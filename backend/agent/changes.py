"""Readable old -> new values for the agent's trace: which fields an `update_fields` call really changed. Plain text for people, never sent to the model."""

from typing import Any, Optional

MAX_ITEMS_SHOWN = 5


def _number(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) and value == int(value) and abs(value) < 1e15 else str(value)


def _line_item(item: dict[str, Any]) -> str:
    text = item.get("description") or "(no description)"
    if item.get("quantity") is not None:
        text += f" x{_number(item['quantity'])}"
    if item.get("unit_price") is not None:
        text += f" @ {_number(item['unit_price'])}"
    if item.get("amount") is not None:
        text += f" = {_number(item['amount'])}"
    return text


def describe(value: Any) -> Optional[str]:
    """None for 'nothing there'; a line-item list becomes '2 items: Widget x2 @ 10 = 20; Gadget = 5'."""
    if value is None or value == "" or value == []:
        return None
    if isinstance(value, list):
        shown = "; ".join(_line_item(item) for item in value[:MAX_ITEMS_SHOWN])
        more = len(value) - MAX_ITEMS_SHOWN
        return f"{len(value)} item{'s' if len(value) != 1 else ''}: {shown}" + (f"; and {more} more" if more > 0 else "")
    return _number(value) if isinstance(value, float) else str(value)


def changes_between(before: dict[str, Any], after: dict[str, Any], fields: list[str]) -> list[dict[str, Optional[str]]]:
    """One entry per field whose stored value really changed (a value sent again unchanged is not a change)."""
    return [{"field": name, "old": describe(before.get(name)), "new": describe(after.get(name))} for name in sorted(fields) if before.get(name) != after.get(name)]
