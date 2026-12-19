"""A safety net for one model mistake: talking about approving or saving without having made a save request.

The note states a fact that is true whenever it is shown (there is no request waiting). It stays quiet in three cases where it only gets in the way:
the agent tried request_confirmation in this turn and was refused (it is explaining why), a sentence that is a question ("Would you like me
to request a save?"), and a draft that is an exact duplicate (it can never be saved, and the duplicate panel already says so). It is NOT hidden for a
saved document UNLESS the reply merely says it is saved: there only an approval or request claim counts ("I'll ask you to approve", "click Approve & Save",
"I've requested a save"), because "already confirmed and saved" is true and needs no correction. It only ever ADDS a note; it never changes the reply
and never saves."""

import re
from typing import Iterable, Optional

from backend.agent.schemas import ToolTraceEntry
from backend.models import Document
from backend.schemas import DuplicateKind

NO_REQUEST_NOTE = "There is no save request waiting for your approval."

_MENTIONS = re.compile(
    r"\bapprov\w*"                                            # approve, approval, approved
    r"|\bsav(e|es|ed|ing)\b"                                   # not "unsaved"
    r"|\b(your|request\w*|ask\w* for) confirmation\b"           # "I'll wait for your confirmation", "requested confirmation"
    r"|\bask\w* you to confirm\b",
    re.IGNORECASE,
)
_APPROVAL = re.compile(                                          # what counts for a document that is ALREADY saved: talk of approval or of a request, not of "saved"
    r"\bapprov\w*"
    r"|\b(your|request\w*|ask\w* for) confirmation\b"
    r"|\bask\w* you to confirm\b"
    r"|\brequest\w*\s+(a\s+|the\s+)?sav(e|ing)\b",
    re.IGNORECASE,
)
_CLOSERS = "\"'”’*_`)]"                                        # Markdown and quotes may follow the "?" or "."
_SENTENCE_BREAK = re.compile(rf"(?<=[.!?])[{re.escape(_CLOSERS)}]*\s+|\n+")


def mentions_saving(reply: str, approval_only: bool = False) -> bool:
    """True if a sentence that is not a question talks about approving or saving (approval_only: about approval or a request, not just "saved")."""
    pattern = _APPROVAL if approval_only else _MENTIONS
    return any(pattern.search(sentence) and not sentence.rstrip(_CLOSERS + " ").endswith("?") for sentence in _SENTENCE_BREAK.split(reply))


def is_unsaveable_duplicate(doc: Optional[Document]) -> bool:
    """A draft that duplicates a saved document exactly: confirm() will always refuse it."""
    return doc is not None and doc.status != "confirmed" and (doc.duplicate or {}).get("kind") == DuplicateKind.exact.value


def needs_note(reply: str, trace: Iterable[ToolTraceEntry], doc: Optional[Document] = None) -> bool:
    """Only meaningful when no request is waiting at the end of the turn."""
    refused = any(entry.tool == "request_confirmation" and not entry.ok for entry in trace)
    already_saved = doc is not None and doc.status == "confirmed"
    return not refused and not is_unsaveable_duplicate(doc) and mentions_saving(reply, approval_only=already_saved)
