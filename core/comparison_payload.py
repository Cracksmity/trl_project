"""
UC5 comparison payload (metrics, deltas, curves). Used by API routes and tests without importing FastAPI app.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import pandas as pd
from sqlalchemy.orm import Session

from db.models import Backtest, PerformanceMetrics


def _delta_pct(current: Optional[float], base: Optional[float], eps: float = 1e-9) -> Optional[float]:
    if base is None or current is None:
        return None
    denom = max(abs(float(base)), eps)
    return round((float(current) - float(base)) / denom * 100.0, 4)


def _load_exec_series(path: str) -> pd.DataFrame:
    if not path or not os.path.exists(path):
        return pd.DataFrame()
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        return pd.read_csv(path)
    return pd.read_parquet(path)


def build_comparison_payload(session: Session, execution_ids: List[int]) -> Dict[str, Any]:
    unique_ids = sorted({int(i) for i in execution_ids})
    if len(unique_ids) < 2:
        raise ValueError("At least two distinct execution IDs are required.")
    executions = (
        session.query(Backtest, PerformanceMetrics)
        .join(PerformanceMetrics, Backtest.id == PerformanceMetrics.backtest_id)
        .filter(Backtest.id.in_(unique_ids))
        .order_by(Backtest.id.asc())
        .all()
    )
    if len(executions) < 2:
        raise ValueError("Not all requested executions were found.")
    base_bt, base_pm = executions[0]
    comparison_results: List[Dict[str, Any]] = []
    curves: List[Dict[str, Any]] = []
    for bt, pm in executions:
        deltas = {
            "total_return": round(pm.total_return - base_pm.total_return, 2),
            "sharpe_ratio": round(pm.sharpe_ratio - base_pm.sharpe_ratio, 2),
            "max_drawdown": round(pm.max_drawdown - base_pm.max_drawdown, 2),
            "win_rate": round(pm.win_rate - base_pm.win_rate, 2),
        }
        deltas_pct = {
            "total_return": _delta_pct(pm.total_return, base_pm.total_return),
            "sharpe_ratio": _delta_pct(pm.sharpe_ratio, base_pm.sharpe_ratio),
            "max_drawdown": _delta_pct(pm.max_drawdown, base_pm.max_drawdown),
            "win_rate": _delta_pct(pm.win_rate, base_pm.win_rate),
        }
        comparison_results.append(
            {
                "id": bt.id,
                "run_date": bt.run_date.isoformat() if bt.run_date else "",
                "strategy_name": bt.strategy_name,
                "metrics": {
                    "total_return": pm.total_return,
                    "sharpe_ratio": pm.sharpe_ratio,
                    "max_drawdown": pm.max_drawdown,
                    "win_rate": pm.win_rate,
                    "annualized_return": pm.annualized_return,
                },
                "deltas": deltas if bt.id != base_bt.id else None,
                "deltas_pct": deltas_pct if bt.id != base_bt.id else None,
            }
        )
        if pm.equity_curve_path and os.path.exists(pm.equity_curve_path):
            curve_df = _load_exec_series(pm.equity_curve_path)
            curves.append({"id": bt.id, "curve": curve_df.to_dict(orient="records")})
    return {"executions": comparison_results, "curves": curves}
