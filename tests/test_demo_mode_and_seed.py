"""Tests for public demo mode security guards, upload/grid limits, and idempotent auto-seeding."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import api.main as api_main
from core.demo_mode import (
    clear_verified_ai_registry,
    register_verified_ai_strategy,
    resolve_builtin_strategy_class,
)
from core.demo_seed import prune_excess_demo_executions, seed_demo_workspace
from db.models import Backtest, PerformanceMetrics, setup_database
from strategies.predefined_strategies import STRATEGY_TEMPLATE_CODE

_SMALL_CSV = (
    "timestamp,open,high,low,close,volume\n"
    + "\n".join(
        f"2024-01-{(i // 24) + 1:02d} {i % 24:02d}:00:00,{100 + i * 0.2:.2f},{101 + i * 0.2:.2f},{99 + i * 0.2:.2f},{100.5 + i * 0.2:.2f},1000"
        for i in range(90)
    )
    + "\n"
)


def _use_temp_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    db_file = tmp_path / "demo_test.db"
    results_dir = tmp_path / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    engine = setup_database(f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(api_main, "db_engine", engine)
    monkeypatch.setattr(api_main, "RESULTS_DIR", str(results_dir))
    return engine, results_dir


def test_status_exposes_demo_mode_flags(monkeypatch):
    client = TestClient(api_main.app)

    monkeypatch.delenv("TRL_DEMO_MODE", raising=False)
    r_off = client.get("/api/status")
    assert r_off.status_code == 200
    assert r_off.json()["demo_mode"] is False
    assert r_off.json()["features"]["custom_strategy_code"] is True
    assert r_off.json()["features"]["destructive_actions"] is True

    monkeypatch.setenv("TRL_DEMO_MODE", "true")
    r_on = client.get("/api/status")
    assert r_on.status_code == 200
    body = r_on.json()
    assert body["demo_mode"] is True
    assert body["features"]["custom_strategy_code"] is False
    assert body["features"]["destructive_actions"] is False
    assert body["features"]["persistent_ingestion"] is False


def test_demo_mode_blocks_destructive_and_ingestion_endpoints(monkeypatch):
    monkeypatch.setenv("TRL_DEMO_MODE", "true")
    client = TestClient(api_main.app)

    assert client.delete("/api/caches").status_code == 403
    assert client.delete("/api/caches/BTC_latest.parquet").status_code == 403
    assert client.delete("/api/executions?confirm=true").status_code == 403
    assert client.delete("/api/executions/1").status_code == 403
    assert client.delete("/api/strategies/CryptoTrend/runs?confirm=true").status_code == 403
    assert client.post("/api/strategies/exclude", json={"display_name": "CryptoTrend"}).status_code == 403
    assert client.delete("/api/strategies/exclude/CryptoTrend").status_code == 403
    assert (
        client.post(
            "/api/ingest",
            data={"source_type": "HTTP_URL", "source_uri": "https://example.com/a.csv", "ticker": "BTC"},
        ).status_code
        == 403
    )


def test_demo_mode_blocks_arbitrary_code_but_allows_builtins_and_verified_ai(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    monkeypatch.setenv("TRL_DEMO_MODE", "true")
    clear_verified_ai_registry()

    client = TestClient(api_main.app)

    arbitrary_code = """
class CustomUserStrategy(Strategy):
    def __init__(self, short_window=5, long_window=15):
        self.short_window = short_window
        self.long_window = long_window
    def generate_signals(self, data):
        df = data.copy()
        df["signal"] = 1
        return df
    def set_parameters(self, params):
        self.short_window = params.get("short_window", self.short_window)
        self.long_window = params.get("long_window", self.long_window)
"""

    # 1. Arbitrary custom code rejected with 403
    r_blocked = client.post(
        "/api/backtest",
        data={"strategy_code": arbitrary_code, "mode": "SIMPLE"},
        files={"file": ("BTC.csv", _SMALL_CSV.encode("utf-8"), "text/csv")},
    )
    assert r_blocked.status_code == 403
    assert "public demo mode" in r_blocked.json()["detail"].lower()

    # 2. Built-in template executes natively without exec()
    builtin_code = STRATEGY_TEMPLATE_CODE["CryptoTrendStrategy"]
    assert resolve_builtin_strategy_class(builtin_code) is not None
    r_builtin = client.post(
        "/api/backtest",
        data={"strategy_code": builtin_code, "mode": "SIMPLE"},
        files={"file": ("BTC.csv", _SMALL_CSV.encode("utf-8"), "text/csv")},
    )
    assert r_builtin.status_code == 200
    assert r_builtin.json()["success"] is True

    # 3. Server-verified AI strategy succeeds in demo mode
    register_verified_ai_strategy(arbitrary_code)
    r_ai = client.post(
        "/api/backtest",
        data={"strategy_code": arbitrary_code, "mode": "SIMPLE"},
        files={"file": ("BTC.csv", _SMALL_CSV.encode("utf-8"), "text/csv")},
    )
    assert r_ai.status_code == 200
    assert r_ai.json()["success"] is True


@pytest.mark.parametrize(
    "bad_snippet",
    [
        "df = pd.read_csv('/etc/passwd')",
        "data.to_csv('/tmp/leak.csv')",
        "pd.read_pickle('/tmp/p.pkl')",
        "np.ctypeslib.load_library('libc', '/')",
        "pd.eval('1+1')",
        "data.query('close > 0')",
        "np.save('/tmp/a.npy', [1, 2])",
    ],
)
def test_sandbox_validator_blocks_pandas_numpy_io_and_eval_sinks(bad_snippet):
    code = f"""
