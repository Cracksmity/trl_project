"""
Informative SLA-style checks (UC1/UC2/UC5). Marked slow; not for strict CI unless tuned per machine.

Run: pytest -m slow --durations=5
Skip: pytest -m "not slow"
"""
import os
import tempfile
import time

import pandas as pd
import pytest

from core.comparison_payload import build_comparison_payload
from core.data_handler import DataHandler
from db.models import Base, Backtest, PerformanceMetrics
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


pytestmark = pytest.mark.slow


def test_datahandler_load_1m_rows_reasonable_time():
    """UC1 §3.3 style: large CSV load (SRS cites ~5M rows / 10s; here a smaller proxy with loose bound)."""
    fd, path = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    try:
        n = 120_000
        dates = pd.date_range("2022-01-01", periods=n, freq="1min")
        df = pd.DataFrame(
            {
                "timestamp": dates,
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.0,
                "volume": 1000.0,
            }
        )
        df.to_csv(path, index=False)
        dh = DataHandler()
        t0 = time.perf_counter()
        dh.load_data(path)
        elapsed = time.perf_counter() - t0
        assert dh.is_ready and len(dh.data) == n
        assert elapsed < 90.0, f"Large CSV load took {elapsed:.1f}s (informative threshold)"
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def test_compare_payload_build_under_five_seconds():
    """UC5 §3.3: building comparison payload for up to 10 executions without parquet IO should be fast."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    try:
        ids = []
        for i in range(10):
            bt = Backtest(strategy_name=f"S{i}", initial_capital=10000.0, final_balance=10000.0 + i)
            sess.add(bt)
            sess.flush()
            pm = PerformanceMetrics(
                backtest_id=bt.id,
                sharpe_ratio=float(i),
                max_drawdown=-5.0,
                total_return=float(i),
                annualized_return=1.0,
                win_rate=50.0,
                equity_curve_path="",
                trade_log_path="",
            )
            sess.add(pm)
            ids.append(bt.id)
        sess.commit()
        t0 = time.perf_counter()
        build_comparison_payload(sess, ids[:5])
        elapsed = time.perf_counter() - t0
        assert elapsed < 5.0, f"Comparison payload build took {elapsed:.2f}s"
    finally:
        sess.close()
        engine.dispose()
        try:
            os.unlink(path)
        except OSError:
            pass
