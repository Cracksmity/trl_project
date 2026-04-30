import pandas as pd
import numpy as np
import re
from pathlib import Path

class DataHandler:
    """
    Handles loading, cleaning, validating, and splitting historical market data.
    Implements the Walk-Forward split for training and testing.
    """
    def __init__(self):
        self.filepath = ""
        self.data = pd.DataFrame()
        self.train_data = pd.DataFrame()
        self.test_data = pd.DataFrame()
        
        # State & Metrics
        self.total_raw_rows = 0
        self.cleaned_rows = 0
        self.missing_values = 0
        self.train_data_size = 0
        self.test_data_size = 0
        self.is_ready = False
        self.validation_passed = False

    def load_data(self, filepath: str) -> pd.DataFrame:
        """
        Loads CSV data from the given filepath.
        """
        self.filepath = filepath
        self.is_ready = False
        self.validation_passed = False
        
        try:
            if filepath.endswith('.parquet'):
                self.data = pd.read_parquet(filepath, engine='pyarrow')
            else:
                try:
                    self.data = pd.read_csv(filepath, engine='pyarrow')
                except Exception:
                    self.data = pd.read_csv(filepath)
            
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
        self.data = data.copy()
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
        
        # Check for gaps in time-series data (warning, not fatal — real market data has natural gaps)
        if len(self.data) > 1:
            time_diffs = self.data['timestamp'].diff().dropna()
            if not (time_diffs == time_diffs.iloc[0]).all():
                import warnings
                warnings.warn(
                    "Inconsistent time-series intervals detected (natural gaps like weekends/holidays). "
                    "Proceeding with available data.",
                    UserWarning
                )
                
        self.validation_passed = True

    @staticmethod
    def _parse_timestamp_series(timestamp_series: pd.Series) -> pd.Series:
        """
        Parse timestamps robustly across epoch units (s/ms/us/ns) and textual datetimes.
        Prioritizes Binance-standard 13-digit millisecond epochs.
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

        invalid_count = int(parsed.isna().sum())
        if invalid_count > 0:
            raise ValueError(
                f"Timestamp parsing error: {invalid_count} invalid timestamp rows detected. "
                "Expected ISO datetime strings or epoch timestamps in seconds/milliseconds/microseconds/nanoseconds "
                "(Binance usually uses 13-digit milliseconds)."
            )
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
        dropped = before_len - len(self.data)
        if dropped > 0:
            print(f"[DataHandler] Dropped {dropped} rows with invalid OHLCV values.")

        initial_nans = self.data.isnull().sum().sum()
        self.missing_values = initial_nans
        
        if initial_nans > 0:
            raise ValueError(f"ValueError: Data contains {initial_nans} missing values. Please clean your dataset before backtesting.")
        
        self.cleaned_rows = len(self.data)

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
