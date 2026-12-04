"""Phase 3 tests: Top/Bottom 10 analytics, all 6 new Power BI chart types, and financial bottom_payees."""

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    with TestClient(app) as c:
        yield c


def test_sales_top_bottom_and_six_new_chart_types(client):
    sales_csv = (
        b"Date,Product,Category,Region,Customer,Quantity,Revenue,Profit\n"
        b"2026-01-10,Laptop,Electronics,North,Acme,2,2000,500\n"
        b"2026-02-15,Mouse,Accessories,South,Beta,5,250,100\n"
        b"2026-02-20,Monitor,Electronics,East,Gamma,1,1000,250\n"
        b"2026-03-05,Keyboard,Accessories,West,Delta,3,450,150\n"
    )
    sid = client.post("/api/analyze", files={"file": ("sales_p3.csv", sales_csv, "text/csv")}).json()["session_id"]
    ba = client.get(f"/api/analysis/{sid}").json()["business_analysis"]

    chart_types = {c["type"] for c in ba["charts"]}
    for expected in ("bar", "line", "pie", "area", "waterfall", "scatter", "heatmap", "treemap", "histogram"):
        assert expected in chart_types, f"Missing chart type: {expected}"

    # Verify Waterfall math: Gross 3700 -> Costs -2700 -> Net Profit 1000
    wf = next(c for c in ba["charts"] if c["type"] == "waterfall")
    assert wf["data"][0]["value"] == 3700.0
    assert wf["data"][1]["value"] == -2700.0
    assert wf["data"][2]["value"] == 1000.0

    # Verify Top & Bottom 10 tables
    tables = {t["title"]: t for t in ba["tables"]}
    assert "Top Customers" in tables
    assert "Bottom 10 Customers by Revenue" in tables
    assert "Bottom 10 Products by Revenue" in tables
    assert tables["Bottom 10 Products by Revenue"]["rows"][0] == ["Mouse", 250.0]


def test_hr_and_inventory_phase3_charts_and_tables(client):
    hr_csv = (
        b"Employee,Department,Gender,Age,Salary\n"
        b"Alice,Eng,F,29,120000\n"
        b"Bob,Eng,M,34,130000\n"
        b"Carol,Sales,F,41,90000\n"
    )
    hr_sid = client.post("/api/analyze", files={"file": ("hr_p3.csv", hr_csv, "text/csv")}).json()["session_id"]
    hr_ba = client.get(f"/api/analysis/{hr_sid}").json()["business_analysis"]
    hr_types = {c["type"] for c in hr_ba["charts"]}
    assert {"histogram", "treemap", "scatter", "heatmap"}.issubset(hr_types)
    hr_tables = {t["title"]: t for t in hr_ba["tables"]}
    assert hr_tables["Top 10 Highest-Paid Employees"]["rows"][0] == ["Bob", 130000.0]
    assert hr_tables["Bottom 10 Lowest-Paid Employees"]["rows"][0] == ["Carol", 90000.0]

    inv_csv = (
        b"SKU,Product,Category,Quantity,Unit_Cost,Reorder_Level\n"
        b"S1,Widget,Hardware,5,100,10\n"
        b"S2,Bolt,Hardware,0,10,50\n"
        b"S3,Cable,Electronics,25,20,10\n"
    )
    inv_sid = client.post("/api/analyze", files={"file": ("inv_p3.csv", inv_csv, "text/csv")}).json()["session_id"]
    inv_ba = client.get(f"/api/analysis/{inv_sid}").json()["business_analysis"]
    inv_types = {c["type"] for c in inv_ba["charts"]}
    assert {"treemap", "histogram", "scatter"}.issubset(inv_types)
    inv_tables = {t["title"]: t for t in inv_ba["tables"]}
    assert inv_tables["Top 10 Highest-Value Stock Items"]["rows"][0][0] in {"Widget", "Cable"}
    assert inv_tables["Bottom 10 Lowest-Stock Items"]["rows"][0] == ["Bolt", 0]


def test_financial_metrics_includes_bottom_payees(client):
    fin_csv = (
        b"Date,Narration,Debit,Credit,Balance\n"
        b"10/01/2026,SALARY CREDIT,,50000,50000\n"
        b"11/01/2026,UPI COFFEE SHOP,150,,49850\n"
        b"12/01/2026,UPI RENT PAYMENT,20000,,29850\n"
    )
    up = client.post("/api/upload", files={"file": ("fin_p3.csv", fin_csv, "text/csv")})
    assert up.status_code == 200
    sid = up.json()["session_id"]
    metrics = client.get(f"/api/results/{sid}").json()["metrics"]
    assert len(metrics["bottom_payees"]) == 2
    assert metrics["bottom_payees"][0]["amount"] == 150.0
