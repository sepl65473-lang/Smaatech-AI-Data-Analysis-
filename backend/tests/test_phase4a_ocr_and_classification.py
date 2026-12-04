import io
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import app  # noqa: E402
from app.config import settings  # noqa: E402
from app.services.doc_classifier import classify_document  # noqa: E402
from app.services.ocr_engine import preprocess_image_for_ocr  # noqa: E402


def _make_digital_pdf(pages_text: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    for page_text in pages_text:
        y = 750
        for line in page_text.splitlines():
            c.drawString(50, y, line)
            y -= 18
        c.showPage()
    c.save()
    return buf.getvalue()


def _make_image_only_pdf(num_pages: int = 1) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    img = Image.new("RGB", (200, 200), color="white")
    img_buf = io.BytesIO()
    img.save(img_buf, format="PNG")
    for _ in range(num_pages):
        img_buf.seek(0)
        c.drawImage(ImageReader(img_buf), 50, 500, width=100, height=100)
        c.showPage()
    c.save()
    return buf.getvalue()


def _make_image_bytes(fmt: str = "PNG", size=(400, 300), exif_orientation: int | None = None) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=(245, 245, 245))
    if exif_orientation is not None and fmt.upper() == "JPEG":
        exif = img.getexif()
        exif[274] = exif_orientation  # Orientation tag
        img.save(buf, format=fmt, exif=exif.tobytes())
    else:
        img.save(buf, format=fmt)
    return buf.getvalue()


