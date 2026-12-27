"""Excel export: GET /documents/export.xlsx. The file is opened with openpyxl and checked cell by cell (types, formats, escaping, filters)."""

import re
import zipfile
from datetime import date, datetime, timezone
from io import BytesIO

import pytest
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from backend.services.export import INVOICE_COLUMNS, LINE_COLUMNS, ExportFilters, export_filename, safe_text
from backend.schemas import ExportStatus

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# --- helpers ---------------------------------------------------------------------------------------------------------------------------
def upload(client, data):
    response = client.post("/documents/upload", files={"file": ("doc.pdf", data, "application/pdf")})
    assert response.status_code == 200, response.text
    return response.json()["document"]["id"]


def confirm(client, document_id):
    body = {"override_issues": True, "acknowledge_instruction_warning": True}
    assert client.post(f"/documents/{document_id}/confirm", json=body).status_code == 200


@pytest.fixture
def four(client, sample_files):
    """Documents 1, 2 and 4 confirmed; document 3 (a maths error) left as a draft. Invoice dates 2024-03-01, -05, -10 (draft), -12."""
    ids = [upload(client, sample_files[name]) for name in ("1_clean_invoice", "2_receipt", "3_math_error", "4_missing_invoice_number")]
    for document_id in (ids[0], ids[1], ids[3]):
        confirm(client, document_id)
    return ids


def export(client, **params):
    return client.get("/documents/export.xlsx", params=params)


def book(response):
    assert response.status_code == 200, response.text
    return load_workbook(BytesIO(response.content))


def body(ws):
    return [row for row in ws.iter_rows(min_row=2, values_only=True)]


def ids(ws):
    return [row[0] for row in body(ws)]


# --- the download ---------------------------------------------------------------------------------------------------------------------
def test_the_answer_is_an_excel_download_named_with_todays_date(client, four):
    response = export(client)
    assert response.status_code == 200 and response.headers["content-type"] == XLSX
    today = datetime.now(timezone.utc).date().isoformat()
    assert response.headers["content-disposition"] == f'attachment; filename="docuagent-export-{today}.xlsx"'
    assert response.headers["cache-control"] == "no-store"
    assert response.content[:2] == b"PK"                                                  # a real zip package, which is what .xlsx is
    assert re.fullmatch(r"docuagent-export-\d{4}-\d{2}-\d{2}\.xlsx", export_filename())
    assert export_filename(date(2026, 12, 27)) == "docuagent-export-2026-12-27.xlsx"


def test_a_browser_page_may_read_the_suggested_filename(client, four):
    response = client.get("/documents/export.xlsx", headers={"Origin": "http://localhost:5173"})
    assert "Content-Disposition" in response.headers["access-control-expose-headers"]


def test_two_sheets_with_the_agreed_headers(client, four):
    workbook = book(export(client))
    assert workbook.sheetnames == ["Invoices", "Line items"]
    assert [c.value for c in workbook["Invoices"][1]] == INVOICE_COLUMNS == [
        "ID", "Document type", "Vendor", "Tax ID", "Invoice number", "Invoice date", "Due date", "Currency", "Subtotal", "Tax", "Total", "Status", "Confirmed at (UTC)"]
    assert [c.value for c in workbook["Line items"][1]] == LINE_COLUMNS == ["Document ID", "Invoice number", "Description", "Quantity", "Unit price", "Amount"]


# --- which documents ------------------------------------------------------------------------------------------------------------------
def test_only_confirmed_documents_by_default(client, four):
    assert ids(book(export(client))["Invoices"]) == [four[0], four[1], four[3]]


def test_status_filter_draft_confirmed_all(client, four):
    assert ids(book(export(client, status="draft"))["Invoices"]) == [four[2]]
    assert ids(book(export(client, status="confirmed"))["Invoices"]) == [four[0], four[1], four[3]]
    assert ids(book(export(client, status="all"))["Invoices"]) == four


def test_invoice_date_range_is_inclusive_and_either_end_may_be_left_out(client, four):
    assert ids(book(export(client, status="all", date_from="2024-03-05", date_to="2024-03-10"))["Invoices"]) == [four[1], four[2]]    # both end days are in
    assert ids(book(export(client, status="all", date_from="2024-03-10"))["Invoices"]) == [four[2], four[3]]
    assert ids(book(export(client, status="all", date_to="2024-03-01"))["Invoices"]) == [four[0]]
    assert ids(book(export(client, date_from="2024-03-10"))["Invoices"]) == [four[3]]                                                  # filters combine with "confirmed"