class SneakyStrategy(Strategy):
    def __init__(self, rsi_period=14):
        self.rsi_period = rsi_period
    def generate_signals(self, data):
        {bad_snippet}
        df = data.copy()
        df["signal"] = 0
        return df
    def set_parameters(self, params):
        self.rsi_period = params.get("rsi_period", self.rsi_period)
"""
    with pytest.raises(ValueError, match="Security Error"):
        api_main._validate_strategy_code(code)


def test_upload_size_limit_returns_413(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    monkeypatch.setenv("TRL_MAX_UPLOAD_MB", "1")
    client = TestClient(api_main.app)

    big_payload = b"a" * (1024 * 1024 + 64)
    r_prev = client.post(
        "/api/dataset-preview",
        files={"file": ("huge.csv", big_payload, "text/csv")},
    )
    assert r_prev.status_code == 413

    r_bt = client.post(
        "/api/backtest",
        data={"strategy_code": STRATEGY_TEMPLATE_CODE["CryptoTrendStrategy"], "mode": "SIMPLE"},
        files={"file": ("huge.csv", big_payload, "text/csv")},
    )
    assert r_bt.status_code == 413


def test_grid_search_excessive_combinations_rejected(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    monkeypatch.setenv("TRL_DEMO_MODE", "true")
    monkeypatch.setenv("TRL_MAX_GRID_COMBINATIONS", "20")
    client = TestClient(api_main.app)

    resp = client.post(
        "/api/backtest",
        data={
            "strategy_code": STRATEGY_TEMPLATE_CODE["CryptoTrendStrategy"],
            "mode": "OPTIMIZE",
            "optimization_algo": "GRID",
            "opt_short_min": "5",
            "opt_short_max": "50",
            "opt_short_step": "1",
            "opt_long_min": "60",
            "opt_long_max": "120",
            "opt_long_step": "1",
        },
        files={"file": ("BTC.csv", _SMALL_CSV.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert "combinations" in body["error"].lower()


def test_seed_demo_workspace_is_idempotent_and_prunes_excess(tmp_path):
    db_file = tmp_path / "seed_test.db"
    data_dir = tmp_path / "db"
    results_dir = tmp_path / "results"
    engine = setup_database(f"sqlite:///{db_file.as_posix()}")

    first = seed_demo_workspace(
        engine,
        datasets_dir=os.path.join("data", "test_datasets"),
        data_dir=str(data_dir),
        results_dir=str(results_dir),
    )
    assert sorted(first["caches_seeded"]) == [
        "AAPL_latest.parquet",
        "BTC_latest.parquet",
        "ETH_latest.parquet",
        "SOL_latest.parquet",
    ]
    assert len(first["runs_seeded"]) == 4
    assert first["skipped_runs"] is False

    # Second call must be completely idempotent
    second = seed_demo_workspace(
        engine,
        datasets_dir=os.path.join("data", "test_datasets"),
        data_dir=str(data_dir),
        results_dir=str(results_dir),
    )
    assert second["caches_seeded"] == []
    assert second["runs_seeded"] == []
    assert second["skipped_runs"] is True

    # Add 3 extra non-seeded runs and prune down to max_runs=5
    with Session(engine) as session:
        for idx in range(3):
            bt = Backtest(
                strategy_name=f"VisitorRun{idx}",
                ticker="BTC",
                initial_capital=10000.0,
                final_balance=10500.0,
                run_config_json='{"seeded_demo": false}',
            )
            session.add(bt)
            session.flush()
            session.add(
                PerformanceMetrics(
                    backtest_id=bt.id,
                    sharpe_ratio=1.0,
                    max_drawdown=-5.0,
                    total_return=5.0,
                    annualized_return=5.0,
                    win_rate=55.0,
                )
            )
        session.commit()

        pruned = prune_excess_demo_executions(session, max_runs=5)
        assert len(pruned) == 2
        remaining = session.query(Backtest).all()
        assert len(remaining) == 5
        seeded_remaining = [r for r in remaining if '"seeded_demo": true' in (r.run_config_json or "")]
        assert len(seeded_remaining) == 4
