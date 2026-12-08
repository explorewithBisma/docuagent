"""A safety net for one model mistake: saying "I'll ask you to approve saving" without calling request_confirmation.

Deliberately simple: a few phrases, checked sentence by sentence, and a sentence with a negation ("cannot", "not", "never") is ignored,
so "This is a duplicate, so it cannot be saved" or "I have not requested a save" never trigger it. It only ever ADDS a note; it never changes
the reply and never saves anything."""

import re

NO_REQUEST_NOTE = "No save request was made. Ask the agent to request the save."

_CLAIM = re.compile(
    r"(ask(ed|ing)? you to (approve|confirm)"
    r"|request(ed|ing)? (a |the |your )?(save|saving|approval|confirmation)"
    r"|(click|press) (the )?approve"
    r"|approve (&|and) save"
    r"|(waiting|awaiting) (for )?(your )?(approval|confirmation)"
    r"|(please|kindly) (approve|confirm) (it|this|the)"
    r"|sent (you )?(a |the )?(save |approval )?request)"
)
_NEGATION = re.compile(r"\b(not|no|never|cannot|can't|can’t|couldn't|unable|didn't|won't|n't)\b|n't\b")
_SENTENCES = re.compile(r"(?<=[.!?\n])\s+")


def claims_a_save_was_requested(reply: str) -> bool:
    for sentence in _SENTENCES.split(reply.lower()):
        if _CLAIM.search(sentence) and not _NEGATION.search(sentence):
            return True
    return False