def test_the_line_items_sheet_follows_the_same_filters(client, four):
    lines = book(export(client, status="draft"))["Line items"]
    assert [row[0] for row in body(lines)] == [four[2]]
    assert len(body(book(export(client, status="all"))["Line items"])) == 3 + 2 + 1 + 1


@pytest.mark.parametrize("params", [{"status": "bogus"}, {"date_from": "yesterday"}, {"date_to": "2024-13-45"}, {"date_from": "2024-03-10", "date_to": "2024-03-01"}])
def test_bad_filters_are_refused(client, four, params):
    assert export(client, **params).status_code == 422


def test_the_default_filter_is_confirmed_only():
    assert ExportFilters().status == ExportStatus.confirmed


# --- values and types -----------------------------------------------------------------------------------------------------------------
def test_one_invoice_row_has_the_right_values_and_cell_types(client, four):
    ws = book(export(client))["Invoices"]
    row = {c.value: ws.cell(row=2, column=i + 1) for i, c in enumerate(ws[1])}
    assert row["ID"].value == four[0] and isinstance(row["ID"].value, int)
    assert [row[k].value for k in ("Document type", "Vendor", "Tax ID", "Invoice number", "Currency", "Status")] == \
        ["invoice", "Northwind Office Supplies Ltd", "TAX-100200", "INV-2024-001", "USD", "confirmed"]
    for name, expected in (("Invoice date", datetime(2024, 3, 1)), ("Due date", datetime(2024, 3, 31))):             # REAL dates, not text
        assert row[name].is_date and row[name].value == expected and row[name].number_format == "yyyy-mm-dd"
    for name, expected in (("Subtotal", 128.97), ("Tax", 10.32), ("Total", 139.29)):                                # numbers, with 2 decimals
        assert isinstance(row[name].value, float) and row[name].value == expected and row[name].data_type == "n" and row[name].number_format == "#,##0.00"
    assert row["Confirmed at (UTC)"].is_date and isinstance(row["Confirmed at (UTC)"].value, datetime) and row["Confirmed at (UTC)"].value.tzinfo is None
    assert row["Currency"].column != row["Total"].column                                                             # the currency has its own column


def test_missing_values_are_empty_cells(client, four):
    ws = book(export(client))["Invoices"]
    receipt = [c.value for c in ws[3]]                                                  # document 2: a receipt without tax ID or due date
    assert receipt[1] == "receipt" and receipt[3] is None and receipt[6] is None
    no_number = [c.value for c in ws[4]]                                                # document 4: no invoice number
    assert no_number[0] == four[3] and no_number[4] is None


def test_line_item_rows_carry_their_document_and_number_types(client, four):
    ws = book(export(client))["Line items"]
    rows = body(ws)
    assert len(rows) == 3 + 2 + 1
    assert rows[0] == (four[0], "INV-2024-001", "Paper A4 (box)", 10.0, 4.5, 45.0)
    assert rows[3][:3] == (four[1], "R-5521", "Coffee") and rows[5][0] == four[3] and rows[5][1] is None
    first = [ws.cell(row=2, column=c) for c in range(1, 7)]
    assert isinstance(first[0].value, int) and all(isinstance(c.value, (int, float)) and c.data_type == "n" for c in first[3:])      # numbers, never text
    assert [c.number_format for c in first[4:]] == ["#,##0.00", "#,##0.00"]


def test_a_draft_with_a_date_that_is_not_valid_keeps_its_text(client, four):
    assert client.patch(f"/documents/{four[2]}", json={"invoice_date": "31/12/2024"}).status_code == 200
    cell = book(export(client, status="draft"))["Invoices"]["F2"]
    assert cell.value == "31/12/2024" and not cell.is_date and cell.data_type == "s"


def test_a_negative_amount_stays_a_number(client, sample_files, fake_llm):
    clean = fake_llm.answers[sample_files["1_clean_invoice"]]
    fake_llm.answers[sample_files["1_clean_invoice"]] = clean.model_copy(update={"total": -139.29, "subtotal": -128.97, "tax": -10.32})
    document_id = upload(client, sample_files["1_clean_invoice"])
    confirm(client, document_id)
    ws = book(export(client))["Invoices"]
    assert ws["K2"].value == -139.29 and ws["K2"].data_type == "n" and ws["I2"].value == -128.97


# --- formula injection ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["=1+1", "+1+1", "-2+3", "@SUM(A1)", "\t=1", "\r=1"])
def test_text_that_excel_would_read_as_a_formula_gets_a_leading_apostrophe(text):
    assert safe_text(text) == "'" + text


