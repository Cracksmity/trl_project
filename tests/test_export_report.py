"""Tests for GET /api/export/{backtest_id} HTML report."""
import datetime
import json
import os
import tempfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from db.models import Backtest, PerformanceMetrics, Trade, setup_database


@pytest.fixture()
def client(monkeypatch):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = setup_database(f"sqlite:///{path}")
    import api.main as main

    monkeypatch.setattr(main, "db_engine", engine)
    yield TestClient(main.app), path
    try:
        os.unlink(path)
    except OSError:
        pass


def test_export_report_404_when_metrics_missing(client):
    tc, _path = client
    import api.main as main

    session_factory = sessionmaker(bind=main.db_engine)
    with session_factory() as session:
        bt = Backtest(
            run_date=datetime.datetime(2026, 1, 1, 12, 0, 0),
            strategy_name="TestStrat",
            ticker="BTCUSDT",
            initial_capital=10000.0,
            final_balance=10100.0,
            run_config_json=json.dumps({"ticker": "BTCUSDT"}),
        )
        session.add(bt)
        session.commit()
        bt_id = bt.id

    res = tc.get(f"/api/export/{bt_id}")
    assert res.status_code == 404
    assert "Metrics not found" in res.json()["detail"]


def test_export_report_200_contains_ticker(client):
    tc, _path = client
    import api.main as main

    session_factory = sessionmaker(bind=main.db_engine)
    with session_factory() as session:
        bt = Backtest(
            run_date=datetime.datetime(2026, 1, 2, 12, 0, 0),
            strategy_name="SMACrossStrategy",
            ticker="ETHUSDT",
            initial_capital=10000.0,
            final_balance=11250.5,
            run_config_json=json.dumps({"ticker": "ETHUSDT", "mode": "SIMPLE"}),
        )
        session.add(bt)
        session.flush()
        pm = PerformanceMetrics(
            backtest_id=bt.id,
            sharpe_ratio=1.25,
            max_drawdown=-8.5,
            total_return=12.5,
            annualized_return=15.0,
            win_rate=58.0,
            equity_curve_path="",
            trade_log_path="",
        )
        tr = Trade(
            backtest_id=bt.id,
            trade_type="LONG",
            exit_time=datetime.datetime(2026, 1, 2, 14, 0, 0),
            exit_price=2500.0,
            pnl=150.0,
        )
        session.add_all([pm, tr])
        session.commit()
        bt_id = bt.id

    res = tc.get(f"/api/export/{bt_id}")
    assert res.status_code == 200
    assert "text/html" in res.headers.get("content-type", "")
    body = res.text
    assert "ETHUSDT" in body
    assert "SMACrossStrategy" in body or "SMACross" in body
    assert "Key performance metrics" in body
