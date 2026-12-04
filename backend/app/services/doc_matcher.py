"""
Invoice vs Purchase Order Two-Way Matching Engine — Phase 4B.

Features:
  - Normalized available-weight similarity (SKU optional; handles duplicate descriptions & repeated SKUs)
  - Globally optimal (N+M) x (N+M) Kuhn-Munkres 1-to-1 assignment with unmatched dummy nodes
  - Exact Decimal eligibility gate (s >= 0.55) + deterministic tie-break at 0.55 (450,000 < 450,002)
  - Hard constraints (currency mismatch, UOM incompatibility)
  - 4-way tax matching (inclusive/exclusive normalization, tax_abs/tax_pct, unknown/missing tax rules)
"""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from app.models.document import MatchTolerances
from app.services.doc_extractors.common import fmt_dec, normalize_uom, to_decimal

MIN_MATCH_SCORE = Decimal("0.55")
_SCORE_SCALE = 1_000_000
_DUMMY_SKIP_COST = 225_001  # 225,001 + 225,001 = 450,002 > 450,000 at s=0.55
_FORBIDDEN_COST = 10**9
_AMBIGUOUS_GAP = Decimal("0.08")


def _within_tolerance(diff: Decimal, base: Decimal, tol_abs: Decimal, tol_pct: Decimal) -> bool:
    pct_limit = (abs(base) * tol_pct / Decimal("100")) if tol_pct > Decimal("0") else Decimal("0")
    limit = max(tol_abs, pct_limit)
    return abs(diff) <= limit


def _desc_similarity(a: str, b: str) -> Decimal:
    ta = set(re.findall(r"[a-z0-9]+", (a or "").lower()))
    tb = set(re.findall(r"[a-z0-9]+", (b or "").lower()))
    if not ta or not tb:
        return Decimal("0")
    inter = len(ta & tb)
    union = len(ta | tb)
    return Decimal(inter) / Decimal(union)


def compute_line_similarity(inv_line: dict[str, Any], po_line: dict[str, Any]) -> tuple[Decimal, bool, str | None]:
    """
    Compute normalized available-weight similarity in [0, 1] using Decimal.
    Returns (score, allowed_by_hard_constraints, hard_failure_reason).
    """
    u_inv = normalize_uom(inv_line.get("unit"))
    u_po = normalize_uom(po_line.get("unit"))
    if u_inv and u_po and u_inv != u_po:
        return Decimal("0"), False, f"UOM mismatch ({u_inv} vs {u_po})"

    earned = Decimal("0")
    available = Decimal("0")

    sku_inv = re.sub(r"[^a-z0-9]", "", str(inv_line.get("sku") or "").lower())
    sku_po = re.sub(r"[^a-z0-9]", "", str(po_line.get("sku") or "").lower())
    if sku_inv and sku_po:
        available += Decimal("0.50")
        if sku_inv == sku_po:
            earned += Decimal("0.50")

    desc_inv = str(inv_line.get("description") or "").strip()
    desc_po = str(po_line.get("description") or "").strip()
    if desc_inv and desc_po:
        available += Decimal("0.25")
        earned += Decimal("0.25") * _desc_similarity(desc_inv, desc_po)

    if u_inv and u_po:
        available += Decimal("0.15")
        earned += Decimal("0.15")  # matched UOM (mismatch already rejected above)

    p_inv = to_decimal(inv_line.get("unit_price"))
    p_po = to_decimal(po_line.get("unit_price"))
    if p_inv is not None and p_po is not None:
        available += Decimal("0.10")
        denom = max(abs(p_po), Decimal("0.01"))
        closeness = max(Decimal("0"), Decimal("1") - min(Decimal("1"), abs(p_inv - p_po) / denom))
        earned += Decimal("0.10") * closeness

    if available <= Decimal("0"):
        return Decimal("0"), True, None
    score = (earned / available).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return score, True, None


