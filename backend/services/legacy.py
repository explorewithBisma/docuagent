"""`adopt-legacy`: give the data that existed before accounts to its first owner. Run once, by the operator, from the command line (backend/cli.py).

Before accounts the app had one shared pile of documents and chats. Migrations 0003 and 0004 put all of it in ONE company that nobody belongs to ("Default company").
This module makes a NEW user the owner of that company, hands the old chats to that user (ids rebuilt in the `co<company>-u<user>-doc<document>` form, every
message and trace kept as it was) and moves the old flat files from `uploads/` into `uploads/<company id>/`.

Why a command and not "the first person to register claims it": on a server open to the internet a stranger could claim the data. The operator proves who they
are by having shell access, and the password is typed into a hidden prompt, never into the command line.

Safety rules kept here:
  * everything is checked BEFORE anything is written (`plan_adoption` changes nothing); `--dry-run` stops there;
  * the database is backed up before the first write (`backup_database`, SQLite backup API);
  * the database change is ONE transaction; if it fails, the files that were moved are moved back;
  * a file is moved only from the flat top level of the upload folder: a database row that points anywhere else (a changed row, a path from another machine)
    never makes this command touch that file;
  * a missing file is reported and skipped, never fatal; nothing is deleted."""

import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.models import Company, Membership, User, utcnow
from backend.services import accounts, passwords
from backend.services import scope as scoped
from backend.services.scope import Scope


class LegacyError(Exception):
    """Something that stops the command. The message is for the operator and never contains a password."""


@dataclass
class FileAction:
    document_id: int
    filename: str
    action: str                        # move | in place | already there | missing | outside | conflict
    source: Optional[Path] = None
    target: Optional[Path] = None


@dataclass
class Plan:
    company_id: int
    company_name: str
    new_name: Optional[str]
    email: str
    documents: int
    chats: list[tuple[str, int]]       # (old id, document id); the new id needs the new user's number
    files: list[FileAction]

    def lines(self, dry_run: bool) -> list[str]:
        moves = [f for f in self.files if f.action == "move"]
        lines = ["DRY RUN - this is what WOULD change (nothing is written):" if dry_run else "Changes to make:",
                 f"  company #{self.company_id} \"{self.company_name}\"" + (f" -> renamed \"{self.new_name}\"" if self.new_name else " (name kept)"),
                 f"  new user {self.email} becomes its OWNER (a new account; password set from the hidden prompt)",
                 f"  {self.documents} document(s) stay in the company",
                 f"  {len(self.chats)} old chat(s) are given to the new user, ids rebuilt as co{self.company_id}-u<new user>-doc<document>; messages and traces are not changed",
                 f"  {len(moves)} file(s) move into uploads/{self.company_id}/"]
        for other, label in (("already there", "already in the company folder (path updated only)"), ("in place", "already in the company folder"),
                             ("missing", "MISSING on disk (reported, skipped)"), ("outside", "NOT in the flat upload folder (skipped, not touched)"),
                             ("conflict", "a different file is already at the destination (skipped)")):
            found = [f for f in self.files if f.action == other]
            if found:
                lines.append(f"  {len(found)} file(s) {label}: " + ", ".join(f"document {f.document_id} ({f.filename})" for f in found))
        return lines


@dataclass
class Result:
    user_id: int
    company_id: int
    chats_moved: int
    files_moved: int
    skipped: list[FileAction] = field(default_factory=list)


# --- before anything is written ---------------------------------------------------------------------------------------------------------------------
def check_password(password: str) -> None:
    """The same rule as registration. The message never repeats the password."""
    try:
        accounts._check_password(password)
    except accounts.AccountError as error:
        raise LegacyError(error.detail)


def _flat_file(settings: Settings, stored: str) -> tuple[Optional[Path], str]:
    """(the file on disk, its name). The stored path is tried first, then the same name in the upload folder (the project may have moved)."""
    name = Path(stored).name
    for candidate in (Path(stored), Path(settings.upload_dir) / name):
        if candidate.is_file():
            return candidate, name
    return None, name


def _plan_file(settings: Settings, company_id: int, document_id: int, stored: str) -> FileAction:
    root = Path(settings.upload_dir).resolve()
    target = root / str(company_id) / Path(stored).name
    source, name = _flat_file(settings, stored)
    if source is None:
        return FileAction(document_id, name, "missing")
    source = source.resolve()
    if source == target:
        return FileAction(document_id, name, "in place", source, target)
    if source.parent != root:                                              # anywhere but the flat top level: not ours to move
        return FileAction(document_id, name, "outside", source, target)
    if target.exists():
        same = target.is_file() and target.stat().st_size == source.stat().st_size and target.read_bytes() == source.read_bytes()
        return FileAction(document_id, name, "already there" if same else "conflict", source, target)
    return FileAction(document_id, name, "move", source, target)


