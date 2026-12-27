"""Request and response models of the agent API."""

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.schemas import DocumentOut


class ChatRequest(BaseModel):
    """A message about one of the caller's documents. There is no session id: the server builds it from the login and the document, so a client cannot
    name (or guess) anyone else's chat, and a request that tries to send one is refused."""
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    document_id: int


class FieldChange(BaseModel):
    field: str
    old: Optional[str] = None                             # readable text; null = the field was empty. Line items read like "2 items: Widget x2 @ 10 = 20"
    new: Optional[str] = None


class ToolTraceEntry(BaseModel):
    step: int
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    ok: bool
    summary: str = ""
    source_message: Optional[dict[str, Any]] = None      # update_fields: which user message the values came from {index, text}
    changes: list[FieldChange] = Field(default_factory=list)   # update_fields: the fields that really changed (old -> new); empty for other tools


class PendingAction(BaseModel):
    type: str = "confirm_document"
    document_id: int
    save_anyway: bool = False
    fields_hash: str                                      # hash of the document's fields when approval was requested
    summary: dict[str, Any] = Field(default_factory=dict)
    requested_at: str


class ChatResponse(BaseModel):
    reply: str
    tool_trace: list[ToolTraceEntry]
    pending_action: Optional[PendingAction] = None
    limit_reached: bool = False                           # True: the agent stopped at its tool-call limit for this message; the user can say "continue"


class ChatMessageOut(BaseModel):
    index: int
    role: str                                             # user | assistant | note
    content: str
    tool_trace: list[ToolTraceEntry] = Field(default_factory=list)
    limit_reached: bool = False


class SessionOut(BaseModel):
    session_id: str
    document_id: Optional[int] = None
    messages: list[ChatMessageOut]
    pending_action: Optional[PendingAction] = None


class ApproveRequest(BaseModel):
    acknowledge_instruction_warning: bool = False     # the user ticked "I checked the original document"


class ApproveResponse(BaseModel):
    document: DocumentOut
    message: str


class RejectResponse(BaseModel):
    message: str
