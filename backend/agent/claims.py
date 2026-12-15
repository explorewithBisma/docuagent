"""A safety net for one model mistake: talking about approving or saving without having made a save request.

The note states a fact that is true whenever it is shown (there is no request waiting). It stays quiet in two cases where it only gets in the way:
the agent tried request_confirmation in this turn and was refused (it is explaining why), and a sentence that is a question ("Would you like me
to request a save?"). It only ever ADDS a note; it never changes the reply and never saves."""

import re
from typing import Iterable

from backend.agent.schemas import ToolTraceEntry

NO_REQUEST_NOTE = "There is no save request waiting for your approval."

_MENTIONS = re.compile(
    r"\bapprov\w*"                                            # approve, approval, approved
    r"|\bsav(e|es|ed|ing)\b"                                   # not "unsaved"
    r"|\b(your|request\w*|ask\w* for) confirmation\b"           # "I'll wait for your confirmation", "requested confirmation"
    r"|\bask\w* you to confirm\b",
    re.IGNORECASE,
)
_CLOSERS = "\"'”’*_`)]"                                        # Markdown and quotes may follow the "?" or "."
_SENTENCE_BREAK = re.compile(rf"(?<=[.!?])[{re.escape(_CLOSERS)}]*\s+|\n+")


def mentions_saving(reply: str) -> bool:
    """True if a sentence that is not a question talks about approving or saving."""
    return any(_MENTIONS.search(sentence) and not sentence.rstrip(_CLOSERS + " ").endswith("?") for sentence in _SENTENCE_BREAK.split(reply))


def needs_note(reply: str, trace: Iterable[ToolTraceEntry]) -> bool:
    """Only meaningful when no request is waiting at the end of the turn."""
    refused = any(entry.tool == "request_confirmation" and not entry.ok for entry in trace)
    return not refused and mentions_saving(reply)
