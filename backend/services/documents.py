"""The document workflow, kept out of the API layer so it can be tested without HTTP:

  upload  -> check type / size / pages -> same file before? (return it, no LLM call) -> LLM extraction -> validation -> duplicate check -> draft
  patch   -> the user fixes fields -> validation and duplicate check run again
  confirm -> blocked by an exact duplicate (always), by error-level issues (unless overridden) or by an instruction-like-text warning the user
             has not acknowledged -> status "confirmed" (and every chat's waiting save request for this document is closed)
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.llm.runner import ExtractionFailed, ResilientExtractor
from backend.models import Document, utcnow
from backend.schemas import (DocumentOut, DocumentStatus, DocumentSummary, DuplicateKind, DuplicateMatch, Invoice, Issue)
from backend.services import scope as scoped
from backend.services.duplicates import find_duplicate
from backend.services.scope import Scope
from backend.services.files import SourceFile, UnreadableFile, count_pages, detect_file_type, sha256_hex
from backend.services.normalize import normalize_invoice_number, normalize_vendor
from backend.services.validation import INSTRUCTION_WARNING, has_errors, validate_invoice


class WorkflowError(Exception):
    """A problem the user can act on. `status_code` is the HTTP status the API answers with; `detail` is the message (or a dict)."""

    def __init__(self, status_code: int, detail: Any, headers: Optional[dict[str, str]] = None):
        super().__init__(str(detail))
        self.status_code, self.detail, self.headers = status_code, detail, headers or {}


@dataclass
class UploadResult:
    document: Document
    file_duplicate: bool
    message: str


# --- conversions ---------------------------------------------------------------------------------------------------------
def to_out(doc: Document) -> DocumentOut:
    return DocumentOut(id=doc.id, status=DocumentStatus(doc.status), filename=doc.filename, content_type=doc.content_type, file_hash=doc.file_hash,
                       provider=doc.provider, data=Invoice.model_validate(doc.data), issues=[Issue.model_validate(i) for i in doc.issues],
                       duplicate=DuplicateMatch.model_validate(doc.duplicate) if doc.duplicate else None,
                       created_at=doc.created_at, confirmed_at=doc.confirmed_at)


def to_summary(doc: Document) -> DocumentSummary:
    data = doc.data or {}
    return DocumentSummary(id=doc.id, status=DocumentStatus(doc.status), filename=doc.filename, vendor_name=data.get("vendor_name"),
                           invoice_number=data.get("invoice_number"), invoice_date=data.get("invoice_date"), currency=data.get("currency"),
                           total=data.get("total"), issue_count=len(doc.issues or []), created_at=doc.created_at)


def _analyse(session: Session, settings: Settings, scope: Scope, doc: Document, invoice: Invoice) -> None:
    """(Re)compute everything derived from the data: issues, duplicate result and the searchable columns."""
    if doc.company_id != scope.company_id:                 # cannot happen through the routes; a bug elsewhere must not touch another company's row
        raise WorkflowError(404, f"Document {doc.id} was not found.")
    doc.data = invoice.model_dump(mode="json")
    doc.issues = [issue.model_dump(mode="json") for issue in validate_invoice(invoice, settings.amount_tolerance)]
    match = find_duplicate(session, scope, invoice, settings, exclude_id=doc.id)
    doc.duplicate = match.model_dump(mode="json") if match else None
    doc.vendor_key = normalize_vendor(invoice.vendor_name)
    doc.invoice_number_key = normalize_invoice_number(invoice.invoice_number)
    doc.total = invoice.total
    doc.invoice_date = invoice.invoice_date


def _extract(extractor: ResilientExtractor, source: SourceFile):
    try:
        return extractor.extract(source)
    except ExtractionFailed as failure:
        # nothing is saved when this fails. A cut-off answer is a 422 (the document is the problem, not the service).
        status = 422 if failure.truncated else 502 if failure.bad_output else 503
        raise WorkflowError(status, {"message": failure.message, "errors": [] if failure.truncated else failure.errors})


# --- upload ------------------------------------------------------------------------------------------------------------------
def create_from_upload(session: Session, settings: Settings, extractor: ResilientExtractor, scope: Scope, filename: str, data: bytes) -> UploadResult:
    if not data:
        raise WorkflowError(400, "The file is empty.")
    if len(data) > settings.max_upload_bytes:
        raise WorkflowError(413, f"The file is larger than {settings.max_upload_mb} MB.")
    file_type = detect_file_type(data)              # by the first bytes: a renamed .txt or .exe is refused whatever it is called
    if file_type is None:
        raise WorkflowError(415, "Only PDF, PNG and JPG files are accepted (the file content is not one of them).")

    file_hash = sha256_hex(data)
    existing = scoped.find_by_hash(session, scope, file_hash)          # this company's own copy only: another company's upload is invisible
    if existing is not None:                         # the same file again: no LLM call, no new record, no cap used
        return UploadResult(existing, True, f"This exact file was already uploaded (document #{existing.id}). Showing that record.")

    try:
        pages = count_pages(data, file_type)
    except UnreadableFile as error:
        raise WorkflowError(422, str(error))
    if pages > settings.max_pages:
        raise WorkflowError(422, f"The PDF has {pages} pages; the limit is {settings.max_pages}.")

    try:
        scoped.spend(session, scope, "upload", settings.daily_upload_cap)          # counted BEFORE the AI call, so a failing call counts too
    except scoped.CapReached as cap:
        raise WorkflowError(429, f"{cap} Try again later.", {"Retry-After": str(cap.retry_after_seconds)})
    result = _extract(extractor, SourceFile(data, file_type.mime, pages))

    folder = Path(settings.upload_dir) / str(scope.company_id)                      # one folder per company
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{file_hash}.{file_type.extension}"
    path.write_bytes(data)
    doc = Document(company_id=scope.company_id, status="draft", filename=Path(filename or "upload").name[:255], content_type=file_type.mime, file_hash=file_hash,
                   file_path=str(path), provider=result.provider, data={}, issues=[])
    session.add(doc)
    try:
        session.flush()                              # gives the document its id (the duplicate check excludes it)
    except IntegrityError:                           # two uploads of the same file raced: the other one won, show its record
        session.rollback()
        existing = scoped.find_by_hash(session, scope, file_hash)
        if existing is None:
            raise
        return UploadResult(existing, True, f"This exact file was already uploaded (document #{existing.id}). Showing that record.")
    _analyse(session, settings, scope, doc, result.invoice)
    session.commit()
    message = ""
    if doc.duplicate:
        message = ("Duplicate: " if doc.duplicate["kind"] == "exact" else "Possible duplicate: ") + doc.duplicate["reason"]
    return UploadResult(doc, False, message)


# --- edit and confirm ------------------------------------------------------------------------------------------------------------
def get_or_404(session: Session, scope: Scope, document_id: int) -> Document:
    """The company's document. Another company's id gets the SAME 404 and message as an id that does not exist."""
    doc = scoped.get_document(session, scope, document_id)
    if doc is None:
        raise WorkflowError(404, f"Document {document_id} was not found.")
    return doc


def apply_patch(session: Session, settings: Settings, scope: Scope, doc: Document, patch: dict[str, Any]) -> Document:
    """The user fixes fields. Only the fields in `patch` change (null clears one). A field that actually CHANGES counts as fully confident
    (it leaves `low_confidence_fields`); sending a field with the value it already has is a no-op and keeps its low-confidence warning."""
    if doc.status == "confirmed":
        raise WorkflowError(409, "This document is already confirmed and can no longer be edited.")
    allowed = set(Invoice.model_fields)
    unknown = sorted(set(patch) - allowed)
    if unknown:
        raise WorkflowError(422, f"Unknown field(s): {', '.join(unknown)}.")
    stored = Invoice.model_validate(doc.data)
    try:
        invoice = Invoice.model_validate({**stored.model_dump(), **patch})
    except ValidationError as error:
        raise WorkflowError(422, "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()))
    if "low_confidence_fields" not in patch:
        # compared after validation, so "usd" over "USD" or " Acme " over "Acme" is not a change either
        changed = {name for name in patch if getattr(invoice, name) != getattr(stored, name)}
        invoice = invoice.model_copy(update={"low_confidence_fields": [f for f in invoice.low_confidence_fields if f not in changed]})
    _analyse(session, settings, scope, doc, invoice)
    session.commit()
    return doc


def needs_acknowledgement(doc: Document) -> bool:
    return any(issue["code"] == INSTRUCTION_WARNING for issue in doc.issues or [])


def acknowledgement_error(doc: Document) -> WorkflowError:
    return WorkflowError(422, {"message": "Some text in this document reads like an instruction. Check the original document, then tick 'I checked the original document'.",
                               "needs_acknowledgement": True, "issues": doc.issues})


def _close_save_requests(session: Session, scope: Scope, document_id: int, approved_in_chat: Optional[str] = None) -> None:
    """A saved document cannot be waiting for approval anywhere in ITS COMPANY (every user's chat), whichever route saved it. Each chat that was waiting gets
    a note saying why the request is gone, so an old "click Approve & Save" reply is not confusing. The chat where the user just approved is left alone (it
    writes its own note). Chats of other companies are never read or touched."""
    where = "on the review page" if approved_in_chat is None else "in another chat"
    for chat in scoped.company_chats(session, scope):
        if chat.pending_action and chat.pending_action.get("document_id") == document_id and chat.id != approved_in_chat:
            chat.pending_action = None
            note = {"role": "note", "content": f"This save request was closed because the document was confirmed {where}.", "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            chat.messages = [*chat.messages, note]
    if approved_in_chat is not None:
        chat = scoped.get_chat(session, scope, approved_in_chat)
        if chat is not None:
            chat.pending_action = None


def confirm(session: Session, settings: Settings, scope: Scope, doc: Document, override_issues: bool = False, acknowledged_instructions: bool = False,
            approved_in_chat: Optional[str] = None) -> Document:
    if doc.status == "confirmed":
        raise WorkflowError(409, "This document is already confirmed.")
    invoice = Invoice.model_validate(doc.data)
    _analyse(session, settings, scope, doc, invoice)        # the saved records may have changed since the upload
    issues = [Issue.model_validate(i) for i in doc.issues]
    duplicate = DuplicateMatch.model_validate(doc.duplicate) if doc.duplicate else None
    if duplicate and duplicate.kind == DuplicateKind.exact:
        session.commit()
        raise WorkflowError(409, {"message": "This is a duplicate of a saved document, so it cannot be saved again.", "duplicate": duplicate.model_dump(mode="json")})
    if has_errors(issues) and not override_issues:
        session.commit()
        raise WorkflowError(422, {"message": "The document still has errors. Fix them, or confirm anyway.", "issues": [i.model_dump(mode="json") for i in issues]})
    if needs_acknowledgement(doc) and not acknowledged_instructions:      # "confirm anyway" for errors does not cover this
        session.commit()
        raise acknowledgement_error(doc)
    doc.status, doc.confirmed_at = "confirmed", utcnow()
    _close_save_requests(session, scope, doc.id, approved_in_chat)
    session.commit()
    return doc


def list_documents(session: Session, scope: Scope, status: Optional[str] = None) -> list[Document]:
    query = scoped.documents(scope).order_by(Document.id.desc())
    if status:
        query = query.where(Document.status == status)
    return list(session.scalars(query))


def refresh(session: Session, settings: Settings, scope: Scope, doc: Document) -> Document:
    """Re-run validation and the duplicate check on the data as it is now (the saved records may have changed)."""
    _analyse(session, settings, scope, doc, Invoice.model_validate(doc.data))
    session.commit()
    return doc


def reextract(session: Session, settings: Settings, extractor: ResilientExtractor, scope: Scope, doc: Document) -> Document:
    """Read the stored file again with the LLM. Replaces the extracted data of a DRAFT (edits made so far are lost)."""
    if doc.status == "confirmed":
        raise WorkflowError(409, "This document is already confirmed and cannot be read again.")
    path = stored_file(settings, doc)
    data = path.read_bytes()
    file_type = detect_file_type(data)
    if file_type is None:
        raise WorkflowError(415, "The stored file is not a PDF, PNG or JPG.")
    try:
        pages = count_pages(data, file_type)
    except UnreadableFile as error:
        raise WorkflowError(422, str(error))
    result = _extract(extractor, SourceFile(data, file_type.mime, pages))
    doc.provider = result.provider
    _analyse(session, settings, scope, doc, result.invoice)
    session.commit()
    return doc


def stored_file(settings: Settings, doc: Document) -> Path:
    """The document's file on disk. It must lie inside the upload folder (a changed database row must not make the server read or serve any other file)
    and exist; otherwise 404 with a message that says nothing about the disk."""
    root = Path(settings.upload_dir).resolve()
    path = Path(doc.file_path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise WorkflowError(404, "The stored file is missing.")
    return path


def search_documents(session: Session, scope: Scope, vendor: Optional[str] = None, date_from: Optional[str] = None, date_to: Optional[str] = None,
                     status: Optional[str] = None, limit: int = 10) -> list[Document]:
    """Read-only search. `vendor` matches the normalised vendor name (part of it is enough); dates are ISO strings compared on the invoice date."""
    query = scoped.documents(scope).order_by(Document.id.desc())
    key = normalize_vendor(vendor) if vendor else ""
    if key:
        query = query.where(Document.vendor_key.contains(key, autoescape=True))
    if date_from:
        query = query.where(Document.invoice_date >= date_from)
    if date_to:
        query = query.where(Document.invoice_date <= date_to)
    if status:
        query = query.where(Document.status == status)
    return list(session.scalars(query.limit(limit)))