def _hungarian_min_cost(cost_matrix: list[list[int]]) -> list[int]:
    """
    Exact O(K^3) Hungarian / Kuhn-Munkres minimum-cost assignment for a K x K integer matrix.
    Returns assignment `ans` where row `i` is assigned to column `ans[i]`.
    """
    k = len(cost_matrix)
    if k == 0:
        return []
    u = [0] * (k + 1)
    v = [0] * (k + 1)
    p = [0] * (k + 1)
    way = [0] * (k + 1)

    for i in range(1, k + 1):
        p[0] = i
        j0 = 0
        minv = [10**18] * (k + 1)
        used = [False] * (k + 1)
        row_i = cost_matrix[i - 1]
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = 10**18
            j1 = 0
            row_i0 = cost_matrix[i0 - 1]
            for j in range(1, k + 1):
                if not used[j]:
                    cur = row_i0[j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(k + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    ans = [0] * k
    for j in range(1, k + 1):
        if p[j] > 0:
            ans[p[j] - 1] = j - 1
    return ans


def _normalize_doc_totals(doc_data: dict[str, Any], is_invoice: bool) -> dict[str, Any]:
    """Extract normalized (net, tax, gross, tax_mode, tax_present) using Decimal."""
    sub = to_decimal(doc_data.get("subtotal"))
    tax = to_decimal(doc_data.get("tax_total"))
    gross = to_decimal(doc_data.get("grand_total" if is_invoice else "total_amount"))
    mode = doc_data.get("tax_mode", "unknown")

    if mode == "inclusive" and gross is not None and tax is not None and sub is None:
        sub = gross - tax
    elif mode == "exclusive" and sub is not None and tax is not None and gross is None:
        gross = sub + tax

    return {
        "net": sub,
        "tax": tax,
        "gross": gross,
        "tax_mode": mode,
        "tax_present": tax is not None,
    }


def match_invoice_and_po(
    invoice_data: dict[str, Any],
    po_data: dict[str, Any],
    tolerances: MatchTolerances | None = None,
    score_override: dict[tuple[int, int], Decimal] | None = None,
) -> dict[str, Any]:
    """
    Perform globally optimal two-way matching between Invoice and Purchase Order.
    `score_override` is an optional test hook for exact boundary score verification.
    """
    tol = tolerances or MatchTolerances()
    qty_abs = to_decimal(tol.qty_abs) or Decimal("0")
    qty_pct = to_decimal(tol.qty_pct) or Decimal("0")
    price_abs = to_decimal(tol.unit_price_abs) or Decimal("0.01")
    price_pct = to_decimal(tol.unit_price_pct) or Decimal("0")
    tax_abs = to_decimal(tol.tax_abs) or Decimal("0.05")
    tax_pct = to_decimal(tol.tax_pct) or Decimal("0")
    total_abs = to_decimal(tol.total_abs) or Decimal("0.05")
    total_pct = to_decimal(tol.total_pct) or Decimal("0")

    findings: list[dict[str, Any]] = []
    ambiguous_candidates: list[dict[str, Any]] = []
    needs_review = False

    # 1. Currency hard constraint
    c_inv = invoice_data.get("currency")
    c_po = po_data.get("currency")
    if c_inv and c_po and c_inv != c_po:
        findings.append({
            "code": "CURRENCY_MISMATCH",
            "severity": "error",
            "field": "currency",
            "expected": c_po,
            "actual": c_inv,
            "message": f"Currency mismatch: Invoice is {c_inv} while PO is {c_po}.",
        })

    # 2. (N+M) x (N+M) Kuhn-Munkres assignment matrix
    inv_lines = invoice_data.get("line_items") or []
    po_lines = po_data.get("line_items") or []
    n = len(inv_lines)
    m = len(po_lines)
    dim = n + m
    cost = [[0 for _ in range(dim)] for _ in range(dim)]
    sim_grid: list[list[Decimal]] = [[Decimal("0") for _ in range(m)] for _ in range(n)]
    hard_blocks: dict[tuple[int, int], str] = {}

    for i in range(n):
        for j in range(m):
            if score_override is not None and (i, j) in score_override:
                s = score_override[(i, j)]
                allowed, reason = True, None
            else:
                s, allowed, reason = compute_line_similarity(inv_lines[i], po_lines[j])
            sim_grid[i][j] = s
            if not allowed:
                hard_blocks[(i, j)] = reason or "Hard constraint violation"
                cost[i][j] = _FORBIDDEN_COST
            elif s < MIN_MATCH_SCORE:
                # Eligibility gate on exact unrounded Decimal score BEFORE integer scaling
                cost[i][j] = _FORBIDDEN_COST
            else:
                scaled_s = int((s * _SCORE_SCALE).to_integral_value(rounding=ROUND_HALF_UP))
                cost[i][j] = _SCORE_SCALE - scaled_s

        # Quadrant B: Invoice i unmatched -> dummy col
        for k in range(m, dim):
            cost[i][k] = _DUMMY_SKIP_COST

    # Quadrant E: dummy row -> PO j unmatched; Quadrant Z: dummy-to-dummy = 0
    for r in range(n, dim):
        for j in range(m):
            cost[r][j] = _DUMMY_SKIP_COST
        for k in range(m, dim):
            cost[r][k] = 0

    assignment = _hungarian_min_cost(cost) if dim > 0 else []
    line_matches: list[dict[str, Any]] = []
    matched_po_indices: set[int] = set()

    for i in range(n):
        j = assignment[i] if i < len(assignment) else m
        inv_li = inv_lines[i]
        if j < m and cost[i][j] < _FORBIDDEN_COST:
            matched_po_indices.add(j)
            po_li = po_lines[j]
            score = sim_grid[i][j]

            # Check ambiguous candidates (other eligible PO lines within _AMBIGUOUS_GAP)
            near_ties = [
                {"po_line_no": po_lines[oj].get("line_no", oj + 1), "score": str(sim_grid[i][oj])}
                for oj in range(m)
                if oj != j and cost[i][oj] < _FORBIDDEN_COST and abs(score - sim_grid[i][oj]) < _AMBIGUOUS_GAP
            ]
            if near_ties:
                needs_review = True
                ambiguous_candidates.append({
                    "invoice_line_no": inv_li.get("line_no", i + 1),
                    "chosen_po_line_no": po_li.get("line_no", j + 1),
                    "chosen_score": str(score),
                    "alternatives": near_ties,
                })
                findings.append({
                    "code": "AMBIGUOUS_MATCH_CANDIDATES",
                    "severity": "warning",
                    "field": f"line_items[{i}]",
                    "message": f"Invoice line {inv_li.get('line_no', i + 1)} has close alternative PO match candidates.",
                })

            q_inv = to_decimal(inv_li.get("quantity"))
            q_po = to_decimal(po_li.get("quantity"))
            p_inv = to_decimal(inv_li.get("unit_price"))
            p_po = to_decimal(po_li.get("unit_price"))

            qty_var = (q_inv - q_po) if (q_inv is not None and q_po is not None) else None
            price_var = (p_inv - p_po) if (p_inv is not None and p_po is not None) else None

            qty_ok = True if qty_var is None else _within_tolerance(qty_var, q_po or Decimal("0"), qty_abs, qty_pct)
            price_ok = True if price_var is None else _within_tolerance(price_var, p_po or Decimal("0"), price_abs, price_pct)

            if not qty_ok:
                findings.append({
                    "code": "LINE_QTY_VARIANCE",
                    "severity": "error",
                    "field": f"line_items[{i}].quantity",
                    "expected": str(q_po),
                    "actual": str(q_inv),
                    "variance": str(qty_var),
                    "message": f"Line {inv_li.get('line_no', i + 1)} qty {q_inv} != PO qty {q_po}.",
                })
            if not price_ok:
                findings.append({
                    "code": "LINE_PRICE_VARIANCE",
                    "severity": "error",
                    "field": f"line_items[{i}].unit_price",
                    "expected": fmt_dec(p_po, "0.0001"),
                    "actual": fmt_dec(p_inv, "0.0001"),
                    "variance": fmt_dec(price_var, "0.0001"),
                    "message": f"Line {inv_li.get('line_no', i + 1)} unit price {p_inv} != PO price {p_po}.",
                })

            line_matches.append({
                "status": "matched" if (qty_ok and price_ok) else "variance",
                "invoice_line_no": inv_li.get("line_no", i + 1),
                "po_line_no": po_li.get("line_no", j + 1),
                "description": inv_li.get("description"),
                "similarity_score": str(score),
                "qty_variance": str(qty_var) if qty_var is not None else None,
                "unit_price_variance": fmt_dec(price_var, "0.0001") if price_var is not None else None,
            })
        else:
            # Check if blocked by UOM mismatch against a same-description/SKU PO line
            uom_reasons = [r for (ri, _), r in hard_blocks.items() if ri == i]
            code = "UOM_MISMATCH" if uom_reasons else "EXTRA_ON_INVOICE"
            msg = uom_reasons[0] if uom_reasons else f"Invoice line {inv_li.get('line_no', i + 1)} ('{inv_li.get('description')}') has no matching PO line."
            findings.append({
                "code": code,
                "severity": "error",
                "field": f"line_items[{i}]",
                "message": msg,
            })
            line_matches.append({
                "status": "unmatched_invoice",
                "invoice_line_no": inv_li.get("line_no", i + 1),
                "po_line_no": None,
                "description": inv_li.get("description"),
                "similarity_score": "0",
            })

    for j in range(m):
        if j not in matched_po_indices:
            po_li = po_lines[j]
            findings.append({
                "code": "UNBILLED_ON_PO",
                "severity": "warning",
                "field": f"po_line_items[{j}]",
                "message": f"PO line {po_li.get('line_no', j + 1)} ('{po_li.get('description')}') is not billed on this invoice.",
            })
            line_matches.append({
                "status": "unbilled_po",
                "invoice_line_no": None,
                "po_line_no": po_li.get("line_no", j + 1),
                "description": po_li.get("description"),
                "similarity_score": "0",
            })

    # 3. 4-Way Tax & Total Verification
    inv_norm = _normalize_doc_totals(invoice_data, is_invoice=True)
    po_norm = _normalize_doc_totals(po_data, is_invoice=False)

    tax_verified = False
    tax_var: Optional[Decimal] = None
    if inv_norm["tax_mode"] == "unknown" or po_norm["tax_mode"] == "unknown":
        needs_review = True
        findings.append({
            "code": "TAX_TREATMENT_UNCONFIRMED",
            "severity": "warning",
            "field": "tax_mode",
            "message": "Tax treatment (inclusive vs exclusive) is unknown on one or both documents.",
        })
    if not inv_norm["tax_present"] or not po_norm["tax_present"]:
        needs_review = True
        findings.append({
            "code": "TAX_AMOUNT_MISSING",
            "severity": "warning",
            "field": "tax_total",
            "message": "Tax amount is missing on one or both documents; cannot confirm tax match.",
        })
    elif inv_norm["tax_mode"] != "unknown" and po_norm["tax_mode"] != "unknown":
        tax_var = inv_norm["tax"] - po_norm["tax"]
        if _within_tolerance(tax_var, po_norm["tax"], tax_abs, tax_pct):
            tax_verified = True
        else:
            findings.append({
                "code": "TAX_VARIANCE",
                "severity": "error",
                "field": "tax_total",
                "expected": fmt_dec(po_norm["tax"]),
                "actual": fmt_dec(inv_norm["tax"]),
                "variance": fmt_dec(tax_var),
                "message": f"Tax variance {fmt_dec(tax_var)} exceeds tolerance.",
            })

    total_var: Optional[Decimal] = None
    if inv_norm["gross"] is not None and po_norm["gross"] is not None:
        total_var = inv_norm["gross"] - po_norm["gross"]
        if not _within_tolerance(total_var, po_norm["gross"], total_abs, total_pct):
            findings.append({
                "code": "TOTAL_AMOUNT_VARIANCE",
                "severity": "error",
                "field": "grand_total",
                "expected": fmt_dec(po_norm["gross"]),
                "actual": fmt_dec(inv_norm["gross"]),
                "variance": fmt_dec(total_var),
                "message": f"Total variance {fmt_dec(total_var)} exceeds tolerance.",
            })

    errors = sum(1 for f in findings if f["severity"] == "error")
    warnings = sum(1 for f in findings if f["severity"] == "warning")

    if errors > 0:
        status = "mismatch"
    elif warnings > 0 or needs_review or not tax_verified:
        status = "partial_match"
    else:
        status = "matched"

    return {
        "status": status,
        "tax_verified": tax_verified,
        "needs_review": needs_review or errors > 0,
        "line_matches": line_matches,
        "ambiguous_candidates": ambiguous_candidates,
        "variances": {
            "tax_variance": fmt_dec(tax_var),
            "total_variance": fmt_dec(total_var),
        },
        "error_count": errors,
        "warning_count": warnings,
        "findings": findings,
    }
