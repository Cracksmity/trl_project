"""Tests for execution deletion and analytics exclusions."""
import datetime
import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from db.models import Base, Backtest, PerformanceMetrics
from core.lifecycle import (
    delete_execution,
    exclude_strategy,
    get_excluded_strategies,
    unexclude_strategy,
)
from core.strategy_names import strategy_display_name


@pytest.fixture()
def memory_session(monkeypatch, tmp_path):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()

    results_dir = tmp_path / "results"
    results_dir.mkdir()
    meta = tmp_path / "lifecycle_meta.json"
    monkeypatch.setattr("core.lifecycle.RESULTS_DIR", str(results_dir))
    monkeypatch.setattr("core.lifecycle.META_PATH", str(meta))
    monkeypatch.setattr(
        "core.lifecycle.ALLOWED_ROOTS",
        (str(results_dir),),
    )

    bt = Backtest(
        run_date=datetime.datetime(2026, 1, 1),
        strategy_name="EMACrossoverStrategy",
        initial_capital=10000.0,
        final_balance=11000.0,
    )
    sess.add(bt)
    sess.flush()
    curve = results_dir / f"exec_{bt.id}_curve.parquet"
    trades = results_dir / f"exec_{bt.id}_trades.parquet"
    curve.write_bytes(b"x")
    trades.write_bytes(b"y")
    pm = PerformanceMetrics(
        backtest_id=bt.id,
        sharpe_ratio=1.0,
        max_drawdown=-5.0,
        total_return=10.0,
        annualized_return=8.0,
        win_rate=50.0,
        equity_curve_path=str(curve),
        trade_log_path=str(trades),
    )
    sess.add(pm)
    sess.commit()

    yield sess, bt.id, curve, trades, path
    sess.close()
    engine.dispose()
    try:
        os.unlink(path)
    except OSError:
        pass


def test_delete_execution_removes_db_and_files(memory_session):
    sess, bt_id, curve, trades, _ = memory_session
    res = delete_execution(sess, bt_id)
    assert res.success
    assert res.deleted_id == bt_id
    assert not curve.exists()
    assert not trades.exists()
    assert sess.get(Backtest, bt_id) is None


def test_exclude_and_unexclude_strategy(memory_session):
    display = strategy_display_name("EMACrossoverStrategy")
    exclude_strategy(display)
    assert display in get_excluded_strategies()
    unexclude_strategy(display)
    assert display not in get_excluded_strategies()
