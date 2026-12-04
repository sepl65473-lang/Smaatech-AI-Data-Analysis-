"""Phase 2 automated tests: AI Q&A, Data Cleaning Preview/Apply/Undo, Multi-Sheet Excel, Universal XLSX download, Inventory Alerts."""

import io
import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    with TestClient(app) as c:
        yield c


def _make_multisheet_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Sales_Q1"
    ws1.append(["Date", "Product", "Category", "Customer", "Quantity", "Revenue", "Profit"])
    ws1.append(["2026-01-10", "Laptop", "Electronics", "Acme", 2, 2000, 500])
    ws1.append(["2026-02-15", "Mouse", "Accessories", "Beta", 5, 1000, 250])

    ws2 = wb.create_sheet("HR_Roster")
    ws2.append(["Employee", "Department", "Gender", "Age", "Salary"])
    ws2.append(["Alice", "Eng", "F", 29, 120000])
    ws2.append(["Bob", "Sales", "M", 34, 90000])

    ws3 = wb.create_sheet("Blank")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_ai_qa_deterministic_and_error_handling(client):
    csv_bytes = (
        b"Date,Product,Category,Customer,Quantity,Revenue,Profit\n"
        b"2026-01-10,Laptop,Electronics,Acme,2,2000,500\n"
        b"2026-02-15,Mouse,Accessories,Beta,5,250,100\n"
        b"2026-02-20,Laptop,Electronics,Acme,1,1000,250\n"
    )
    sid = client.post("/api/analyze", files={"file": ("sales.csv", csv_bytes, "text/csv")}).json()["session_id"]

    q1 = client.post(f"/api/analysis/{sid}/qa", json={"question": "What is the total Revenue?"})
    assert q1.status_code == 200
    assert "3,250.00" in q1.json()["answer"]
    assert q1.json()["evidence"]["value"] == 3250.0

    q2 = client.post(f"/api/analysis/{sid}/qa", json={"question": "How many rows are in the dataset?"})
    assert q2.status_code == 200
    assert "3 rows" in q2.json()["answer"]

    q_empty = client.post(f"/api/analysis/{sid}/qa", json={"question": "   "})
    assert q_empty.status_code == 400

    q_missing = client.post("/api/analysis/nonexistent-sid/qa", json={"question": "Total?"})
    assert q_missing.status_code == 404


def test_data_cleaning_preview_apply_and_undo_preserves_original(client):
    dup_csv = (
        b"Date,Product,Category,Customer,Quantity,Revenue,Profit\n"
        b"2026-01-10,Laptop,Electronics,Acme,2,2000,500\n"
        b"2026-01-10,Laptop,Electronics,Acme,2,2000,500\n"
        b"2026-02-15,Mouse,Accessories,Beta,5,250,100\n"
    )
    sid = client.post("/api/analyze", files={"file": ("dups.csv", dup_csv, "text/csv")}).json()["session_id"]

    # 1. Preview only — must NOT alter stored row_count
    prev = client.post(f"/api/analysis/{sid}/clean", json={"operations": [{"action": "remove_duplicates"}], "apply": False})
    assert prev.status_code == 200
    p_data = prev.json()
    assert p_data["status"] == "preview"
    assert p_data["original_rows"] == 3
    assert p_data["cleaned_rows"] == 2
    assert client.get(f"/api/analysis/{sid}").json()["row_count"] == 3

    # 2. Apply cleaning
    app_res = client.post(f"/api/analysis/{sid}/clean", json={"operations": [{"action": "remove_duplicates"}], "apply": True})
    assert app_res.status_code == 200
    assert app_res.json()["status"] == "applied"
    assert app_res.json()["cleaned_rows"] == 2
    assert app_res.json()["can_undo"] is True

    after = client.get(f"/api/analysis/{sid}").json()
    assert after["row_count"] == 2
    assert after["can_undo"] is True
    assert after["business_analysis"]["kpis"]["total_revenue"] == 2250.0

    # 3. Undo restores original dataset
    undo_res = client.post(f"/api/analysis/{sid}/undo")
    assert undo_res.status_code == 200
    assert undo_res.json()["status"] == "restored"
    assert undo_res.json()["row_count"] == 3
    assert client.get(f"/api/analysis/{sid}").json()["row_count"] == 3


def test_multisheet_excel_inspection_isolated_switching_and_xlsx_download(client):
    xlsx_bytes = _make_multisheet_xlsx()
    up = client.post(
        "/api/analyze",
        files={"file": ("workbook.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert up.status_code == 200
    sid = up.json()["session_id"]

    sheets_res = client.get(f"/api/analysis/{sid}/sheets")
    assert sheets_res.status_code == 200
    s_data = sheets_res.json()
    assert s_data["available_sheets"] == ["Sales_Q1", "HR_Roster", "Blank"]

    # Switch to HR_Roster — must NOT mix Sales_Q1 rows
    sw_hr = client.post(f"/api/analysis/{sid}/select-sheet", json={"sheet_name": "HR_Roster"})
    assert sw_hr.status_code == 200
    assert sw_hr.json()["active_sheet"] == "HR_Roster"
    assert sw_hr.json()["dataset_type"] == "hr"

    hr_analysis = client.get(f"/api/analysis/{sid}").json()
    assert hr_analysis["active_sheet"] == "HR_Roster"
    assert hr_analysis["columns"] == ["Employee", "Department", "Gender", "Age", "Salary"]
    assert hr_analysis["business_analysis"]["kpis"]["total_payroll"] == 210000.0
    assert "total_revenue" not in hr_analysis["business_analysis"]["kpis"]

    # Switch to Sales_Q1
    sw_sales = client.post(f"/api/analysis/{sid}/select-sheet", json={"sheet_name": "Sales_Q1"})
    assert sw_sales.status_code == 200
    assert sw_sales.json()["dataset_type"] == "sales"
    sales_analysis = client.get(f"/api/analysis/{sid}").json()
    assert sales_analysis["business_analysis"]["kpis"]["total_revenue"] == 3000.0

    # Invalid & blank sheets rejected cleanly
    assert client.post(f"/api/analysis/{sid}/select-sheet", json={"sheet_name": "Missing"}).status_code == 400
    assert client.post(f"/api/analysis/{sid}/select-sheet", json={"sheet_name": "Blank"}).status_code == 422

    # Universal XLSX download matches active sheet
    dl = client.get(f"/api/analysis/{sid}/download?format=xlsx")
    assert dl.status_code == 200
    assert "spreadsheetml.sheet" in dl.headers["content-type"]
    wb = openpyxl.load_workbook(io.BytesIO(dl.content))
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0] == ("Date", "Product", "Category", "Customer", "Quantity", "Revenue", "Profit")
    assert len(rows) == 3  # 1 header + 2 data rows


def test_invalid_and_empty_uploads_rejected(client):
    assert client.post("/api/analyze", files={"file": ("empty.csv", b"", "text/csv")}).status_code == 400
    assert client.post("/api/analyze", files={"file": ("bad.txt", b"hello world 12345", "text/plain")}).status_code == 415
    assert client.post("/api/analyze", files={"file": ("blank.csv", b"ColA,ColB\n", "text/csv")}).status_code == 422
