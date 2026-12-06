"""Comprehensive tests for BacktestEngine, ReportGenerator, Strategies, Ingestion, Optimizer, and Sandbox."""

import io
import os
import tempfile

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from core.data_handler import DataHandler
from core.engine import BacktestEngine
from core.ingestion import HTTPExtractor, merge_binance_csv_paths
from core.optimizer import GridSearchOptimizer, _is_valid_param_combo
from core.report_generator import ReportGenerator, infer_periods_per_year
from strategies.base import Strategy
from strategies.predefined_strategies import (
    CryptoTrendStrategy,
    EMACrossoverStrategy,
    MeanReversionStrategy,
    MomentumV2Strategy,
)


def _make_df(closes, opens=None, highs=None, lows=None, freq="4h", start="2024-01-01"):
    n = len(closes)
    dates = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = np.asarray(closes, dtype=float)
    o = c.copy() if opens is None else np.asarray(opens, dtype=float)
    h = np.maximum(o, c) if highs is None else np.asarray(highs, dtype=float)
    l = np.minimum(o, c) if lows is None else np.asarray(lows, dtype=float)
    return pd.DataFrame(
        {"timestamp": dates, "open": o, "high": h, "low": l, "close": c, "volume": 1000.0}
    )


class FixedSignalsStrategy(Strategy):
    def __init__(self, sigs):
        self.sigs = list(sigs)

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        df = data.copy()
        df["signal"] = self.sigs[: len(df)]
        return df

    def set_parameters(self, params: dict):
        pass


def test_next_open_execution_eliminates_lookahead():
    # Signal 1 on bar 0 -> must execute at bar 1 open (110), NOT bar 0 close (100).
    df = _make_df(
        opens=[100.0, 110.0, 120.0, 130.0],
        closes=[100.0, 115.0, 125.0, 132.0],
    )
    dh = DataHandler()
    dh.load_dataframe(df)
    eng = BacktestEngine(
        dh,
        initial_capital=10000.0,
        fee_rate=0.0,
        slippage_pct=0.0,
        position_size_fraction=1.0,
        execution_timing="next_open",
    )
    eng.set_strategy(FixedSignalsStrategy([1, 1, 0, 0]))
    final = eng.run_simulation(dh.data)

    # Buy at bar 1 open (110.0), signal goes 0 at bar 2 close -> sell at bar 3 open (130.0)
    assert eng.trade_log[0]["action"] == "BUY"
    assert eng.trade_log[0]["price"] == pytest.approx(110.0)
    assert eng.trade_log[1]["action"] == "SELL"
    assert eng.trade_log[1]["price"] == pytest.approx(130.0)
    expected = 10000.0 * (130.0 / 110.0)
    assert final == pytest.approx(expected, rel=1e-6)
    assert eng.equity_curve[-1]["equity"] == pytest.approx(final, rel=1e-6)


def test_exit_fee_uses_exit_notional_and_reconciles_balance():
    # Price doubles from 100 to 200; exit fee must be charged on ~2x notional, not 1x entry notional.
    df = _make_df(opens=[100.0, 100.0, 200.0, 200.0], closes=[100.0, 150.0, 200.0, 200.0])
    dh = DataHandler()
    dh.load_dataframe(df)
    eng = BacktestEngine(
        dh,
        initial_capital=10000.0,
        commission_rate=0.01,
        slippage_pct=0.0,
        position_size_fraction=1.0,
        execution_timing="next_open",
    )
    eng.set_strategy(FixedSignalsStrategy([1, 0, 0, 0]))
    final = eng.run_simulation(dh.data)

    entry = eng.trade_log[0]
    exit_t = eng.trade_log[1]
    assert exit_t["notional"] == pytest.approx(entry["notional"] * 2.0, rel=1e-6)
    assert exit_t["fee"] == pytest.approx(exit_t["notional"] * 0.01, rel=1e-6)
    # Sum of entry + exit pnl equals final_balance - initial_capital
    assert (entry["pnl"] + exit_t["pnl"]) == pytest.approx(final - 10000.0, rel=1e-6)
    assert exit_t["net_pnl"] == pytest.approx(final - 10000.0, rel=1e-6)