@pytest.fixture
def anon_client(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    return TestClient(app)


def test_digital_pdf_extraction_and_invoice_classification(anon_client):
    pdf_bytes = _make_digital_pdf([
        "TAX INVOICE\nInvoice No: INV-2026-001\nGSTIN: 27ABCDE1234F1Z5\nBill To: Acme Corp\nDue Date: 2026-12-15\nSubtotal: 1000.00\nGrand Total: 1180.00",
        "Line Item 2: Support Services\nAmount Due: 1180.00",
    ])
    res = anon_client.post(
        "/api/documents/analyze",
        files={"file": ("invoice_sample.pdf", pdf_bytes, "application/pdf")},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["analysis_type"] == "document"
    assert data["file_type"] == "pdf"
    assert data["page_count"] == 2
    assert data["is_scanned_document"] is False
    assert data["ocr_used"] is False
    assert data["ocr_confidence"] == 100.0
    assert data["document_type"] == "invoice"
    assert data["classification"]["confidence"] >= 0.7
    assert "tax_invoice_header" in data["classification"]["matched_signals"]


def test_scanned_one_page_and_multipage_pdf_ocr(anon_client):
    pdf_1p = _make_image_only_pdf(1)
    pdf_2p = _make_image_only_pdf(2)

    fake_img = Image.new("RGB", (1000, 1200), color="white")
    fake_data = {"text": ["PURCHASE", "ORDER", "PO-991", "Ship", "To"], "conf": ["91", "89", "95", "88", "92"]}

    with patch("pdf2image.convert_from_bytes", return_value=[fake_img.copy()]), \
         patch("pytesseract.image_to_osd", return_value="Rotate: 0"), \
         patch("pytesseract.image_to_data", return_value=fake_data), \
         patch("pytesseract.image_to_string", return_value="PURCHASE ORDER\nPO Number: PO-991\nShip To: Warehouse A\nVendor: Beta Supplies"):
        r1 = anon_client.post(
            "/api/documents/analyze",
            files={"file": ("scanned_po.pdf", pdf_1p, "application/pdf")},
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["is_scanned_document"] is True
        assert d1["ocr_used"] is True
        assert d1["page_count"] == 1
        assert d1["ocr_confidence"] == 91.0
        assert d1["document_type"] == "purchase_order"

        r2 = anon_client.post(
            "/api/documents/analyze",
            files={"file": ("scanned_2p.pdf", pdf_2p, "application/pdf")},
        )
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["page_count"] == 2
        assert len(d2["pages"]) == 2
        assert all(p["is_scanned"] for p in d2["pages"])


def test_png_jpg_and_rotated_low_quality_image_ocr(anon_client):
    png_bytes = _make_image_bytes("PNG", size=(500, 400))  # triggers low-res upscale
    jpg_bytes = _make_image_bytes("JPEG", size=(1000, 1200), exif_orientation=6)

    # Direct preprocessing check for low-res & EXIF orientation
    with Image.open(io.BytesIO(jpg_bytes)) as raw_jpg:
        processed, pre_warnings = preprocess_image_for_ocr(raw_jpg)
        assert processed.mode == "L"
        assert processed.size == (1200, 1000)  # EXIF 6 rotated 90 deg

    low_conf_data = {"text": ["Blurry", "Balance", "Sheet"], "conf": ["42", "48", "45"]}
    with patch("pytesseract.image_to_osd", return_value="Rotate: 90"), \
         patch("pytesseract.image_to_data", return_value=low_conf_data), \
         patch("pytesseract.image_to_string", return_value="BALANCE SHEET\nTotal Assets 50000\nTotal Liabilities 20000\nTotal Equity 30000"):
        res_png = anon_client.post(
            "/api/documents/analyze",
            files={"file": ("scan_low.png", png_bytes, "image/png")},
        )
        assert res_png.status_code == 200
        d_png = res_png.json()
        assert d_png["file_type"] == "image"
        assert d_png["ocr_confidence"] == 45.0
        assert d_png["document_type"] == "balance_sheet"
        assert any("upscaled" in w.lower() for w in d_png["warnings"])
        assert any("auto-rotated" in w.lower() for w in d_png["warnings"])
        assert any("low ocr confidence" in w.lower() for w in d_png["warnings"])

        res_jpg = anon_client.post(
            "/api/documents/analyze",
            files={"file": ("scan.jpg", jpg_bytes, "image/jpeg")},
        )
        assert res_jpg.status_code == 200


def test_blank_corrupt_unsupported_and_oversized_rejections(anon_client, monkeypatch):
    # Empty file -> 400
    r_empty = anon_client.post(
        "/api/documents/analyze",
        files={"file": ("empty.pdf", b"", "application/pdf")},
    )
    assert r_empty.status_code == 400

    # Unsupported format -> 400
    r_unsup = anon_client.post(
        "/api/documents/analyze",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert r_unsup.status_code == 400

    # Corrupt PDF header -> 422
    r_corrupt = anon_client.post(
        "/api/documents/analyze",
        files={"file": ("bad.pdf", b"NOT_A_PDF_HEADER", "application/pdf")},
    )
    assert r_corrupt.status_code == 422

    # Corrupt PNG header -> 422
    r_bad_png = anon_client.post(
        "/api/documents/analyze",
        files={"file": ("bad.png", b"NOT_PNG", "image/png")},
    )
    assert r_bad_png.status_code == 422

    # Oversized upload -> 413
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE_MB", 1)
    big_bytes = b"%PDF-1.4\n" + (b"0" * (1024 * 1024 + 100))
    r_big = anon_client.post(
        "/api/documents/analyze",
        files={"file": ("huge.pdf", big_bytes, "application/pdf")},
    )
    assert r_big.status_code == 413


def test_deterministic_classification_all_six_types():
    assert classify_document("TAX INVOICE Invoice No: INV-101 GSTIN 27AA Bill To: ABC Grand Total 500")["document_type"] == "invoice"
    assert classify_document("PURCHASE ORDER PO Number: PO-44 Ship To: Plant 2 Vendor: XYZ")["document_type"] == "purchase_order"
    assert classify_document("BALANCE SHEET As at 31 March Total Assets Current Liabilities Shareholders' Equity")["document_type"] == "balance_sheet"
    assert classify_document("STATEMENT OF PROFIT AND LOSS Revenue from operations Cost of goods sold Gross Profit EBITDA Net Profit")["document_type"] == "profit_loss"
    assert classify_document("BANK STATEMENT Opening Balance Closing Balance Debit Credit NEFT UTR IFSC")["document_type"] == "bank_statement"
    assert classify_document("Random internal memo about office picnic on Friday")["document_type"] == "unknown"


def test_document_auth_and_session_ownership(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    client = TestClient(app)

    # Unauthenticated upload blocked with 401
    pdf_bytes = _make_digital_pdf(["TAX INVOICE\nInvoice No: INV-99\nGrand Total: 500"])
    r_unauth = client.post(
        "/api/documents/analyze",
        files={"file": ("inv.pdf", pdf_bytes, "application/pdf")},
    )
    assert r_unauth.status_code == 401

    # Mock authenticated owner_1 vs other_user_2
    with patch("app.routers.auth.current_user", return_value={"id": "user_1", "role": "user"}), \
         patch("app.routers.auth.require_csrf_for_mutation", return_value=None), \
         patch("app.routers.documents.current_user", return_value={"id": "user_1", "role": "user"}):
        r_ok = client.post(
            "/api/documents/analyze",
            files={"file": ("inv.pdf", pdf_bytes, "application/pdf")},
        )
        assert r_ok.status_code == 200
        sid = r_ok.json()["session_id"]

        r_owner_get = client.get(f"/api/documents/{sid}")
        assert r_owner_get.status_code == 200

    with patch("app.routers.auth.current_user", return_value={"id": "user_2", "role": "user"}), \
         patch("app.routers.documents.current_user", return_value={"id": "user_2", "role": "user"}):
        r_forbidden = client.get(f"/api/documents/{sid}")
        assert r_forbidden.status_code == 403
