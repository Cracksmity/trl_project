import os
import re
import tempfile
import time
from pathlib import Path
from io import StringIO
from typing import Dict, Any, List, Optional, Tuple

import pandas as pd
import requests

from core.data_handler import DataHandler


BINANCE_RAW_COLUMNS = [
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_asset_volume",
    "number_of_trades",
    "taker_buy_base_asset_volume",
    "taker_buy_quote_asset_volume",
    "ignore",
]


def merge_binance_csv_paths(paths: List[str]) -> pd.DataFrame:
    """
    Read headerless Binance CSV exports, assign standard columns, concat, and sort by open_time.
    """
    if not paths:
        raise ValueError("At least one CSV path is required for merge.")
    frames = []
    for path in paths:
        df = pd.read_csv(path, header=None, names=BINANCE_RAW_COLUMNS)
        frames.append(df)
    merged = pd.concat(frames, ignore_index=True)
    open_time = pd.to_datetime(merged["open_time"], unit="ms", errors="coerce")
    if open_time.isna().any():
        open_time = pd.to_datetime(merged["open_time"], errors="coerce")
    merged["open_time"] = open_time
    merged = merged.dropna(subset=["open_time"]).sort_values("open_time").reset_index(drop=True)
    if merged.empty:
        raise ValueError("No valid rows after merging Binance CSV files.")
    return merged