@pytest.mark.parametrize("text", ["Acme Ltd", "INV-2024-001", "1-2", " =x", "a=b", "", "'already"])
def test_ordinary_text_is_left_alone(text):
    assert safe_text(text) == text


def test_none_stays_empty_and_numbers_are_not_touched_by_the_text_escape():
    assert safe_text(None) is None


def test_formula_like_document_text_is_escaped_in_every_text_column_and_never_stored_as_a_formula(client, sample_files, fake_llm):
    from backend.schemas import LineItem
    clean = fake_llm.answers[sample_files["1_clean_invoice"]]
    nasty = clean.model_copy(update={
        "vendor_name": '=HYPERLINK("http://evil.example","click")', "vendor_tax_id": "+1+1", "invoice_number": "-2+3",
        "line_items": [LineItem(description="@SUM(A1:A9)", quantity=1, unit_price=10.0, amount=10.0), LineItem(description="=cmd|' /C calc'!A0", quantity=1, unit_price=2.0, amount=2.0)],
        "subtotal": 12.0, "tax": 0.0, "total": 12.0})
    fake_llm.answers[sample_files["1_clean_invoice"]] = nasty
    confirm(client, upload(client, sample_files["1_clean_invoice"]))
    response = export(client)
    workbook = book(response)
    invoices, lines = workbook["Invoices"], workbook["Line items"]
    assert [invoices["C2"].value, invoices["D2"].value, invoices["E2"].value] == ["'" + nasty.vendor_name, "'+1+1", "'-2+3"]
    assert [lines["B2"].value, lines["C2"].value, lines["C3"].value] == ["'-2+3", "'@SUM(A1:A9)", "'" + nasty.line_items[1].description]
    for cell in (invoices["C2"], invoices["D2"], invoices["E2"], lines["B2"], lines["C2"], lines["C3"]):
        assert cell.data_type == "s"                                                    # a string cell, not a formula ("f")
    package = zipfile.ZipFile(BytesIO(response.content))
    for name in ("xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml"):
        assert b"<f>" not in package.read(name) and b"<f " not in package.read(name)  # the file contains no formula at all


# --- format ---------------------------------------------------------------------------------------------------------------------------
def test_header_is_bold_frozen_filtered_and_columns_are_sized(client, four):
    workbook = book(export(client))
    invoices, lines = workbook["Invoices"], workbook["Line items"]
    for ws, last in ((invoices, "M4"), (lines, "F7")):
        assert all(cell.font.bold for cell in ws[1])
        assert not any(cell.font.bold for cell in ws[2])
        assert ws.freeze_panes == "A2"
        assert ws.auto_filter.ref == f"A1:{last}"
        widths = [ws.column_dimensions[letter].width for letter in "ABCDEF"]
        assert all(10 <= w <= 60 for w in widths)
    assert invoices.column_dimensions["C"].width > invoices.column_dimensions["A"].width            # the vendor column is wider than the id column
    assert invoices.column_dimensions["M"].width >= len("Confirmed at (UTC)")
    for ws in (invoices, lines):                                                                    # no header is covered by the filter arrow, even with short content
        for index, cell in enumerate(ws[1], start=1):
            assert ws.column_dimensions[get_column_letter(index)].width >= min(60, len(cell.value) + 3), cell.value
    assert lines.column_dimensions["C"].width >= len("Paper A4 (box)")


def test_a_very_long_text_does_not_make_a_huge_column(client, sample_files, fake_llm):
    clean = fake_llm.answers[sample_files["1_clean_invoice"]]
    fake_llm.answers[sample_files["1_clean_invoice"]] = clean.model_copy(update={"vendor_name": "Long " * 40})
    confirm(client, upload(client, sample_files["1_clean_invoice"]))
    assert book(export(client))["Invoices"].column_dimensions["C"].width == 60


def test_an_empty_export_is_still_a_valid_file_with_headers(client):
    workbook = book(export(client))                                                      # no documents at all
    for name, headers, last in (("Invoices", INVOICE_COLUMNS, "M1"), ("Line items", LINE_COLUMNS, "F1")):
        ws = workbook[name]
        assert [c.value for c in ws[1]] == headers and ws.max_row == 1
        assert all(c.font.bold for c in ws[1]) and ws.freeze_panes == "A2" and ws.auto_filter.ref == f"A1:{last}"


def test_a_filter_that_matches_nothing_gives_headers_only(client, four):
    workbook = book(export(client, status="all", date_from="2030-01-01"))
    assert body(workbook["Invoices"]) == [] and body(workbook["Line items"]) == []
    assert [c.value for c in workbook["Invoices"][1]] == INVOICE_COLUMNS
