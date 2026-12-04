import io
import json
import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest
from fastapi.testclient import TestClient
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import app  # noqa: E402
from app.models.document import MatchTolerances  # noqa: E402
from app.routers.documents import delete_document_session_with_chunks  # noqa: E402
from app.services.doc_exporter import build_document_xlsx_bytes  # noqa: E402
from app.services.doc_extractors.common import parse_date_field, validate_gstin  # noqa: E402
from app.services.doc_matcher import match_invoice_and_po  # noqa: E402
from app.services.doc_validator import validate_document_data, verify_audit_trail  # noqa: E402
from app.session.store import session_store  # noqa: E402


def _make_structured_doc_pdf(header_lines: list[str], table_rows: list[list[str]]) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter)
    styles = getSampleStyleSheet()
    story = [Paragraph(ln, styles["Normal"]) for ln in header_lines]
    story.append(Spacer(1, 10))
    t = Table(table_rows)
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
    ]))
    story.append(t)
    doc.build(story)
    return buf.getvalue()


@pytest.fixture
def anon_client(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    return TestClient(app)


def test_gstin_structure_and_luhn_mod36_checksum():
    assert validate_gstin("27AAPFU0939F1ZV")[:2] == (True, True)
    assert validate_gstin("29GGGGG1314R9Z6")[:2] == (True, False)  # bad checksum
    assert validate_gstin("00AAPFU0939F1ZV")[:2] == (False, False)  # invalid state code 00
    assert validate_gstin("INVALID123")[:2] == (False, False)


def test_ambiguous_vs_unambiguous_dates():
    amb = parse_date_field("04/05/2026")
    assert amb.raw == "04/05/2026"
    assert amb.iso is None
    assert amb.ambiguous is True

    unamb = parse_date_field("24-May-2026")
    assert unamb.iso == "2026-05-24"
    assert unamb.ambiguous is False


def test_decimal_exclusive_and_inclusive_validation():
    excl_doc = {
        "invoice_number": "INV-100",
        "vendor": {"name": "Acme Corp", "tax_id": "27AAPFU0939F1ZV"},
        "tax_identifiers": ["27AAPFU0939F1ZV"],
        "tax_mode": "exclusive",
        "line_items": [
            {"line_no": 1, "description": "Widget", "quantity": "2", "unit_price": "500.00", "tax_rate": "18", "tax_amount": "180.00", "line_total": "1180.00", "tax_mode": "exclusive"},
        ],
        "subtotal": "1000.00",
        "tax_total": "180.00",
        "grand_total": "1180.00",
    }
    res_excl = validate_document_data("invoice", excl_doc)
    assert res_excl["math_verified"] is True
    assert res_excl["tax_verified"] is True

    incl_doc = {
        "invoice_number": "INV-101",
        "vendor": {"name": "Acme Corp"},
        "tax_mode": "inclusive",
        "line_items": [
            {"line_no": 1, "description": "Widget", "quantity": "2", "unit_price": "590.00", "tax_rate": "18", "line_total": "1180.00", "tax_mode": "inclusive"},
        ],
        "tax_total": "180.00",
        "grand_total": "1180.00",
    }
    res_incl = validate_document_data("invoice", incl_doc)
    assert res_incl["math_verified"] is True


def test_assignment_boundary_scores_and_skuless_matching():
    inv = {
        "currency": "INR",
        "tax_mode": "exclusive",
        "tax_total": "180.00",
        "grand_total": "1180.00",
        "line_items": [{"line_no": 1, "description": "Cloud Support Plan", "quantity": "2", "unit": "each", "unit_price": "500.00"}],
    }
    po = {
        "currency": "INR",
        "tax_mode": "exclusive",
        "tax_total": "180.00",
        "total_amount": "1180.00",
        "line_items": [{"line_no": 1, "description": "Cloud Support Plan", "quantity": "2", "unit": "nos", "unit_price": "500.00"}],
    }
    # Natural SKU-less match (nos == each)
    m_nat = match_invoice_and_po(inv, po)
    assert m_nat["status"] == "matched"
    assert m_nat["line_matches"][0]["status"] == "matched"

    # Boundary tests: 0.5499 -> unmatched, 0.55 -> matched (tie-break), 0.5501 -> matched
    m_low = match_invoice_and_po(inv, po, score_override={(0, 0): Decimal("0.5499")})
    assert m_low["line_matches"][0]["status"] == "unmatched_invoice"

    m_eq = match_invoice_and_po(inv, po, score_override={(0, 0): Decimal("0.55")})
    assert m_eq["line_matches"][0]["status"] == "matched"

    m_high = match_invoice_and_po(inv, po, score_override={(0, 0): Decimal("0.5501")})
    assert m_high["line_matches"][0]["status"] == "matched"


def test_four_way_tax_matrix_and_unmatched_dummy_nodes():
    base_inv = {
        "currency": "INR",
        "line_items": [
            {"line_no": 1, "description": "Steel Bolt M8", "quantity": "10", "unit": "each", "unit_price": "100.00"},
            {"line_no": 2, "description": "Emergency Courier Fee", "quantity": "1", "unit": "each", "unit_price": "200.00"},
        ],
        "grand_total": "1200.00",
    }
    base_po = {
        "currency": "INR",
        "line_items": [
            {"line_no": 1, "description": "Bolt M8 Steel", "quantity": "10", "unit": "each", "unit_price": "100.00"},
        ],
        "total_amount": "1000.00",
    }
    # Multi unmatched check
    m_multi = match_invoice_and_po({**base_inv, "tax_mode": "exclusive", "tax_total": "0.00"}, {**base_po, "tax_mode": "exclusive", "tax_total": "0.00"})
    assert any(lm["status"] == "unmatched_invoice" for lm in m_multi["line_matches"])
    assert m_multi["status"] == "mismatch"

    # Single-line 4-way tax matrix
    inv1 = {**base_inv, "line_items": [base_inv["line_items"][0]], "grand_total": "1180.00"}
    po1 = {**base_po, "total_amount": "1180.00"}

    # 1. Known + present within tolerance
    r1 = match_invoice_and_po({**inv1, "tax_mode": "exclusive", "tax_total": "180.00"}, {**po1, "tax_mode": "exclusive", "tax_total": "180.05"}, MatchTolerances(tax_abs="0.05"))
    assert r1["tax_verified"] is True and r1["status"] == "matched"

    # 2. Known + missing tax_total
    r2 = match_invoice_and_po({**inv1, "tax_mode": "exclusive", "tax_total": "180.00"}, {**po1, "tax_mode": "exclusive", "tax_total": None})
    assert r2["tax_verified"] is False and r2["needs_review"] is True and r2["status"] == "partial_match"
    assert any(f["code"] == "TAX_AMOUNT_MISSING" for f in r2["findings"])

    # 3. Unknown tax_mode + present tax_total
    r3 = match_invoice_and_po({**inv1, "tax_mode": "unknown", "tax_total": "180.00"}, {**po1, "tax_mode": "exclusive", "tax_total": "180.00"})
    assert r3["tax_verified"] is False and r3["needs_review"] is True and r3["status"] == "partial_match"
    assert any(f["code"] == "TAX_TREATMENT_UNCONFIRMED" for f in r3["findings"])

    # 4. Unknown tax_mode + missing tax_total
    r4 = match_invoice_and_po({**inv1, "tax_mode": "unknown", "tax_total": None}, {**po1, "tax_mode": "unknown", "tax_total": None})
    codes4 = {f["code"] for f in r4["findings"]}
    assert {"TAX_TREATMENT_UNCONFIRMED", "TAX_AMOUNT_MISSING"}.issubset(codes4)
    assert r4["status"] == "partial_match"


def test_invoice_po_e2e_correction_cas_original_duplicate_and_exports(anon_client):
    inv_pdf = _make_structured_doc_pdf(
        [
            "TAX INVOICE",
            "Invoice No: INV-2026-501",
            "Invoice Date: 04/05/2026",
            "Vendor: Delta Industrial Supplies",
            "GSTIN: 27AAPFU0939F1ZV",
            "Currency: INR",
            "Subtotal: 1000.00",
            "Tax Total: 180.00",
            "Grand Total: 1180.00",
        ],
        [
            ["SKU", "Description", "Qty", "Unit", "Unit Price", "Tax", "Total"],
            ["SKU-1", "Industrial Valve", "2", "pcs", "500.00", "180.00", "1180.00"],
        ],
    )
    po_pdf = _make_structured_doc_pdf(
        [
            "PURCHASE ORDER",
            "PO Number: PO-2026-501",
            "PO Date: 2026-05-01",
            "Supplier: Delta Industrial Supplies",
            "Buyer: Acme Plant",
            "Payment Terms: Net 30",
            "Currency: INR",
            "Subtotal: 1000.00",
            "Tax Total: 180.00",
            "Total Amount: 1180.00",
        ],
        [
            ["SKU", "Description", "Qty", "Unit", "Unit Price", "Total"],
            ["SKU-1", "Industrial Valve", "2", "each", "500.00", "1000.00"],
        ],
    )

    r_inv = anon_client.post("/api/documents/analyze", files={"file": ("inv501.pdf", inv_pdf, "application/pdf")})
    assert r_inv.status_code == 200, r_inv.text
    inv_json = r_inv.json()
    inv_sid = inv_json["session_id"]
    assert inv_json["document_type"] == "invoice"
    assert inv_json["structured_data"]["invoice_date"]["iso"] is None
    assert inv_json["structured_data"]["invoice_date"]["ambiguous"] is True
    assert inv_json["audit_integrity_ok"] is True

    # Original file byte-for-byte retrieval
    r_orig = anon_client.get(f"/api/documents/{inv_sid}/original")
    assert r_orig.status_code == 200 and r_orig.content == inv_pdf

    # Duplicate invoice detection preserves multiple occurrences
    r_inv_dup = anon_client.post("/api/documents/analyze", files={"file": ("inv501_copy.pdf", inv_pdf, "application/pdf")})
    assert r_inv_dup.status_code == 200
    dup_sid = r_inv_dup.json()["session_id"]
    assert r_inv_dup.json()["duplicate_check"]["is_duplicate"] is True

    # Manual correction + CAS conflict
    r_patch = anon_client.patch(
        f"/api/documents/{inv_sid}/fields",
        json={"expected_version": 1, "updates": {"invoice_date_iso": "2026-05-04"}, "reason": "Confirmed DD/MM"},
    )
    assert r_patch.status_code == 200
    patched = r_patch.json()
    assert patched["version"] == 2
    assert patched["structured_data"]["invoice_date"]["iso"] == "2026-05-04"
    assert patched["original_extracted"]["invoice_date"]["iso"] is None
    assert patched["audit_integrity_ok"] is True

    r_conflict = anon_client.patch(
        f"/api/documents/{inv_sid}/fields",
        json={"expected_version": 1, "updates": {"invoice_number": "STALE"}},
    )
    assert r_conflict.status_code == 409

    # Audit tamper detection
    raw_stored = session_store.get(inv_sid)
    tampered_trail = list(raw_stored["audit_trail"])
    tampered_trail[0]["event"] = "tampered"
    assert verify_audit_trail(tampered_trail) is False

    # Upload PO & match
    r_po = anon_client.post("/api/documents/analyze", files={"file": ("po501.pdf", po_pdf, "application/pdf")})
    assert r_po.status_code == 200
    po_sid = r_po.json()["session_id"]

    r_match = anon_client.post("/api/documents/match", json={"invoice_session_id": inv_sid, "po_session_id": po_sid})
    assert r_match.status_code == 200
    match_id = r_match.json()["match_id"]
    assert r_match.json()["status"] == "matched"

    # Exports (JSON, PDF, XLSX) on both document & match
    for url in (
        f"/api/documents/{inv_sid}/export?format=json",
        f"/api/documents/{inv_sid}/export?format=pdf",
        f"/api/documents/{inv_sid}/export?format=xlsx",
        f"/api/documents/matches/{match_id}/export?format=json",
        f"/api/documents/matches/{match_id}/export?format=pdf",
        f"/api/documents/matches/{match_id}/export?format=xlsx",
    ):
        ex = anon_client.get(url)
        assert ex.status_code == 200, f"Export failed: {url}"

    # Parent deletion cleans raw chunks
    delete_document_session_with_chunks(inv_sid)
    delete_document_session_with_chunks(dup_sid)
    delete_document_session_with_chunks(po_sid)
    assert anon_client.get(f"/api/documents/{inv_sid}/original").status_code == 404


def test_excel_formula_injection_separate_from_legitimate_formulas():
    doc = {
        "analysis_type": "document",
        "document_type": "invoice",
        "display_label": "Invoice",
        "filename": "inject.pdf",
        "structured_data": {
            "invoice_number": "=1+1",
            "vendor": {"name": "@SUM(1,2)"},
            "currency": "INR",
            "tax_mode": "exclusive",
            "subtotal": "999999999999.99",
            "tax_total": "0.00",
            "grand_total": "999999999999.99",
            "line_items": [
                {"line_no": 1, "sku": "S1", "description": "=CMD('calc')", "quantity": "1", "unit": "each", "unit_price": "999999999999.99", "tax_amount": "0.00", "line_total": "999999999999.99"},
            ],
        },
        "validation": {"findings": []},
    }
    xlsx_bytes = build_document_xlsx_bytes(doc)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws_sum = wb["Summary"]
    ws_li = wb["Line_Items"]
    # User strings escaped
    assert ws_sum["B4"].value == "'=1+1"
    assert ws_sum["B5"].value == "'@SUM(1,2)"
    assert ws_li["C2"].value == "'=CMD('calc')"
    # Exact decimal string preserved
    assert ws_sum["C8"].value == "999999999999.99"
    # Legitimate generated Excel formulas remain active
    assert ws_li["I2"].value == "=ROUND(D2*F2,2)"
    assert ws_li["H3"].value == "=SUM(H2:H2)"


def test_phase4b_cross_user_and_admin_authorization(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    client = TestClient(app)
    inv_pdf = _make_structured_doc_pdf(["TAX INVOICE\nInvoice No: INV-AUTH-1\nGrand Total: 100.00"], [["Desc", "Total"], ["Item", "100.00"]])

    with patch("app.routers.auth.current_user", return_value={"id": "owner_1", "role": "user"}), \
         patch("app.routers.auth.require_csrf_for_mutation", return_value=None), \
         patch("app.routers.documents.current_user", return_value={"id": "owner_1", "role": "user"}):
        r = client.post("/api/documents/analyze", files={"file": ("a.pdf", inv_pdf, "application/pdf")})
        assert r.status_code == 200
        sid = r.json()["session_id"]

    # Non-owner blocked with 403 on original, correction, export
    with patch("app.routers.auth.current_user", return_value={"id": "other_2", "role": "user"}), \
         patch("app.routers.auth.require_csrf_for_mutation", return_value=None), \
         patch("app.routers.documents.current_user", return_value={"id": "other_2", "role": "user"}):
        assert client.get(f"/api/documents/{sid}/original").status_code == 403
        assert client.patch(f"/api/documents/{sid}/fields", json={"expected_version": 1, "updates": {"invoice_number": "X"}}).status_code == 403
        assert client.get(f"/api/documents/{sid}/export?format=json").status_code == 403

    # Administrator allowed
    with patch("app.routers.auth.current_user", return_value={"id": "admin_1", "role": "administrator"}), \
         patch("app.routers.documents.current_user", return_value={"id": "admin_1", "role": "administrator"}):
        assert client.get(f"/api/documents/{sid}/original").status_code == 200
        assert client.get(f"/api/documents/{sid}/export?format=json").status_code == 200


def test_windows_safe_registry_key_and_owner_isolation():
    from app.routers.documents import _build_registry_key

    k1 = _build_registry_key("user_1", "Acme Corp.", "INV-001")
    k2 = _build_registry_key("user_2", "Acme Corp.", "INV-001")
    assert k1 is not None and k2 is not None
    assert ":" not in k1 and k1.startswith("invidx_")
    assert k1 != k2  # owner isolation preserved
    assert k1 == _build_registry_key("user_1", "acme corp", "inv001")


def test_inclusive_subtotal_and_ambiguous_subtotal_validation():
    # Tax-inclusive printed subtotal == grand_total (must NOT double-add tax)
    incl_gross_sub = {
        "invoice_number": "INV-INC-2",
        "vendor": {"name": "Beta Ltd"},
        "tax_mode": "inclusive",
        "line_items": [
            {"line_no": 1, "description": "Item A", "quantity": "2", "unit_price": "590.00", "tax_rate": "18", "line_total": "1180.00", "tax_mode": "inclusive"},
        ],
        "subtotal": "1180.00",
        "tax_total": "180.00",
        "grand_total": "1180.00",
    }
    res = validate_document_data("invoice", incl_gross_sub)
    assert res["math_verified"] is True
    assert not any(f["code"] in ("SUBTOTAL_MISMATCH", "GRAND_TOTAL_MISMATCH") for f in res["findings"])

    # Unknown tax_mode with subtotal == grand_total and tax_total present -> flagged for review, not false mismatch
    amb_sub = {**incl_gross_sub, "tax_mode": "unknown"}
    res_amb = validate_document_data("invoice", amb_sub)
    assert res_amb["needs_review"] is True
    assert any(f["code"] == "SUBTOTAL_TAX_AMBIGUOUS" for f in res_amb["findings"])
    assert not any(f["code"] == "GRAND_TOTAL_MISMATCH" for f in res_amb["findings"])


def test_patch_validation_and_duplicate_registry_sync(anon_client):
    import uuid
    uniq = uuid.uuid4().hex[:6].upper()
    inv_no_1 = f"INV-SYNC-{uniq}-1"
    inv_no_2 = f"INV-SYNC-{uniq}-2"
    pdf1 = _make_structured_doc_pdf(
        ["TAX INVOICE", f"Invoice No: {inv_no_1}", "Vendor: Sync Vendors", "Grand Total: 500.00"],
        [["Description", "Qty", "Unit Price", "Total"], ["Item 1", "1", "500.00", "500.00"]],
    )
    pdf2 = _make_structured_doc_pdf(
        ["TAX INVOICE", f"Invoice No: {inv_no_2}", "Vendor: Sync Vendors", "Grand Total: 500.00"],
        [["Description", "Qty", "Unit Price", "Total"], ["Item 1", "1", "500.00", "500.00"]],
    )
    r1 = anon_client.post("/api/documents/analyze", files={"file": ("s1.pdf", pdf1, "application/pdf")})
    r2 = anon_client.post("/api/documents/analyze", files={"file": ("s2.pdf", pdf2, "application/pdf")})
    assert r1.status_code == 200 and r2.status_code == 200
    sid1, sid2 = r1.json()["session_id"], r2.json()["session_id"]
    assert r2.json()["duplicate_check"]["is_duplicate"] is False

    # Invalid updates rejected with 422
    bad_line = anon_client.patch(
        f"/api/documents/{sid2}/fields",
        json={"expected_version": 1, "updates": {"line_items": [{"line_no": 1, "quantity": "not-a-number"}]}},
    )
    assert bad_line.status_code == 422
    bad_vendor = anon_client.patch(
        f"/api/documents/{sid2}/fields",
        json={"expected_version": 1, "updates": {"vendor_name": "   "}},
    )
    assert bad_vendor.status_code == 422

    # Valid identity correction syncs duplicate registry to detect match with INV-SYNC-1
    ok_sync = anon_client.patch(
        f"/api/documents/{sid2}/fields",
        json={"expected_version": 1, "updates": {"invoice_number": inv_no_1}},
    )
    assert ok_sync.status_code == 200
    synced = ok_sync.json()
    assert synced["duplicate_check"]["is_duplicate"] is True
    assert synced["duplicate_check"]["prior_session_id"] == sid1
    assert synced["original_extracted"]["invoice_number"] == inv_no_2

    delete_document_session_with_chunks(sid1)
    delete_document_session_with_chunks(sid2)


def test_interrupted_patch_sync_recovers_on_read_and_chained_patch(anon_client, monkeypatch):
    import uuid
    import app.routers.documents as docs_mod

    uniq = uuid.uuid4().hex[:6].upper()
    inv_a = f"INV-INT-{uniq}-A"
    inv_b = f"INV-INT-{uniq}-B"
    inv_c = f"INV-INT-{uniq}-C"
    pdf_a = _make_structured_doc_pdf(
        ["TAX INVOICE", f"Invoice No: {inv_a}", "Vendor: CrashSafe Ltd", "Grand Total: 250.00"],
        [["Description", "Qty", "Unit Price", "Total"], ["Item 1", "1", "250.00", "250.00"]],
    )
    pdf_b = _make_structured_doc_pdf(
        ["TAX INVOICE", f"Invoice No: {inv_b}", "Vendor: CrashSafe Ltd", "Grand Total: 250.00"],
        [["Description", "Qty", "Unit Price", "Total"], ["Item 1", "1", "250.00", "250.00"]],
    )
    r1 = anon_client.post("/api/documents/analyze", files={"file": ("a.pdf", pdf_a, "application/pdf")})
    r2 = anon_client.post("/api/documents/analyze", files={"file": ("b.pdf", pdf_b, "application/pdf")})
    assert r1.status_code == 200 and r2.status_code == 200
    sid1, sid2 = r1.json()["session_id"], r2.json()["session_id"]
    owner_scope = (docs_mod.session_store.get(sid2) or {}).get("owner_id") or "anon"
    actual_vendor = (r2.json()["structured_data"].get("vendor") or {}).get("name")
    actual_inv_a = r1.json()["structured_data"].get("invoice_number") or inv_a
    actual_inv_b = r2.json()["structured_data"].get("invoice_number") or inv_b

    key_a = docs_mod._build_registry_key(owner_scope, actual_vendor, actual_inv_a)
    key_b = docs_mod._build_registry_key(owner_scope, actual_vendor, actual_inv_b)
    key_c = docs_mod._build_registry_key(owner_scope, actual_vendor, inv_c)

    # Simulate interruption right after update_versioned during PATCH (B -> A)
    real_reconcile = docs_mod._reconcile_registry_sync

    def _boom(_sid, _doc):
        raise RuntimeError("simulated interruption before registry sync")

    monkeypatch.setattr(docs_mod, "_reconcile_registry_sync", _boom)
    with pytest.raises(RuntimeError, match="simulated interruption"):
        anon_client.patch(
            f"/api/documents/{sid2}/fields",
            json={"expected_version": 1, "updates": {"invoice_number": actual_inv_a}},
        )

    # Verify durable pending_registry_sync is persisted and B is still uncleaned
    stored = docs_mod.session_store.get(sid2)
    assert stored["version"] == 2
    assert stored.get("pending_registry_sync") is not None
    assert key_b in stored["pending_registry_sync"]["stale_keys"]

    # Restore reconciliation and verify GET recovers automatically without leaking internal state
    monkeypatch.setattr(docs_mod, "_reconcile_registry_sync", real_reconcile)
    recovered = anon_client.get(f"/api/documents/{sid2}")
    assert recovered.status_code == 200
    body = recovered.json()
    assert "pending_registry_sync" not in body
    assert body["duplicate_check"]["is_duplicate"] is True
    assert body["duplicate_check"]["prior_session_id"] == sid1
    assert docs_mod._doc_registry.get(key_b) is None
    assert [o["session_id"] for o in docs_mod._doc_registry.get(key_a)["occurrences"]] == [sid1, sid2]
    assert docs_mod.session_store.get(sid2).get("pending_registry_sync") is None

    # Chained interruption: A -> C (interrupted) followed by C -> B (succeeds) cleans up A and C
    monkeypatch.setattr(docs_mod, "_reconcile_registry_sync", _boom)
    with pytest.raises(RuntimeError, match="simulated interruption"):
        anon_client.patch(
            f"/api/documents/{sid2}/fields",
            json={"expected_version": 2, "updates": {"invoice_number": inv_c}},
        )
    monkeypatch.setattr(docs_mod, "_reconcile_registry_sync", real_reconcile)
    final_patch = anon_client.patch(
        f"/api/documents/{sid2}/fields",
        json={"expected_version": 3, "updates": {"invoice_number": actual_inv_b}},
    )
    assert final_patch.status_code == 200
    assert final_patch.json()["duplicate_check"]["is_duplicate"] is False
    assert [o["session_id"] for o in docs_mod._doc_registry.get(key_a)["occurrences"]] == [sid1]
    assert docs_mod._doc_registry.get(key_c) is None
    assert [o["session_id"] for o in docs_mod._doc_registry.get(key_b)["occurrences"]] == [sid2]

    delete_document_session_with_chunks(sid1)
    delete_document_session_with_chunks(sid2)


def test_concurrent_patch_identity_corrections_cas_and_registry(anon_client):
    import uuid
    from concurrent.futures import ThreadPoolExecutor
    import app.routers.documents as docs_mod

    uniq = uuid.uuid4().hex[:6].upper()
    inv_orig = f"INV-CONC-{uniq}-0"
    inv_w1 = f"INV-CONC-{uniq}-W1"
    inv_w2 = f"INV-CONC-{uniq}-W2"
    pdf = _make_structured_doc_pdf(
        ["TAX INVOICE", f"Invoice No: {inv_orig}", "Vendor: Concurrent Vendors", "Grand Total: 100.00"],
        [["Description", "Qty", "Unit Price", "Total"], ["Item 1", "1", "100.00", "100.00"]],
    )
    r = anon_client.post("/api/documents/analyze", files={"file": ("c.pdf", pdf, "application/pdf")})
    assert r.status_code == 200
    sid = r.json()["session_id"]

    def _patch(target_inv: str):
        return anon_client.patch(
            f"/api/documents/{sid}/fields",
            json={
                "expected_version": 1,
                "updates": {"vendor_name": "Concurrent Vendors", "invoice_number": target_inv},
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_patch, inv_w1)
        f2 = pool.submit(_patch, inv_w2)
        res1, res2 = f1.result(), f2.result()

    statuses = sorted([res1.status_code, res2.status_code])
    assert statuses == [200, 409]
    winner = res1 if res1.status_code == 200 else res2
    winning_inv = winner.json()["structured_data"]["invoice_number"]
    winning_vendor = (winner.json()["structured_data"].get("vendor") or {}).get("name")
    losing_inv = inv_w2 if winning_inv == inv_w1 else inv_w1

    owner_scope = (docs_mod.session_store.get(sid) or {}).get("owner_id") or "anon"
    win_key = docs_mod._build_registry_key(owner_scope, winning_vendor, winning_inv)
    lose_key = docs_mod._build_registry_key(owner_scope, winning_vendor, losing_inv)
    orig_key = docs_mod._build_registry_key(owner_scope, winning_vendor, inv_orig)
    assert [o["session_id"] for o in docs_mod._doc_registry.get(win_key)["occurrences"]] == [sid]
    assert docs_mod._doc_registry.get(lose_key) is None
    assert docs_mod._doc_registry.get(orig_key) is None

    delete_document_session_with_chunks(sid)


def test_concurrent_remove_duplicate_occurrence_preserves_new_upload(monkeypatch):
    import threading
    import uuid
    import app.routers.documents as docs_mod

    uniq = uuid.uuid4().hex[:6].upper()
    vendor = "RaceSafe Corp"
    inv_no = f"INV-RACE-{uniq}"
    reg_key = docs_mod._build_registry_key("anon", vendor, inv_no)
    sid_old = f"old-{uniq}"
    sid_new = f"new-{uniq}"

    docs_mod._record_duplicate_invoice("anon", vendor, inv_no, sid_old, "old.pdf", "100.00", "2026-12-03T00:00:00Z")

    entered_delete = threading.Event()
    proceed_delete = threading.Event()
    real_delete_if = docs_mod._doc_registry.delete_if

    def _paused_delete_if(key, predicate):
        if key == reg_key:
            entered_delete.set()
            assert proceed_delete.wait(timeout=5)
        return real_delete_if(key, predicate)

    monkeypatch.setattr(docs_mod._doc_registry, "delete_if", _paused_delete_if)

    t_remove = threading.Thread(target=docs_mod._remove_duplicate_occurrence, args=(reg_key, sid_old))
    t_remove.start()
    assert entered_delete.wait(timeout=5)

    # Concurrent upload registers sid_new while t_remove is paused right before delete_if
    dup_res = docs_mod._record_duplicate_invoice("anon", vendor, inv_no, sid_new, "new.pdf", "100.00", "2026-12-03T00:01:00Z")
    assert dup_res["is_duplicate"] is False

    proceed_delete.set()
    t_remove.join(timeout=5)

    reg_entry = docs_mod._doc_registry.get(reg_key)
    assert reg_entry is not None
    assert [o["session_id"] for o in reg_entry["occurrences"]] == [sid_new]

    # Cleanup
    docs_mod._remove_duplicate_occurrence(reg_key, sid_new)
    assert docs_mod._doc_registry.get(reg_key) is None


def test_delete_if_compatibility_file_and_mongo_store(tmp_path):
    from app.session.store import FileSessionStore
    from app.session.mongo_store import MongoSessionStore

    # 1. FileSessionStore.delete_if
    fstore = FileSessionStore(ttl_minutes=10, data_dir=str(tmp_path))
    fstore.set("k1", {"occurrences": [{"session_id": "s1"}]})
    assert fstore.delete_if("k1", lambda d: not d.get("occurrences")) is False
    assert fstore.get("k1") is not None
    fstore.update("k1", lambda d: d.__setitem__("occurrences", []))
    assert fstore.delete_if("k1", lambda d: not d.get("occurrences")) is True
    assert fstore.get("k1") is None

    # 2. MongoSessionStore.delete_if with concurrent modification detection
    class _FakeDeleteResult:
        def __init__(self, count: int):
            self.deleted_count = count

    class _FakeCollection:
        def __init__(self):
            self.docs = {}
            self.on_before_delete = None

        def find_one(self, filt):
            return self.docs.get(filt["_id"])

        def delete_one(self, filt):
            if self.on_before_delete:
                self.on_before_delete()
                self.on_before_delete = None
            doc = self.docs.get(filt["_id"])
            if not doc:
                return _FakeDeleteResult(0)
            for k, v in filt.items():
                if doc.get(k) != v:
                    return _FakeDeleteResult(0)
            del self.docs[filt["_id"]]
            return _FakeDeleteResult(1)

    fake_col = _FakeCollection()
    mstore = MongoSessionStore(ttl_minutes=10, collection_name="doc_registry")
    mstore._get_collection = lambda: fake_col

    exp = mstore._make_expiry()
    fake_col.docs["k_mongo"] = {"_id": "k_mongo", "data": {"occurrences": []}, "expires_at": exp, "updated_at": "t1"}

    # Simulate concurrent upload modifying data right before delete_one executes
    def _concurrent_append():
        fake_col.docs["k_mongo"]["data"] = {"occurrences": [{"session_id": "s_new"}]}
        fake_col.docs["k_mongo"]["updated_at"] = "t2"

    fake_col.on_before_delete = _concurrent_append
    assert mstore.delete_if("k_mongo", lambda d: not d.get("occurrences")) is False
    assert fake_col.docs["k_mongo"]["data"]["occurrences"] == [{"session_id": "s_new"}]

    # When empty and unmodified, delete_if succeeds
    fake_col.docs["k_empty"] = {"_id": "k_empty", "data": {"occurrences": []}, "expires_at": exp, "updated_at": "t1"}
    assert mstore.delete_if("k_empty", lambda d: not d.get("occurrences")) is True
    assert "k_empty" not in fake_col.docs


def test_json_export_reconciles_and_never_leaks_pending_registry_sync(anon_client, monkeypatch):
    import json
    import uuid
    import app.routers.documents as docs_mod
    from app.services.doc_exporter import build_document_json_bytes

    # 1. Defense in depth: build_document_json_bytes strips internal metadata even if called directly
    raw_bytes = build_document_json_bytes({
        "session_id": "s-direct",
        "owner_id": "user-1",
        "raw_manifest": {"chunk_keys": ["c1"]},
        "pending_registry_sync": {"sync_id": "secret-sync", "stale_keys": ["k1"]},
        "structured_data": {"grand_total": "100.00"},
    })
    parsed_direct = json.loads(raw_bytes.decode("utf-8"))
    assert "pending_registry_sync" not in parsed_direct
    assert "owner_id" not in parsed_direct
    assert "raw_manifest" not in parsed_direct

    # 2. End-to-end interrupted PATCH -> immediate JSON export reconciles and never leaks
    uniq = uuid.uuid4().hex[:6].upper()
    inv_a = f"INV-EXP-{uniq}-A"
    inv_b = f"INV-EXP-{uniq}-B"
    pdf_a = _make_structured_doc_pdf(
        ["TAX INVOICE", f"Invoice No: {inv_a}", "Vendor: ExportSafe Ltd", "Grand Total: 300.00"],
        [["Description", "Qty", "Unit Price", "Total"], ["Item 1", "1", "300.00", "300.00"]],
    )
    pdf_b = _make_structured_doc_pdf(
        ["TAX INVOICE", f"Invoice No: {inv_b}", "Vendor: ExportSafe Ltd", "Grand Total: 300.00"],
        [["Description", "Qty", "Unit Price", "Total"], ["Item 1", "1", "300.00", "300.00"]],
    )
    r1 = anon_client.post("/api/documents/analyze", files={"file": ("ea.pdf", pdf_a, "application/pdf")})
    r2 = anon_client.post("/api/documents/analyze", files={"file": ("eb.pdf", pdf_b, "application/pdf")})
    assert r1.status_code == 200 and r2.status_code == 200
    sid1, sid2 = r1.json()["session_id"], r2.json()["session_id"]
    actual_inv_a = r1.json()["structured_data"].get("invoice_number") or inv_a

    real_reconcile = docs_mod._reconcile_registry_sync

    def _boom(_sid, _doc):
        raise RuntimeError("simulated interruption before export")

    monkeypatch.setattr(docs_mod, "_reconcile_registry_sync", _boom)
    with pytest.raises(RuntimeError, match="simulated interruption"):
        anon_client.patch(
            f"/api/documents/{sid2}/fields",
            json={"expected_version": 1, "updates": {"invoice_number": actual_inv_a}},
        )

    assert docs_mod.session_store.get(sid2).get("pending_registry_sync") is not None

    monkeypatch.setattr(docs_mod, "_reconcile_registry_sync", real_reconcile)
    exp_res = anon_client.get(f"/api/documents/{sid2}/export?format=json")
    assert exp_res.status_code == 200
    exported = json.loads(exp_res.content.decode("utf-8"))
    assert "pending_registry_sync" not in exported
    assert "owner_id" not in exported
    assert "raw_manifest" not in exported
    assert exported["duplicate_check"]["is_duplicate"] is True
    assert exported["duplicate_check"]["prior_session_id"] == sid1
    assert docs_mod.session_store.get(sid2).get("pending_registry_sync") is None

    delete_document_session_with_chunks(sid1)
    delete_document_session_with_chunks(sid2)