def test_stop_loss_intrabar_and_no_reentry_loop():
    # Persistent signal=1 during a crash; 5% SL must exit ONCE and NOT re-enter on subsequent bars.
    prices = [100, 100, 94, 88, 82, 76, 70, 65]
    df = _make_df(opens=prices, closes=prices, highs=prices, lows=prices)
    dh = DataHandler()
    dh.load_dataframe(df)
    eng = BacktestEngine(
        dh,
        initial_capital=10000.0,
        fee_rate=0.0,
        slippage_pct=0.0,
        stop_loss_pct=0.05,
        position_size_fraction=1.0,
        execution_timing="next_open",
    )
    eng.set_strategy(FixedSignalsStrategy([1] * len(prices)))
    final = eng.run_simulation(dh.data)

    # Exactly 1 BUY (bar 1 at 100) and 1 SELL_SL (bar 2 when price gaps to 94 <= 95), ZERO re-entries!
    assert len(eng.trade_log) == 2
    assert eng.trade_log[0]["action"] == "BUY"
    assert eng.trade_log[1]["action"] == "SELL_SL"
    assert final == pytest.approx(9400.0, rel=1e-6)


def test_spot_long_only_vs_futures_allow_short():
    prices = [100.0, 100.0, 90.0, 80.0, 80.0]
    df = _make_df(opens=prices, closes=prices)
    dh = DataHandler()
    dh.load_dataframe(df)

    eng_spot = BacktestEngine(dh, fee_rate=0.0, slippage_pct=0.0, allow_short=False)
    eng_spot.set_strategy(FixedSignalsStrategy([-1, -1, -1, 0, 0]))
    bal_spot = eng_spot.run_simulation(dh.data)
    assert bal_spot == pytest.approx(10000.0)
    assert len(eng_spot.trade_log) == 0

    eng_fut = BacktestEngine(dh, fee_rate=0.0, slippage_pct=0.0, allow_short=True)
    eng_fut.set_strategy(FixedSignalsStrategy([-1, -1, -1, 0, 0]))
    bal_fut = eng_fut.run_simulation(dh.data)
    assert bal_fut > 11000.0
    assert eng_fut.trade_log[0]["action"] == "SHORT"
    assert eng_fut.trade_log[1]["action"] == "COVER"


def test_symmetric_entry_only_regime_filter_no_whipsaw():
    # Uptrend above SMA(5) then temporary dip below SMA(5): open long must NOT be whipsaw-closed;
    # and new shorts above SMA(5) MUST be blocked symmetrically.
    prices = [100, 102, 104, 106, 108, 110, 105, 104, 112, 115]
    df = _make_df(opens=prices, closes=prices)
    dh = DataHandler()
    dh.load_dataframe(df)

    # Short signal while price > SMA5 should be blocked
    eng = BacktestEngine(
        dh,
        fee_rate=0.0,
        slippage_pct=0.0,
        allow_short=True,
        use_regime_filter=True,
        regime_ma_window=5,
    )
    eng.set_strategy(FixedSignalsStrategy([0, 0, 0, 0, -1, -1, 0, 0, 0, 0]))
    bal = eng.run_simulation(dh.data)
    assert bal == pytest.approx(10000.0)
    assert len(eng.trade_log) == 0


def test_nan_signals_do_not_crash_or_drain_fees():
    df = _make_df(closes=[100.0 + i for i in range(15)])
    dh = DataHandler()
    dh.load_dataframe(df)
    eng = BacktestEngine(dh)
    eng.set_strategy(FixedSignalsStrategy([np.nan] * 15))
    final = eng.run_simulation(dh.data)
    assert final == pytest.approx(10000.0)
    assert len(eng.trade_log) == 0


def test_funding_rate_applied_on_crypto_perps():
    # Flat price of 100 over 24 hours (6 x 4h bars) with +0.01 (1% per 8h) funding -> 3 funding intervals
    prices = [100.0] * 10
    df = _make_df(opens=prices, closes=prices, freq="4h")
    dh = DataHandler()
    dh.load_dataframe(df)

    eng_long = BacktestEngine(dh, fee_rate=0.0, slippage_pct=0.0, funding_rate=0.001, allow_short=True)
    eng_long.set_strategy(FixedSignalsStrategy([1] * 10))
    bal_long = eng_long.run_simulation(dh.data)
    assert bal_long < 10000.0

    eng_short = BacktestEngine(dh, fee_rate=0.0, slippage_pct=0.0, funding_rate=0.001, allow_short=True)
    eng_short.set_strategy(FixedSignalsStrategy([-1] * 10))
    bal_short = eng_short.run_simulation(dh.data)
    assert bal_short > 10000.0


