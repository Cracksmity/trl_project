import pandas as pd
import numpy as np
from strategies.base import Strategy


class CryptoTrendStrategy(Strategy):
    """
    Crypto-tuned EMA trend-following strategy (optimizer-compatible via short_window / long_window).
    Goes LONG (1) on bullish EMA alignment, flattens to CASH (0) on pullbacks above the macro trend,
    and signals SHORT (-1) only when both fast < slow AND price is below the macro 200-bar trend.
    Works cleanly in both Spot (Long Only) and Futures (Long & Short) modes.
    """

    def __init__(self, short_window: int = 20, long_window: int = 60):
        self.short_window = short_window
        self.long_window = long_window

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        df = data.copy()
        fast = max(int(self.short_window), 2)
        slow = max(int(self.long_window), fast + 1)
        df["ema_fast"] = df["close"].ewm(span=fast, adjust=False).mean()
        df["ema_slow"] = df["close"].ewm(span=slow, adjust=False).mean()
        df["trend_ma"] = df["close"].rolling(window=200, min_periods=slow).mean()

        df["signal"] = 0
        df.loc[df["ema_fast"] > df["ema_slow"], "signal"] = 1
        df.loc[(df["ema_fast"] < df["ema_slow"]) & (df["close"] < df["trend_ma"]), "signal"] = -1
        # Wait until slow window warms up before emitting signals
        df.iloc[:slow, df.columns.get_loc("signal")] = 0
        return df

    def set_parameters(self, params: dict):
        self.short_window = params.get("short_window", self.short_window)
        self.long_window = params.get("long_window", self.long_window)


class EMACrossoverStrategy(Strategy):
    def __init__(self, fast_ema: int = 20, slow_ema: int = 50):
        self.fast_ema = fast_ema
        self.slow_ema = slow_ema

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        df = data.copy()
        fast = max(int(self.fast_ema), 2)
        slow = max(int(self.slow_ema), fast + 1)
        df["ema_fast"] = df["close"].ewm(span=fast, adjust=False).mean()
        df["ema_slow"] = df["close"].ewm(span=slow, adjust=False).mean()
        df["signal"] = 0
        df.loc[df["ema_fast"] > df["ema_slow"], "signal"] = 1
        df.loc[df["ema_fast"] < df["ema_slow"], "signal"] = -1
        df.iloc[:slow, df.columns.get_loc("signal")] = 0
        return df

    def set_parameters(self, params: dict):
        self.fast_ema = params.get("fast_ema", self.fast_ema)
        self.slow_ema = params.get("slow_ema", self.slow_ema)


class MeanReversionStrategy(Strategy):
    """
    Bollinger Band mean reversion with macro trend filter.
    Buys oversold dips below lower band when above SMA200 and takes profit at the middle band (0).
    Shorts overbought spikes above upper band only when below SMA200 (bear regime).
    """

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
        win = max(int(self.bb_window), 2)
        df["sma"] = df["close"].rolling(window=win).mean()
        df["std"] = df["close"].rolling(window=win).std()
        df["bb_upper"] = df["sma"] + float(self.bb_std) * df["std"]
        df["bb_lower"] = df["sma"] - float(self.bb_std) * df["std"]
        df["sma200"] = df["close"].rolling(
            window=max(int(self.sma_filter_window), win), min_periods=win
        ).mean()

        # Event-based state machine using numpy (fast & vectorized-friendly)
        close = df["close"].to_numpy(dtype=float)
        sma = df["sma"].to_numpy(dtype=float)
        upper = df["bb_upper"].to_numpy(dtype=float)
        lower = df["bb_lower"].to_numpy(dtype=float)
        sma200 = df["sma200"].to_numpy(dtype=float)

        sig = np.zeros(len(df), dtype=np.int8)
        state = 0
        for i in range(len(df)):
            if np.isnan(sma[i]) or np.isnan(lower[i]) or np.isnan(upper[i]) or np.isnan(sma200[i]):
                sig[i] = 0
                continue
            if state == 0:
                if close[i] < lower[i] and close[i] > sma200[i]:
                    state = 1
                elif close[i] > upper[i] and close[i] < sma200[i]:
                    state = -1
            elif state == 1:
                if close[i] >= sma[i]:
                    state = 0
            elif state == -1:
                if close[i] <= sma[i]:
                    state = 0
            sig[i] = state

        df["signal"] = sig
        return df

    def set_parameters(self, params: dict):
        self.bb_window = params.get("bb_window", self.bb_window)
        self.bb_std = params.get("bb_std", self.bb_std)
        self.sma_filter_window = params.get("sma_filter_window", self.sma_filter_window)


