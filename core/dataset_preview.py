"""
Dataset date bounds and downsampled close preview using the same DataHandler path as backtests.
Preview points are for visualization only (uniform index sampling over cleaned rows).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from core.data_handler import DataHandler


def normalize_raw_csv_before_datahandler(raw_df: pd.DataFrame) -> pd.DataFrame:
    """
    Match api/main.py backtest upload path: strip headers and Kaggle/Binance Open time handling.
    """
    raw_df = raw_df.copy()
    raw_df.columns = [str(c).replace("\ufeff", "").strip() for c in raw_df.columns]
    if "Open time" in raw_df.columns or "open_time" in raw_df.columns:
        src_col = "Open time" if "Open time" in raw_df.columns else "open_time"
        dt_series = pd.to_datetime(raw_df[src_col], errors="coerce", utc=True).dt.floor("s")
        raw_df["datetime"] = dt_series
        raw_df = raw_df.drop(columns=[src_col])
        raw_df = raw_df.set_index("datetime", drop=False)
        if "timestamp" not in raw_df.columns:
            raw_df["timestamp"] = raw_df["datetime"]
    return raw_df


def _utc_calendar_date(ts: pd.Timestamp) -> str:
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    else:
        t = t.tz_convert("UTC")
    return t.strftime("%Y-%m-%d")


def _preview_points_from_cleaned(
    df: pd.DataFrame, max_preview_points: int
) -> List[Dict[str, Any]]:
    """df must have timestamp and close columns (cleaned)."""
    sub = df[["timestamp", "close"]].copy()
    n = len(sub)
    if n > max_preview_points:
        idx = sorted({int(i) for i in np.linspace(0, n - 1, max_preview_points, dtype=int)})
        sub = sub.iloc[idx]
    out: List[Dict[str, Any]] = []
    for t, c in zip(sub["timestamp"].to_numpy(), sub["close"].to_numpy()):
        try:
            cf = float(c)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(cf):
            continue
        pt = pd.Timestamp(t)
        if pd.isna(pt):
            continue
        out.append({"timestamp": pt.isoformat(), "close": cf})
    return out


def build_dataset_preview_payload(
    *,
    filepath: Optional[str] = None,
    raw_csv_df: Optional[pd.DataFrame] = None,
    source_name: str = "dataset",
    ticker: str = "",
    max_preview_points: int = 2000,
) -> Dict[str, Any]:
    """
    Load via DataHandler (same defaults as default backtest) and return bounds + preview series.

    Exactly one of filepath or raw_csv_df must be provided.
    """
    if (filepath is None) == (raw_csv_df is None):
        raise ValueError("Provide either filepath or raw_csv_df, not both or neither.")

    dh = DataHandler(max_close_jump_pct=1.0, fail_on_irregular_intervals=False)
    source_label = source_name

    if raw_csv_df is not None:
        raw_df = normalize_raw_csv_before_datahandler(raw_csv_df)
        ticker_stripped = (ticker or "").strip()
        label_ticker = ticker_stripped.upper() if ticker_stripped else DataHandler._infer_ticker_from_path(
            source_name
        )
        dh.load_dataframe(raw_df, source_name=source_name, ticker=label_ticker)
    else:
        assert filepath is not None
        source_label = filepath
        dh.load_data(filepath)

    if dh.data is None or len(dh.data) == 0:
        raise ValueError("Dataset is empty after loading and validation.")

    work = dh.data.reset_index(drop=True)
    ts_col = work["timestamp"]
    min_date = _utc_calendar_date(pd.Timestamp(ts_col.min()))
    max_date = _utc_calendar_date(pd.Timestamp(ts_col.max()))
    preview = _preview_points_from_cleaned(work, max_preview_points=max_preview_points)

    return {
        "success": True,
        "min_date": min_date,
        "max_date": max_date,
        "preview": preview,
        "row_count": int(len(work)),
        "source_label": source_label,
    }
