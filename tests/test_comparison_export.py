"""Tests for UC5 comparison payload and CSV export (no live server)."""
import datetime
import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from db.models import Base, Backtest, PerformanceMetrics
from core.comparison_payload import build_comparison_payload


@pytest.fixture()
def memory_session():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess, path
    sess.close()
    engine.dispose()
    try:
        os.unlink(path)
    except OSError:
        pass


def test_build_comparison_payload_and_deltas(memory_session):
    sess, _path = memory_session
    bt1 = Backtest(
        run_date=datetime.datetime(2026, 1, 1, 12, 0, 0),
        strategy_name="StratA",
        initial_capital=10000.0,
        final_balance=11000.0,
    )
    bt2 = Backtest(
        run_date=datetime.datetime(2026, 1, 2, 12, 0, 0),
        strategy_name="StratB",
        initial_capital=10000.0,
        final_balance=10500.0,
    )
    sess.add_all([bt1, bt2])
    sess.flush()
    pm1 = PerformanceMetrics(
        backtest_id=bt1.id,
        sharpe_ratio=1.0,
        max_drawdown=-10.0,
        total_return=10.0,
        annualized_return=8.0,
        win_rate=55.0,
        equity_curve_path="",
        trade_log_path="",
    )
    pm2 = PerformanceMetrics(
        backtest_id=bt2.id,
        sharpe_ratio=1.5,
        max_drawdown=-12.0,
        total_return=5.0,
        annualized_return=4.0,
        win_rate=50.0,
        equity_curve_path="",
        trade_log_path="",
    )
    sess.add_all([pm1, pm2])
    sess.commit()

    payload = build_comparison_payload(sess, [bt2.id, bt1.id])
    assert "executions" in payload
    ex = payload["executions"]
    assert len(ex) == 2
    assert ex[0]["id"] == bt1.id
    assert ex[1]["deltas"]["total_return"] == pytest.approx(-5.0)
    assert ex[1]["deltas_pct"]["total_return"] is not None
    assert ex[1]["deltas"] is not None
    assert ex[0]["deltas"] is None


def test_build_comparison_requires_two_distinct_ids(memory_session):
    sess, _path = memory_session
    with pytest.raises(ValueError, match="distinct"):
        build_comparison_payload(sess, [1])