class MomentumV2Strategy(Strategy):
    """
    Wilder-smoothed RSI momentum strategy with safe zero-loss handling (RSI = 100 in pure uptrends).
    """

    def __init__(self, rsi_period: int = 14):
        self.rsi_period = rsi_period

    @staticmethod
    def _rsi(series: pd.Series, period: int) -> pd.Series:
        p = max(int(period), 2)
        delta = series.diff()
        gain = delta.clip(lower=0.0).ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
        loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
        rs = gain / loss.replace(0.0, np.nan)
        rsi = 100.0 - (100.0 / (1.0 + rs))
        rsi = rsi.where(loss != 0.0, np.where(gain > 0.0, 100.0, 50.0))
        return rsi

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        df = data.copy()
        df["rsi"] = self._rsi(df["close"], self.rsi_period)
        prev_rsi = df["rsi"].shift(1)
        cross_above_30 = (prev_rsi <= 30) & (df["rsi"] > 30)
        cross_below_70 = (prev_rsi >= 70) & (df["rsi"] < 70)
        df["signal"] = np.nan
        df.loc[cross_above_30, "signal"] = 1
        df.loc[cross_below_70, "signal"] = -1
        df["signal"] = df["signal"].ffill().fillna(0).astype(int)
        return df

    def set_parameters(self, params: dict):
        self.rsi_period = params.get("rsi_period", self.rsi_period)


STRATEGY_TEMPLATE_CODE = {
    "CryptoTrendStrategy": """class CryptoTrendStrategy(Strategy):
    def __init__(self, short_window=20, long_window=60):
        self.short_window = short_window
        self.long_window = long_window

    def generate_signals(self, data):
        df = data.copy()
        fast = max(int(self.short_window), 2)
        slow = max(int(self.long_window), fast + 1)
        df['ema_fast'] = df['close'].ewm(span=fast, adjust=False).mean()
        df['ema_slow'] = df['close'].ewm(span=slow, adjust=False).mean()
        df['trend_ma'] = df['close'].rolling(window=200, min_periods=slow).mean()
        df['signal'] = 0
        df.loc[df['ema_fast'] > df['ema_slow'], 'signal'] = 1
        df.loc[(df['ema_fast'] < df['ema_slow']) & (df['close'] < df['trend_ma']), 'signal'] = -1
        df.iloc[:slow, df.columns.get_loc('signal')] = 0
        return df

    def set_parameters(self, params):
        self.short_window = params.get('short_window', self.short_window)
        self.long_window = params.get('long_window', self.long_window)
""",
    "EMACrossoverStrategy": """class EMACrossoverStrategy(Strategy):
    def __init__(self, fast_ema=20, slow_ema=50):
        self.fast_ema = fast_ema
        self.slow_ema = slow_ema

    def generate_signals(self, data):
        df = data.copy()
        fast = max(int(self.fast_ema), 2)
        slow = max(int(self.slow_ema), fast + 1)
        df['ema_fast'] = df['close'].ewm(span=fast, adjust=False).mean()
        df['ema_slow'] = df['close'].ewm(span=slow, adjust=False).mean()
        df['signal'] = 0
        df.loc[df['ema_fast'] > df['ema_slow'], 'signal'] = 1
        df.loc[df['ema_fast'] < df['ema_slow'], 'signal'] = -1
        df.iloc[:slow, df.columns.get_loc('signal')] = 0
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
        win = max(int(self.bb_window), 2)
        df['sma'] = df['close'].rolling(window=win).mean()
        df['std'] = df['close'].rolling(window=win).std()
        df['bb_upper'] = df['sma'] + float(self.bb_std) * df['std']
        df['bb_lower'] = df['sma'] - float(self.bb_std) * df['std']
        df['sma200'] = df['close'].rolling(window=max(int(self.sma_filter_window), win), min_periods=win).mean()

        close = df['close'].to_numpy(dtype=float)
        sma = df['sma'].to_numpy(dtype=float)
        upper = df['bb_upper'].to_numpy(dtype=float)
        lower = df['bb_lower'].to_numpy(dtype=float)
        sma200 = df['sma200'].to_numpy(dtype=float)
        sig = np.zeros(len(df), dtype=int)
        state = 0
        for i in range(len(df)):
            if np.isnan(sma[i]) or np.isnan(lower[i]) or np.isnan(upper[i]) or np.isnan(sma200[i]):
                sig[i] = 0
                continue
            if state == 0:
                if close[i] < lower[i] and close[i] > sma200[i]:
                    state = 1
                elif close[i] > upper[i] and close[i] < sma200[i]:
                    state = -1
            elif state == 1 and close[i] >= sma[i]:
                state = 0
            elif state == -1 and close[i] <= sma[i]:
                state = 0
            sig[i] = state
        df['signal'] = sig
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
        p = max(int(period), 2)
        delta = series.diff()
        gain = delta.clip(lower=0.0).ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
        loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
        rs = gain / loss.replace(0.0, np.nan)
        rsi = 100.0 - (100.0 / (1.0 + rs))
        return rsi.where(loss != 0.0, np.where(gain > 0.0, 100.0, 50.0))

    def generate_signals(self, data):
        df = data.copy()
        df['rsi'] = self._rsi(df['close'], self.rsi_period)
        prev_rsi = df['rsi'].shift(1)
        cross_above_30 = (prev_rsi <= 30) & (df['rsi'] > 30)
        cross_below_70 = (prev_rsi >= 70) & (df['rsi'] < 70)
        df['signal'] = np.nan
        df.loc[cross_above_30, 'signal'] = 1
        df.loc[cross_below_70, 'signal'] = -1
        df['signal'] = df['signal'].ffill().fillna(0).astype(int)
        return df

    def set_parameters(self, params):
        self.rsi_period = params.get('rsi_period', self.rsi_period)
""",
}


def get_predefined_strategy_templates():
    return [{"name": k, "code": v} for k, v in STRATEGY_TEMPLATE_CODE.items()]