def _write_parquet_atomic(df: pd.DataFrame, final_path: str, compression: Optional[str] = "snappy") -> None:
    """Write parquet via temp file + os.replace (UC4 atomic partition writes)."""
    final_dir = os.path.dirname(final_path) or "."
    os.makedirs(final_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(suffix=".parquet.tmp", dir=final_dir)
    os.close(fd)
    try:
        kwargs = {"engine": "pyarrow"}
        if compression is not None:
            kwargs["compression"] = compression
        df.to_parquet(tmp_path, **kwargs)
        os.replace(tmp_path, final_path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass
        raise


class BaseExtractor:
    def extract(self, source_uri: str) -> pd.DataFrame:
        raise NotImplementedError("Subclasses must implement extract()")


class LocalCSVExtractor(BaseExtractor):
    def extract(self, source_uri: str) -> pd.DataFrame:
        print(f"Extracting LOCAL_CSV from {source_uri}")
        try:
            df = pd.read_csv(source_uri, engine="pyarrow")
        except Exception:
            df = pd.read_csv(source_uri)
        df.columns = [str(c).replace("\ufeff", "").strip() for c in df.columns]
        return df


class HTTPExtractor(BaseExtractor):
    def extract(self, source_uri: str) -> pd.DataFrame:
        print(f"Extracting HTTP_URL from {source_uri}")
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                response = requests.get(source_uri, timeout=45)
                response.raise_for_status()
                csv_data = StringIO(response.text)
                df = pd.read_csv(csv_data)
                df.columns = [str(c).replace("\ufeff", "").strip() for c in df.columns]
                return df
            except Exception as e:
                last_err = e
                if attempt < 2:
                    time.sleep(1.5**attempt)
        raise ValueError(f"Failed to extract from HTTP_URL after retries: {last_err}")


class IngestionPipeline:
    """
    Decoupled ETL Pipeline for Financial Market Data.
    Extracts from source via Strategy, validates/transforms schema, and loads to partitions/cache.

    Sanitization (via DataHandler): invalid OHLCV rows removed, optional removal of rows whose
    close jumps implausibly vs the previous close (default 100% threshold for major pairs).
    """

    def __init__(
        self,
        data_dir: str = "data/db",
        max_close_jump_pct: Optional[float] = 1.0,
        fail_on_irregular_intervals: bool = False,
    ):
        """
        max_close_jump_pct: fraction vs previous close above which a row is dropped (1.0 = 100%).
        None or <= 0 disables that filter (e.g. for extremely volatile micro-caps).
        """
        self.data_dir = data_dir
        self.partitions_dir = os.path.join(self.data_dir, "partitions")
        self.cache_dir = os.path.join(self.data_dir, "cache")
        if max_close_jump_pct is not None and max_close_jump_pct <= 0:
            max_close_jump_pct = None
        self.max_close_jump_pct = max_close_jump_pct
        self.fail_on_irregular_intervals = fail_on_irregular_intervals

        os.makedirs(self.partitions_dir, exist_ok=True)
        os.makedirs(self.cache_dir, exist_ok=True)

        self.extractors = {"LOCAL_CSV": LocalCSVExtractor(), "HTTP_URL": HTTPExtractor()}

    def extract(self, source_type: str, source_uri: str) -> pd.DataFrame:
        extractor = self.extractors.get(source_type)
        if not extractor:
            raise ValueError(f"Unsupported source_type: {source_type}")
        return extractor.extract(source_uri)

    @staticmethod
    def _infer_ticker_from_path(source_uri: str) -> str:
        """
        Extract ticker from file name prefix before first hyphen.
        Example: BTCUSDT-4h-2026-03.csv -> BTCUSDT
        """
        name = Path(source_uri).name
        stem = Path(name).stem
        match = re.match(r"^([A-Za-z0-9_]+?)(?:-|$)", stem)
        if not match:
            return "UNKNOWN"
        return match.group(1).upper()

    def validate_and_transform(self, df: pd.DataFrame, ticker: str) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """
        Transform step (FR-4.2).
        Uses the same schema + timestamp + OHLCV rules as DataHandler so ingestion
        accepts Binance, Kaggle-style CSVs, BOM headers, and drops bad tail rows.
        Returns the cleaned frame plus a small sanitization report for API/UI.
        """
        df = df.copy().reset_index(drop=True)
        df.columns = [str(c).replace("\ufeff", "").strip() for c in df.columns]

        dh = DataHandler(
            max_close_jump_pct=self.max_close_jump_pct,
            fail_on_irregular_intervals=self.fail_on_irregular_intervals,
        )
        clean = dh.load_dataframe(df, source_name="ingestion.csv", ticker=ticker)

        rows_before_dedup = len(clean)
        clean = clean.drop_duplicates(subset=["timestamp"]).reset_index(drop=True)
        duplicate_rows_dropped = rows_before_dedup - len(clean)
        if clean.empty:
            raise ValueError("Integrity Error: No rows left after deduplication.")

        sanitization: Dict[str, Any] = {
            "invalid_ohlc_rows_dropped": dh.last_invalid_ohlc_dropped,
            "close_jump_outliers_dropped": dh.last_close_jump_outliers_dropped,
            "max_close_jump_pct": self.max_close_jump_pct,
            "duplicate_timestamp_rows_dropped": duplicate_rows_dropped,
        }
        return clean, sanitization

    def generate_partitions(self, df: pd.DataFrame):
        """
        Load step 1: Generate physical hierarchical partitions (FR-4.3).
        Groups by ticker and year, saves to data/partitions/TICKER/YEAR.parquet
        """
        df["year"] = df["timestamp"].dt.year

        for (ticker_sym, year), group in df.groupby(["ticker", "year"]):
            ticker_dir = os.path.join(self.partitions_dir, str(ticker_sym))
            os.makedirs(ticker_dir, exist_ok=True)

            file_name = f"{year}.parquet"
            file_path = os.path.join(ticker_dir, file_name)

            group_clean = group.drop(columns=["year"])
            _write_parquet_atomic(group_clean, file_path, compression="snappy")

        df.drop(columns=["year"], inplace=True)

    def generate_optimized_cache(self, df: pd.DataFrame, ticker: str = "UNKNOWN"):
        """
        Load step 2: Optimized cache (FR-4.4).
        Creates a single, high-performance file for immediate engine ingestion.
        """
        cache_file = os.path.join(self.cache_dir, f"{ticker}_latest.parquet")
        _write_parquet_atomic(df, cache_file, compression=None)

    def run_pipeline(
        self,
        source_type: str,
        source_uri: str,
        ticker: str = "UNKNOWN",
        use_cache: bool = True,
        raw_df: Optional[pd.DataFrame] = None,
        files_merged: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Orchestrates the ETL.
        When raw_df is provided, extraction is skipped (e.g. merged Binance uploads).
        """
        if not ticker or ticker.upper() == "UNKNOWN":
            ticker = self._infer_ticker_from_path(source_uri)

        # 1. Extract (or use pre-merged frame)
        if raw_df is not None:
            raw_df = raw_df.copy()
        else:
            raw_df = self.extract(source_type, source_uri)
        initial_rows = len(raw_df)

        # 2. Transform/Validate
        clean_df, sanitization = self.validate_and_transform(raw_df, ticker)
        clean_rows = len(clean_df)

        # 3. Load
        self.generate_partitions(clean_df)

        if use_cache:
            self.generate_optimized_cache(clean_df, ticker)

        result: Dict[str, Any] = {
            "status": "SUCCESS",
            "initial_rows": initial_rows,
            "cleaned_rows": clean_rows,
            "ticker": ticker,
            "cache_generated": use_cache,
            "sanitization": sanitization,
        }
        if files_merged is not None:
            result["files_merged"] = files_merged
        return result
