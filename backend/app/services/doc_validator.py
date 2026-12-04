"""
Deterministic Validation & Tamper-Evident Audit Chain — Phase 4B.
Uses Python Decimal for all monetary calculations and tolerances.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.services.doc_extractors.common import fmt_dec, to_decimal, validate_gstin

_MATH_TOLERANCE = Decimal("0.05")
_ZERO = Decimal("0.00")


def _audit_hmac_key() -> bytes | None:
    key = (os.getenv("AUDIT_HMAC_KEY") or os.getenv("AUTH_SECRET") or "").strip()
    return key.encode("utf-8") if key else None


def _compute_entry_hash(entry_without_hash: dict[str, Any]) -> str:
    canonical = json.dumps(entry_without_hash, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    key = _audit_hmac_key()
    if key:
        return "hmac-sha256:" + hmac.new(key, canonical, hashlib.sha256).hexdigest()
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def append_audit_entry(
    trail: list[dict[str, Any]],
    event: str,
    actor_id: str = "system",
    actor_role: str = "system",
    details: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Append a hash-chained tamper-evident audit entry."""
    prev_hash = trail[-1]["entry_hash"] if trail else ("0" * 64)
    entry = {
        "seq": len(trail) + 1,
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "actor_id": actor_id,
        "actor_role": actor_role,
        "details": details or {},
        "prev_hash": prev_hash,
    }
    entry["entry_hash"] = _compute_entry_hash(entry)
    trail.append(entry)
    return trail


def verify_audit_trail(trail: list[dict[str, Any]]) -> bool:
    """Verify hash-chain integrity across all audit entries (tamper-evident check)."""
    if not trail:
        return True
    expected_prev = "0" * 64
    for idx, entry in enumerate(trail, start=1):
        if entry.get("seq") != idx or entry.get("prev_hash") != expected_prev:
            return False
        body = {k: v for k, v in entry.items() if k != "entry_hash"}
        if entry.get("entry_hash") != _compute_entry_hash(body):
            return False
        expected_prev = entry["entry_hash"]
    return True


