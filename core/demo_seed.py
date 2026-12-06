"""
Idempotent demo workspace seeding and bounded retention for public deployments.

Populates:
1. Four optimized Parquet market caches from data/test_datasets/ (BTC, ETH, AAPL, SOL).
2. Four showcase backtests (one per built-in strategy on its matching market regime)
   when the backtests table is empty so Dashboard, Analytics, Portfolio Simulator, and
   Compare Runs are immediately rich on first visit.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from core.data_handler import DataHandler
from core.engine import BacktestEngine
from core.ingestion import IngestionPipeline
from core.lifecycle import delete_execution
from core.report_generator import ReportGenerator
from db.models import Backtest, PerformanceMetrics, Trade
from strategies.predefined_strategies import (
    CryptoTrendStrategy,
    EMACrossoverStrategy,
    MeanReversionStrategy,
    MomentumV2Strategy,
    STRATEGY_TEMPLATE_CODE,
)

logger = logging.getLogger("trl")

DEMO_DATASETS: Tuple[Tuple[str, str], ...] = (
    ("BTC", "bull_market_btc.csv"),
    ("ETH", "bear_market_eth.csv"),
    ("AAPL", "sideways_market_aapl.csv"),
    ("SOL", "volatile_crypto_sol.csv"),
)

DEMO_SHOWCASE_RUNS: Tuple[Dict[str, Any], ...] = (
    {
        "ticker": "BTC",
        "strategy_cls": CryptoTrendStrategy,
        "template_key": "CryptoTrendStrategy",
        "allow_short": False,
        "initial_capital": 10000.0,
    },
    {
        "ticker": "ETH",
        "strategy_cls": EMACrossoverStrategy,
        "template_key": "EMACrossoverStrategy",
        "allow_short": True,
        "initial_capital": 10000.0,
    },
    {
        "ticker": "AAPL",
        "strategy_cls": MeanReversionStrategy,
        "template_key": "MeanReversionStrategy",
        "allow_short": False,
        "initial_capital": 10000.0,
    },
    {
        "ticker": "SOL",
        "strategy_cls": MomentumV2Strategy,
        "template_key": "MomentumV2Strategy",
        "allow_short": True,
        "initial_capital": 10000.0,
    },
)


def _default_persist_series(
    equity_curve: list,
    trade_log: list,
    exec_id: int,
    results_dir: str,
) -> Tuple[str, str]:
    os.makedirs(results_dir, exist_ok=True)
    base = os.path.join(results_dir, f"exec_{exec_id}")
    curve_df = pd.DataFrame(equity_curve)
    trade_df = pd.DataFrame(trade_log)
    try:
        import pyarrow  # noqa: F401

        curve_path = f"{base}_curve.parquet"
        trade_path = f"{base}_trades.parquet"
        curve_df.to_parquet(curve_path, engine="pyarrow")
        trade_df.to_parquet(trade_path, engine="pyarrow")
        return curve_path, trade_path
    except ImportError:
        curve_path = f"{base}_curve.csv"
        trade_path = f"{base}_trades.csv"
        curve_df.to_csv(curve_path, index=False)
        trade_df.to_csv(trade_path, index=False)
        return curve_path, trade_path


def seed_demo_workspace(
    db_engine: Engine,
    *,
    datasets_dir: str = os.path.join("data", "test_datasets"),
    data_dir: str = os.path.join("data", "db"),
    results_dir: str = os.path.join("data", "results"),
    persist_series_fn: Optional[Callable[[list, list, int], Tuple[str, str]]] = None,
) -> Dict[str, Any]:
    """
    Idempotently seed Parquet caches and showcase backtests when missing.
    Safe to call on every startup.
    """
    summary: Dict[str, Any] = {
        "caches_seeded": [],
        "runs_seeded": [],
        "skipped_runs": False,
    }

    cache_dir = os.path.join(data_dir, "cache")
    os.makedirs(cache_dir, exist_ok=True)
    os.makedirs(results_dir, exist_ok=True)

    pipeline = IngestionPipeline(data_dir=data_dir, max_close_jump_pct=1.0)
    for ticker, filename in DEMO_DATASETS:
        cache_path = os.path.join(cache_dir, f"{ticker}_latest.parquet")
        csv_path = os.path.join(datasets_dir, filename)
        if os.path.isfile(cache_path) or not os.path.isfile(csv_path):
            continue
        try:
            pipeline.run_pipeline(
                source_type="LOCAL_CSV",
                source_uri=csv_path,
                ticker=ticker,
                use_cache=True,
            )
            summary["caches_seeded"].append(f"{ticker}_latest.parquet")
        except Exception as exc:
            logger.warning("Demo seed failed for dataset %s: %s", filename, exc)

    with Session(db_engine) as session:
        existing_runs = session.query(Backtest.id).count()
        if existing_runs > 0:
            summary["skipped_runs"] = True
            return summary

    for spec in DEMO_SHOWCASE_RUNS:
        ticker = spec["ticker"]
        cache_path = os.path.join(cache_dir, f"{ticker}_latest.parquet")
        if not os.path.isfile(cache_path):
            continue
        try:
            dh = DataHandler(max_close_jump_pct=1.0)
            dh.load_data(cache_path)

            strategy_cls = spec["strategy_cls"]
            strategy = strategy_cls()
            initial_capital = float(spec["initial_capital"])
            allow_short = bool(spec["allow_short"])

            engine = BacktestEngine(
                data_handler=dh,
                initial_capital=initial_capital,
                fee_rate=0.001,
                commission_rate=0.001,
                slippage_pct=0.0005,
                allow_short=allow_short,
                execution_timing="next_open",
            )
            engine.set_strategy(strategy)
            final_balance = engine.run_simulation(dh.data.copy())

            rg = ReportGenerator(
                engine.equity_curve,
                initial_capital=initial_capital,
                trade_log=engine.trade_log,
            )
            metrics = rg.calculate_metrics()

            template_key = spec["template_key"]
            run_config = {
                "config_version": 2,
                "seeded_demo": True,
                "strategy_class": strategy_cls.__name__,
                "strategy_code": STRATEGY_TEMPLATE_CODE.get(template_key, ""),
                "mode": "SIMPLE",
                "initial_capital": initial_capital,
                "commission_rate": 0.001,
                "slippage_pct": 0.0005,
                "allow_short": allow_short,
                "execution_timing": "next_open",
                "ticker": ticker,
                "cache_file": f"{ticker}_latest.parquet",
                "data_path": cache_path.replace("\\", "/"),
                "periods_per_year": float(rg.periods_per_year)
                if getattr(rg, "periods_per_year", None)
                else None,
            }

            with Session(db_engine) as session:
                bt = Backtest(
                    run_date=datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None),
                    strategy_name=strategy_cls.__name__,
                    ticker=ticker,
                    initial_capital=initial_capital,
                    final_balance=final_balance,
                    run_config_json=json.dumps(run_config, default=str),
                )
                session.add(bt)
                session.flush()

                if persist_series_fn is not None:
                    curve_path, trade_path = persist_series_fn(
                        engine.equity_curve, engine.trade_log, bt.id
                    )
                else:
                    curve_path, trade_path = _default_persist_series(
                        engine.equity_curve, engine.trade_log, bt.id, results_dir
                    )

                pm = PerformanceMetrics(
                    backtest_id=bt.id,
                    sharpe_ratio=metrics.get("Sharpe Ratio", 0),
                    max_drawdown=metrics.get("Max Drawdown", 0),
                    total_return=metrics.get("Total Return", 0),
                    annualized_return=metrics.get("Annualized Return", 0),
                    win_rate=metrics.get("Win Rate", 0),
                    equity_curve_path=curve_path,
                    trade_log_path=trade_path,
                )
                session.add(pm)

                for t in engine.trade_log:
                    session.add(
                        Trade(
                            backtest_id=bt.id,
                            trade_type=t["action"],
                            exit_time=pd.Timestamp(t["timestamp"]).to_pydatetime(),
                            exit_price=t["price"],
                            pnl=t["pnl"],
                        )
                    )
                session.commit()
                summary["runs_seeded"].append({"id": bt.id, "strategy": strategy_cls.__name__, "ticker": ticker})
        except Exception as exc:
            logger.warning("Demo showcase run failed for %s/%s: %s", spec["template_key"], ticker, exc)

    if summary["caches_seeded"] or summary["runs_seeded"]:
        logger.info(
            "Demo workspace seeded: caches=%s runs=%s",
            summary["caches_seeded"],
            [r["strategy"] for r in summary["runs_seeded"]],
        )
    return summary


def _is_seeded_backtest(bt: Backtest) -> bool:
    if not bt.run_config_json:
        return False
    try:
        cfg = json.loads(bt.run_config_json)
        return bool(cfg.get("seeded_demo"))
    except (json.JSONDecodeError, TypeError, AttributeError):
        return False


def prune_excess_demo_executions(session: Session, max_runs: int) -> List[int]:
    """
    Keep total saved executions <= max_runs in public demo mode by deleting the
    oldest non-seeded executions first so disk and SQLite stay bounded.
    """
    if max_runs <= 0:
        return []
    all_runs = session.query(Backtest).order_by(Backtest.id.asc()).all()
    excess = len(all_runs) - max_runs
    if excess <= 0:
        return []

    non_seeded = [bt for bt in all_runs if not _is_seeded_backtest(bt)]
    seeded = [bt for bt in all_runs if _is_seeded_backtest(bt)]
    candidates = (non_seeded + seeded)[:excess]

    pruned_ids: List[int] = []
    for bt in candidates:
        res = delete_execution(session, bt.id)
        if res.success and res.deleted_id is not None:
            pruned_ids.append(res.deleted_id)
    return pruned_ids
