"""Regression tests for robust document ingestion across PDF, Excel, CSV, and OCR fallbacks."""
from __future__ import annotations

import io
from pathlib import Path

import openpyxl
import pandas as pd
import pytest
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet

from app.services import ocr_engine
from app.services.cleaner import clean_transactions
from app.services.ingestion import (
    extract_dataframe,
    extract_dataframe_multi_sheet,
    extract_transactions,
)
from app.services.metrics import compute_metrics

TESTS_DIR = Path(__file__).resolve().parent


def _build_pdf_bytes(story_elements) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter)
    doc.build(story_elements)
    return buf.getvalue()


def test_canonical_axis_june_2023_pdf_exact_metrics():
    pdf_path = TESTS_DIR / "axis_june_2023_original.pdf"
    file_bytes = pdf_path.read_bytes()
    raw_rows = extract_transactions(file_bytes, pdf_path.name)
    txns, _ = clean_transactions(raw_rows)
    m = compute_metrics(txns)

    assert len(txns) == 162
    assert m.debit_count == 153
    assert m.credit_count == 9
    assert round(m.total_income, 2) == 4548780.0
    assert round(m.total_spend, 2) == 4626410.0
    assert round(m.closing_balance, 2) == 38285.26
    assert round(m.reconciliation_delta, 2) == 0.0
    assert m.is_reconciled is True


def test_multipage_pdf_and_irregular_borderless_pdf():
    # Multi-page PDF with borderless text-aligned table
    styles = getSampleStyleSheet()
    page1_table = Table([
        ["Date", "Description", "Debit", "Credit", "Balance"],
        ["01-06-2026", "Opening Salary Credit", "", "50000.00", "50000.00"],
        ["02-06-2026", "Office Rent NEFT", "15000.00", "", "35000.00"],
    ])
    page2_table = Table([
        ["03-06-2026", "Cloud Hosting", "5000.00", "", "30000.00"],
        ["04-06-2026", "Client Retainer", "", "20000.00", "50000.00"],
    ])
    pdf_bytes = _build_pdf_bytes([
        Paragraph("Statement Summary", styles["Normal"]),
        page1_table,
        PageBreak(),
        page2_table,
    ])

    rows = extract_transactions(pdf_bytes, "multipage_borderless.pdf")
    assert len(rows) == 4
    df = extract_dataframe(pdf_bytes, "multipage_borderless.pdf")
    assert len(df) == 4


def test_scanned_pdf_and_mixed_text_scanned_pdf(monkeypatch):
    styles = getSampleStyleSheet()
    # Page 1 has digital text; Page 2 is blank (simulating a scanned page)
    digital_table = Table([
        ["Date", "Particulars", "Debit", "Credit", "Balance"],
        ["01-07-2026", "Digital Page Txn", "", "10000.00", "10000.00"],
    ])
    digital_table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    mixed_pdf = _build_pdf_bytes([digital_table, PageBreak(), Paragraph(" ", styles["Normal"])])

    monkeypatch.setattr(
        ocr_engine,
        "extract_document_text",
        lambda b, fn: {
            "pages": [
                {"page": 1, "text": ""},
                {"page": 2, "text": "02-07-2026 Scanned Page Debit 2500.00 7500.00"},
            ]
        },
    )

    rows = extract_transactions(mixed_pdf, "mixed_scan.pdf")
    assert len(rows) == 2
    assert any("Digital Page Txn" in r["description"] for r in rows)
    assert any("Scanned Page Debit" in r["description"] for r in rows)

    # Fully scanned PDF via extract_dataframe
    blank_pdf = _build_pdf_bytes([Paragraph(" ", styles["Normal"])])
    monkeypatch.setattr(
        ocr_engine,
        "extract_document_text",
        lambda b, fn: {
            "pages": [
                {"page": 1, "text": "05-07-2026 OCR Invoice Payment 1200.00 8800.00"},
            ]
        },
    )
    df = extract_dataframe(blank_pdf, "scanned_only.pdf")
    assert len(df) == 1


def test_excel_multisheet_with_merged_preamble_and_csv_delimiters():
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Summary"
    ws1["A1"] = "Report Title"
    ws1.merge_cells("A1:C1")
    ws1.append(["Metric", "Value"])
    ws1.append(["Total", "100"])

    ws2 = wb.create_sheet("Transactions")
    ws2["A1"] = "Smaatech Statement"
    ws2.merge_cells("A1:D1")
    ws2.append(["Date", "Description", "Amount", "Balance"])
    ws2.append(["01-06-2026", "Invoice A", "1500.00", "1500.00"])
    ws2.append(["02-06-2026", "Vendor B", "-500.00", "1000.00"])

    xlsx_buf = io.BytesIO()
    wb.save(xlsx_buf)
    xlsx_bytes = xlsx_buf.getvalue()

    sheets = extract_dataframe_multi_sheet(xlsx_bytes, "multisheet.xlsx")
    assert set(sheets.keys()) == {"Summary", "Transactions"}
    assert "Date" in sheets["Transactions"].columns
    assert len(sheets["Transactions"]) == 2

    rows = extract_transactions(xlsx_bytes, "multisheet.xlsx")
    assert len(rows) == 2

    # Semicolon and pipe-delimited CSVs with preamble
    for sep in (";", "|", "\t", ","):
        csv_text = f"Bank Export\nDate{sep}Description{sep}Amount\n01-06-2026{sep}Salary{sep}25000\n"
        df = extract_dataframe(csv_text.encode("utf-8"), "export.csv")
        assert len(df) == 1
        assert list(df.columns) == ["Date", "Description", "Amount"]


