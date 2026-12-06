import pandas as pd
import numpy as np
from strategies.base import Strategy

class SMACrossover(Strategy):
    """
    Moving Average Crossover Strategy.
    Buys when fast MA crosses above slow MA. Sells/Shorts when fast MA crosses below slow MA.
    """
    def __init__(self, fast_ma: int = 20, slow_ma: int = 50):
        self.fast_ma = fast_ma
        self.slow_ma = slow_ma

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        df = data.copy()
        df['fast_ma'] = df['close'].rolling(window=self.fast_ma).mean()
        df['slow_ma'] = df['close'].rolling(window=self.slow_ma).mean()
        
        df['signal'] = 0
        df.loc[df['fast_ma'] > df['slow_ma'], 'signal'] = 1
        df.loc[df['fast_ma'] <= df['slow_ma'], 'signal'] = -1
        
        # Fill NaNs with 0 (no position until MAs are established)
        df['signal'] = df['signal'].fillna(0)
        return df

    def set_parameters(self, params: dict):
        self.fast_ma = params.get('fast_ma', self.fast_ma)
        self.slow_ma = params.get('slow_ma', self.slow_ma)


class RSIMeanReversion(Strategy):
    """
    RSI Mean Reversion Strategy.
    Buys when RSI < oversold_threshold. Sells/Shorts when RSI > overbought_threshold.
    Holds position otherwise.
    """
    def __init__(self, rsi_period: int = 14, oversold_threshold: int = 30, overbought_threshold: int = 70):
        self.rsi_period = rsi_period
        self.oversold_threshold = oversold_threshold
        self.overbought_threshold = overbought_threshold

    def calculate_rsi(self, series: pd.Series, period: int) -> pd.Series:
        p = max(int(period), 2)
        delta = series.diff()
        gain = delta.clip(lower=0.0).ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
        loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
        rs = gain / loss.replace(0.0, np.nan)
        rsi = 100.0 - (100.0 / (1.0 + rs))
        return rsi.where(loss != 0.0, np.where(gain > 0.0, 100.0, 50.0))

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        df = data.copy()
        df['rsi'] = self.calculate_rsi(df['close'], self.rsi_period)
        
        # Default to flat (0)
        df['signal'] = 0
        
        # Buy signal
        df.loc[df['rsi'] < self.oversold_threshold, 'signal'] = 1
        
        # Sell/Short signal
        df.loc[df['rsi'] > self.overbought_threshold, 'signal'] = -1
        
        # Note: In a real mean-reversion, you might hold the previous signal until the opposite threshold is hit.
        # Here we do a simplified instantaneous signal.
        df['signal'] = df['signal'].replace(0, np.nan).ffill().fillna(0)
        return df

    def set_parameters(self, params: dict):
        self.rsi_period = params.get('rsi_period', self.rsi_period)
        self.oversold_threshold = params.get('oversold_threshold', self.oversold_threshold)
        self.overbought_threshold = params.get('overbought_threshold', self.overbought_threshold)
