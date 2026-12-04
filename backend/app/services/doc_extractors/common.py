"""
Shared deterministic parsing helpers for Invoice & Purchase Order extraction.
Uses Python Decimal for all monetary values and preserves ambiguous dates as iso=None.
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional

import pdfplumber

from app.models.document import DateField, DocumentLineItem, PartyInfo

# Maintained Indian GST state codes (01-38, 97 Other Territory, 99 Centre Jurisdiction)
VALID_GST_STATE_CODES: frozenset[str] = frozenset(
    [f"{i:02d}" for i in range(1, 39)] + ["97", "99"]
)

_GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSTIN_REGEX = re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b")
_VAT_REGEX = re.compile(r"\bVAT\s*(?:NO|ID|#|:)?\s*[:\-]?\s*([A-Z]{2}[0-9A-Z]{6,14})\b", re.IGNORECASE)

_UOM_ALIASES: dict[str, str] = {
    "pc": "each", "pcs": "each", "piece": "each", "pieces": "each",
    "ea": "each", "each": "each", "no": "each", "nos": "each", "unit": "each", "units": "each",
    "kg": "kg", "kgs": "kg", "kilogram": "kg", "kilograms": "kg",
    "g": "g", "gm": "g", "gms": "g", "gram": "g", "grams": "g",
    "box": "box", "boxes": "box", "bx": "box",
    "ltr": "liter", "ltrs": "liter", "l": "liter", "liter": "liter", "liters": "liter",
    "hr": "hour", "hrs": "hour", "hour": "hour", "hours": "hour",
    "day": "day", "days": "day", "month": "month", "months": "month",
    "set": "set", "sets": "set", "pack": "pack", "packs": "pack", "pkt": "pack",
}

_CURRENCY_PATTERNS: list[tuple[str, str]] = [
    ("INR", r"(₹|\bINR\b|\bRs\.?\b)"),
    ("USD", r"(\$|\bUSD\b)"),
    ("EUR", r"(€|\bEUR\b)"),
    ("GBP", r"(£|\bGBP\b)"),
]

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def to_decimal(val: Any) -> Optional[Decimal]:
    """Parse a raw scalar/string into Decimal without binary float conversion."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, Decimal):
        return val if val.is_finite() else None
    if isinstance(val, int):
        return Decimal(val)
    s = str(val).strip()
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip()
    s = re.sub(r"[₹$€£,\s]", "", s)
    s = re.sub(r"^(INR|USD|EUR|GBP|Rs\.?)", "", s, flags=re.IGNORECASE).strip()
    if s.endswith("%"):
        s = s[:-1].strip()
    if not s or not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", s):
        return None
    try:
        d = Decimal(s)
        if neg:
            d = -d
        return d if d.is_finite() else None
    except InvalidOperation:
        return None


def fmt_dec(d: Optional[Decimal], places: str = "0.01") -> Optional[str]:
    if d is None:
        return None
    return str(d.quantize(Decimal(places), rounding=ROUND_HALF_UP))


