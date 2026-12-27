"""Export documents to an Excel workbook (.xlsx): plain Python + openpyxl, no LLM, no network.

Two sheets: "Invoices" (one row per document) and "Line items" (one row per line). Dates are real Excel dates, amounts are numbers with
2 decimals, and the currency has its own column. Text that came from a document is untrusted: a cell that starts with = + - @ tab or CR would be
run as a formula by Excel, so such text gets a leading apostrophe and is always stored as a string (see safe_text).

Who may export what is decided in ONE place, `select_documents`: it takes the logged-in `Scope` and reads only that company's documents."""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from io import BytesIO
from typing import Any, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy.orm import Session

from backend.models import Document
from backend.schemas import ExportStatus
from backend.services import scope as scoped
from backend.services.documents import WorkflowError
from backend.services.scope import Scope

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
MONEY_FORMAT = "#,##0.00"
DATE_FORMAT = "yyyy-mm-dd"
DATETIME_FORMAT = "yyyy-mm-dd hh:mm:ss"
MIN_WIDTH, MAX_WIDTH = 10, 60
FILTER_ARROW = 3                                       # extra characters under the header: the auto-filter dropdown arrow covers the end of the header text

INVOICE_COLUMNS = ["ID", "Document type", "Vendor", "Tax ID", "Invoice number", "Invoice date", "Due date", "Currency", "Subtotal", "Tax", "Total", "Status",
                   "Confirmed at (UTC)"]
LINE_COLUMNS = ["Document ID", "Invoice number", "Description", "Quantity", "Unit price", "Amount"]


@dataclass
class ExportFilters:
    status: ExportStatus = ExportStatus.confirmed          # confirmed documents only, unless the caller asks for more
    date_from: Optional[date] = None                       # on the INVOICE date, inclusive
    date_to: Optional[date] = None


def export_filename(today: Optional[date] = None) -> str:
    return f"docuagent-export-{(today or datetime.now(timezone.utc).date()).isoformat()}.xlsx"


def select_documents(session: Session, scope: Scope, filters: ExportFilters) -> list[Document]:
    """The documents of the scope's company to export, oldest first. THE place that decides who may export what."""
    if filters.date_from and filters.date_to and filters.date_from > filters.date_to:
        raise WorkflowError(422, "date_from is after date_to.")
    query = scoped.documents(scope).order_by(Document.id)
    if filters.status != ExportStatus.all:
        query = query.where(Document.status == filters.status.value)
    if filters.date_from:
        query = query.where(Document.invoice_date >= filters.date_from.isoformat())        # ISO dates compare correctly as text
    if filters.date_to:
        query = query.where(Document.invoice_date <= filters.date_to.isoformat())
    return list(session.scalars(query))


# --- cell helpers ------------------------------------------------------------------------------------------------------------------
def safe_text(value: Any) -> Optional[str]:
    """Text for a cell. Anything Excel could read as a formula gets a leading apostrophe. None stays empty."""
    if value is None:
        return None
    text = str(value)
    return "'" + text if text.startswith(FORMULA_STARTS) else text


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _text(ws: Worksheet, row: int, column: int, value: Any) -> int:
    cell = ws.cell(row=row, column=column)
    text = safe_text(value)
    if text is not None:
        cell.value = text
        cell.data_type = "s"                               # a string, whatever it looks like: never a formula
    return len(text or "")


def _money(ws: Worksheet, row: int, column: int, value: Any) -> int:
    if value is None:
        return 0
    if not _is_number(value):
        return _text(ws, row, column, value)               # something odd in an old record: keep it, as safe text
    cell = ws.cell(row=row, column=column, value=float(value))
    cell.number_format = MONEY_FORMAT
    return len(f"{float(value):,.2f}")


def _number(ws: Worksheet, row: int, column: int, value: Any) -> int:
    """A plain number (quantity): shown as it is, not forced to 2 decimals."""
    if value is None:
        return 0
    if not _is_number(value):
        return _text(ws, row, column, value)
    ws.cell(row=row, column=column, value=float(value))
    return len(f"{value:g}")


def _date(ws: Worksheet, row: int, column: int, value: Any) -> int:
    if not value:
        return 0
    try:
        parsed = date.fromisoformat(str(value))
    except ValueError:
        return _text(ws, row, column, value)               # a draft may still hold a date that is not valid: keep what is there
    ws.cell(row=row, column=column, value=parsed).number_format = DATE_FORMAT
    return len(DATE_FORMAT)


def _moment(ws: Worksheet, row: int, column: int, value: Optional[datetime]) -> int:
    if value is None:
        return 0
    naive = value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value      # Excel has no time zones: the column says UTC
    ws.cell(row=row, column=column, value=naive).number_format = DATETIME_FORMAT
    return len(DATETIME_FORMAT)


def _id(ws: Worksheet, row: int, column: int, value: int) -> int:
    ws.cell(row=row, column=column, value=int(value)).number_format = "0"
    return len(str(value))


def _style_sheet(ws: Worksheet, headers: list[str], widths: list[int]) -> None:
    """Bold header, frozen header row, auto-filter, and column widths that fit the content."""
    header_fill = PatternFill("solid", start_color="E2E8F0", end_color="E2E8F0")
    for column, name in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=column, value=name)
        cell.font, cell.fill, cell.alignment = Font(bold=True), header_fill, Alignment(vertical="center")
        wanted = max(widths[column - 1] + 2, len(name) + 2 + FILTER_ARROW)        # the content, or the (bold) header plus its padding and the arrow
        ws.column_dimensions[get_column_letter(column)].width = max(MIN_WIDTH, min(MAX_WIDTH, wanted))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(ws.max_row, 1)}"


def build_workbook(documents: list[Document]) -> bytes:
    workbook = Workbook()
    invoices, lines = workbook.active, workbook.create_sheet("Line items")
    invoices.title = "Invoices"
    workbook.properties.creator = "DocuAgent"
    invoice_widths, line_widths = [0] * len(INVOICE_COLUMNS), [0] * len(LINE_COLUMNS)

    def widen(widths: list[int], column: int, size: int) -> None:
        widths[column - 1] = max(widths[column - 1], size)

    row, line_row = 1, 1
    for doc in documents:
        data = doc.data or {}
        row += 1
        cells = [(_id, doc.id), (_text, data.get("doc_type")), (_text, data.get("vendor_name")), (_text, data.get("vendor_tax_id")),
                 (_text, data.get("invoice_number")), (_date, data.get("invoice_date")), (_date, data.get("due_date")), (_text, data.get("currency")),
                 (_money, data.get("subtotal")), (_money, data.get("tax")), (_money, data.get("total")), (_text, doc.status), (_moment, doc.confirmed_at)]
        for column, (write, value) in enumerate(cells, start=1):
            widen(invoice_widths, column, write(invoices, row, column, value))
        for item in data.get("line_items") or []:
            line_row += 1
            cells = [(_id, doc.id), (_text, data.get("invoice_number")), (_text, item.get("description")), (_number, item.get("quantity")),
                     (_money, item.get("unit_price")), (_money, item.get("amount"))]
            for column, (write, value) in enumerate(cells, start=1):
                widen(line_widths, column, write(lines, line_row, column, value))

    _style_sheet(invoices, INVOICE_COLUMNS, invoice_widths)
    _style_sheet(lines, LINE_COLUMNS, line_widths)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