def validate_document_data(
    doc_type: str,
    structured_data: dict[str, Any],
    ocr_confidence: float = 100.0,
) -> dict[str, Any]:
    """
    Run deterministic Decimal validation on Invoice or Purchase Order structured_data.
    Returns {math_verified, tax_verified, needs_review, error_count, warning_count, findings}.
    """
    findings: list[dict[str, Any]] = []
    if doc_type not in ("invoice", "purchase_order"):
        return {
            "math_verified": True,
            "tax_verified": False,
            "needs_review": False,
            "error_count": 0,
            "warning_count": 0,
            "findings": [],
        }

    is_invoice = doc_type == "invoice"
    doc_no = structured_data.get("invoice_number" if is_invoice else "po_number")
    party = structured_data.get("vendor" if is_invoice else "supplier") or {}
    total_key = "grand_total" if is_invoice else "total_amount"
    grand_total_d = to_decimal(structured_data.get(total_key))

    if not doc_no:
        findings.append({
            "code": "MISSING_DOCUMENT_NUMBER",
            "severity": "warning",
            "field": "invoice_number" if is_invoice else "po_number",
            "message": f"{'Invoice' if is_invoice else 'PO'} number could not be extracted.",
        })
    if not party.get("name"):
        findings.append({
            "code": "MISSING_COUNTERPARTY",
            "severity": "warning",
            "field": "vendor.name" if is_invoice else "supplier.name",
            "message": f"{'Vendor' if is_invoice else 'Supplier'} name is missing.",
        })
    if grand_total_d is None:
        findings.append({
            "code": "MISSING_TOTAL_AMOUNT",
            "severity": "warning",
            "field": total_key,
            "message": "Document grand total is missing.",
        })

    # OCR confidence warning
    if float(ocr_confidence) < 60.0:
        findings.append({
            "code": "LOW_OCR_CONFIDENCE",
            "severity": "warning",
            "field": "ocr_confidence",
            "actual": ocr_confidence,
            "message": f"OCR confidence ({ocr_confidence:.1f}%) is low; verify extracted amounts.",
        })

    # Date checks (ambiguous + chronological order)
    date_keys = ("invoice_date", "due_date") if is_invoice else ("po_date", "expected_delivery_date")
    for dk in date_keys:
        dfield = structured_data.get(dk) or {}
        if dfield.get("raw") and dfield.get("ambiguous") and not dfield.get("iso"):
            findings.append({
                "code": "AMBIGUOUS_DATE_FORMAT",
                "severity": "warning",
                "field": dk,
                "actual": dfield.get("raw"),
                "message": f"Date '{dfield.get('raw')}' on {dk} is ambiguous (DD/MM vs MM/DD) and requires user confirmation.",
            })

    d1_iso = (structured_data.get(date_keys[0]) or {}).get("iso")
    d2_iso = (structured_data.get(date_keys[1]) or {}).get("iso")
    if d1_iso and d2_iso and d2_iso < d1_iso:
        findings.append({
            "code": "DATE_ORDER_ANOMALY",
            "severity": "warning",
            "field": date_keys[1],
            "expected": f">= {d1_iso}",
            "actual": d2_iso,
            "message": f"{date_keys[1]} ({d2_iso}) precedes {date_keys[0]} ({d1_iso}).",
        })

    # GSTIN format & checksum checks
    for tid in structured_data.get("tax_identifiers") or []:
        if len(str(tid)) == 15 and str(tid)[:2].isdigit():
            struct_ok, chk_ok, reason = validate_gstin(str(tid))
            if not struct_ok:
                findings.append({
                    "code": "GSTIN_INVALID_STRUCTURE",
                    "severity": "warning",
                    "field": "tax_identifiers",
                    "actual": tid,
                    "message": reason,
                })
            elif not chk_ok:
                findings.append({
                    "code": "GSTIN_INVALID_CHECKSUM",
                    "severity": "warning",
                    "field": "tax_identifiers",
                    "actual": tid,
                    "message": reason,
                })

    # Line-item Decimal math (tax-exclusive vs tax-inclusive + discounts)
    line_items = structured_data.get("line_items") or []
    doc_tax_mode = structured_data.get("tax_mode", "unknown")
    subtotal_d = to_decimal(structured_data.get("subtotal"))
    doc_disc_d = to_decimal(structured_data.get("document_discount")) or _ZERO
    tax_total_d = to_decimal(structured_data.get("tax_total"))
    shipping_d = to_decimal(structured_data.get("shipping_charges")) or _ZERO

    if not line_items:
        findings.append({
            "code": "MISSING_LINE_ITEMS",
            "severity": "warning",
            "field": "line_items",
            "message": "No line items were extracted from this document.",
        })

    sum_line_net = _ZERO
    sum_line_tax = _ZERO
    sum_line_total = _ZERO
    has_line_net = False
    has_line_tax = False

    for idx, li in enumerate(line_items):
        qty = to_decimal(li.get("quantity"))
        price = to_decimal(li.get("unit_price"))
        disc = to_decimal(li.get("line_discount")) or _ZERO
        rate = to_decimal(li.get("tax_rate"))
        ltax = to_decimal(li.get("tax_amount"))
        ltot = to_decimal(li.get("line_total"))
        mode = li.get("tax_mode") if li.get("tax_mode") in ("exclusive", "inclusive") else doc_tax_mode

        if qty is not None and price is not None:
            gross = (qty * price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            net = gross - disc
            if mode == "inclusive":
                if rate is not None and rate > _ZERO:
                    implied_base = (net / (Decimal("1") + rate / Decimal("100"))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    implied_tax = net - implied_base
                    sum_line_net += implied_base
                    sum_line_tax += ltax if ltax is not None else implied_tax
                    has_line_tax = True
                else:
                    sum_line_net += net
                expected_tot = net
            else:
                # Exclusive or unknown with explicit line tax
                calc_tax = ltax
                if calc_tax is None and rate is not None and mode == "exclusive":
                    calc_tax = (net * rate / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if calc_tax is not None:
                    sum_line_tax += calc_tax
                    has_line_tax = True
                sum_line_net += net
                expected_tot = net + (calc_tax or _ZERO)

            has_line_net = True
            li["computed_total"] = fmt_dec(expected_tot)
            if ltot is not None:
                diff = abs(expected_tot - ltot)
                ok = diff <= _MATH_TOLERANCE
                li["math_ok"] = ok
                if not ok:
                    findings.append({
                        "code": "LINE_ITEM_MATH_MISMATCH",
                        "severity": "error",
                        "field": f"line_items[{idx}].line_total",
                        "expected": fmt_dec(expected_tot),
                        "actual": fmt_dec(ltot),
                        "variance": fmt_dec(ltot - expected_tot),
                        "message": f"Line {li.get('line_no', idx + 1)} total {fmt_dec(ltot)} != expected {fmt_dec(expected_tot)}.",
                    })
                sum_line_total += ltot
            else:
                sum_line_total += expected_tot
        elif ltot is not None:
            sum_line_total += ltot

    # Subtotal vs line sum (distinguish inclusive gross subtotal vs exclusive net subtotal)
    subtotal_is_inclusive_gross = False
    if subtotal_d is not None and has_line_net and line_items:
        net_diff = abs(sum_line_net - subtotal_d)
        gross_diff = abs(sum_line_total - subtotal_d) if sum_line_total > _ZERO else net_diff
        if doc_tax_mode == "inclusive":
            if gross_diff <= _MATH_TOLERANCE and (net_diff > _MATH_TOLERANCE or sum_line_tax == _ZERO):
                subtotal_is_inclusive_gross = True
            elif net_diff > _MATH_TOLERANCE and gross_diff > _MATH_TOLERANCE:
                findings.append({
                    "code": "SUBTOTAL_MISMATCH",
                    "severity": "error",
                    "field": "subtotal",
                    "expected": fmt_dec(sum_line_total if sum_line_total > _ZERO else sum_line_net),
                    "actual": fmt_dec(subtotal_d),
                    "variance": fmt_dec(subtotal_d - (sum_line_total if sum_line_total > _ZERO else sum_line_net)),
                    "message": f"Subtotal {fmt_dec(subtotal_d)} matches neither net {fmt_dec(sum_line_net)} nor inclusive gross {fmt_dec(sum_line_total)}.",
                })
        elif doc_tax_mode == "unknown":
            if net_diff > _MATH_TOLERANCE and gross_diff > _MATH_TOLERANCE:
                findings.append({
                    "code": "SUBTOTAL_AMBIGUOUS_REVIEW",
                    "severity": "warning",
                    "field": "subtotal",
                    "expected": fmt_dec(sum_line_net),
                    "actual": fmt_dec(subtotal_d),
                    "message": "Subtotal differs from line sum while tax treatment is unknown; requires manual review.",
                })
        else:
            if net_diff > _MATH_TOLERANCE:
                findings.append({
                    "code": "SUBTOTAL_MISMATCH",
                    "severity": "error",
                    "field": "subtotal",
                    "expected": fmt_dec(sum_line_net),
                    "actual": fmt_dec(subtotal_d),
                    "variance": fmt_dec(subtotal_d - sum_line_net),
                    "message": f"Subtotal {fmt_dec(subtotal_d)} != sum of line net amounts {fmt_dec(sum_line_net)}.",
                })

    # Grand total check
    if grand_total_d is not None:
        base_sub = subtotal_d if subtotal_d is not None else (sum_line_net if has_line_net else None)
        if base_sub is not None:
            eff_tax = tax_total_d if tax_total_d is not None else (sum_line_tax if has_line_tax else _ZERO)
            expected_direct = base_sub - doc_disc_d + shipping_d
            expected_plus_tax = base_sub - doc_disc_d + eff_tax + shipping_d

            if doc_tax_mode == "inclusive" and subtotal_d is not None:
                if subtotal_is_inclusive_gross or (not has_line_net and abs(expected_direct - grand_total_d) <= _MATH_TOLERANCE):
                    expected_grand = expected_direct
                elif abs(expected_plus_tax - grand_total_d) <= _MATH_TOLERANCE:
                    expected_grand = expected_plus_tax
                else:
                    expected_grand = expected_direct
            elif doc_tax_mode == "unknown" and subtotal_d is not None and eff_tax > _ZERO and abs(expected_direct - grand_total_d) <= _MATH_TOLERANCE:
                # Ambiguous whether printed subtotal already includes tax
                expected_grand = grand_total_d
                findings.append({
                    "code": "SUBTOTAL_TAX_AMBIGUOUS",
                    "severity": "warning",
                    "field": "subtotal",
                    "message": "Printed subtotal already equals grand total while tax_total is present and tax_mode is unknown; confirm inclusive vs exclusive.",
                })
            elif subtotal_d is None and tax_total_d is None and not has_line_tax and sum_line_total > _ZERO:
                expected_grand = sum_line_total - doc_disc_d + shipping_d
            else:
                expected_grand = expected_plus_tax

            grand_diff = abs(expected_grand - grand_total_d)
            if grand_diff > _MATH_TOLERANCE:
                findings.append({
                    "code": "GRAND_TOTAL_MISMATCH",
                    "severity": "error",
                    "field": total_key,
                    "expected": fmt_dec(expected_grand),
                    "actual": fmt_dec(grand_total_d),
                    "variance": fmt_dec(grand_total_d - expected_grand),
                    "message": f"Document total {fmt_dec(grand_total_d)} != expected {fmt_dec(expected_grand)}.",
                })

    # Tax treatment / missing tax checks
    tax_verified = True
    if doc_tax_mode == "unknown":
        tax_verified = False
        findings.append({
            "code": "TAX_TREATMENT_UNCONFIRMED",
            "severity": "warning",
            "field": "tax_mode",
            "message": "Tax treatment (inclusive vs exclusive) could not be confirmed automatically.",
        })
    if tax_total_d is None and not has_line_tax:
        tax_verified = False
        findings.append({
            "code": "TAX_AMOUNT_MISSING",
            "severity": "warning",
            "field": "tax_total",
            "message": "Tax amount is missing; not assumed to be zero.",
        })

    errors = sum(1 for f in findings if f["severity"] == "error")
    warnings = sum(1 for f in findings if f["severity"] == "warning")
    return {
        "math_verified": errors == 0,
        "tax_verified": tax_verified,
        "needs_review": errors > 0 or not tax_verified or any(f["code"] == "AMBIGUOUS_DATE_FORMAT" for f in findings),
        "error_count": errors,
        "warning_count": warnings,
        "findings": findings,
    }