def normalize_uom(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    cleaned = re.sub(r"[^a-z]", "", raw.lower())
    if not cleaned:
        return None
    return _UOM_ALIASES.get(cleaned, cleaned)


def detect_currency(text: str) -> Optional[str]:
    for code, pat in _CURRENCY_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            return code
    return None


def validate_gstin(gstin: str) -> tuple[bool, bool, str]:
    """
    Validate GSTIN format & state code and Luhn Mod-36 checksum.
    Returns (structure_valid, checksum_valid, reason).
    Note: Does NOT verify live government GST registration status.
    """
    g = (gstin or "").strip().upper()
    if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", g):
        return False, False, "GSTIN does not match the 15-character alphanumeric structure."
    state_code = g[:2]
    if state_code not in VALID_GST_STATE_CODES:
        return False, False, f"Invalid GST state code '{state_code}'."

    total = 0
    for idx, ch in enumerate(g[:14]):
        val = _GSTIN_CHARS.index(ch)
        factor = 1 if idx % 2 == 0 else 2
        prod = val * factor
        total += (prod // 36) + (prod % 36)
    expected_check = _GSTIN_CHARS[(36 - (total % 36)) % 36]
    if g[14] != expected_check:
        return True, False, f"GSTIN checksum mismatch (expected '{expected_check}', got '{g[14]}')."
    return True, True, "Valid GSTIN format and checksum."


def extract_tax_identifiers(text: str) -> list[str]:
    found: list[str] = []
    for m in _GSTIN_REGEX.findall((text or "").upper()):
        if m not in found:
            found.append(m)
    for m in _VAT_REGEX.findall(text or ""):
        u = m.upper()
        if u not in found:
            found.append(u)
    return found


def parse_date_field(raw: Optional[str]) -> DateField:
    """
    Parse date string into DateField.
    Unambiguous dates populate `iso`; ambiguous numeric dates (both parts <= 12)
    preserve `raw` and leave `iso=None, ambiguous=True` until user confirmation.
    """
    if not raw or not str(raw).strip():
        return DateField()
    s = str(raw).strip()

    # ISO YYYY-MM-DD or YYYY/MM/DD
    m_iso = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            iso = datetime(y, m, d).strftime("%Y-%m-%d")
            return DateField(raw=s, iso=iso, confidence=0.98, ambiguous=False)
        except ValueError:
            return DateField(raw=s, iso=None, confidence=0.2, ambiguous=True)

    # Named month: 24-May-2026 or May 24, 2026
    m_named = re.fullmatch(r"(\d{1,2})[\s\-/]([A-Za-z]+)[\s\-/,]+(\d{2,4})", s)
    if m_named and m_named.group(2).lower() in _MONTHS:
        d = int(m_named.group(1))
        m = _MONTHS[m_named.group(2).lower()]
        y = int(m_named.group(3))
        if y < 100:
            y += 2000
        try:
            iso = datetime(y, m, d).strftime("%Y-%m-%d")
            return DateField(raw=s, iso=iso, confidence=0.96, ambiguous=False)
        except ValueError:
            return DateField(raw=s, iso=None, confidence=0.2, ambiguous=True)

    m_named2 = re.fullmatch(r"([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})", s)
    if m_named2 and m_named2.group(1).lower() in _MONTHS:
        m = _MONTHS[m_named2.group(1).lower()]
        d = int(m_named2.group(2))
        y = int(m_named2.group(3))
        try:
            iso = datetime(y, m, d).strftime("%Y-%m-%d")
            return DateField(raw=s, iso=iso, confidence=0.96, ambiguous=False)
        except ValueError:
            return DateField(raw=s, iso=None, confidence=0.2, ambiguous=True)

    # Numeric DD/MM/YYYY or MM/DD/YYYY
    m_num = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
    if m_num:
        p1, p2, y = int(m_num.group(1)), int(m_num.group(2)), int(m_num.group(3))
        if y < 100:
            y += 2000
        if p1 <= 12 and p2 <= 12 and p1 != p2:
            # Ambiguous DD/MM vs MM/DD: preserve raw, set iso=None until user confirms
            return DateField(raw=s, iso=None, confidence=0.50, ambiguous=True)
        day, mon = (p1, p2) if p1 > 12 else (p2, p1) if p2 > 12 else (p1, p2)
        try:
            iso = datetime(y, mon, day).strftime("%Y-%m-%d")
            return DateField(raw=s, iso=iso, confidence=0.95, ambiguous=False)
        except ValueError:
            return DateField(raw=s, iso=None, confidence=0.2, ambiguous=True)

    return DateField(raw=s, iso=None, confidence=0.30, ambiguous=True)


def extract_labeled_value(text: str, patterns: list[str]) -> Optional[str]:
    for pat in patterns:
        m = re.search(pat, text or "", re.IGNORECASE | re.MULTILINE)
        if m:
            val = m.group(1).strip()
            if val:
                return val
    return None


def extract_party_block(text: str, labels: list[str], tax_ids: list[str]) -> PartyInfo:
    for lbl in labels:
        m = re.search(
            rf"\b{lbl}\s*[:\-]?\s*([^\n]+)",
            text or "",
            re.IGNORECASE,
        )
        if m:
            name = m.group(1).strip().strip(".,")
            # Remove inline tax ID if present on the same line
            tid = None
            gm = _GSTIN_REGEX.search(name.upper())
            if gm:
                tid = gm.group(1)
            elif tax_ids:
                tid = tax_ids[0]
            return PartyInfo(name=name[:160], tax_id=tid)
    return PartyInfo()


def detect_tax_mode(text: str, has_tax_values: bool) -> str:
    low = (text or "").lower()
    if re.search(r"\b(tax\s+inclusive|inclusive\s+of\s+(all\s+)?tax(?:es)?|incl\.?\s+of\s+tax|mrp)\b", low):
        return "inclusive"
    if re.search(r"\b(tax\s+exclusive|exclusive\s+of\s+tax(?:es)?|excl\.?\s+tax|plus\s+tax|cgst|sgst|igst|vat)\b", low) or has_tax_values:
        return "exclusive"
    return "unknown"


def extract_line_items_from_pdf_or_text(
    file_bytes: Optional[bytes],
    full_text: str,
    default_tax_mode: str = "unknown",
) -> list[DocumentLineItem]:
    """Extract line items from PDF tables first, falling back to OCR/text row parsing."""
    items: list[DocumentLineItem] = []

    if file_bytes and file_bytes[:1024].lstrip().startswith(b"%PDF"):
        try:
            with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
                for page in pdf.pages:
                    for table in page.extract_tables() or []:
                        parsed = _parse_line_table(table, default_tax_mode, start_no=len(items) + 1)
                        items.extend(parsed)
        except Exception:
            pass

    if not items and full_text:
        items = _parse_line_items_from_text(full_text, default_tax_mode)

    return items


def _parse_line_table(table: list[list[Any]], default_tax_mode: str, start_no: int = 1) -> list[DocumentLineItem]:
    if not table or len(table) < 2:
        return []
    header = [str(c or "").strip().lower() for c in table[0]]
    col_map: dict[str, int] = {}
    for idx, h in enumerate(header):
        if any(k in h for k in ("sku", "item code", "part no", "code")) and "hsn" not in h:
            col_map.setdefault("sku", idx)
        elif any(k in h for k in ("desc", "item", "product", "particular", "service")):
            col_map.setdefault("description", idx)
        elif any(k in h for k in ("qty", "quantity")):
            col_map.setdefault("quantity", idx)
        elif any(k in h for k in ("uom", "unit")) and "price" not in h:
            col_map.setdefault("unit", idx)
        elif any(k in h for k in ("unit price", "rate", "price")):
            col_map.setdefault("unit_price", idx)
        elif "disc" in h:
            col_map.setdefault("line_discount", idx)
        elif "tax rate" in h or "gst %" in h or "vat %" in h:
            col_map.setdefault("tax_rate", idx)
        elif "tax" in h or "gst" in h or "vat" in h:
            col_map.setdefault("tax_amount", idx)
        elif any(k in h for k in ("total", "amount", "net")):
            col_map.setdefault("line_total", idx)

    if "description" not in col_map and "line_total" not in col_map:
        return []

    out: list[DocumentLineItem] = []
    for row in table[1:]:
        if not row or all(not str(c or "").strip() for c in row):
            continue
        desc = str(row[col_map["description"]] or "").strip() if "description" in col_map and col_map["description"] < len(row) else ""
        if re.search(r"^\s*(sub\s*total|subtotal|grand\s*total|total|tax\s*total)\b", desc, re.IGNORECASE):
            continue
        qty_d = to_decimal(row[col_map["quantity"]]) if "quantity" in col_map and col_map["quantity"] < len(row) else None
        price_d = to_decimal(row[col_map["unit_price"]]) if "unit_price" in col_map and col_map["unit_price"] < len(row) else None
        disc_d = to_decimal(row[col_map["line_discount"]]) if "line_discount" in col_map and col_map["line_discount"] < len(row) else None
        rate_d = to_decimal(row[col_map["tax_rate"]]) if "tax_rate" in col_map and col_map["tax_rate"] < len(row) else None
        tax_d = to_decimal(row[col_map["tax_amount"]]) if "tax_amount" in col_map and col_map["tax_amount"] < len(row) else None
        tot_d = to_decimal(row[col_map["line_total"]]) if "line_total" in col_map and col_map["line_total"] < len(row) else None
        sku = str(row[col_map["sku"]] or "").strip() if "sku" in col_map and col_map["sku"] < len(row) else None
        unit = normalize_uom(str(row[col_map["unit"]] or "").strip()) if "unit" in col_map and col_map["unit"] < len(row) else None

        if not desc and tot_d is None:
            continue

        out.append(DocumentLineItem(
            line_no=start_no + len(out),
            sku=sku or None,
            description=desc or f"Item {start_no + len(out)}",
            quantity=str(qty_d) if qty_d is not None else None,
            unit=unit,
            unit_price=fmt_dec(price_d, "0.0001") if price_d is not None else None,
            line_discount=fmt_dec(disc_d) if disc_d is not None else None,
            tax_rate=str(rate_d) if rate_d is not None else None,
            tax_amount=fmt_dec(tax_d) if tax_d is not None else None,
            line_total=fmt_dec(tot_d) if tot_d is not None else None,
            tax_mode=default_tax_mode if default_tax_mode in ("exclusive", "inclusive") else "unknown",
        ))
    return out


def _parse_line_items_from_text(full_text: str, default_tax_mode: str) -> list[DocumentLineItem]:
    """Fallback regex line-item parser for OCR / non-grid text."""
    items: list[DocumentLineItem] = []
    # Pattern: optional SKU, description, qty, optional unit, unit_price, total
    row_re = re.compile(
        r"^(?:(?P<sku>[A-Z0-9\-]{3,16})\s+)?(?P<desc>[A-Za-z][A-Za-z0-9\s\-/,&().]{2,60}?)\s+"
        r"(?P<qty>\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-z]{1,6})?\s+"
        r"(?:x|@)?\s*[₹$€£]?(?P<price>\d[\d,]*(?:\.\d{1,4})?)\s+"
        r"[₹$€£]?(?P<total>\d[\d,]*(?:\.\d{1,2})?)\s*$"
    )
    skip_re = re.compile(r"^(subtotal|sub\s+total|tax|cgst|sgst|igst|vat|discount|grand\s+total|total)\b", re.IGNORECASE)
    for raw_line in (full_text or "").splitlines():
        ln = raw_line.strip()
        if not ln or skip_re.match(ln):
            continue
        m = row_re.match(ln)
        if not m:
            continue
        qty_d = to_decimal(m.group("qty"))
        price_d = to_decimal(m.group("price"))
        tot_d = to_decimal(m.group("total"))
        if qty_d is None or price_d is None or tot_d is None:
            continue
        items.append(DocumentLineItem(
            line_no=len(items) + 1,
            sku=m.group("sku"),
            description=m.group("desc").strip(),
            quantity=str(qty_d),
            unit=normalize_uom(m.group("unit")),
            unit_price=fmt_dec(price_d, "0.0001"),
            line_total=fmt_dec(tot_d),
            tax_mode=default_tax_mode if default_tax_mode in ("exclusive", "inclusive") else "unknown",
        ))
    return items
