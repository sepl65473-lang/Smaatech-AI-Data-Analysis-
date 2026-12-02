"""Regression tests for Phase 3 audit defect fixes: 1-row NaN std JSON crash and single/all-null numeric columns."""

import json
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    with TestClient(app) as c:
        yield c


def test_single_row_zero_sales_dataset_serializes_cleanly(client):
    zero_csv = (
        b"Date,Product,Category,Customer,Quantity,Revenue,Profit\n"
        b"2026-01-01,ZeroItem,CatZ,CustZ,0,0,0\n"
    )
    up = client.post("/api/analyze", files={"file": ("one_row_zero.csv", zero_csv, "text/csv")})
    assert up.status_code == 200
    sid = up.json()["session_id"]

    res = client.get(f"/api/analysis/{sid}")
    assert res.status_code == 200
    body = res.json()
    assert body["row_count"] == 1
    assert body["business_analysis"]["kpis"]["total_revenue"] == 0.0
    assert body["business_analysis"]["kpis"]["profit_margin"] == 0.0
    for stat in body["data_quality"]["column_stats"]:
        if stat.get("dtype") == "numeric":
            assert stat["std"] == 0.0
    # Ensure strict JSON compliance (no NaN/Inf)
    json.dumps(body, allow_nan=False)


def test_single_row_general_and_null_numeric_columns(client):
    gen_csv = (
        b"MetricName,Score,Notes\n"
        b"OnlyRow,42,\n"
    )
    up = client.post("/api/analyze", files={"file": ("one_row_gen.csv", gen_csv, "text/csv")})
    assert up.status_code == 200
    sid = up.json()["session_id"]

    res = client.get(f"/api/analysis/{sid}")
    assert res.status_code == 200
    body = res.json()
    assert body["dataset_type"] == "general"
    for col in body["business_analysis"]["column_analysis"]:
        if col.get("type") == "numeric":
            assert col["std"] == 0.0
            assert col["mean"] == 42.0
    json.dumps(body, allow_nan=False)
