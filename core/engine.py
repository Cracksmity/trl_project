import pandas as pd
import numpy as np
import logging
from typing import Optional, Dict, Any
from core.data_handler import DataHandler
from strategies.base import Strategy

logger = logging.getLogger("trl")

class BacktestEngine:
    """
    Core engine to run historical simulations.
    Tracks equity, executes trades, and applies fees.
    """
    def __init__(
        self,
        data_handler: DataHandler,
        initial_capital: float = 10000.0,
        fee_rate: float = 0.001,
        commission_rate: Optional[float] = None,
        slippage_pct: float = 0.0005,
        funding_rate: float = 0.0001,
        stop_loss_pct: float = 0.0,
        take_profit_pct: float = 0.0,
        hard_stop_loss_pct: float = 0.03,
        position_size_fraction: float = 0.2,
        use_regime_filter: bool = True,
        regime_ma_window: int = 200,
    ):
        self.data_handler = data_handler
        self.initial_capital = initial_capital
        self.current_balance = initial_capital
        # Backward compatibility: if commission_rate is omitted, keep old fee_rate behavior.
        self.commission_rate = fee_rate if commission_rate is None else commission_rate
        self.fee_rate = self.commission_rate
        self.slippage_pct = max(slippage_pct, 0.0)
        self.funding_rate = funding_rate
        self.stop_loss_pct = stop_loss_pct
        self.take_profit_pct = take_profit_pct
        self.hard_stop_loss_pct = max(hard_stop_loss_pct, 0.0)
        self.position_size_fraction = min(max(position_size_fraction, 0.01), 1.0)
        self.use_regime_filter = use_regime_filter
        self.regime_ma_window = regime_ma_window
        
        self.status = "IDLE"  # IDLE, RUNNING, COMPLETED, OFFLINE
        self.active_strategy: Optional[Strategy] = None
        
        # Logging
        self.trade_log = []
        self.equity_curve = []

    def set_strategy(self, strategy: Strategy):
        self.active_strategy = strategy

    def _execution_price(self, price: float, side: int) -> float:
        if side > 0:
            return price * (1 + self.slippage_pct)
        return price * (1 - self.slippage_pct)

    def _commission_cost(self, notional: float) -> float:
        return max(notional, 0.0) * self.commission_rate

    def run_simulation(self, data: pd.DataFrame, params: Optional[Dict[str, Any]] = None) -> float:
        """
        Executes the simulation over the provided dataset (Train or Test).
        Returns the final score (e.g. Total Return) which is useful for the Optimizer.
        """
        if self.status == "OFFLINE":
            raise SystemError("BacktestEngine is OFFLINE due to data issues.")
        
        if self.active_strategy is None:
            raise ValueError("No strategy has been set.")
            
        self.status = "RUNNING"
        self.current_balance = self.initial_capital
        self.trade_log = []
        self.equity_curve = []
        
        # Apply parameters if optimizing
        if params:
            self.active_strategy.set_parameters(params)
            
        # Generate signals
        df_signals = self.active_strategy.generate_signals(data)
        if not isinstance(df_signals, pd.DataFrame):
            raise ValueError(
                "generate_signals must return a pandas DataFrame with the same row count as the input "
                "(do not return only df['signal'] or a Series)."
            )
        if "timestamp" not in df_signals.columns:
            idx = df_signals.index
            if pd.api.types.is_datetime64_any_dtype(idx.dtype):
                df_signals = df_signals.copy()
                df_signals["timestamp"] = idx
            elif "timestamp" in data.columns and len(df_signals) == len(data):
                df_signals = df_signals.copy()
                df_signals["timestamp"] = data["timestamp"].to_numpy(copy=False)
            else:
                raise ValueError(
                    "Strategy output must include a 'timestamp' column aligned with the input bars. "
                    "Keep the column when returning (avoid `return df.set_index('timestamp')` without restoring it)."
                )
        if "close" not in df_signals.columns:
            raise ValueError(
                "Strategy output must include a 'close' column (same length as input). "
                "Use df = data.copy() before computing indicators."
            )
        logger.info(
            "[Backtest] Starting simulation rows=%s strategy=%s",
            len(df_signals),
            self.active_strategy.__class__.__name__,
        )
        if len(df_signals) > 0:
            preview_cols = [c for c in ['timestamp', 'open', 'high', 'low', 'close', 'volume', 'signal'] if c in df_signals.columns]
            logger.info("[Backtest] Data preview: %s", df_signals[preview_cols].head(3).to_dict(orient="records"))
        indicator_cols = [c for c in df_signals.columns if c not in ['timestamp', 'open', 'high', 'low', 'close', 'volume', 'signal', 'ticker']]
        if indicator_cols:
            logger.info("[Backtest] Indicator columns available: %s", indicator_cols)
        
        # Simulation Logic
        position = 0 # 1 long, -1 short, 0 none
        entry_price = 0.0
        position_notional = 0.0
        position_units = 0.0
        entry_equity = self.initial_capital
        
        # Vectorized iteration using numpy arrays for performance (FR-3.3)
        timestamps = df_signals['timestamp'].values
        closes = df_signals['close'].values
        
        if 'signal' in df_signals.columns:
            signals = df_signals['signal'].values
        else:
            signals = np.zeros(len(df_signals))
        signal_counts = pd.Series(signals).value_counts(dropna=False).to_dict() if len(signals) > 0 else {}
        logger.info("[Backtest] Signal distribution: %s", signal_counts)
        if self.use_regime_filter:
            df_signals['regime_ma'] = (
                df_signals['close'].rolling(window=self.regime_ma_window, min_periods=self.regime_ma_window).mean()
            )
            regime_ma = df_signals['regime_ma'].values
        else:
            regime_ma = np.full(len(df_signals), np.nan)

        regime_blocked_longs = 0
        opened_positions = 0

        for i in range(len(closes)):
            current_price = closes[i]
            signal = signals[i]
            current_time = timestamps[i]
            ma_val = regime_ma[i]
            is_bearish_regime = self.use_regime_filter and (not np.isnan(ma_val)) and (current_price < ma_val)
            
            # Check Stop Loss / Take Profit
            if position != 0:
                if position == 1:
                    exit_ref_price = self._execution_price(current_price, -1)
                    unrealized_pnl = (exit_ref_price - entry_price) * position_units
                else:
                    exit_ref_price = self._execution_price(current_price, +1)
                    unrealized_pnl = (entry_price - exit_ref_price) * position_units
                price_diff_pct = unrealized_pnl / position_notional if position_notional > 0 else 0.0
                
                hit_sl = (self.stop_loss_pct > 0) and (price_diff_pct <= -self.stop_loss_pct)
                hit_tp = (self.take_profit_pct > 0) and (price_diff_pct >= self.take_profit_pct)
                hit_hard_sl = (self.hard_stop_loss_pct > 0) and (unrealized_pnl <= -(entry_equity * self.hard_stop_loss_pct))
                
                if hit_sl or hit_tp or hit_hard_sl:
                    # Close position
                    realized_pnl = unrealized_pnl
                    close_fee = self._commission_cost(position_notional)
                    self.current_balance += realized_pnl - close_fee
                    
                    reason = "HARD_SL" if hit_hard_sl else ("SL" if hit_sl else "TP")
                    self.trade_log.append({
                        'action': f'COVER_{reason}' if position == -1 else f'SELL_{reason}',
                        'price': exit_ref_price,
                        'timestamp': str(pd.Timestamp(current_time)),
                        'pnl': realized_pnl - close_fee
                    })
                    position = 0
                    position_notional = 0.0
                    position_units = 0.0
                    signal = 0

            # Record equity
            unrealized_pnl = 0
            if position == 1:
                mark_price = self._execution_price(current_price, -1)
                unrealized_pnl = (mark_price - entry_price) * position_units
            elif position == -1:
                mark_price = self._execution_price(current_price, +1)
                unrealized_pnl = (entry_price - mark_price) * position_units
                
            current_equity = self.current_balance + unrealized_pnl
            self.equity_curve.append({
                'timestamp': str(pd.Timestamp(current_time)),
                'equity': current_equity,
                'close': current_price
            })
            if signal == 1 and is_bearish_regime:
                regime_blocked_longs += 1
                signal = 0
            
            # Logic to switch positions based on signals
            if position != signal:
                # 1. Close existing position if any
                if position != 0:
                    realized_pnl = 0
                    close_exec_price = self._execution_price(current_price, -position)
                    if position == 1:
                        realized_pnl = (close_exec_price - entry_price) * position_units
                    elif position == -1:
                        realized_pnl = (entry_price - close_exec_price) * position_units
                        
                    # Apply fees for closing
                    close_fee = self._commission_cost(position_notional)
                    self.current_balance += realized_pnl - close_fee
                    
                    self.trade_log.append({
                        'action': 'SELL' if position == 1 else 'COVER',
                        'price': close_exec_price,
                        'timestamp': str(pd.Timestamp(current_time)),
                        'pnl': realized_pnl - close_fee
                    })
                    position = 0
                    position_notional = 0.0
                    position_units = 0.0
                
                # 2. Open new position
                if signal != 0:
                    position = signal
                    entry_price = self._execution_price(current_price, position)
                    entry_equity = current_equity
                    position_notional = max(self.current_balance * self.position_size_fraction, 0.0)
                    position_units = (position_notional / entry_price) if entry_price > 0 else 0.0
                    # Apply fee for opening
                    open_fee = self._commission_cost(position_notional)
                    self.current_balance -= open_fee
                    
                    self.trade_log.append({
                        'action': 'BUY' if position == 1 else 'SHORT',
                        'price': entry_price,
                        'timestamp': str(pd.Timestamp(current_time)),
                        'pnl': -open_fee # Immediate fee impact
                    })
                    opened_positions += 1
                    if opened_positions <= 5:
                        logger.info(
                            "[Backtest] Opened %s at %s price=%.6f signal=%s",
                            'LONG' if position == 1 else 'SHORT',
                            str(pd.Timestamp(current_time)),
                            entry_price,
                            int(signal),
                        )
                    
        # Close any open positions at the end of simulation
        if position != 0:
            last_price = closes[-1]
            last_time = timestamps[-1]
            close_exec_price = self._execution_price(last_price, -position)
            realized_pnl = 0
            if position == 1:
                realized_pnl = (close_exec_price - entry_price) * position_units
            elif position == -1:
                realized_pnl = (entry_price - close_exec_price) * position_units
            
            close_fee = self._commission_cost(position_notional)
            self.current_balance += realized_pnl - close_fee
            self.trade_log.append({
                'action': 'CLOSE_EOD',
                'price': close_exec_price,
                'timestamp': str(pd.Timestamp(last_time)),
                'pnl': realized_pnl - close_fee
            })

        self.status = "COMPLETED"
        if opened_positions == 0:
            logger.warning(
                "[Backtest] No positions opened. Possible causes: all signals are 0, "
                "signals blocked by regime filter, or insufficient data for indicators."
            )
        logger.info(
            "[Backtest] Completed. final_balance=%.2f trades=%s blocked_longs=%s",
            self.current_balance,
            len(self.trade_log),
            regime_blocked_longs,
        )
        return self.current_balance
