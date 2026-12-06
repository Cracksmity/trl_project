import ipaddress
import os
import re
import socket
import tempfile
import time
from pathlib import Path
from io import StringIO
from typing import Dict, Any, List, Optional, Tuple
from urllib.parse import urlparse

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

_KNOWN_HEADER_TOKENS = {
    "timestamp",
    "open_time",
    "open time",
    "date",
    "datetime",
    "time",
    "open",
    "high",
    "low",
    "close",
    "volume",
}


def _csv_has_header(path: str) -> bool:
    """Detect whether a CSV starts with a column header row vs headerless Binance OHLCV."""
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        first_line = ""
        for line in f:
            if line.strip():
                first_line = line.strip()
                break
    if not first_line:
        return False
    cells = [c.strip().strip('"').strip("'").lower() for c in first_line.split(",")]
    if any(c in _KNOWN_HEADER_TOKENS for c in cells):
        return True
    # If the first cell parses as a pure number (epoch timestamp), it is headerless.
    try:
        float(cells[0])
        return False
    except ValueError:
        # Could still be an ISO datetime row without header; check if cells 1..4 are numeric
        if len(cells) >= 5:
            try:
                for c in cells[1:5]:
                    float(c)
                return False
            except ValueError:
                return True
        return True


def _validate_http_url(url: str) -> str:
    """Prevent SSRF by only allowing public http(s) endpoints."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Only http:// and https:// URLs are allowed.")
    host = parsed.hostname
    if not host:
        raise ValueError("Invalid URL: missing hostname.")
    if host.lower() in ("localhost", "localhost.localdomain"):
        raise ValueError("Access to localhost URLs is not allowed.")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as e:
        raise ValueError(f"Could not resolve hostname '{host}': {e}") from e
    for info in infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValueError(f"Blocked URL resolving to non-public IP address ({ip_str}).")
    return url.strip()


def merge_binance_csv_paths(paths: List[str]) -> pd.DataFrame:
    """
    Read one or more CSV exports (headerless 12-column Binance exports in ms/us/s OR
    standard headered OHLCV CSVs), normalize schema, parse timestamps safely across
    epoch units (s/ms/us/ns) and ISO dates, concat, and sort chronologically.
    """
    if not paths:
        raise ValueError("At least one CSV path is required for merge.")
    frames = []
    for path in paths:
        if _csv_has_header(path):
            df = pd.read_csv(path)
        else:
            df = pd.read_csv(path, header=None)
            if len(df.columns) == 12:
                df.columns = BINANCE_RAW_COLUMNS
            elif len(df.columns) >= 6:
                base_cols = ["timestamp", "open", "high", "low", "close", "volume"]
                extra = [f"col_{i}" for i in range(6, len(df.columns))]
                df.columns = base_cols + extra
        df = DataHandler._normalize_market_schema(df, filepath=path)
        df["timestamp"] = DataHandler._parse_timestamp_series(df["timestamp"])
        frames.append(df)
    merged = pd.concat(frames, ignore_index=True)
    merged = merged.dropna(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
    if merged.empty:
        raise ValueError("No valid rows after merging CSV files.")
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


MAX_HTTP_DOWNLOAD_BYTES = 20 * 1024 * 1024


class HTTPExtractor(BaseExtractor):
    def extract(self, source_uri: str) -> pd.DataFrame:
        safe_url = _validate_http_url(source_uri)
        print(f"Extracting HTTP_URL from {safe_url}")
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                with requests.get(safe_url, timeout=45, allow_redirects=False, stream=True) as response:
                    if 300 <= response.status_code < 400 and response.headers.get("Location"):
                        redirect_url = _validate_http_url(response.headers["Location"])
                        with requests.get(redirect_url, timeout=45, allow_redirects=False, stream=True) as redir_resp:
                            return self._read_bounded_csv(redir_resp)
                    return self._read_bounded_csv(response)
            except ValueError:
                raise
            except Exception as e:
                last_err = e
                if attempt < 2:
                    time.sleep(1.5**attempt)
        raise ValueError(f"Failed to extract from HTTP_URL after retries: {last_err}")

    @staticmethod
    def _read_bounded_csv(response: requests.Response) -> pd.DataFrame:
        response.raise_for_status()
        chunks: List[bytes] = []
        total = 0
        for chunk in response.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_HTTP_DOWNLOAD_BYTES:
                raise ValueError(
                    f"Remote CSV exceeds maximum allowed size ({MAX_HTTP_DOWNLOAD_BYTES // (1024 * 1024)} MB)."
                )
            chunks.append(chunk)
        text_body = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")
        df = pd.read_csv(StringIO(text_body))
        df.columns = [str(c).replace("\ufeff", "").strip() for c in df.columns]
        return df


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
