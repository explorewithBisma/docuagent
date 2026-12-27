"""The HTTP endpoints. Thin: they read the request, call backend.services.documents and shape the response.

Every route needs a login (`get_scope`, which answers 401 without one) and works on the logged-in company's documents only. A document of another company
answers 404, exactly like one that does not exist."""

from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from backend.api.auth import get_scope, require_trusted_origin
from backend.config import Settings, get_settings
from backend.database import get_db
from backend.llm.runner import ResilientExtractor, build_extractor
from backend.schemas import ConfirmRequest, DocumentOut, DocumentStatus, DocumentSummary, ExportStatus, UploadResponse
from backend.services import documents as service
from backend.services import export as export_service
from backend.services.scope import Scope

router = APIRouter(prefix="/documents", tags=["documents"], dependencies=[Depends(require_trusted_origin)])


def get_extractor(settings: Settings = Depends(get_settings)) -> ResilientExtractor:
    """The LLM runner (order from LLM_PROVIDER_ORDER, default Groq then Gemini). Tests replace this dependency with a fake."""
    return build_extractor(settings)


def _raise(error: service.WorkflowError):
    raise HTTPException(status_code=error.status_code, detail=error.detail, headers=error.headers or None)


@router.post("/upload", response_model=UploadResponse)
async def upload_document(file: UploadFile = File(...), scope: Scope = Depends(get_scope), session: Session = Depends(get_db),
                          settings: Settings = Depends(get_settings), extractor: ResilientExtractor = Depends(get_extractor)) -> UploadResponse:
    """Upload a PDF, PNG or JPG (max 10 MB, max 5 pages). Returns a draft with the extracted data, issues and any duplicate."""
    data = await file.read(settings.max_upload_bytes + 1)          # one byte more than the limit is enough to know it is too big
    try:
        result = service.create_from_upload(session, settings, extractor, scope, file.filename or "upload", data)
    except service.WorkflowError as error:
        _raise(error)
    return UploadResponse(document=service.to_out(result.document), file_duplicate=result.file_duplicate, message=result.message)


@router.get("", response_model=list[DocumentSummary])
def list_documents(status: Optional[DocumentStatus] = Query(None), scope: Scope = Depends(get_scope), session: Session = Depends(get_db)) -> list[DocumentSummary]:
    return [service.to_summary(d) for d in service.list_documents(session, scope, status.value if status else None)]


@router.get("/export.xlsx", responses={200: {"description": "An Excel workbook", "content": {export_service.XLSX_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}}}})
def export_documents(status: ExportStatus = Query(ExportStatus.confirmed, description="draft, confirmed or all; confirmed by default"),
                     date_from: Optional[date] = Query(None, description="Invoice date from (YYYY-MM-DD), inclusive"),
                     date_to: Optional[date] = Query(None, description="Invoice date to (YYYY-MM-DD), inclusive"),
                     scope: Scope = Depends(get_scope), session: Session = Depends(get_db)) -> Response:
    """The company's documents as an Excel file: sheet "Invoices" (one row per document) and sheet "Line items". Declared BEFORE /{document_id} so the
    path is not taken for a document number."""
    try:
        documents = export_service.select_documents(session, scope, export_service.ExportFilters(status, date_from, date_to))
    except service.WorkflowError as error:
        _raise(error)
    return Response(export_service.build_workbook(documents), media_type=export_service.XLSX_MEDIA_TYPE,
                    headers={"Content-Disposition": f'attachment; filename="{export_service.export_filename()}"', "Cache-Control": "no-store"})


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(document_id: int, scope: Scope = Depends(get_scope), session: Session = Depends(get_db)) -> DocumentOut:
    try:
        return service.to_out(service.get_or_404(session, scope, document_id))
    except service.WorkflowError as error:
        _raise(error)


@router.get("/{document_id}/file")
def get_file(document_id: int, scope: Scope = Depends(get_scope), session: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> FileResponse:
    """The original uploaded file (so the user can compare it with the extracted fields)."""
    try:
        doc = service.get_or_404(session, scope, document_id)
        path = service.stored_file(settings, doc)
    except service.WorkflowError as error:
        _raise(error)
    return FileResponse(path, media_type=doc.content_type, filename=doc.filename)


@router.patch("/{document_id}", response_model=DocumentOut)
def update_document(document_id: int, patch: dict[str, Any] = Body(...), scope: Scope = Depends(get_scope), session: Session = Depends(get_db),
                    settings: Settings = Depends(get_settings)) -> DocumentOut:
    """The user fixes fields: send only the fields to change. Validation and the duplicate check run again."""
    try:
        doc = service.get_or_404(session, scope, document_id)
        return service.to_out(service.apply_patch(session, settings, scope, doc, patch))
    except service.WorkflowError as error:
        _raise(error)


@router.post("/{document_id}/confirm", response_model=DocumentOut)
def confirm_document(document_id: int, body: ConfirmRequest = ConfirmRequest(), scope: Scope = Depends(get_scope), session: Session = Depends(get_db),
                     settings: Settings = Depends(get_settings)) -> DocumentOut:
    """Save the document (draft -> confirmed). Blocked for an exact duplicate; blocked by errors unless override_issues is true,
    and by an instruction-like-text warning unless acknowledge_instruction_warning is true."""
    try:
        doc = service.get_or_404(session, scope, document_id)
        return service.to_out(service.confirm(session, settings, scope, doc, body.override_issues, body.acknowledge_instruction_warning))
    except service.WorkflowError as error:
        _raise(error)
