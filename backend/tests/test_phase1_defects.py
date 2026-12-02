"""Phase 1 regression tests for universal dataset detection, inventory alerts, and chart types."""

import os
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def api_client(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    with TestClient(app) as client:
        yield client


def test_sales_dataset_kpis_and_chart_types(api_client):
    sales_csv = (
        b"Date,Product,Category,Region,Customer,Quantity,Revenue,Profit\n"
        b"2026-01-10,Laptop,Electronics,North,Acme,2,2000,500\n"
        b"2026-02-15,Mouse,Accessories,South,Beta,5,250,100\n"
        b"2026-02-20,Laptop,Electronics,North,Acme,1,1000,250\n"
    )
    res = api_client.post("/api/analyze", files={"file": ("sales.csv", sales_csv, "text/csv")})
    assert res.status_code == 200
    sid = res.json()["session_id"]

    data = api_client.get(f"/api/analysis/{sid}").json()
    assert data["dataset_type"] == "sales"
    ba = data["business_analysis"]
    assert ba["kpis"]["total_revenue"] == 3250.0
    assert ba["kpis"]["total_orders"] == 3
    assert ba["kpis"]["total_units_sold"] == 8
    assert ba["kpis"]["total_profit"] == 850.0
    chart_types = {c["title"]: c["type"] for c in ba["charts"]}
    assert chart_types["Revenue by Category"] == "pie"
    assert chart_types["Monthly Revenue Trend"] == "line"
    assert chart_types["Top Products by Revenue"] == "bar"


def test_hr_dataset_kpis_and_charts(api_client):
    hr_csv = (
        b"Employee,Department,Gender,Age,Salary\n"
        b"Alice,Eng,F,29,120000\n"
        b"Bob,Eng,M,34,130000\n"
        b"Carol,Sales,F,41,90000\n"
    )
    res = api_client.post("/api/analyze", files={"file": ("hr.csv", hr_csv, "text/csv")})
    assert res.status_code == 200
    sid = res.json()["session_id"]

    data = api_client.get(f"/api/analysis/{sid}").json()
    assert data["dataset_type"] == "hr"
    ba = data["business_analysis"]
    assert ba["kpis"]["total_employees"] == 3
    assert ba["kpis"]["departments"] == 2
    assert ba["kpis"]["total_payroll"] == 340000.0
    assert ba["kpis"]["median_salary"] == 120000.0
    chart_types = {c["title"]: c["type"] for c in ba["charts"]}
    assert chart_types["Gender Distribution"] == "pie"
    assert chart_types["Headcount by Department"] == "bar"


def test_inventory_sku_dataset_not_misclassified_as_sales(api_client):
    inv_csv = (
        b"SKU,Product,Category,Quantity,Unit_Cost,Reorder_Level\n"
        b"S1,Widget,Hardware,5,100,10\n"
        b"S2,Bolt,Hardware,0,10,50\n"
        b"S3,Cable,Electronics,25,20,10\n"
    )
    res = api_client.post("/api/analyze", files={"file": ("inv.csv", inv_csv, "text/csv")})
    assert res.status_code == 200
    sid = res.json()["session_id"]

    data = api_client.get(f"/api/analysis/{sid}").json()
    assert data["dataset_type"] == "inventory"
    ba = data["business_analysis"]
    assert ba["kpis"]["total_stock_units"] == 30
    assert ba["kpis"]["total_inventory_value"] == 1000.0
    assert ba["kpis"]["out_of_stock_items"] == 1
    assert len(ba["alerts"]) == 2
    assert {a["product"] for a in ba["alerts"]} == {"Widget", "Bolt"}


def test_inventory_warehouse_bin_alert_does_not_map_warehouse_to_product(api_client):
    inv_wh_csv = (
        b"Warehouse,Bin,Stock,On_Hand,Unit_Cost,Reorder_Level,Category\n"
        b"W1,B1,5,5,100,10,Hardware\n"
        b"W1,B2,0,0,10,50,Hardware\n"
        b"W2,B3,25,25,20,10,Electronics\n"
    )
    res = api_client.post("/api/analyze", files={"file": ("inv_wh.csv", inv_wh_csv, "text/csv")})
    assert res.status_code == 200
    sid = res.json()["session_id"]

    data = api_client.get(f"/api/analysis/{sid}").json()
    assert data["dataset_type"] == "inventory"
    alerts = data["business_analysis"]["alerts"]
    assert len(alerts) == 2
    for alert in alerts:
        assert alert["product"] != "W1"
        assert alert["warehouse"] == "W1"
        assert alert["product"] in {"Bin B1", "Bin B2"}
