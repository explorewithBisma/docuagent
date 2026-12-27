"""WHO MAY SEE WHAT: the only module that queries the `documents` and `chat_sessions` tables by itself.

A `Scope` (company + user) comes from the login cookie (api/auth.py: `get_scope`), never from a request body or a tool argument. Everything that needs a
document asks THIS module, so a company can never reach another company's rows by forgetting a `where`. A test (tests/test_isolation.py) scans the
source and fails when `select(Document)`, `session.get(Document, ...)` and friends appear anywhere else.

Another company's id answers exactly like a missing one: `get_document` returns None for both, and the caller says 404 in both cases."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from backend.models import ChatSession, Document, UsageEvent, utcnow


@dataclass(frozen=True)
class Scope:
    company_id: int
    user_id: int


def documents(scope: Scope) -> Select:
    """`select(Document)` limited to the scope's company. Add filters and ordering to it; never start a document query any other way."""
    return select(Document).where(Document.company_id == scope.company_id)


def get_document(session: Session, scope: Scope, document_id: int) -> Optional[Document]:
    """The document, or None when it does not exist OR belongs to another company (the same answer on purpose)."""
    return session.scalar(documents(scope).where(Document.id == document_id))


def find_by_hash(session: Session, scope: Scope, file_hash: str) -> Optional[Document]:
    """The company's own document made from this exact file. Another company's copy is invisible."""
    return session.scalar(documents(scope).where(Document.file_hash == file_hash))


# --- chats: one per user and document --------------------------------------------------------------------------------------------------------------
def chat_id(scope: Scope, document_id: int) -> str:
    """The id of the caller's chat about a document. Built here from the login; a client never sends or chooses it."""
    return f"co{scope.company_id}-u{scope.user_id}-doc{document_id}"


def chats(scope: Scope) -> Select:
    """`select(ChatSession)` limited to the caller's OWN chats (their company AND their user). Never start a chat query any other way."""
    return select(ChatSession).where(ChatSession.company_id == scope.company_id, ChatSession.user_id == scope.user_id)


def get_chat(session: Session, scope: Scope, chat: str) -> Optional[ChatSession]:
    """The caller's chat with this id, or None. Someone else's chat (another company OR another user of the same company) is None too."""
    return session.scalar(chats(scope).where(ChatSession.id == chat))


def company_chats(session: Session, scope: Scope) -> list[ChatSession]:
    """Every chat of the caller's COMPANY, whoever owns it: only for closing a save request when a document is saved (all its users must see that it is
    closed). Never to show a chat to a user."""
    return list(session.scalars(select(ChatSession).where(ChatSession.company_id == scope.company_id)))


# --- ADMIN reads for the one-off `adopt-legacy` command (backend/services/legacy.py). Not scoped to a user on purpose: they take a company id that the
# --- operator chose on the command line, never one from a request. A test fails if anything but legacy.py uses them.
def company_documents(session: Session, company_id: int) -> list[Document]:
    return list(session.scalars(select(Document).where(Document.company_id == company_id).order_by(Document.id)))


def unowned_chats(session: Session, company_id: int) -> list[ChatSession]:
    """The company's old chats that no user owns yet (`user_id` NULL)."""
    return list(session.scalars(select(ChatSession).where(ChatSession.company_id == company_id, ChatSession.user_id.is_(None)).order_by(ChatSession.id)))


def chat_id_taken(session: Session, chat: str) -> bool:
    return session.scalar(select(ChatSession.id).where(ChatSession.id == chat)) is not None


# --- the daily cap on AI calls ---------------------------------------------------------------------------------------------------
class CapReached(Exception):
    def __init__(self, kind: str, limit: int, retry_after_seconds: int):
        super().__init__(f"Your company has used its {limit} {kind}s for the last 24 hours.")
        self.kind, self.limit, self.retry_after_seconds = kind, limit, retry_after_seconds


def spend(session: Session, scope: Scope, kind: str, limit: int, window: timedelta = timedelta(hours=24)) -> None:
    """Records one AI call for the company, or raises CapReached when it already made `limit` in the last 24 hours. The row is committed at once, BEFORE the
    call is made, so a call that fails still counts (a failing document must not be a way to burn the quota)."""
    now = utcnow()
    since = now - window
    times = list(session.scalars(select(UsageEvent.at).where(UsageEvent.company_id == scope.company_id, UsageEvent.kind == kind, UsageEvent.at > since)
                                 .order_by(UsageEvent.at)))
    if len(times) >= limit:
        # the call that made room is the (count - limit + 1)-th oldest one; with a cap of 0 nothing ever frees up, so say "a day"
        free_at = times[len(times) - limit] + window if limit > 0 else now + window
        raise CapReached(kind, limit, max(1, int((free_at - now).total_seconds()) + 1))
    session.add(UsageEvent(company_id=scope.company_id, user_id=scope.user_id, kind=kind, at=now))
    session.commit()


def count_recent(session: Session, scope: Scope, kind: str, window: timedelta = timedelta(hours=24)) -> int:
    return session.scalar(select(func.count()).select_from(UsageEvent).where(UsageEvent.company_id == scope.company_id, UsageEvent.kind == kind,
                                                                             UsageEvent.at > utcnow() - window)) or 0
