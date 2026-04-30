import os
import re
from pathlib import Path
import pandas as pd
import requests
from io import StringIO
from typing import Dict, Any, Optional

class BaseExtractor:
    def extract(self, source_uri: str) -> pd.DataFrame:
        raise NotImplementedError("Subclasses must implement extract()")

class LocalCSVExtractor(BaseExtractor):
    def extract(self, source_uri: str) -> pd.DataFrame:
        print(f"Extracting LOCAL_CSV from {source_uri}")
        try:
            df = pd.read_csv(source_uri, engine='pyarrow')
        except Exception:
            df = pd.read_csv(source_uri)
        return df

class HTTPExtractor(BaseExtractor):
    def extract(self, source_uri: str) -> pd.DataFrame:
        print(f"Extracting HTTP_URL from {source_uri}")
        try:
            response = requests.get(source_uri, timeout=30)
            response.raise_for_status()
            csv_data = StringIO(response.text)
            df = pd.read_csv(csv_data)
            return df
        except Exception as e:
            raise ValueError(f"Failed to extract from HTTP_URL: {str(e)}")

class IngestionPipeline:
    """
    Decoupled ETL Pipeline for Financial Market Data.
    Extracts from source via Strategy, validates/transforms schema, and loads to partitions/cache.
    """
    def __init__(self, data_dir: str = "data/db"):
        self.data_dir = data_dir
        self.partitions_dir = os.path.join(self.data_dir, "partitions")
        self.cache_dir = os.path.join(self.data_dir, "cache")
        
        os.makedirs(self.partitions_dir, exist_ok=True)
        os.makedirs(self.cache_dir, exist_ok=True)
        
        self.extractors = {
            "LOCAL_CSV": LocalCSVExtractor(),
            "HTTP_URL": HTTPExtractor()
        }
        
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

    @staticmethod
    def _normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
        required_numeric = ['open', 'high', 'low', 'close', 'volume']
        before_len = len(df)
        for col in required_numeric:
            df[col] = pd.to_numeric(df[col], errors='coerce')
        df = df.dropna(subset=required_numeric).reset_index(drop=True)
        dropped = before_len - len(df)
        if dropped > 0:
            print(f"[Ingestion] Dropped {dropped} rows with invalid OHLCV values.")
        if df.empty:
            raise ValueError("Integrity Error: No valid OHLCV rows after numeric normalization.")
        return df

    def validate_and_transform(self, df: pd.DataFrame, ticker: str) -> pd.DataFrame:
        """
        Transform step (FR-4.2).
        Checks schema, injects ticker, drops duplicates, verifies timestamps.
        """
        required_columns = ['timestamp', 'open', 'high', 'low', 'close', 'volume']
        missing_cols = [col for col in required_columns if col not in df.columns]
        
        if missing_cols:
            if len(df.columns) == 12:
                # Binance format fallback
                df.columns = ['timestamp', 'open', 'high', 'low', 'close', 'volume', 
                              'close_time', 'qav', 'num_trades', 'tbbav', 'tbqav', 'ignore']
            else:
                raise ValueError(f"Integrity Error: Missing required columns: {missing_cols}")
                
        df = self._normalize_ohlcv(df)

        # Inject Ticker if missing
        if 'ticker' not in df.columns:
            df['ticker'] = ticker
            
        # Drop duplicates
        df = df.drop_duplicates(subset=['timestamp'])
        
        df['timestamp'] = self._parse_timestamp_series(df['timestamp'])
            
        df = df.sort_values(by='timestamp').reset_index(drop=True)
        df = df.set_index('timestamp', drop=False)
        
        # Check gaps
        if len(df) > 1:
            time_diffs = df['timestamp'].diff().dropna()
            if not (time_diffs == time_diffs.iloc[0]).all():
                raise ValueError("Integrity Error: Inconsistent time-series intervals (gaps detected).")
                
        return df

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
                f"Integrity Error: {invalid_count} invalid timestamp rows detected. "
                "Expected ISO datetime strings or epoch timestamps in seconds/milliseconds/microseconds/nanoseconds "
                "(Binance usually uses 13-digit milliseconds)."
            )
        return parsed

    def generate_partitions(self, df: pd.DataFrame):
        """
        Load step 1: Generate physical hierarchical partitions (FR-4.3).
        Groups by ticker and year, saves to data/partitions/TICKER/YEAR.parquet
        """
        df['year'] = df['timestamp'].dt.year
        
        for (ticker_sym, year), group in df.groupby(['ticker', 'year']):
            # Create ticker dir
            ticker_dir = os.path.join(self.partitions_dir, str(ticker_sym))
            os.makedirs(ticker_dir, exist_ok=True)
            
            file_name = f"{year}.parquet"
            file_path = os.path.join(ticker_dir, file_name)
            
            # Drop the helper column
            group_clean = group.drop(columns=['year'])
            group_clean.to_parquet(file_path, engine='pyarrow', compression='snappy')
            
        # Cleanup
        df.drop(columns=['year'], inplace=True)

    def generate_optimized_cache(self, df: pd.DataFrame, ticker: str = "UNKNOWN"):
        """
        Load step 2: Optimized cache (FR-4.4).
        Creates a single, high-performance file for immediate engine ingestion.
        """
        cache_file = os.path.join(self.cache_dir, f"{ticker}_latest.parquet")
        df.to_parquet(cache_file, engine='pyarrow', compression=None)
        
    def run_pipeline(self, source_type: str, source_uri: str, ticker: str = "UNKNOWN", use_cache: bool = True) -> Dict[str, Any]:
        """
        Orchestrates the ETL.
        """
        if not ticker or ticker.upper() == "UNKNOWN":
            ticker = self._infer_ticker_from_path(source_uri)

        # 1. Extract
        raw_df = self.extract(source_type, source_uri)
        initial_rows = len(raw_df)
        
        # 2. Transform/Validate
        clean_df = self.validate_and_transform(raw_df, ticker)
        clean_rows = len(clean_df)
        
        # 3. Load
        self.generate_partitions(clean_df)
        
        if use_cache:
            self.generate_optimized_cache(clean_df, ticker)
            
        return {
            "status": "SUCCESS",
            "initial_rows": initial_rows,
            "cleaned_rows": clean_rows,
            "ticker": ticker,
            "cache_generated": use_cache
        }
