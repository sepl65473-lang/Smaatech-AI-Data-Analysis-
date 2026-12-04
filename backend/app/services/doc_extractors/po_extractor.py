"""Purchase Order (PO) field extractor — Phase 4B."""

from __future__ import annotations

import re
from typing import Optional

from app.models.document import PurchaseOrderData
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


def extract_purchase_order(
    full_text: str,
    file_bytes: Optional[bytes] = None,
    ocr_confidence: float = 100.0,
) -> tuple[PurchaseOrderData, dict[str, float]]:
    """
    Extract structured PurchaseOrderData and per-field confidence scores (0.0-1.0).
    """
    text = full_text or ""
    tax_ids = extract_tax_identifiers(text)

    po_no = extract_labeled_value(text, [
        r"(?:purchase\s+order|p\.?o\.?)\s*(?:no\.?|number|#)\s*[:\-]?\s*([A-Z0-9\-/]{3,40})",
        r"\b(PO[-/]\d{2,12}(?:[-/]\d+)?)\b",
    ])
    raw_po_date = extract_labeled_value(text, [
        r"(?:po\s+date|order\s+date)\s*[:\-]?\s*([A-Za-z0-9\-/.,\s]{6,25})",
        r"\bdate\s*[:\-]\s*([A-Za-z0-9\-/.,\s]{6,25})",
    ])
    raw_del_date = extract_labeled_value(text, [
        r"(?:expected\s+delivery|delivery\s+date|req(?:uired)?\s+by)\s*[:\-]?\s*([A-Za-z0-9\-/.,\s]{6,25})",
    ])
    po_date = parse_date_field(raw_po_date.splitlines()[0].strip() if raw_po_date else None)
    del_date = parse_date_field(raw_del_date.splitlines()[0].strip() if raw_del_date else None)

    supplier = extract_party_block(text, [r"supplier", r"vendor", r"to"], tax_ids)
    buyer = extract_party_block(text, [r"buyer", r"bill\s+to", r"ordered\s+by", r"from"], tax_ids[1:] if len(tax_ids) > 1 else [])
    ship_to = extract_labeled_value(text, [r"(?:ship\s+to|deliver\s+to|delivery\s+address)\s*[:\-]?\s*([^\n]+)"])
    payment_terms = extract_labeled_value(text, [r"payment\s+terms\s*[:\-]?\s*([^\n]+)"])
    delivery_terms = extract_labeled_value(text, [r"(?:delivery\s+terms|incoterms|shipping\s+terms)\s*[:\-]?\s*([^\n]+)"])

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
    tax_total_d = to_decimal(extract_labeled_value(text, [
        r"(?:total\s+tax|tax\s+amount|tax\s+total|\btax\b(?:\s*\([^)]*\))?)\s*[:\-]?\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)",
    ]))
    total_d = to_decimal(extract_labeled_value(text, [
        r"(?:total\s+po\s+amount|total\s+amount|grand\s+total|order\s+total)\s*[:\-]?\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)",
        r"\btotal\s*[:\-]\s*[₹$€£]?\s*([0-9,]+\.\d{1,2}|[0-9,]+)",
    ]))

    tax_mode = detect_tax_mode(text, has_tax_values=(tax_total_d is not None))
    line_items = extract_line_items_from_pdf_or_text(file_bytes, text, default_tax_mode=tax_mode)

    data = PurchaseOrderData(
        po_number=po_no,
        po_date=po_date,
        expected_delivery_date=del_date,
        supplier=supplier,
        buyer=buyer,
        ship_to=ship_to,
        payment_terms=payment_terms,
        delivery_terms=delivery_terms,
        tax_identifiers=tax_ids,
        currency=currency,
        tax_mode=tax_mode,  # type: ignore[arg-type]
        line_items=line_items,
        subtotal=fmt_dec(subtotal_d),
        document_discount=fmt_dec(doc_disc_d),
        tax_total=fmt_dec(tax_total_d),
        shipping_charges=fmt_dec(shipping_d),
        total_amount=fmt_dec(total_d),
    )

    ocr_factor = max(0.0, min(1.0, float(ocr_confidence) / 100.0))
    field_confidence = {
        "po_number": round(0.95 * ocr_factor, 2) if po_no else 0.0,
        "vendor": round(0.90 * ocr_factor, 2) if supplier.name else 0.0,
        "gstin": round(0.96 * ocr_factor, 2) if tax_ids else 0.0,
        "dates": round(po_date.confidence * ocr_factor, 2) if po_date.raw else 0.0,
        "quantity": round(0.92 * ocr_factor, 2) if any(li.quantity is not None for li in line_items) else 0.0,
        "unit_price": round(0.92 * ocr_factor, 2) if any(li.unit_price is not None for li in line_items) else 0.0,
        "tax": round(0.94 * ocr_factor, 2) if tax_total_d is not None else 0.0,
        "grand_total": round(0.96 * ocr_factor, 2) if total_d is not None else 0.0,
    }
    return data, field_confidence
