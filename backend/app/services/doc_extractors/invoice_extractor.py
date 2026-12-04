"""Invoice field extractor — Phase 4B."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Optional

from app.models.document import InvoiceData
from app.services.doc_extractors.common import (
    detect_currency,
    detect_tax_mode,
    extract_labeled_value,
    extract_line_items_from_pdf_or_text,
    extract_party_block,
    extract_tax_identifiers,
    fmt_dec,
    parse_date_field,
    to_decimal,
)


def extract_invoice(
    full_text: str,
    file_bytes: Optional[bytes] = None,
    ocr_confidence: float = 100.0,
) -> tuple[InvoiceData, dict[str, float]]:
    """
    Extract structured InvoiceData and per-field confidence scores (0.0-1.0).
    """
    text = full_text or ""
    tax_ids = extract_tax_identifiers(text)

    inv_no = extract_labeled_value(text, [
        r"invoice\s*(?:no\.?|number|#)\s*[:\-]?\s*([A-Z0-9\-/]{3,40})",
        r"\binv\s*(?:no\.?|#)?\s*[:\-]\s*([A-Z0-9\-/]{3,40})",
    ])
    po_ref = extract_labeled_value(text, [
        r"(?:po|purchase\s+order)\s*(?:no\.?|number|ref|#)\s*[:\-]?\s*([A-Z0-9\-/]{3,40})",
    ])

    raw_inv_date = extract_labeled_value(text, [
        r"invoice\s+date\s*[:\-]?\s*([A-Za-z0-9\-/.,\s]{6,25})",
        r"\bdate\s*[:\-]\s*([A-Za-z0-9\-/.,\s]{6,25})",
    ])
    raw_due_date = extract_labeled_value(text, [
        r"(?:due\s+date|payment\s+due)\s*[:\-]?\s*([A-Za-z0-9\-/.,\s]{6,25})",
    ])
    inv_date = parse_date_field(raw_inv_date.splitlines()[0].strip() if raw_inv_date else None)
    due_date = parse_date_field(raw_due_date.splitlines()[0].strip() if raw_due_date else None)

    vendor = extract_party_block(text, [r"vendor", r"seller", r"supplier", r"from"], tax_ids)
    buyer = extract_party_block(text, [r"bill\s+to", r"billed\s+to", r"buyer", r"customer"], tax_ids[1:] if len(tax_ids) > 1 else [])

    # Fallback vendor: first non-header line if no explicit Vendor label
    if not vendor.name:
        for ln in text.splitlines():
            s = ln.strip()
            if s and not re.search(r"tax\s+invoice|invoice\s*(no|date|#)|gstin", s, re.IGNORECASE):
                vendor.name = s[:120]
                if tax_ids and not vendor.tax_id:
                    vendor.tax_id = tax_ids[0]
                break

    currency = detect_currency(text)

    subtotal_d = to_decimal(extract_labeled_value(text, [
        r"sub\s*total\s*[:\-]?\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)",
    ]))
    doc_disc_d = to_decimal(extract_labeled_value(text, [
        r"(?:overall\s+|document\s+)?discount\s*[:\-]?\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)",
    ]))
    shipping_d = to_decimal(extract_labeled_value(text, [
        r"(?:shipping|freight|delivery\s+charges?)\s*[:\-]?\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)",
    ]))

    tax_breakdown: dict[str, str] = {}
    for label, pat in (
        ("cgst", r"cgst(?:\s*\([^)]*\))?\s*[:\-]?\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)"),
        ("sgst", r"sgst(?:\s*\([^)]*\))?\s*[:\-]?\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)"),
        ("igst", r"igst(?:\s*\([^)]*\))?\s*[:\-]?\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)"),
        ("vat", r"\bvat(?:\s*\([^)]*\))?\s*[:\-]?\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)"),
    ):
        val = to_decimal(extract_labeled_value(text, [pat]))
        if val is not None:
            tax_breakdown[label] = fmt_dec(val) or "0.00"

    explicit_tax_d = to_decimal(extract_labeled_value(text, [
        r"(?:total\s+tax|tax\s+amount|tax\s+total|\btax\b(?:\s*\([^)]*\))?)\s*[:\-]?\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)",
    ]))
    if explicit_tax_d is not None:
        tax_total_d = explicit_tax_d
    elif tax_breakdown:
        tax_total_d = sum((Decimal(v) for v in tax_breakdown.values()), Decimal("0.00"))
    else:
        tax_total_d = None

    grand_total_d = to_decimal(extract_labeled_value(text, [
        r"(?:grand\s+total|total\s+amount\s+due|amount\s+due|invoice\s+total|total\s+payable)\s*[:\-]?\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)",
        r"\btotal\s*[:\-]\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)",
    ]))

    tax_mode = detect_tax_mode(text, has_tax_values=(tax_total_d is not None or bool(tax_breakdown)))
    line_items = extract_line_items_from_pdf_or_text(file_bytes, text, default_tax_mode=tax_mode)

    data = InvoiceData(
        invoice_number=inv_no,
        po_reference=po_ref,
        invoice_date=inv_date,
        due_date=due_date,
        vendor=vendor,
        buyer=buyer,
        tax_identifiers=tax_ids,
        currency=currency,
        tax_mode=tax_mode,  # type: ignore[arg-type]
        line_items=line_items,
        subtotal=fmt_dec(subtotal_d),
        document_discount=fmt_dec(doc_disc_d),
        tax_breakdown=tax_breakdown,
        tax_total=fmt_dec(tax_total_d),
        shipping_charges=fmt_dec(shipping_d),
        grand_total=fmt_dec(grand_total_d),
    )

    ocr_factor = max(0.0, min(1.0, float(ocr_confidence) / 100.0))
    field_confidence = {
        "invoice_number": round(0.95 * ocr_factor, 2) if inv_no else 0.0,
        "vendor": round(0.90 * ocr_factor, 2) if vendor.name else 0.0,
        "gstin": round(0.96 * ocr_factor, 2) if tax_ids else 0.0,
        "dates": round(inv_date.confidence * ocr_factor, 2) if inv_date.raw else 0.0,
        "quantity": round(0.92 * ocr_factor, 2) if any(li.quantity is not None for li in line_items) else 0.0,
        "unit_price": round(0.92 * ocr_factor, 2) if any(li.unit_price is not None for li in line_items) else 0.0,
        "tax": round(0.94 * ocr_factor, 2) if tax_total_d is not None else 0.0,
        "grand_total": round(0.96 * ocr_factor, 2) if grand_total_d is not None else 0.0,
    }
    return data, field_confidence