def test_report_generator_true_win_rate_and_metrics():
    # 2 winning round trips and 1 losing round trip -> Win Rate must be 66.67%, NOT 33.33%!
    prices = [100, 100, 110, 110, 100, 100, 120, 120, 100, 100, 90, 90]
    sigs =   [  1,   0,   0,   0,   1,   0,   0,   0,   1,   0,  0,  0]
    df = _make_df(opens=prices, closes=prices, freq="1D")
    dh = DataHandler()
    dh.load_dataframe(df)

    eng = BacktestEngine(dh, initial_capital=10000.0, commission_rate=0.001, slippage_pct=0.0)
    eng.set_strategy(FixedSignalsStrategy(sigs))
    final = eng.run_simulation(dh.data)

    rg = ReportGenerator(eng.equity_curve, initial_capital=10000.0, trade_log=eng.trade_log)
    m = rg.calculate_metrics()

    assert m["Final Equity"] == pytest.approx(final, abs=0.02)
    assert m["Total Trades"] == 3
    assert m["Win Rate"] == pytest.approx(66.67, abs=0.05)
    assert m["Profit Factor"] > 1.0
    assert "Buy & Hold Return" in m
    assert "Excess Return" in m
    assert "Sortino Ratio" in m
    assert m["Total Fees"] > 0.0
    assert len(rg.monthly_returns) >= 1


def test_report_generator_survives_total_loss_without_complex_number():
    eq = [
        {"timestamp": "2024-01-01T00:00:00Z", "equity": 10000.0, "close": 100.0},
        {"timestamp": "2024-02-01T00:00:00Z", "equity": 0.0, "close": 10.0},
    ]
    rg = ReportGenerator(eq, initial_capital=10000.0, trade_log=[])
    m = rg.calculate_metrics()
    assert m["Total Return"] == -100.0
    assert m["Annualized Return"] == -100.0
    assert m["Max Drawdown"] == -100.0


def test_infer_periods_per_year_crypto_vs_equities():
    crypto_daily = pd.date_range("2024-01-01", periods=60, freq="D", tz="UTC")
    equity_daily = pd.bdate_range("2024-01-01", periods=60, tz="UTC")
    assert infer_periods_per_year(pd.Series(crypto_daily)) == pytest.approx(365.25, rel=0.01)
    assert infer_periods_per_year(pd.Series(equity_daily)) == pytest.approx(252.0, rel=0.01)


def test_rsi_pure_uptrend_returns_100_not_nan():
    s = pd.Series([100.0 + i for i in range(40)])
    rsi = MomentumV2Strategy._rsi(s, 14)
    assert rsi.iloc[-1] == pytest.approx(100.0)
    assert not rsi.iloc[15:].isna().any()


def test_predefined_strategies_run_cleanly():
    prices = [100 + np.sin(i / 8.0) * 10 + i * 0.2 for i in range(300)]
    df = _make_df(opens=prices, closes=prices)
    dh = DataHandler()
    dh.load_dataframe(df)
    for cls in (CryptoTrendStrategy, EMACrossoverStrategy, MeanReversionStrategy, MomentumV2Strategy):
        eng = BacktestEngine(dh)
        eng.set_strategy(cls())
        bal = eng.run_simulation(dh.data)
        assert bal > 0


def test_merge_binance_csv_handles_microseconds_and_headers():
    with tempfile.TemporaryDirectory() as tmp:
        # 16-digit microsecond Binance CSV (2026-03-01 00:00:00 UTC = 1772323200000000 us)
        us_path = os.path.join(tmp, "btc_us.csv")
        pd.DataFrame(
            [[1772323200000000, 67000, 68000, 66000, 67500, 100, 0, 0, 10, 50, 50, 0]]
        ).to_csv(us_path, header=False, index=False)
        merged_us = merge_binance_csv_paths([us_path])
        assert merged_us["timestamp"].iloc[0].year == 2026

        # Standard headered CSV
        hdr_path = os.path.join(tmp, "std.csv")
        pd.DataFrame(
            {
                "timestamp": ["2025-01-01T00:00:00Z", "2025-01-01T04:00:00Z"],
                "open": [100.0, 101.0],
                "high": [102.0, 103.0],
                "low": [99.0, 100.0],
                "close": [101.0, 102.0],
                "volume": [500.0, 600.0],
            }
        ).to_csv(hdr_path, index=False)
        merged_hdr = merge_binance_csv_paths([hdr_path])
        assert len(merged_hdr) == 2
        assert merged_hdr["timestamp"].iloc[0].year == 2025


