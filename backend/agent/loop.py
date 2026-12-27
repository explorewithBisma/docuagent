"""The agent loop for ONE user message: ask the model, run the tools it asks for, give it the results, repeat until it answers in plain text.

Safety rules enforced here (not left to the model):
- at most `max_calls` tool calls per user message;
- an unknown tool, unparsable JSON or invalid arguments are refused with a short message and nothing runs;
- a tool error goes back to the model as a short message;
- a final reply that promises a save request that was never made gets ONE corrective turn (see _should_correct), inside the same tool-call cap;
- the only tools that exist are in tools.TOOLS, and none of them can confirm a document."""

import json
import logging
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from backend.agent.claims import mentions_saving
from backend.agent.llm import AgentLLM, ToolCall
from backend.agent.tools import TOOLS, ToolContext, ToolError, tool_specs
from backend.llm.base import LLMBadOutput, LLMError
from backend.schemas import DuplicateKind
from backend.services import agent_sessions
from backend.services import scope as scoped

log = logging.getLogger(__name__)

MAX_RESULT_CHARS = 1800
LIMIT_REPLY = ("I reached my limit of {n} steps for one message. Tell me to continue and I will pick up where I stopped.")
CORRECTION = ("[app note, not from the user] Your reply talks about saving or approval, but you did not call request_confirmation, so nothing is waiting "
              "for the user. Call request_confirmation NOW only if the user's last message asked you to save or to request a save (or said yes to your offer) "
              "and the checks allow it. Otherwise answer again without saying that a request was or will be made.")
CORRECTION_STEP = "app_check"                  # how the corrective turn shows in the trace; not a tool, and it does not count towards the cap


@dataclass
class TurnResult:
    reply: str
    trace: list[dict[str, Any]]
    limit_reached: bool = False


def _short(text: str, size: int = 200) -> str:
    return text if len(text) <= size else text[:size - 1] + "…"


def _execute(call: ToolCall, ctx: ToolContext, step: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """Runs one tool call. Returns (what the model sees, the trace entry). Never raises."""
    entry: dict[str, Any] = {"step": step, "tool": call.name, "args": {}, "ok": False, "summary": ""}
    tool = TOOLS.get(call.name)
    if tool is None:
        entry["summary"] = f"unknown tool '{_short(call.name, 40)}' (refused)"
        return {"error": f"Unknown tool '{_short(call.name, 40)}'. Available: {', '.join(TOOLS)}."}, entry
    try:
        raw = json.loads(call.arguments or "{}")
        if not isinstance(raw, dict):
            raise ValueError("arguments must be a JSON object")
    except ValueError:
        entry["args"] = {"raw": _short(call.arguments or "", 120)}
        entry["summary"] = "arguments were not valid JSON (refused)"
        return {"error": "Arguments must be a valid JSON object."}, entry
    entry["args"] = raw
    try:
        args = tool.args_model.model_validate(raw)
    except ValidationError as error:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in error.errors()[:4])
        entry["summary"] = _short(f"invalid arguments (refused): {problems}")
        return {"error": _short(f"Invalid arguments: {problems}", 300)}, entry
    try:
        result = tool.run(args, ctx)
    except ToolError as error:
        entry["summary"] = _short(f"error: {error}")
        return {"error": _short(str(error), 300)}, entry
    except Exception:                                              # a bug in a tool must not crash the chat
        log.exception("Tool %s failed", call.name)
        entry["summary"] = "the tool failed unexpectedly"
        return {"error": "The tool failed unexpectedly."}, entry
    entry.update(ok=True, summary=result.summary)
    if result.source_message is not None:
        entry["source_message"] = result.source_message
    if result.changes:
        entry["changes"] = result.changes
    return result.data, entry


def _should_correct(ctx: ToolContext, reply: str, trace: list[dict[str, Any]]) -> bool:
    """The model talked about a save, never tried to request one, nothing is waiting, and a request could actually succeed."""
    if not mentions_saving(reply) or any(entry["tool"] == "request_confirmation" for entry in trace):
        return False
    if agent_sessions.live_pending(ctx.db, ctx.scope, ctx.chat) is not None or ctx.chat.document_id is None:
        return False
    doc = scoped.get_document(ctx.db, ctx.scope, ctx.chat.document_id)
    # request_confirmation would certainly refuse these, so do not spend a model call on them
    return doc is not None and doc.status != "confirmed" and (doc.duplicate or {}).get("kind") != DuplicateKind.exact.value


def run_turn(llm: AgentLLM, ctx: ToolContext, messages: list[dict[str, Any]], max_calls: int) -> TurnResult:
    """`messages` = system prompt + history, ending with the user's new message. The list is extended in place with the turn's tool exchange."""
    specs, trace, made, repairs = tool_specs(), [], 0, 1
    uncorrected: str | None = None                                  # the reply that caused the corrective turn, once there was one
    while True:
        try:
            reply = llm.chat(messages, specs)
        except LLMError as error:
            if isinstance(error, LLMBadOutput) and repairs:         # a malformed tool call: tell the model once, then give up
                repairs -= 1
                messages.append({"role": "user", "content": "[app note, not from the user] Your last tool call was malformed. Call the tool again with valid JSON arguments."})
                continue
            if uncorrected is None:
                raise
            log.warning("The corrective turn failed: %s", error)    # the user still gets the answer we already had
            return TurnResult(uncorrected, trace)
        if not reply.tool_calls:
            text = (reply.content or "").strip() or uncorrected or "I have nothing to add."
            if uncorrected is None and made < max_calls and _should_correct(ctx, text, trace):
                uncorrected = text
                trace.append({"step": len(trace) + 1, "tool": CORRECTION_STEP, "args": {}, "ok": True,
                              "summary": "the reply talked about saving without a request, so the app asked the agent to request it or correct itself"})
                messages += [{"role": "assistant", "content": text}, {"role": "system", "content": CORRECTION}]
                continue
            return TurnResult(text, trace)
        messages.append({"role": "assistant", "content": reply.content,
                         "tool_calls": [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}} for c in reply.tool_calls]})
        for call in reply.tool_calls:
            if made >= max_calls:
                return TurnResult(LIMIT_REPLY.format(n=max_calls), trace, limit_reached=True)
            made += 1
            data, entry = _execute(call, ctx, len(trace) + 1)
            trace.append(entry)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": _short(json.dumps(data, separators=(",", ":"), ensure_ascii=False), MAX_RESULT_CHARS)})
