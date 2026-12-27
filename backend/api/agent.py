"""Agent endpoints. Thin: they call backend.agent.chat and backend.services.agent_sessions.

Every route needs a login and a trusted Origin. A chat belongs to ONE user and ONE document: the URL and the body carry only the document number, and the
server builds the chat's id from the login (`co<company>-u<user>-doc<document>`), so there is no chat id for a client to guess. Someone else's chat, a
document of another company and a chat nobody started all answer the same 404.

The agent can only REQUEST a save. The document is confirmed by POST /agent/documents/{id}/approve, which the UI calls when the user clicks
"Approve & Save": it checks that the fields did not change since the request, then runs the same confirm step as POST /documents/{id}/confirm."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.agent.chat import handle_chat
from backend.agent.llm import AgentLLM, build_agent_llm
from backend.agent.schemas import ApproveRequest, ApproveResponse, ChatMessageOut, ChatRequest, ChatResponse, PendingAction, RejectResponse, SessionOut
from backend.api.auth import get_scope, require_trusted_origin
from backend.api.documents import get_extractor
from backend.config import Settings, get_settings
from backend.database import get_db
from backend.llm.base import LLMError, LLMNotConfigured
from backend.llm.runner import ResilientExtractor
from backend.services import agent_sessions
from backend.services import documents as docs
from backend.services.scope import Scope

router = APIRouter(prefix="/agent", tags=["agent"], dependencies=[Depends(require_trusted_origin)])


def get_agent_llm(settings: Settings = Depends(get_settings)) -> AgentLLM:
    """The agent's model. Tests replace this dependency with a scripted fake."""
    return build_agent_llm(settings)


def _raise(error: docs.WorkflowError):
    raise HTTPException(status_code=error.status_code, detail=error.detail, headers=error.headers or None)


def _session_out(db: Session, scope: Scope, chat) -> SessionOut:
    pending = agent_sessions.live_pending(db, scope, chat)
    return SessionOut(session_id=chat.id, document_id=chat.document_id, pending_action=PendingAction.model_validate(pending) if pending else None,
                      messages=[ChatMessageOut(index=i, role=m["role"], content=m["content"], tool_trace=m.get("tool_trace", []), limit_reached=m.get("limit_reached", False)) for i, m in enumerate(chat.messages)])


@router.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest, scope: Scope = Depends(get_scope), db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
         extractor: ResilientExtractor = Depends(get_extractor), llm: AgentLLM = Depends(get_agent_llm)) -> ChatResponse:
    try:
        return handle_chat(db, settings, extractor, llm, scope, request)
    except docs.WorkflowError as error:
        _raise(error)
    except LLMNotConfigured as error:
        raise HTTPException(503, {"message": str(error)})
    except LLMError as error:
        raise HTTPException(503, {"message": "The agent's AI model is busy or unavailable right now. Please try again in a minute.", "errors": [str(error)]})


@router.get("/documents/{document_id}/session", response_model=SessionOut)
def get_session(document_id: int, scope: Scope = Depends(get_scope), db: Session = Depends(get_db)) -> SessionOut:
    """The caller's own chat about this document (404 until they have sent a message)."""
    try:
        return _session_out(db, scope, agent_sessions.get_or_404(db, scope, document_id))
    except docs.WorkflowError as error:
        _raise(error)


@router.post("/documents/{document_id}/approve", response_model=ApproveResponse)
def approve(document_id: int, body: ApproveRequest = ApproveRequest(), scope: Scope = Depends(get_scope), db: Session = Depends(get_db),
            settings: Settings = Depends(get_settings)) -> ApproveResponse:
    """The user clicked Approve & Save."""
    try:
        chat = agent_sessions.get_or_404(db, scope, document_id)
        doc = agent_sessions.approve(db, settings, scope, chat, body.acknowledge_instruction_warning)
        return ApproveResponse(document=docs.to_out(doc), message=f"Document {doc.id} saved.")
    except docs.WorkflowError as error:
        _raise(error)


@router.post("/documents/{document_id}/reject", response_model=RejectResponse)
def reject(document_id: int, scope: Scope = Depends(get_scope), db: Session = Depends(get_db)) -> RejectResponse:
    """The user clicked Reject."""
    try:
        return RejectResponse(message=agent_sessions.reject(db, agent_sessions.get_or_404(db, scope, document_id)))
    except docs.WorkflowError as error:
        _raise(error)