def test_borderless_pdf_preserves_split_withdrawal_and_deposit_columns():
    # Empty Withdrawal + populated Deposit -> CREDIT (+80000),
    # Populated Withdrawal + empty Deposit -> DEBIT (-2500, -20000),
    # Empty both -> skipped safely; multi-page continuation preserves columns.
    p1 = Table([
        ["Txn Date", "Narration", "Withdrawal", "Deposit", "Closing Balance"],
        ["01-05-2026", "NEFT-SALARY-ACME", "", "80000.00", "80000.00"],
        ["03-05-2026", "UPI-GROCERY-MART", "2500.00", "", "77500.00"],
        ["04-05-2026", "EMPTY-BOTH-ROW", "", "", "77500.00"],
    ])
    p2 = Table([
        ["05-05-2026", "IMPS-RENT-TRANSFER", "20000.00", "", "57500.00"],
        ["06-05-2026", "BONUS-CREDIT", "", "10000.00", "67500.00"],
    ])
    pdf_bytes = _build_pdf_bytes([p1, PageBreak(), p2])
    raw = extract_transactions(pdf_bytes, "hdfc_borderless.pdf")
    txns, _ = clean_transactions(raw)
    m = compute_metrics(txns)

    assert len(txns) == 4
    assert txns[0].amount == 80000.0 and txns[0].balance == 80000.0
    assert txns[1].amount == -2500.0 and txns[1].balance == 77500.0
    assert txns[2].amount == -20000.0 and txns[2].balance == 57500.0
    assert txns[3].amount == 10000.0 and txns[3].balance == 67500.0
    assert round(m.total_income, 2) == 90000.0
    assert round(m.total_spend, 2) == 22500.0
    assert round(m.closing_balance, 2) == 67500.0
    assert round(m.reconciliation_delta, 2) == 0.0


def test_borderless_pdf_dr_cr_and_debit_credit_amount_variants():
    # Variant 1: Debit Amount / Credit Amount with populated Withdrawal ₹80,000
    t1 = Table([
        ["Date", "Particulars", "Debit Amount", "Credit Amount", "Balance"],
        ["01-06-2026", "VENDOR-PAYOUT", "80000.00", "", "20000.00"],
        ["02-06-2026", "CLIENT-INFLOW", "", "15000.00", "35000.00"],
    ])
    raw1 = extract_transactions(_build_pdf_bytes([t1]), "variant_debit_credit_amt.pdf")
    txns1, _ = clean_transactions(raw1)
    assert len(txns1) == 2
    assert txns1[0].amount == -80000.0
    assert txns1[1].amount == 15000.0

    # Variant 2: Single Amount + Dr/Cr column
    t2 = Table([
        ["Date", "Description", "Amount", "Dr/Cr", "Balance"],
        ["01-06-2026", "ATM-CASH", "5000.00", "Dr", "45000.00"],
        ["02-06-2026", "REFUND", "2000.00", "Cr", "47000.00"],
    ])
    raw2 = extract_transactions(_build_pdf_bytes([t2]), "variant_drcr.pdf")
    txns2, _ = clean_transactions(raw2)
    assert len(txns2) == 2
    assert txns2[0].amount == -5000.0
    assert txns2[1].amount == 2000.0


def test_corrupted_and_non_tabular_files_return_clear_errors(monkeypatch):
    with pytest.raises(ValueError, match="corrupted"):
        extract_transactions(b"%PDF-1.4\ncorrupted-bytes", "broken.pdf")

    with pytest.raises(ValueError, match="Could not parse Excel"):
        extract_dataframe(b"not-a-valid-xlsx", "broken.xlsx")

    # Prose-only PDF genuinely containing no tables
    styles = getSampleStyleSheet()
    prose_pdf = _build_pdf_bytes([
        Paragraph("This is a narrative letter with no financial tables or columns.", styles["Normal"]),
    ])
    monkeypatch.setattr(ocr_engine, "extract_document_text", lambda b, fn: {"pages": []})
    with pytest.raises(ValueError, match="No tables found"):
        extract_dataframe(prose_pdf, "letter.pdf")
