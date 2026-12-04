"""
Document & Match Report Exporter — Phase 4B.
Supports exact Decimal-string JSON, ReportLab PDF, and OpenPyXL XLSX
(numeric calculation cells + live Excel formulas + Exact_Decimal_Text + formula-injection escaping).
"""

from __future__ import annotations

import io
import json
from decimal import Decimal
from typing import Any

from openpyxl import Workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.services.doc_extractors.common import to_decimal

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_excel_text(value: Any) -> str:
    """Escape user-supplied strings that could be interpreted as Excel formulas."""
    if value is None:
        return ""
    s = str(value)
    if s.startswith(_FORMULA_PREFIXES):
        return "'" + s
    return s


def build_document_json_bytes(session_data: dict[str, Any]) -> bytes:
    """Serialize document or match session as exact Decimal-string JSON."""
    clean = {k: v for k, v in session_data.items() if k not in ("owner_id", "raw_manifest", "pending_registry_sync")}
    return json.dumps(clean, indent=2, default=str).encode("utf-8")


def build_document_pdf_bytes(session_data: dict[str, Any]) -> bytes:
    """Generate a clean ReportLab PDF report for a document or two-way match session."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4)
    styles = getSampleStyleSheet()
    story: list[Any] = []

    is_match = session_data.get("analysis_type") == "document_match"
    title = "Two-Way Match Report (Invoice vs PO)" if is_match else f"Document Intelligence Report — {session_data.get('display_label', 'Document')}"
    story.append(Paragraph(title, styles["Title"]))
    story.append(Spacer(1, 10))

    if is_match:
        rows = [
            ["Field", "Value"],
            ["Match Status", str(session_data.get("status", ""))],
            ["Tax Verified", str(session_data.get("tax_verified", False))],
            ["Needs Review", str(session_data.get("needs_review", False))],
            ["Tax Variance", str((session_data.get("variances") or {}).get("tax_variance") or "N/A")],
            ["Total Variance", str((session_data.get("variances") or {}).get("total_variance") or "N/A")],
        ]
        t = Table(rows, colWidths=[160, 320])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)]))
        story.append(t)
        story.append(Spacer(1, 12))

        lm_rows = [["Inv Line", "PO Line", "Description", "Status", "Score", "Qty Var", "Price Var"]]
        for lm in session_data.get("line_matches") or []:
            lm_rows.append([
                str(lm.get("invoice_line_no") or "-"),
                str(lm.get("po_line_no") or "-"),
                str(lm.get("description") or "")[:40],
                str(lm.get("status") or ""),
                str(lm.get("similarity_score") or ""),
                str(lm.get("qty_variance") or "-"),
                str(lm.get("unit_price_variance") or "-"),
            ])
        lt = Table(lm_rows, colWidths=[45, 45, 160, 75, 55, 50, 60])
        lt.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)]))
        story.append(lt)
    else:
        sd = session_data.get("structured_data") or {}
        val = session_data.get("validation") or {}
        is_inv = session_data.get("document_type") == "invoice"
        party = sd.get("vendor" if is_inv else "supplier") or {}
        rows = [
            ["Field", "Value"],
            ["Filename", str(session_data.get("filename", ""))],
            ["Document Type", str(session_data.get("display_label", ""))],
            ["Document Number", str(sd.get("invoice_number" if is_inv else "po_number") or "N/A")],
            ["Counterparty", str(party.get("name") or "N/A")],
            ["Currency", str(sd.get("currency") or "N/A")],
            ["Tax Mode", str(sd.get("tax_mode") or "unknown")],
            ["Subtotal", str(sd.get("subtotal") or "N/A")],
            ["Tax Total", str(sd.get("tax_total") or "N/A")],
            ["Grand Total", str(sd.get("grand_total" if is_inv else "total_amount") or "N/A")],
            ["Math Verified", str(val.get("math_verified", False))],
        ]
        t = Table(rows, colWidths=[160, 320])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)]))
        story.append(t)
        story.append(Spacer(1, 12))

        li_rows = [["#", "SKU", "Description", "Qty", "Unit Price", "Tax", "Line Total"]]
        for li in sd.get("line_items") or []:
            li_rows.append([
                str(li.get("line_no", "")),
                str(li.get("sku") or "-"),
                str(li.get("description") or "")[:40],
                str(li.get("quantity") or "-"),
                str(li.get("unit_price") or "-"),
                str(li.get("tax_amount") or "-"),
                str(li.get("line_total") or "-"),
            ])
        lt = Table(li_rows, colWidths=[25, 65, 165, 45, 65, 55, 70])
        lt.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)]))
        story.append(lt)

    doc.build(story)
    return buf.getvalue()


def build_document_xlsx_bytes(session_data: dict[str, Any]) -> bytes:
    """
    Build OpenPyXL workbook for document or match session.
    Numeric calculation cells store Decimal values with #,##0.00 format;
    Exact_Decimal_Text preserves exact string representation;
    User text cells are formula-injection sanitized separately from generated formulas.
    """
    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "Summary"

    if session_data.get("analysis_type") == "document_match":
        ws_sum.append(["Metric", "Value", "Exact_Decimal_Text"])
        ws_sum.append(["Match Status", sanitize_excel_text(session_data.get("status")), ""])
        ws_sum.append(["Tax Verified", str(session_data.get("tax_verified", False)), ""])
        ws_sum.append(["Needs Review", str(session_data.get("needs_review", False)), ""])
        vars_dict = session_data.get("variances") or {}
        for lbl, key in (("Tax Variance", "tax_variance"), ("Total Variance", "total_variance")):
            raw_s = vars_dict.get(key)
            dec_v = to_decimal(raw_s)
            ws_sum.append([lbl, dec_v if dec_v is not None else "", raw_s or ""])

        ws_lines = wb.create_sheet("Two_Way_Match")
        ws_lines.append(["Invoice_Line", "PO_Line", "Description", "Status", "Similarity", "Qty_Variance", "Price_Variance"])
        for lm in session_data.get("line_matches") or []:
            ws_lines.append([
                lm.get("invoice_line_no") or "",
                lm.get("po_line_no") or "",
                sanitize_excel_text(lm.get("description")),
                sanitize_excel_text(lm.get("status")),
                to_decimal(lm.get("similarity_score")) or Decimal("0"),
                to_decimal(lm.get("qty_variance")) if lm.get("qty_variance") is not None else "",
                to_decimal(lm.get("unit_price_variance")) if lm.get("unit_price_variance") is not None else "",
            ])
    else:
        sd = session_data.get("structured_data") or {}
        is_inv = session_data.get("document_type") == "invoice"
        party = sd.get("vendor" if is_inv else "supplier") or {}
        ws_sum.append(["Field", "Value", "Exact_Decimal_Text"])
        ws_sum.append(["Filename", sanitize_excel_text(session_data.get("filename")), ""])
        ws_sum.append(["Document Type", sanitize_excel_text(session_data.get("display_label")), ""])
        ws_sum.append(["Document Number", sanitize_excel_text(sd.get("invoice_number" if is_inv else "po_number")), ""])
        ws_sum.append(["Counterparty", sanitize_excel_text(party.get("name")), ""])
        ws_sum.append(["Currency", sanitize_excel_text(sd.get("currency")), ""])
        ws_sum.append(["Tax Mode", sanitize_excel_text(sd.get("tax_mode")), ""])
        for lbl, key in (
            ("Subtotal", "subtotal"),
            ("Document Discount", "document_discount"),
            ("Tax Total", "tax_total"),
            ("Grand Total", "grand_total" if is_inv else "total_amount"),
        ):
            raw_s = sd.get(key)
            dec_v = to_decimal(raw_s)
            ws_sum.append([lbl, dec_v if dec_v is not None else "", raw_s or ""])
            if dec_v is not None:
                ws_sum.cell(row=ws_sum.max_row, column=2).number_format = "#,##0.00"

        ws_lines = wb.create_sheet("Line_Items")
        ws_lines.append(["Line_No", "SKU", "Description", "Qty", "Unit", "Unit_Price", "Tax_Amount", "Line_Total", "Computed_Net_Formula", "Exact_Decimal_Text"])
        line_items = sd.get("line_items") or []
        for idx, li in enumerate(line_items, start=2):
            qty_d = to_decimal(li.get("quantity"))
            price_d = to_decimal(li.get("unit_price"))
            tax_d = to_decimal(li.get("tax_amount"))
            tot_d = to_decimal(li.get("line_total"))
            ws_lines.append([
                li.get("line_no", idx - 1),
                sanitize_excel_text(li.get("sku")),
                sanitize_excel_text(li.get("description")),
                qty_d if qty_d is not None else "",
                sanitize_excel_text(li.get("unit")),
                price_d if price_d is not None else "",
                tax_d if tax_d is not None else "",
                tot_d if tot_d is not None else "",
                f"=ROUND(D{idx}*F{idx},2)" if (qty_d is not None and price_d is not None) else "",
                li.get("line_total") or "",
            ])
        if line_items:
            last_row = len(line_items) + 1
            ws_lines.append([
                "TOTAL", "", "", "", "", "",
                f"=SUM(G2:G{last_row})",
                f"=SUM(H2:H{last_row})",
                f"=SUM(I2:I{last_row})",
                "",
            ])

    ws_val = wb.create_sheet("Validation_Findings")
    ws_val.append(["Code", "Severity", "Field", "Message"])
    findings = (session_data.get("validation") or {}).get("findings") if session_data.get("analysis_type") != "document_match" else session_data.get("findings")
    for f in findings or []:
        ws_val.append([
            sanitize_excel_text(f.get("code")),
            sanitize_excel_text(f.get("severity")),
            sanitize_excel_text(f.get("field")),
            sanitize_excel_text(f.get("message")),
        ])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