def plan_adoption(session: Session, settings: Settings, *, email: str, company_name: Optional[str], company_id: Optional[int] = None) -> Plan:
    """Checks everything and says what would happen. Writes nothing."""
    email = accounts.normalize_email(email)
    if len(email) > 254 or not accounts.EMAIL_PATTERN.match(email):
        raise LegacyError("Enter a valid email address.")
    new_name = None
    if company_name is not None:
        try:
            new_name = accounts._clean(company_name, "company name", 2, 120)
            accounts._check_company_text(new_name, "company name", "name")
        except accounts.AccountError as error:
            raise LegacyError(error.detail)
    if session.scalar(select(User.id).where(User.email == email)) is not None:
        raise LegacyError("An account with this email already exists (it belongs to a company). adopt-legacy creates a NEW account: use another email.")

    owned = select(Membership.company_id)
    if company_id is not None:
        company = session.get(Company, company_id)
        if company is None:
            raise LegacyError(f"There is no company #{company_id}.")
        if session.scalar(select(func.count()).select_from(Membership).where(Membership.company_id == company.id)):
            raise LegacyError(f"Company #{company.id} \"{company.name}\" already has an owner. Nothing to adopt.")
    else:
        found = []
        for candidate in session.scalars(select(Company).where(Company.id.not_in(owned)).order_by(Company.id)):
            if scoped.company_documents(session, candidate.id) or scoped.unowned_chats(session, candidate.id):
                found.append(candidate)
        if not found:
            raise LegacyError("There is no company without an owner that holds documents or chats, so there is nothing to adopt (was it already adopted? "
                              "a company that has an owner is never touched).")
        if len(found) > 1:
            listing = "; ".join(f"#{c.id} \"{c.name}\" ({len(scoped.company_documents(session, c.id))} document(s))" for c in found)
            raise LegacyError(f"More than one company has no owner: {listing}. Choose one with --company-id.")
        company = found[0]

    documents = scoped.company_documents(session, company.id)
    chats = [(chat.id, chat.document_id) for chat in scoped.unowned_chats(session, company.id)]
    files = [_plan_file(settings, company.id, d.id, d.file_path) for d in documents]
    return Plan(company.id, company.name, new_name, email, len(documents), chats, files)


# --- the backup ---------------------------------------------------------------------------------------------------------------------------------------
def backup_database(settings: Settings, now: Optional[datetime] = None) -> Path:
    """A consistent copy of the SQLite database next to it (`<name>.bak-<time>-before-adopt-legacy.db`), checked before it is trusted."""
    url = make_url(settings.sqlalchemy_url)
    if url.get_backend_name() != "sqlite" or not url.database:
        raise LegacyError("This database is not a SQLite file, so it cannot be backed up here. Back it up with your database's own tool, then run again with --backup-done.")
    source = Path(url.database)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    target = source.with_name(f"{source.stem}.bak-{stamp}-before-adopt-legacy{source.suffix}")
    if target.exists():
        raise LegacyError(f"The backup file {target.name} already exists; wait a second and run again.")
    reading = sqlite3.connect(f"file:{source.resolve().as_posix()}?mode=ro", uri=True)
    writing = sqlite3.connect(target)
    try:
        with writing:
            reading.backup(writing)
        if writing.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise LegacyError(f"The backup {target.name} did not pass its integrity check; nothing was changed.")
    finally:
        reading.close()
        writing.close()
    return target


# --- the change ----------------------------------------------------------------------------------------------------------------------------------------
def apply_adoption(session: Session, settings: Settings, plan: Plan, *, password: str) -> Result:
    """Creates the owner, renames the company if asked, hands over the chats and moves the files. One database transaction; files already moved are
    moved back if it fails."""
    check_password(password)
    moved: list[tuple[Path, Path]] = []
    try:
        company = session.get(Company, plan.company_id)
        assert company is not None
        user = User(email=plan.email, password_hash=passwords.hash_password(password), display_name=None, is_active=True, created_at=utcnow())
        session.add(user)
        session.flush()
        session.add(Membership(user_id=user.id, company_id=company.id, role="owner", created_at=utcnow()))
        if plan.new_name:
            company.name = plan.new_name
        owner = Scope(company_id=company.id, user_id=user.id)

        chats = {chat.id: chat for chat in scoped.unowned_chats(session, company.id)}
        for old_id, document_id in plan.chats:
            new_id = scoped.chat_id(owner, document_id)
            if scoped.chat_id_taken(session, new_id):
                raise LegacyError(f"A chat with the id {new_id} already exists; nothing was changed.")
            chat = chats[old_id]
            chat.id, chat.user_id = new_id, user.id               # messages, traces and everything else stay exactly as they were
            session.flush()

        by_id = {d.id: d for d in scoped.company_documents(session, company.id)}
        skipped = []
        for action in plan.files:
            if action.action == "move":
                action.target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(action.source), str(action.target))
                moved.append((action.source, action.target))
                by_id[action.document_id].file_path = str(action.target)
            elif action.action == "already there":
                by_id[action.document_id].file_path = str(action.target)
            elif action.action != "in place":
                skipped.append(action)
        session.commit()
    except Exception:
        session.rollback()
        for source, target in reversed(moved):
            if target.exists() and not source.exists():
                shutil.move(str(target), str(source))
        raise
    return Result(user_id=user.id, company_id=company.id, chats_moved=len(plan.chats), files_moved=len(moved), skipped=skipped)
