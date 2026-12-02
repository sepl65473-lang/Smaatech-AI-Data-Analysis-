"""
Document Classification Foundation — Phase 4A

Deterministic weighted-signal classifier for business & financial documents:
  - invoice
  - purchase_order
  - balance_sheet
  - profit_loss
  - bank_statement
  - unknown

External AI calls are NOT made unless explicitly enabled via
ENABLE_DOC_AI_CLASSIFICATION=true and GROQ_API_KEY is configured.
"""

from __future__ import annotations

import os
import re

DOCUMENT_LABELS: dict[str, str] = {
    "invoice": "Invoice",
    "purchase_order": "Purchase Order",
    "balance_sheet": "Balance Sheet",
    "profit_loss": "Profit & Loss",
    "bank_statement": "Bank Statement",
    "unknown": "Unknown",
}

# Each rule: (signal_label, regex_pattern, weight)
_CLASSIFICATION_RULES: dict[str, list[tuple[str, str, float]]] = {
    "invoice": [
        ("tax_invoice_header", r"\b(tax\s+invoice|commercial\s+invoice|invoice)\b", 3.0),
        ("invoice_number", r"\b(invoice\s*(no|number|#)|inv[-/\s]*\d+)\b", 2.5),
        ("due_date", r"\b(due\s+date|payment\s+due)\b", 1.5),
        ("gstin_vat", r"\b(gstin|vat\s*(no|id)|cgst|sgst|igst|hsn|sac)\b", 2.0),
        ("bill_to", r"\b(bill\s+to|billed\s+to|sold\s+to)\b", 1.5),
        ("subtotal_grand_total", r"\b(subtotal|sub\s+total|grand\s+total|amount\s+due)\b", 1.5),
    ],
    "purchase_order": [
        ("po_header", r"\b(purchase\s+order)\b", 3.5),
        ("po_number", r"\b(p\.?o\.?\s*(no|number|#)|po[-/\s]*\d+)\b", 2.5),
        ("ship_to", r"\b(ship\s+to|delivery\s+address|deliver\s+to)\b", 1.8),
        ("vendor_supplier", r"\b(vendor|supplier)\b", 1.2),
        ("delivery_date", r"\b(delivery\s+date|expected\s+delivery|requisition)\b", 1.5),
        ("payment_terms", r"\b(payment\s+terms|f\.?o\.?b\.?|incoterms)\b", 1.2),
    ],
    "balance_sheet": [
        ("balance_sheet_header", r"\b(balance\s+sheet|statement\s+of\s+financial\s+position)\b", 3.5),
        ("assets_section", r"\b(current\s+assets|non[-\s]?current\s+assets|fixed\s+assets|total\s+assets)\b", 2.5),
        ("liabilities_section", r"\b(current\s+liabilities|long[-\s]?term\s+liabilities|total\s+liabilities)\b", 2.5),
        ("equity_section", r"\b(shareholders['’]?\s+equity|stockholders['’]?\s+equity|retained\s+earnings|share\s+capital|total\s+equity)\b", 2.5),
        ("as_of_date", r"\b(as\s+at|as\s+of)\b", 1.0),
    ],
    "profit_loss": [
        ("pnl_header", r"\b(profit\s*(&|and)\s*loss|income\s+statement|statement\s+of\s+profit\s+and\s+loss|p\s*&\s*l)\b", 3.5),
        ("revenue_cogs", r"\b(gross\s+profit|cost\s+of\s+goods\s+sold|cogs|cost\s+of\s+sales|revenue\s+from\s+operations)\b", 2.5),
        ("operating_expenses", r"\b(operating\s+expenses|operating\s+income|ebitda|ebit|opex)\b", 2.0),
        ("net_profit_loss", r"\b(net\s+profit|net\s+income|net\s+loss|profit\s+before\s+tax|profit\s+after\s+tax)\b", 2.5),
    ],
    "bank_statement": [
        ("bank_stmt_header", r"\b(bank\s+statement|account\s+statement|statement\s+of\s+account)\b", 3.0),
        ("opening_closing_bal", r"\b(opening\s+balance|closing\s+balance|available\s+balance)\b", 2.5),
        ("debit_credit_cols", r"\b(withdrawal|deposit|debit|credit|running\s+balance)\b", 2.0),
        ("bank_codes", r"\b(ifsc|iban|swift|neft|rtgs|imps|upi|utr|chq)\b", 2.0),
        ("account_number", r"\b(account\s*(no|number)|a/c\s*no)\b", 1.5),
    ],
}

_MIN_CONFIDENCE_THRESHOLD = 0.25


def classify_document(text: str, filename: str = "") -> dict:
    """
    Classify a document deterministically from extracted text (and optional filename hint).

    Returns dict:
        document_type   - canonical key ('invoice' | 'purchase_order' | 'balance_sheet' | 'profit_loss' | 'bank_statement' | 'unknown')
        display_label   - human-readable label
        confidence      - float in [0.0, 1.0]
        matched_signals - list of matched rule names
        scores          - per-type raw scores
        method          - 'deterministic'
    """
    combined = f"{filename or ''}\n{text or ''}".lower()
    if not combined.strip():
        return {
            "document_type": "unknown",
            "display_label": DOCUMENT_LABELS["unknown"],
            "confidence": 0.0,
            "matched_signals": [],
            "scores": {k: 0.0 for k in _CLASSIFICATION_RULES},
            "method": "deterministic",
        }

    scores: dict[str, float] = {}
    signals_by_type: dict[str, list[str]] = {}

    for doc_type, rules in _CLASSIFICATION_RULES.items():
        score = 0.0
        matched: list[str] = []
        for sig_name, pattern, weight in rules:
            if re.search(pattern, combined, re.IGNORECASE):
                score += weight
                matched.append(sig_name)
        scores[doc_type] = round(score, 2)
        signals_by_type[doc_type] = matched

    best_type = max(scores, key=lambda k: scores[k])
    best_score = scores[best_type]
    max_possible = sum(w for _, _, w in _CLASSIFICATION_RULES[best_type])

    if best_score < 2.0:
        return {
            "document_type": "unknown",
            "display_label": DOCUMENT_LABELS["unknown"],
            "confidence": round(min(best_score / max(max_possible, 1.0), 0.24), 2),
            "matched_signals": signals_by_type[best_type],
            "scores": scores,
            "method": "deterministic",
        }

    # Margin over second-best type increases certainty
    sorted_scores = sorted(scores.values(), reverse=True)
    second_score = sorted_scores[1] if len(sorted_scores) > 1 else 0.0
    coverage = best_score / max(max_possible, 1.0)
    margin = (best_score - second_score) / max(best_score, 1.0)
    confidence = round(min(1.0, max(_MIN_CONFIDENCE_THRESHOLD, 0.55 * coverage + 0.45 * margin + 0.15)), 2)

    return {
        "document_type": best_type,
        "display_label": DOCUMENT_LABELS[best_type],
        "confidence": confidence,
        "matched_signals": signals_by_type[best_type],
        "scores": scores,
        "method": "deterministic",
    }
