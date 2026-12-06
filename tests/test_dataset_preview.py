"""Tests for dataset preview bounds and downsampling (no live server for core tests)."""

import io

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from core.dataset_preview import build_dataset_preview_payload, normalize_raw_csv_before_datahandler


def test_normalize_raw_csv_kaggle_open_time():
    raw = pd.DataFrame(
        {
            "Open time": [1_704_067_200_000, 1_704_070_800_000],
            "open": [1.0, 1.1],
            "high": [1.2, 1.3],
            "low": [0.9, 1.0],
            "close": [1.1, 1.15],
            "volume": [10.0, 11.0],
        }
    )
    out = normalize_raw_csv_before_datahandler(raw)
    assert "timestamp" in out.columns
    assert "Open time" not in out.columns
    assert out["timestamp"].iloc[0].year == 2024


def test_build_dataset_preview_payload_valid():
    raw = pd.DataFrame(
        {
            "timestamp": pd.date_range("2024-01-01", periods=10, freq="D", tz="UTC"),
            "open": [1.0] * 10,
            "high": [1.2] * 10,
            "low": [0.9] * 10,
            "close": [1.0 + i * 0.01 for i in range(10)],
            "volume": [100.0] * 10,
        }
    )
    payload = build_dataset_preview_payload(raw_csv_df=raw, source_name="unit.csv", max_preview_points=2000)
    assert payload["success"] is True
    assert payload["min_date"] == "2024-01-01"
    assert payload["max_date"] == "2024-01-10"
    assert payload["row_count"] == 10
    assert len(payload["preview"]) == 10
    assert all("timestamp" in p and "close" in p for p in payload["preview"])


def test_build_dataset_preview_downsamples():
    raw = pd.DataFrame(
        {
            "timestamp": pd.date_range("2024-01-01", periods=5000, freq="h", tz="UTC"),
            "open": [1.0] * 5000,
            "high": [1.2] * 5000,
            "low": [0.9] * 5000,
            "close": [1.0] * 5000,
            "volume": [100.0] * 5000,
        }
    )
    payload = build_dataset_preview_payload(raw_csv_df=raw, source_name="big.csv", max_preview_points=100)
    assert payload["row_count"] == 5000
    assert len(payload["preview"]) <= 100


def test_build_dataset_preview_invalid_schema():
    raw = pd.DataFrame({"foo": [1], "bar": [2]})
    with pytest.raises(ValueError, match="Missing required columns"):
        build_dataset_preview_payload(raw_csv_df=raw, source_name="bad.csv")


def test_dataset_preview_endpoint_upload_csv():
    from api.main import app

    csv_buf = io.StringIO()
    pd.DataFrame(
        {
            "timestamp": pd.date_range("2024-06-01", periods=8, freq="D", tz="UTC"),
            "open": [10.0] * 8,
            "high": [11.0] * 8,
            "low": [9.0] * 8,
            "close": [10.5 + i * 0.1 for i in range(8)],
            "volume": [1000.0] * 8,
        }
    ).to_csv(csv_buf, index=False)
    body = csv_buf.getvalue().encode("utf-8")

    client = TestClient(app)
    res = client.post(
        "/api/dataset-preview",
        files={"file": ("preview_unit.csv", body, "text/csv")},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["success"] is True
    assert data["min_date"] == "2024-06-01"
    assert data["max_date"] == "2024-06-08"
