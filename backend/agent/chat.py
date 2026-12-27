"""One chat turn: store the user's message, run the agent loop, store the reply. No model call happens unless the user sends a message."""

from sqlalchemy.orm import Session

from backend.agent import prompts
from backend.agent.claims import NO_REQUEST_NOTE, needs_note
from backend.agent.llm import AgentLLM
from backend.agent.loop import run_turn
from backend.agent.schemas import ChatRequest, ChatResponse, ToolTraceEntry
from backend.agent.tools import ToolContext
from backend.config import Settings
from backend.llm.runner import ResilientExtractor
from backend.services import agent_sessions
from backend.services.documents import WorkflowError
from backend.services import scope as scoped
from backend.services.scope import Scope


def handle_chat(db: Session, settings: Settings, extractor: ResilientExtractor, llm: AgentLLM, scope: Scope, request: ChatRequest) -> ChatResponse:
    chat = agent_sessions.get_or_create(db, scope, request.document_id)       # 404 for a document that is not the caller's company's
    try:
        scoped.spend(db, scope, "chat", settings.daily_chat_cap)                  # one AI call to the company's daily allowance, counted before the model is asked
    except scoped.CapReached as cap:
        raise WorkflowError(429, f"{cap} Try again later.", {"Retry-After": str(cap.retry_after_seconds)})
    agent_sessions.append(chat, "user", request.message)
    db.commit()                                                  # the message is kept even if the model is unavailable

    doc = scoped.get_document(db, scope, chat.document_id) if chat.document_id is not None else None
    messages = [{"role": "system", "content": prompts.system_prompt(chat.document_id, doc.status if doc else None)},
                *agent_sessions.model_history(chat, settings.agent_history_messages)]
    result = run_turn(llm, ToolContext(db, settings, extractor, chat, scope), messages, settings.agent_max_tool_calls)

    trace = [ToolTraceEntry.model_validate(entry) for entry in result.trace]
    agent_sessions.append(chat, "assistant", result.reply, tool_trace=[t.model_dump(mode="json") for t in trace], limit_reached=result.limit_reached)
    pending = agent_sessions.live_pending(db, scope, chat)
    if pending is None and needs_note(result.reply, trace, scoped.get_document(db, scope, chat.document_id) if chat.document_id is not None else None):
        agent_sessions.append(chat, "note", NO_REQUEST_NOTE)         # the user knows nothing is waiting
    db.commit()
    return ChatResponse(reply=result.reply, tool_trace=trace, pending_action=pending, limit_reached=result.limit_reached)
