import math
import logging
from typing import Optional, Dict, Any
import pandas as pd
import numpy as np
from core.data_handler import DataHandler
from strategies.base import Strategy

logger = logging.getLogger("trl")


class BacktestEngine:
    """
    Core engine to run historical simulations.
    Tracks equity, executes trades with realistic next-bar execution (no look-ahead),
    intrabar Stop-Loss / Take-Profit, symmetric entry-only regime filtering,
    crypto funding rates, and exact fee/slippage accounting.
    """

    def __init__(
        self,
        data_handler: DataHandler,
        initial_capital: float = 10000.0,
        fee_rate: float = 0.001,
        commission_rate: Optional[float] = None,
        slippage_pct: float = 0.0005,
        funding_rate: float = 0.0,
        stop_loss_pct: float = 0.0,
        take_profit_pct: float = 0.0,
        hard_stop_loss_pct: float = 0.0,
        position_size_fraction: float = 1.0,
        use_regime_filter: bool = False,
        regime_ma_window: int = 200,
        allow_short: bool = False,
        execution_timing: str = "next_open",
    ):
        if initial_capital <= 0 or not math.isfinite(initial_capital):
            raise ValueError("initial_capital must be a positive finite number.")
        if execution_timing not in ("next_open", "same_close"):
            raise ValueError("execution_timing must be 'next_open' or 'same_close'.")

        self.data_handler = data_handler
        self.initial_capital = float(initial_capital)
        self.current_balance = float(initial_capital)
        # Backward compatibility: if commission_rate is omitted, keep fee_rate.
        resolved_comm = fee_rate if commission_rate is None else commission_rate
        self.commission_rate = max(float(resolved_comm), 0.0)
        self.fee_rate = self.commission_rate
        self.slippage_pct = max(float(slippage_pct), 0.0)
        self.funding_rate = float(funding_rate)
        self.stop_loss_pct = max(float(stop_loss_pct), 0.0)
        self.take_profit_pct = max(float(take_profit_pct), 0.0)
        self.hard_stop_loss_pct = max(float(hard_stop_loss_pct), 0.0)
        self.position_size_fraction = min(max(float(position_size_fraction), 0.01), 1.0)
        self.use_regime_filter = bool(use_regime_filter)
        self.regime_ma_window = max(int(regime_ma_window), 2)
        self.allow_short = bool(allow_short)
        self.execution_timing = execution_timing

        self.status = "IDLE"  # IDLE, RUNNING, COMPLETED, OFFLINE
        self.active_strategy: Optional[Strategy] = None

        # Logging
        self.trade_log = []
        self.equity_curve = []

    def set_strategy(self, strategy: Strategy):
        self.active_strategy = strategy

    def _execution_price(self, price: float, side: int) -> float:
        if side > 0:
            return float(price) * (1.0 + self.slippage_pct)
        return float(price) * (1.0 - self.slippage_pct)

    def _commission_cost(self, notional: float) -> float:
        return max(float(notional), 0.0) * self.commission_rate

    @staticmethod
    def _sanitize_signals(raw_signals: Any, length: int) -> np.ndarray:
        if raw_signals is None:
            return np.zeros(length, dtype=np.int8)
        s = pd.to_numeric(pd.Series(raw_signals), errors="coerce").replace([np.inf, -np.inf], np.nan).fillna(0.0)
        arr = np.sign(s.to_numpy(dtype=float)).astype(np.int8)
        return arr

    def run_simulation(
        self,
        data: pd.DataFrame,
        params: Optional[Dict[str, Any]] = None,
        eval_start_idx: int = 0,
    ) -> float:
        """
        Executes the simulation over the provided dataset (Train or Test).
        When eval_start_idx > 0, rows before eval_start_idx serve as indicator warmup
        and trading/equity tracking starts at eval_start_idx.
        Returns the final settled balance.
        """
        if self.status == "OFFLINE":
            raise SystemError("BacktestEngine is OFFLINE due to data issues.")

        if self.active_strategy is None:
            raise ValueError("No strategy has been set.")

        self.status = "RUNNING"
        self.current_balance = self.initial_capital
        self.trade_log = []
        self.equity_curve = []

        if params:
            self.active_strategy.set_parameters(params)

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

        n_rows = len(df_signals)
        start_idx = max(0, min(int(eval_start_idx), n_rows))
        if n_rows == 0 or start_idx >= n_rows:
            self.status = "COMPLETED"
            return self.current_balance

        logger.info(
            "[Backtest] Starting simulation rows=%s eval_start=%s strategy=%s timing=%s allow_short=%s",
            n_rows,
            start_idx,
            self.active_strategy.__class__.__name__,
            self.execution_timing,
            self.allow_short,
        )

        timestamps = df_signals["timestamp"].to_numpy()
        closes = pd.to_numeric(df_signals["close"], errors="coerce").to_numpy(dtype=float)
        opens = (
            pd.to_numeric(df_signals["open"], errors="coerce").to_numpy(dtype=float)
            if "open" in df_signals.columns
            else closes.copy()
        )
        highs = (
            pd.to_numeric(df_signals["high"], errors="coerce").to_numpy(dtype=float)
            if "high" in df_signals.columns
            else closes.copy()
        )
        lows = (
            pd.to_numeric(df_signals["low"], errors="coerce").to_numpy(dtype=float)
            if "low" in df_signals.columns
            else closes.copy()
        )
        # Fill any missing open/high/low entries with close as safe fallback
        opens = np.where(np.isfinite(opens) & (opens > 0), opens, closes)
        highs = np.where(np.isfinite(highs) & (highs > 0), highs, np.maximum(opens, closes))
        lows = np.where(np.isfinite(lows) & (lows > 0), lows, np.minimum(opens, closes))

        signals = self._sanitize_signals(
            df_signals["signal"].to_numpy() if "signal" in df_signals.columns else None,
            n_rows,
        )

        if self.use_regime_filter:
            regime_ma = (
                pd.Series(closes)
                .rolling(window=self.regime_ma_window, min_periods=self.regime_ma_window)
                .mean()
                .to_numpy(dtype=float)
            )
        else:
            regime_ma = np.full(n_rows, np.nan, dtype=float)

        # Precompute elapsed hours per bar (pandas version/unit independent) for funding calculation
        ts_index = pd.to_datetime(timestamps, utc=True, errors="coerce")
        dt_hours_arr = (
            pd.Series(ts_index).diff().dt.total_seconds().fillna(0.0).clip(lower=0.0, upper=72.0 * 3600.0).to_numpy(dtype=float)
            / 3600.0
        )

        # Simulation state
        position = 0  # 1 long, -1 short, 0 flat
        entry_price = 0.0
        entry_notional = 0.0
        entry_fee = 0.0
        entry_timestamp = ""
        position_units = 0.0
        entry_equity = self.initial_capital
        accumulated_funding = 0.0
        blocked_reentry_signal = 0  # Prevents infinite SL/TP re-entry loop on persistent signals
        bankrupt = False

        regime_blocked_longs = 0
        regime_blocked_shorts = 0
        opened_positions = 0

        first_eval_close = float(closes[start_idx])
        if not math.isfinite(first_eval_close) or first_eval_close <= 0:
            first_eval_close = 1.0

        def close_position(exec_price: float, current_time: Any, reason: str = "SIGNAL") -> None:
            nonlocal position, entry_price, entry_notional, entry_fee, entry_timestamp
            nonlocal position_units, entry_equity, accumulated_funding, bankrupt

            if position == 0:
                return

            prev_side = position
            if prev_side == 1:
                realized_pnl = (exec_price - entry_price) * position_units
            else:
                realized_pnl = (entry_price - exec_price) * position_units

            exit_notional = max(exec_price * position_units, 0.0)
            close_fee = self._commission_cost(exit_notional)

            balance_before = self.current_balance
            new_balance = balance_before + realized_pnl - close_fee
            if new_balance <= 0.0:
                new_balance = 0.0
                bankrupt = True
            cash_delta = new_balance - balance_before
            self.current_balance = new_balance

            net_rt_pnl = cash_delta - entry_fee - accumulated_funding
            ret_pct = (net_rt_pnl / entry_notional * 100.0) if entry_notional > 0 else 0.0

            if reason == "EOD":
                action_name = "CLOSE_EOD"
            elif reason == "LIQUIDATED":
                action_name = "LIQUIDATED"
            elif reason == "SIGNAL":
                action_name = "SELL" if prev_side == 1 else "COVER"
            else:
                action_name = f"SELL_{reason}" if prev_side == 1 else f"COVER_{reason}"

            self.trade_log.append(
                {
                    "action": action_name,
                    "event": "EXIT",
                    "side": "LONG" if prev_side == 1 else "SHORT",
                    "price": float(exec_price),
                    "timestamp": str(pd.Timestamp(current_time)),
                    "pnl": float(cash_delta),
                    "net_pnl": float(net_rt_pnl),
                    "fee": float(close_fee),
                    "entry_fee": float(entry_fee),
                    "funding_pnl": float(-accumulated_funding),
                    "entry_price": float(entry_price),
                    "entry_timestamp": entry_timestamp,
                    "return_pct": float(ret_pct),
                    "units": float(position_units),
                    "notional": float(exit_notional),
                }
            )

            position = 0
            entry_price = 0.0
            entry_notional = 0.0
            entry_fee = 0.0
            entry_timestamp = ""
            position_units = 0.0
            accumulated_funding = 0.0

        def open_position(side: int, ref_price: float, current_time: Any) -> None:
            nonlocal position, entry_price, entry_notional, entry_fee, entry_timestamp
            nonlocal position_units, entry_equity, accumulated_funding, opened_positions

            if bankrupt or self.current_balance <= 0.0 or side == 0:
                return
            if not math.isfinite(ref_price) or ref_price <= 0.0:
                return

            exec_price = self._execution_price(ref_price, side)
            if exec_price <= 0.0:
                return

            budget = self.current_balance * self.position_size_fraction
            max_notional = self.current_balance / (1.0 + self.commission_rate)
            notional = min(budget, max_notional)
            if notional <= 0.0:
                return

            units = notional / exec_price
            open_fee = self._commission_cost(notional)
            self.current_balance = max(self.current_balance - open_fee, 0.0)

            position = int(side)
            entry_price = float(exec_price)
            entry_notional = float(notional)
            entry_fee = float(open_fee)
            entry_timestamp = str(pd.Timestamp(current_time))
            position_units = float(units)
            entry_equity = float(self.current_balance)
            accumulated_funding = 0.0
            opened_positions += 1

            self.trade_log.append(
                {
                    "action": "BUY" if position == 1 else "SHORT",
                    "event": "ENTRY",
                    "side": "LONG" if position == 1 else "SHORT",
                    "price": float(exec_price),
                    "timestamp": entry_timestamp,
                    "pnl": float(-open_fee),
                    "fee": float(open_fee),
                    "units": float(units),
                    "notional": float(notional),
                }
            )

            if opened_positions <= 5:
                logger.info(
                    "[Backtest] Opened %s at %s price=%.6f notional=%.2f",
                    "LONG" if position == 1 else "SHORT",
                    entry_timestamp,
                    exec_price,
                    notional,
                )

        def apply_signal(
            raw_sig: int,
            exec_ref_price: float,
            current_time: Any,
            regime_price: float,
            regime_ma_val: float,
        ) -> None:
            nonlocal blocked_reentry_signal, regime_blocked_longs, regime_blocked_shorts

            desired = int(raw_sig)
            if not self.allow_short and desired < 0:
                desired = 0

            # Clear stop-out re-entry lock once the strategy moves off the stopped-out signal
            if blocked_reentry_signal != 0 and desired != blocked_reentry_signal:
                blocked_reentry_signal = 0
            if blocked_reentry_signal != 0 and desired == blocked_reentry_signal:
                desired = 0

            # Symmetric, entry-only regime filter (never whipsaws an already-open position)
            if self.use_regime_filter and math.isfinite(regime_ma_val) and math.isfinite(regime_price):
                if desired == 1 and position != 1 and regime_price < regime_ma_val:
                    regime_blocked_longs += 1
                    desired = 0
                elif desired == -1 and position != -1 and regime_price > regime_ma_val:
                    regime_blocked_shorts += 1
                    desired = 0

            if position != desired:
                if position != 0:
                    close_exec = self._execution_price(exec_ref_price, -position)
                    close_position(close_exec, current_time, reason="SIGNAL")
                if desired != 0:
                    open_position(desired, exec_ref_price, current_time)

        # In next_open mode, if we have warmup bars before start_idx, carry the last warmup bar's signal
        pending_signal = int(signals[start_idx - 1]) if (self.execution_timing == "next_open" and start_idx > 0) else 0
        pending_regime_price = float(closes[start_idx - 1]) if (self.execution_timing == "next_open" and start_idx > 0) else np.nan
        pending_regime_ma = float(regime_ma[start_idx - 1]) if (self.execution_timing == "next_open" and start_idx > 0) else np.nan

        for i in range(start_idx, n_rows):
            bar_open = float(opens[i])
            bar_high = float(highs[i])
            bar_low = float(lows[i])
            bar_close = float(closes[i])
            current_time = timestamps[i]

            if not math.isfinite(bar_close) or bar_close <= 0.0:
                continue

            # 1. Execute pending signal at bar open (zero look-ahead bias)
            if self.execution_timing == "next_open" and i > start_idx:
                apply_signal(
                    pending_signal,
                    exec_ref_price=bar_open,
                    current_time=current_time,
                    regime_price=pending_regime_price,
                    regime_ma_val=pending_regime_ma,
                )
            elif self.execution_timing == "next_open" and i == start_idx and start_idx > 0:
                apply_signal(
                    pending_signal,
                    exec_ref_price=bar_open,
                    current_time=current_time,
                    regime_price=pending_regime_price,
                    regime_ma_val=pending_regime_ma,
                )

            # 2. Intrabar Liquidation / Stop-Loss / Hard SL / Take-Profit check
            if position != 0 and position_units > 0.0:
                if position == 1:
                    sl_price = entry_price * (1.0 - self.stop_loss_pct) if self.stop_loss_pct > 0 else -math.inf
                    hard_sl_price = (
                        entry_price - (entry_equity * self.hard_stop_loss_pct / position_units)
                        if self.hard_stop_loss_pct > 0
                        else -math.inf
                    )
                    eff_stop = max(sl_price, hard_sl_price)
                    liq_price = max(entry_price - (self.current_balance / position_units), 0.0)
                    tp_price = entry_price * (1.0 + self.take_profit_pct) if self.take_profit_pct > 0 else math.inf

                    if bar_low <= liq_price and liq_price > eff_stop and (
                        self.current_balance + (bar_low - entry_price) * position_units <= 0.0
                    ):
                        close_position(max(liq_price, 0.0), current_time, reason="LIQUIDATED")
                        blocked_reentry_signal = 1
                    elif eff_stop > -math.inf and bar_low <= eff_stop:
                        trigger_ref = min(bar_open, eff_stop) if bar_open <= eff_stop else eff_stop
                        exit_exec = self._execution_price(max(trigger_ref, 0.0), -1)
                        reason = "HARD_SL" if (self.hard_stop_loss_pct > 0 and hard_sl_price >= sl_price) else "SL"
                        close_position(exit_exec, current_time, reason=reason)
                        blocked_reentry_signal = 1
                    elif tp_price < math.inf and bar_high >= tp_price:
                        exit_exec = bar_open if bar_open >= tp_price else tp_price
                        close_position(exit_exec, current_time, reason="TP")
                        blocked_reentry_signal = 1
                else:
                    sl_price = entry_price * (1.0 + self.stop_loss_pct) if self.stop_loss_pct > 0 else math.inf
                    hard_sl_price = (
                        entry_price + (entry_equity * self.hard_stop_loss_pct / position_units)
                        if self.hard_stop_loss_pct > 0
                        else math.inf
                    )
                    eff_stop = min(sl_price, hard_sl_price)
                    liq_price = entry_price + (self.current_balance / position_units)
                    tp_price = entry_price * (1.0 - self.take_profit_pct) if self.take_profit_pct > 0 else -math.inf

                    if bar_high >= liq_price and liq_price <= eff_stop:
                        close_position(liq_price, current_time, reason="LIQUIDATED")
                        blocked_reentry_signal = -1
                    elif eff_stop < math.inf and bar_high >= eff_stop:
                        trigger_ref = max(bar_open, eff_stop) if bar_open >= eff_stop else eff_stop
                        exit_exec = self._execution_price(trigger_ref, +1)
                        reason = "HARD_SL" if (self.hard_stop_loss_pct > 0 and hard_sl_price <= sl_price) else "SL"
                        close_position(exit_exec, current_time, reason=reason)
                        blocked_reentry_signal = -1
                    elif tp_price > -math.inf and bar_low <= tp_price:
                        exit_exec = bar_open if bar_open <= tp_price else tp_price
                        close_position(max(exit_exec, 0.0), current_time, reason="TP")
                        blocked_reentry_signal = -1

            # 3. Apply crypto perpetual funding rate (per 8h interval) when holding a position
            if self.funding_rate != 0.0 and position != 0 and i > start_idx:
                dt_hours = float(dt_hours_arr[i])
                if dt_hours > 0.0:
                    funding_cost = (bar_close * position_units) * self.funding_rate * (dt_hours / 8.0) * position
                    if funding_cost >= self.current_balance and funding_cost > 0:
                        accumulated_funding += self.current_balance
                        self.current_balance = 0.0
                        close_position(bar_close, current_time, reason="LIQUIDATED")
                    else:
                        self.current_balance -= funding_cost
                        accumulated_funding += funding_cost

            # 4. In same_close mode, execute signal immediately at bar close
            if self.execution_timing == "same_close":
                apply_signal(
                    int(signals[i]),
                    exec_ref_price=bar_close,
                    current_time=current_time,
                    regime_price=bar_close,
                    regime_ma_val=float(regime_ma[i]),
                )

            # 5. Mark-to-market equity at bar close (after all actions on bar i)
            unrealized_pnl = 0.0
            if position == 1:
                unrealized_pnl = (bar_close - entry_price) * position_units
            elif position == -1:
                unrealized_pnl = (entry_price - bar_close) * position_units

            current_equity = max(self.current_balance + unrealized_pnl, 0.0)
            benchmark_equity = self.initial_capital * (bar_close / first_eval_close)
            self.equity_curve.append(
                {
                    "timestamp": str(pd.Timestamp(current_time)),
                    "equity": float(current_equity),
                    "close": float(bar_close),
                    "benchmark_equity": float(benchmark_equity),
                }
            )

            # Queue bar i's signal for bar i+1 open
            if self.execution_timing == "next_open":
                pending_signal = int(signals[i])
                pending_regime_price = bar_close
                pending_regime_ma = float(regime_ma[i])

        # Close any open position at end of simulation and reconcile last equity point
        if position != 0:
            last_price = float(closes[-1])
            last_time = timestamps[-1]
            close_exec = self._execution_price(last_price, -position)
            close_position(close_exec, last_time, reason="EOD")
            if self.equity_curve:
                self.equity_curve[-1]["equity"] = float(self.current_balance)

        self.status = "COMPLETED"
        if opened_positions == 0:
            logger.warning(
                "[Backtest] No positions opened. Possible causes: all signals are 0, "
                "signals blocked by regime filter/direction, or insufficient data for indicators."
            )
        logger.info(
            "[Backtest] Completed. final_balance=%.2f trades=%s blocked_longs=%s blocked_shorts=%s",
            self.current_balance,
            len(self.trade_log),
            regime_blocked_longs,
            regime_blocked_shorts,
        )
        return self.current_balance
