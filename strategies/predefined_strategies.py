import pandas as pd
import numpy as np
from strategies.base import Strategy


class EMACrossoverStrategy(Strategy):
    def __init__(self, fast_ema: int = 20, slow_ema: int = 50):
        self.fast_ema = fast_ema
        self.slow_ema = slow_ema

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        df = data.copy()
        df["ema_fast"] = df["close"].ewm(span=self.fast_ema, adjust=False).mean()
        df["ema_slow"] = df["close"].ewm(span=self.slow_ema, adjust=False).mean()
        df["signal"] = 0
        df.loc[df["ema_fast"] > df["ema_slow"], "signal"] = 1
        df.loc[df["ema_fast"] < df["ema_slow"], "signal"] = -1
        return df

    def set_parameters(self, params: dict):
        self.fast_ema = params.get("fast_ema", self.fast_ema)
        self.slow_ema = params.get("slow_ema", self.slow_ema)


class MeanReversionStrategy(Strategy):
    def __init__(
        self,
        bb_window: int = 20,
        bb_std: float = 2.0,
        sma_filter_window: int = 200,
    ):
        self.bb_window = bb_window
        self.bb_std = bb_std
        self.sma_filter_window = sma_filter_window

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        df = data.copy()
        df["sma"] = df["close"].rolling(window=self.bb_window).mean()
        df["std"] = df["close"].rolling(window=self.bb_window).std()
        df["bb_upper"] = df["sma"] + self.bb_std * df["std"]
        df["bb_lower"] = df["sma"] - self.bb_std * df["std"]
        df["sma200"] = df["close"].rolling(window=self.sma_filter_window).mean()
        df["signal"] = 0
        buy_cond = (df["close"] < df["bb_lower"]) & (df["close"] > df["sma200"])
        sell_cond = df["close"] > df["bb_upper"]
        df.loc[buy_cond, "signal"] = 1
        df.loc[sell_cond, "signal"] = -1
        df["signal"] = df["signal"].replace(0, np.nan).ffill().fillna(0)
        return df

    def set_parameters(self, params: dict):
        self.bb_window = params.get("bb_window", self.bb_window)
        self.bb_std = params.get("bb_std", self.bb_std)
        self.sma_filter_window = params.get("sma_filter_window", self.sma_filter_window)


class MomentumV2Strategy(Strategy):
    def __init__(self, rsi_period: int = 14):
        self.rsi_period = rsi_period

    @staticmethod
    def _rsi(series: pd.Series, period: int) -> pd.Series:
        delta = series.diff()
        gain = delta.clip(lower=0).rolling(window=period).mean()
        loss = (-delta.clip(upper=0)).rolling(window=period).mean()
        rs = gain / loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        df = data.copy()
        df["rsi"] = self._rsi(df["close"], self.rsi_period)
        prev_rsi = df["rsi"].shift(1)
        cross_above_30 = (prev_rsi <= 30) & (df["rsi"] > 30)
        cross_below_70 = (prev_rsi >= 70) & (df["rsi"] < 70)
        df["signal"] = 0
        df.loc[cross_above_30, "signal"] = 1
        df.loc[cross_below_70, "signal"] = -1
        df["signal"] = df["signal"].replace(0, np.nan).ffill().fillna(0)
        return df

    def set_parameters(self, params: dict):
        self.rsi_period = params.get("rsi_period", self.rsi_period)


STRATEGY_TEMPLATE_CODE = {
    "EMACrossoverStrategy": """class EMACrossoverStrategy(Strategy):
    def __init__(self, fast_ema=20, slow_ema=50):
        self.fast_ema = fast_ema
        self.slow_ema = slow_ema

    def generate_signals(self, data):
        df = data.copy()
        df['ema_fast'] = df['close'].ewm(span=self.fast_ema, adjust=False).mean()
        df['ema_slow'] = df['close'].ewm(span=self.slow_ema, adjust=False).mean()
        df['signal'] = 0
        df.loc[df['ema_fast'] > df['ema_slow'], 'signal'] = 1
        df.loc[df['ema_fast'] < df['ema_slow'], 'signal'] = -1
        return df

    def set_parameters(self, params):
        self.fast_ema = params.get('fast_ema', self.fast_ema)
        self.slow_ema = params.get('slow_ema', self.slow_ema)
""",
    "MeanReversionStrategy": """class MeanReversionStrategy(Strategy):
    def __init__(self, bb_window=20, bb_std=2.0, sma_filter_window=200):
        self.bb_window = bb_window
        self.bb_std = bb_std
        self.sma_filter_window = sma_filter_window

    def generate_signals(self, data):
        df = data.copy()
        df['sma'] = df['close'].rolling(window=self.bb_window).mean()
        df['std'] = df['close'].rolling(window=self.bb_window).std()
        df['bb_upper'] = df['sma'] + self.bb_std * df['std']
        df['bb_lower'] = df['sma'] - self.bb_std * df['std']
        df['sma200'] = df['close'].rolling(window=self.sma_filter_window).mean()
        df['signal'] = 0
        buy_cond = (df['close'] < df['bb_lower']) & (df['close'] > df['sma200'])
        sell_cond = df['close'] > df['bb_upper']
        df.loc[buy_cond, 'signal'] = 1
        df.loc[sell_cond, 'signal'] = -1
        df['signal'] = df['signal'].replace(0, np.nan).ffill().fillna(0)
        return df

    def set_parameters(self, params):
        self.bb_window = params.get('bb_window', self.bb_window)
        self.bb_std = params.get('bb_std', self.bb_std)
        self.sma_filter_window = params.get('sma_filter_window', self.sma_filter_window)
""",
    "MomentumV2Strategy": """class MomentumV2Strategy(Strategy):
    def __init__(self, rsi_period=14):
        self.rsi_period = rsi_period

    def _rsi(self, series, period):
        delta = series.diff()
        gain = delta.clip(lower=0).rolling(window=period).mean()
        loss = (-delta.clip(upper=0)).rolling(window=period).mean()
        rs = gain / loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))

    def generate_signals(self, data):
        df = data.copy()
        df['rsi'] = self._rsi(df['close'], self.rsi_period)
        prev_rsi = df['rsi'].shift(1)
        cross_above_30 = (prev_rsi <= 30) & (df['rsi'] > 30)
        cross_below_70 = (prev_rsi >= 70) & (df['rsi'] < 70)
        df['signal'] = 0
        df.loc[cross_above_30, 'signal'] = 1
        df.loc[cross_below_70, 'signal'] = -1
        df['signal'] = df['signal'].replace(0, np.nan).ffill().fillna(0)
        return df

    def set_parameters(self, params):
        self.rsi_period = params.get('rsi_period', self.rsi_period)
""",
}


def get_predefined_strategy_templates():
    return [{"name": k, "code": v} for k, v in STRATEGY_TEMPLATE_CODE.items()]