def test_http_extractor_blocks_ssrf_targets():
    ext = HTTPExtractor()
    for bad_url in [
        "http://127.0.0.1:8000/api/status",
        "http://localhost:8000/secret",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
    ]:
        with pytest.raises(ValueError):
            ext.extract(bad_url)


def test_optimizer_filters_invalid_window_pairs():
    assert _is_valid_param_combo({"short_window": 10, "long_window": 50}) is True
    assert _is_valid_param_combo({"short_window": 50, "long_window": 50}) is False
    assert _is_valid_param_combo({"short_window": 60, "long_window": 50}) is False
    assert _is_valid_param_combo({"fast_ema": 30, "slow_ema": 20}) is False

    df = _make_df(closes=[100 + i * 0.5 for i in range(120)])
    dh = DataHandler()
    dh.load_dataframe(df)
    eng = BacktestEngine(dh)
    eng.set_strategy(CryptoTrendStrategy())
    opt = GridSearchOptimizer(eng, objective_metric="Total Return", iterations=20)
    opt.set_search_space({"short_window": [10, 30, 50], "long_window": [20, 40]})
    best_params, _ = opt.optimize(dh.data)
    assert best_params["short_window"] < best_params["long_window"]


def test_ast_sandbox_blocks_dunder_escape_and_imports():
    from api.main import _validate_strategy_code

    for malicious in [
        "import os\nclass X(Strategy):\n    def generate_signals(self, d): return d\n    def set_parameters(self, p): pass",
        "x = ().__class__.__base__.__subclasses__()",
        "x = open('README.md').read()",
        "x = eval('1+1')",
    ]:
        with pytest.raises(ValueError, match="Security Error"):
            _validate_strategy_code(malicious)

    # Valid strategy passes
    _validate_strategy_code(
        "class OkStrategy(Strategy):\n"
        "    def __init__(self, short_window=10, long_window=30):\n"
        "        self.short_window = short_window\n"
        "        self.long_window = long_window\n"
        "    def generate_signals(self, data):\n"
        "        df = data.copy()\n"
        "        df['signal'] = 1\n"
        "        return df\n"
        "    def set_parameters(self, params): pass\n"
    )


def test_api_backtest_respects_editor_init_params_and_returns_benchmark(monkeypatch, tmp_path):
    import api.main as main
    from db.models import setup_database

    db_path = str(tmp_path / "test.db")
    engine = setup_database(f"sqlite:///{db_path}")
    monkeypatch.setattr(main, "db_engine", engine)
    monkeypatch.setattr(main, "RESULTS_DIR", str(tmp_path / "results"))

    csv_buf = io.StringIO()
    _make_df(closes=[100.0 + i * 1.5 for i in range(80)], freq="4h").to_csv(csv_buf, index=False)

    code = """class CustomParamsStrategy(Strategy):
    def __init__(self, short_window=7, long_window=21):
        self.short_window = short_window
        self.long_window = long_window

    def generate_signals(self, data):
        df = data.copy()
        df['s'] = df['close'].rolling(self.short_window).mean()
        df['l'] = df['close'].rolling(self.long_window).mean()
        df['signal'] = np.where(df['s'] > df['l'], 1, 0)
        return df

    def set_parameters(self, params):
        self.short_window = params.get('short_window', self.short_window)
        self.long_window = params.get('long_window', self.long_window)
"""
    try:
        client = TestClient(main.app)
        res = client.post(
            "/api/backtest",
            data={
                "strategy_code": code,
                "mode": "SIMPLE",
                "initial_capital": "10000",
                "allow_short": "false",
                "position_size_fraction": "1.0",
                "execution_timing": "next_open",
            },
            files={"file": ("BTCUSDT-4h.csv", csv_buf.getvalue().encode("utf-8"), "text/csv")},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["success"] is True, body
        assert body["metrics"]["Total Return"] > 0
        assert body["metrics"]["Buy & Hold Return"] > 0
        assert body["metrics"]["Win Rate"] == 100.0
        assert body["metrics"]["Total Trades"] == 1
        assert "benchmark_equity" in body["equity_curve"][0]

        # Verify saved config preserved short_window=7, long_window=21 (NOT overwritten to 50/200)
        detail = client.get(f"/api/executions/{body['backtest_id']}").json()
        assert detail["run_config"]["short_window"] == 7
        assert detail["run_config"]["long_window"] == 21
    finally:
        engine.dispose()
        try:
            os.unlink(db_path)
        except OSError:
            pass
