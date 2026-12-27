"""Operator commands. Run from the repo root, inside the virtual environment:

    python -m backend.cli adopt-legacy --email owner@example.com [--company-name "Real Company Ltd"] [--dry-run]

`adopt-legacy` makes a NEW account the owner of the data that existed before accounts (see backend/services/legacy.py). It asks for the password at a hidden
prompt, twice. A password is NEVER taken from the command line (it would stay in the shell history and in the process list), and it is never printed or logged.

Exit codes: 0 done (or a dry run), 1 refused (nothing was changed), 2 wrong usage or the passwords did not match (nothing was changed)."""

import argparse
import getpass
import sys
from typing import Callable, Optional, Sequence, TextIO

from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.database import SchemaOutOfDate, check_schema_current, make_engine
from backend.services import legacy

PASSWORD_ON_COMMAND_LINE = "This command never takes a password on the command line (it would stay in your shell history). It asks for it at a hidden prompt."


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m backend.cli", description="DocuAgent operator commands.", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    adopt = commands.add_parser("adopt-legacy", allow_abbrev=False, help="make a new account the owner of the data from before accounts",
                                description="Makes a NEW user the owner of the legacy company (the one nobody belongs to), gives that user the old chats and moves the "
                                            "old files into uploads/<company id>/. Asks for the password at a hidden prompt.")
    adopt.add_argument("--email", required=True, help="the new owner's email (must not be registered yet)")
    adopt.add_argument("--company-name", default=None, help="a new name for the legacy company (its real name); kept when omitted")
    adopt.add_argument("--company-id", type=int, default=None, help="only needed when more than one company has no owner")
    adopt.add_argument("--dry-run", action="store_true", help="show what would change and change nothing (no password is asked, no backup is made)")
    adopt.add_argument("--backup-done", action="store_true", help="only for a database that is not SQLite: you have made a backup yourself")
    return parser


def _adopt(args: argparse.Namespace, settings: Settings, ask: Callable[[str], str], out: TextIO, err: TextIO) -> int:
    sqlite = make_url(settings.sqlalchemy_url).get_backend_name() == "sqlite"
    if not sqlite and not args.dry_run and not args.backup_done:
        print("Refused: this database is not a SQLite file, so it cannot be backed up here. Back it up with your database's own tool, then run again with --backup-done.", file=err)
        return 1
    engine = make_engine(settings.sqlalchemy_url)
    try:
        try:
            check_schema_current(engine)
        except SchemaOutOfDate as error:
            print(f"Refused: {error}", file=err)
            return 1
        with Session(engine, expire_on_commit=False) as session:
            try:
                plan = legacy.plan_adoption(session, settings, email=args.email, company_name=args.company_name, company_id=args.company_id)
            except legacy.LegacyError as error:
                print(f"Refused: {error}", file=err)
                return 1
            print("\n".join(plan.lines(args.dry_run)), file=out)
            if args.dry_run:
                print("Dry run: nothing was changed, nothing was backed up.", file=out)
                return 0

            password = ask(f"Password for {plan.email} (hidden): ")
            if ask("Type it again to confirm (hidden): ") != password:
                print("The two passwords are not the same. Nothing was changed.", file=err)
                return 2
            try:
                legacy.check_password(password)
                if sqlite:
                    backup = legacy.backup_database(settings)
                    print(f"Backup made: {backup.name}", file=out)
                result = legacy.apply_adoption(session, settings, plan, password=password)
            except legacy.LegacyError as error:
                print(f"Refused: {error}", file=err)
                return 1
            print(f"Done. {plan.email} is now the owner of company #{result.company_id}. {result.chats_moved} chat(s) given to them, {result.files_moved} file(s) moved "
                  f"into uploads/{result.company_id}/.", file=out)
            for action in result.skipped:
                print(f"  not moved: document {action.document_id} ({action.filename}): {action.action}", file=out)
            return 0
    finally:
        engine.dispose()


def main(argv: Optional[Sequence[str]] = None, *, settings: Optional[Settings] = None, ask: Callable[[str], str] = getpass.getpass,
         out: Optional[TextIO] = None, err: Optional[TextIO] = None) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(token.lower().startswith(("--pass", "--pw", "-p")) for token in argv):          # refused WITHOUT printing the token: it may be the password
        print(PASSWORD_ON_COMMAND_LINE, file=err)
        return 2
    parser = build_parser()
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        print(f"Unknown option(s) ({len(unknown)}). {PASSWORD_ON_COMMAND_LINE}", file=err)       # the values are not echoed
        return 2
    return _adopt(args, settings or get_settings(), ask, out, err)


if __name__ == "__main__":
    sys.exit(main())
