import pandas as pd
import numpy as np
import re
from pathlib import Path
from typing import Optional

class DataHandler:
    """
    Handles loading, cleaning, validating, and splitting historical market data.
    Implements the Walk-Forward split for training and testing.
    """
    def __init__(
        self,
        max_close_jump_pct: Optional[float] = 1.0,
        fail_on_irregular_intervals: bool = False,
    ):
        """
        max_close_jump_pct: if set (e.g. 1.0), drop rows whose close moves more than
        that fraction vs the previous close (1.0 = 100%). None disables this filter.
        fail_on_irregular_intervals: if True, non-constant bar spacing raises (UC1 strict validation).
        """
        self.filepath = ""
        self.data = pd.DataFrame()
        self.train_data = pd.DataFrame()
        self.test_data = pd.DataFrame()
        self.max_close_jump_pct = max_close_jump_pct
        self.fail_on_irregular_intervals = fail_on_irregular_intervals

        # State & Metrics
        self.total_raw_rows = 0
        self.cleaned_rows = 0
        self.missing_values = 0
        self.train_data_size = 0
        self.test_data_size = 0
        self.is_ready = False
        self.validation_passed = False
        self.last_invalid_ohlc_dropped = 0
        self.last_close_jump_outliers_dropped = 0

    def load_data(self, filepath: str) -> pd.DataFrame:
        """
        Loads CSV data from the given filepath.
        """
        self.filepath = filepath
        self.is_ready = False
        self.validation_passed = False
        self.last_invalid_ohlc_dropped = 0
        self.last_close_jump_outliers_dropped = 0

        try:
            if filepath.endswith('.parquet'):
                self.data = pd.read_parquet(filepath, engine='pyarrow')
            else:
                try:
                    self.data = pd.read_csv(filepath, engine='pyarrow')
                except Exception:
                    self.data = pd.read_csv(filepath)

            # Normalize index to avoid ambiguity when timestamp exists as both index and column.
            self.data = self.data.reset_index(drop=True)
            
            self.data = self._normalize_market_schema(self.data, filepath=filepath)
            self.total_raw_rows = len(self.data)

            if 'ticker' not in self.data.columns:
                self.data['ticker'] = self._infer_ticker_from_path(filepath)

            # Basic validation
            self._validate_timestamps()
            self._clean_data()
            self.data = self.data.set_index('timestamp', drop=False)
            
            self.is_ready = True
            return self.data
            
        except Exception as e:
            self.is_ready = False
            self.validation_passed = False
            # Pass exception to be caught in UI/Engine to change status to "ERROR_STATE" or "OFFLINE"
            raise ValueError(f"Data loading error: {str(e)}")

    def load_dataframe(self, data: pd.DataFrame, source_name: str = "uploaded.csv", ticker: str = "UNKNOWN") -> pd.DataFrame:
        """
        Loads data from an in-memory DataFrame (e.g. UploadFile stream).
        """
        self.filepath = source_name
        self.is_ready = False
        self.validation_passed = False
        self.last_invalid_ohlc_dropped = 0
        self.last_close_jump_outliers_dropped = 0
        self.data = data.copy().reset_index(drop=True)
        try:
            self.data = self._normalize_market_schema(self.data, filepath=source_name)
            if ticker and ticker.upper() != "UNKNOWN":
                self.data['ticker'] = ticker.upper()
            elif 'ticker' not in self.data.columns:
                self.data['ticker'] = self._infer_ticker_from_path(source_name)

            self.total_raw_rows = len(self.data)
            self._validate_timestamps()
            self._clean_data()
            self.data = self.data.set_index('timestamp', drop=False)
            self.is_ready = True
            return self.data
        except Exception as e:
            self.is_ready = False
            self.validation_passed = False
            raise ValueError(f"Data loading error: {str(e)}")

    @staticmethod
    def _normalize_market_schema(df: pd.DataFrame, filepath: str = "") -> pd.DataFrame:
        """
        Normalize common market-data headers (including Kaggle style) to engine schema.
        """
        # Normalize raw headers first (strip whitespace + BOM artifacts).
        df = df.copy()
        df.columns = [str(c).replace("\ufeff", "").strip() for c in df.columns]

        if len(df.columns) == 12 and 'timestamp' not in df.columns:
            # Headerless Binance-style fallback
            df.columns = [
                'timestamp', 'open', 'high', 'low', 'close', 'volume',
                'close_time', 'qav', 'num_trades', 'tbbav', 'tbqav', 'ignore'
            ]
            return df

        col_map = {
            'Open time': 'timestamp',
            'Date': 'timestamp',
            'Datetime': 'timestamp',
            'Open': 'open',
            'High': 'high',
            'Low': 'low',
            'Close': 'close',
            'Volume': 'volume',
        }
        df = df.rename(columns=col_map)
        normalized = {c: c.strip().lower().replace(" ", "_") for c in df.columns}
        df = df.rename(columns=normalized)
        # Second-pass aliases after canonical normalization.
        df = df.rename(
            columns={
                "open_time": "timestamp",
                "date": "timestamp",
                "datetime": "timestamp",
            }
        )
        # If normalization produced duplicate column names (e.g., both datetime and timestamp),
        # keep the first occurrence to guarantee Series access like df['timestamp'].
        if df.columns.duplicated().any():
            df = df.loc[:, ~df.columns.duplicated()].copy()

        required_columns = ['timestamp', 'open', 'high', 'low', 'close', 'volume']
        missing_cols = [col for col in required_columns if col not in df.columns]
        if missing_cols:
            raise ValueError(
                f"Missing required columns: {missing_cols}. Ensure your CSV has headers or matches Binance/Kaggle OHLCV format."
            )
        return df

    def _validate_timestamps(self):
        """
        Checks if the timestamp column exists and is strictly monotonic.
        """
        # Drop blank/null timestamp rows first (common in large exported CSV tails).
        ts_raw = self.data['timestamp']
        if ts_raw.dtype == object:
            ts_raw = ts_raw.astype(str).str.strip().replace("", np.nan)
            self.data['timestamp'] = ts_raw

        missing_before_parse = int(self.data['timestamp'].isnull().sum())
        if missing_before_parse > 0:
            self.data = self.data[self.data['timestamp'].notna()].copy()
            self.missing_values += missing_before_parse
            print(f"[DataHandler] Dropped {missing_before_parse} rows with missing timestamp.")
            if self.data.empty:
                raise ValueError("ValueError: Missing timestamps detected.")

        parsed_timestamps = self._parse_timestamp_series(self.data['timestamp'])
        invalid_after_parse = int(parsed_timestamps.isna().sum())
        if invalid_after_parse > 0:
            valid_mask = parsed_timestamps.notna()
            self.data = self.data[valid_mask].copy()
            parsed_timestamps = parsed_timestamps[valid_mask]
            self.missing_values += invalid_after_parse
            print(f"[DataHandler] Dropped {invalid_after_parse} rows with invalid parsed timestamp.")
            if self.data.empty:
                raise ValueError("ValueError: Missing timestamps detected.")
        self.data['timestamp'] = parsed_timestamps
        
        # Sort values just in case
        self.data = self.data.sort_values(by='timestamp').reset_index(drop=True)
        
        # Check for gaps in time-series data (warning by default; optional strict halt for SRS UC1)
        if len(self.data) > 1:
            time_diffs = self.data["timestamp"].diff().dropna()
            if not (time_diffs == time_diffs.iloc[0]).all():
                msg = (
                    "Inconsistent time-series intervals detected (gaps or mixed bar sizes). "
                    "Enable lenient mode (fail_on_irregular_intervals=false) to proceed with a warning."
                )
                if self.fail_on_irregular_intervals:
                    raise ValueError(msg)
                import warnings

                warnings.warn(msg + " Proceeding with available data.", UserWarning)

        self.validation_passed = True

    @staticmethod
    def _parse_timestamp_series(timestamp_series: pd.Series) -> pd.Series:
        """
        Parse timestamps robustly across epoch units (s/ms/us/ns) and textual datetimes.
        Prioritizes Binance-standard 13-digit millisecond epochs.

        May return NaT for rows that cannot be parsed; callers (_validate_timestamps) drop those
        rows instead of failing the whole pipeline (e.g. corrupt last line in large CSV exports).
        """
        ts_numeric = pd.to_numeric(timestamp_series, errors='coerce')
        numeric_mask = ts_numeric.notna()

        if numeric_mask.any():
            valid_numeric = ts_numeric[numeric_mask].astype('int64')
            median_abs = float(valid_numeric.abs().median())
            if median_abs >= 1e18:
                unit = 'ns'
            elif median_abs >= 1e15:
                unit = 'us'
            elif median_abs >= 1e12:
                unit = 'ms'
            else:
                unit = 's'

            parsed = pd.to_datetime(ts_numeric, unit=unit, errors='coerce', utc=True)
            if (~numeric_mask).any():
                parsed_text = pd.to_datetime(
                    timestamp_series[~numeric_mask], errors='coerce', utc=True
                )
                parsed.loc[~numeric_mask] = parsed_text
        else:
            parsed = pd.to_datetime(timestamp_series, errors='coerce', utc=True)

        return parsed

    @staticmethod
    def _infer_ticker_from_path(filepath: str) -> str:
        """
        Extract ticker from filename prefix before first hyphen.
        Example: BTCUSDT-4h-2026-03.csv -> BTCUSDT
        """
        stem = Path(filepath).stem
        match = re.match(r"^([A-Za-z0-9_]+?)(?:-|$)", stem)
        if not match:
            return "UNKNOWN"
        return match.group(1).upper()

    def _clean_data(self):
        """
        Normalizes OHLCV to numeric and validates nulls.
        """
        numeric_cols = ['open', 'high', 'low', 'close', 'volume']
        for col in numeric_cols:
            self.data[col] = pd.to_numeric(self.data[col], errors='coerce')

        before_len = len(self.data)
        self.data = self.data.dropna(subset=numeric_cols).reset_index(drop=True)
        # Drop rows with non-positive prices or inverted high/low candles
        valid_ohlc = (
            (self.data["open"] > 0)
            & (self.data["high"] > 0)
            & (self.data["low"] > 0)
            & (self.data["close"] > 0)
            & (self.data["high"] >= self.data["low"])
            & (self.data["volume"] >= 0)
        )
        self.data = self.data.loc[valid_ohlc].reset_index(drop=True)
        dropped = before_len - len(self.data)
        self.last_invalid_ohlc_dropped = dropped
        if dropped > 0:
            print(f"[DataHandler] Dropped {dropped} rows with invalid OHLCV values.")

        # Single-bar spikes vs previous close (corrupt merges / misaligned rows) blow up
        # MA-based signals and mark-to-market PnL, especially for shorts.
        if self.max_close_jump_pct is not None and self.max_close_jump_pct > 0:
            self._drop_implausible_close_jumps(max_move_pct=self.max_close_jump_pct)
        else:
            self.last_close_jump_outliers_dropped = 0

        initial_nans = int(self.data[numeric_cols].isnull().sum().sum())
        self.missing_values = initial_nans

        if initial_nans > 0:
            raise ValueError(f"ValueError: Data contains {initial_nans} missing values. Please clean your dataset before backtesting.")

        if self.data.empty:
            raise ValueError("ValueError: No valid OHLCV rows remained after data cleaning.")

        self.cleaned_rows = len(self.data)

    def _drop_implausible_close_jumps(self, max_move_pct: float = 1.0) -> None:
        """
        Remove rows where close moves more than ``max_move_pct`` (e.g. 1.0 = 100%)
        vs the previous bar's close. 4h BTC almost never has >100% bar-to-bar moves;
        such rows are usually bad data and destabilize backtests.
        """
        if len(self.data) < 2:
            self.last_close_jump_outliers_dropped = 0
            return
        c = self.data["close"].astype(float)
        prev = c.shift(1)
        with np.errstate(divide="ignore", invalid="ignore"):
            rel = (c - prev).abs() / prev.abs()
        bad = prev.notna() & (prev != 0) & (rel > max_move_pct)
        n = int(bad.sum())
        self.last_close_jump_outliers_dropped = n
        if n:
            print(
                f"[DataHandler] Dropped {n} row(s) with implausible close jump "
                f"(>{max_move_pct:.0%} vs previous close)."
            )
            self.data = self.data.loc[~bad].reset_index(drop=True)

    def walk_forward_split(self, train_ratio: float = 0.75):
        """
        Splits the data chronologically into Train and Test sets.
        """
        if not self.is_ready or self.data.empty:
            raise ValueError("Data not loaded or not validated yet.")
            
        if not (0 < train_ratio < 1):
            raise ValueError("Train ratio must be between 0 and 1.")

        split_index = int(self.cleaned_rows * train_ratio)
        
        self.train_data = self.data.iloc[:split_index].copy()
        self.test_data = self.data.iloc[split_index:].copy()
        
        self.train_data_size = len(self.train_data)
        self.test_data_size = len(self.test_data)
        
        return self.train_data, self.test_data
