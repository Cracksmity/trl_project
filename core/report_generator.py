import math
import pandas as pd
import numpy as np
from typing import List, Dict, Any, Optional

# Seconds per Gregorian year (mean tropical year approximation for 24/7 crypto annualization).
_SECONDS_PER_YEAR = 365.25 * 24 * 3600


def infer_periods_per_year(timestamps: pd.Series) -> float:
    """
    Estimate bar frequency from median delta-t between sorted timestamps.
    Detects 5-day equity calendars (~252 trading days/yr) vs 24/7 crypto calendars (365.25 days/yr).
    Returns equivalent bars per year for Sharpe/Sortino sqrt annualization (min 1).
    """
    ts = pd.to_datetime(timestamps, errors="coerce", utc=True).dropna()
    if len(ts) < 2:
        return 365.25
    ts_sorted = ts.sort_values()
    deltas_sec = ts_sorted.diff().dt.total_seconds().dropna()
    deltas_sec = deltas_sec[deltas_sec > 0]
    if deltas_sec.empty:
        return 365.25
    median_sec = float(deltas_sec.median())
    if median_sec <= 0:
        return 365.25

    # Detect weekday-only daily equities (e.g. VTI, NFLX) vs 24/7 crypto daily bars
    if 80_000 <= median_sec <= 92_000 and len(ts_sorted) >= 20:
        weekend_ratio = float((ts_sorted.dt.dayofweek >= 5).mean())
        if weekend_ratio < 0.02:
            return 252.0

    periods = _SECONDS_PER_YEAR / median_sec
    return max(float(periods), 1.0)


def _extract_closed_trades(trade_log: pd.DataFrame) -> pd.DataFrame:
    """
    Return only closed round-trip exit rows from trade_log.
    Supports both the enriched schema (`event == 'EXIT'` / `net_pnl`) and legacy logs
    (where entry actions are 'BUY' and 'SHORT' and exit actions are everything else).
    """
    if trade_log.empty:
        return pd.DataFrame()
    if "event" in trade_log.columns and trade_log["event"].notna().any():
        exits = trade_log[trade_log["event"] == "EXIT"].copy()
        if not exits.empty:
            return exits
    if "action" in trade_log.columns:
        return trade_log[~trade_log["action"].isin(["BUY", "SHORT"])].copy()
    return trade_log.copy()


def _safe_round(value: float, decimals: int = 2, fallback: float = 0.0) -> float:
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(fv):
        return fallback
    return round(fv, decimals)


class ReportGenerator:
    """
    Consumes output from BacktestEngine to calculate institutional metrics and generate reports.
    """

    def __init__(
        self,
        engine_output: List[Dict[str, Any]],
        initial_capital: float = 10000.0,
        trade_log: Optional[List[Dict[str, Any]]] = None,
    ):
        self.equity_curve = pd.DataFrame(engine_output)
        self.initial_capital = float(initial_capital)
        self.trade_log = pd.DataFrame(trade_log) if trade_log else pd.DataFrame()
        self.metrics: Dict[str, Any] = {}
        self.monthly_returns: List[Dict[str, Any]] = []
        self.periods_per_year: Optional[float] = None

    def calculate_metrics(self) -> Dict[str, Any]:
        """
        Calculates Total Return, Annualized Return, Buy & Hold Return, Excess Return,
        Sharpe Ratio, Sortino Ratio, Calmar Ratio, Max Drawdown, Win Rate, Profit Factor,
        Total Trades, Total Fees, and Monthly Returns.
        """
        if self.equity_curve.empty:
            self.periods_per_year = None
            return self.metrics

        self.equity_curve["timestamp"] = pd.to_datetime(
            self.equity_curve["timestamp"], errors="coerce", utc=True
        )
        self.equity_curve = self.equity_curve.dropna(subset=["timestamp"]).reset_index(drop=True)
        if self.equity_curve.empty:
            self.periods_per_year = None
            return self.metrics

        self.periods_per_year = infer_periods_per_year(self.equity_curve["timestamp"])

        equity_series = pd.to_numeric(self.equity_curve["equity"], errors="coerce").ffill().fillna(self.initial_capital)
        self.equity_curve["equity"] = equity_series

        # Periodic returns (prepend initial_capital so bar-0 return is captured cleanly)
        prev_equity = equity_series.shift(1).fillna(self.initial_capital)
        with np.errstate(divide="ignore", invalid="ignore"):
            pct = (equity_series - prev_equity) / prev_equity.replace(0, np.nan)
        pct = pct.replace([np.inf, -np.inf], np.nan).fillna(0.0)
        self.equity_curve["pct_change"] = pct

        final_equity = float(equity_series.iloc[-1])

        # -- Total Return --
        total_return = (
            (final_equity - self.initial_capital) / self.initial_capital
            if self.initial_capital > 0
            else 0.0
        )

        # -- Buy & Hold Benchmark Return --
        buy_hold_return = 0.0
        if "close" in self.equity_curve.columns:
            closes = pd.to_numeric(self.equity_curve["close"], errors="coerce").dropna()
            if len(closes) >= 2 and float(closes.iloc[0]) > 0:
                buy_hold_return = (float(closes.iloc[-1]) / float(closes.iloc[0])) - 1.0
        excess_return = total_return - buy_hold_return

        # -- Sharpe Ratio --
        mean_return = float(pct.mean())
        std_return = float(pct.std(ddof=1)) if len(pct) > 1 else 0.0
        if std_return > 0 and math.isfinite(std_return):
            sharpe_ratio = (mean_return / std_return) * math.sqrt(self.periods_per_year)
        else:
            sharpe_ratio = 0.0

        # -- Sortino Ratio (downside deviation only) --
        downside = np.minimum(pct.to_numpy(dtype=float), 0.0)
        downside_dev = float(np.sqrt(np.mean(downside ** 2)))
        if downside_dev > 0 and math.isfinite(downside_dev):
            sortino_ratio = (mean_return / downside_dev) * math.sqrt(self.periods_per_year)
        else:
            sortino_ratio = 0.0

        # -- Max Drawdown (include initial_capital as starting peak) --
        peak_series = pd.concat(
            [pd.Series([self.initial_capital]), equity_series], ignore_index=True
        ).cummax().iloc[1:].reset_index(drop=True)
        with np.errstate(divide="ignore", invalid="ignore"):
            drawdowns = (equity_series - peak_series) / peak_series.replace(0, np.nan)
        drawdowns = drawdowns.replace([np.inf, -np.inf], np.nan).fillna(0.0)
        max_drawdown = float(min(drawdowns.min(), 0.0))

        # -- Annualized Return (safe against total loss and tiny windows) --
        elapsed_sec = float(
            (self.equity_curve["timestamp"].iloc[-1] - self.equity_curve["timestamp"].iloc[0]).total_seconds()
        )
        elapsed_days = elapsed_sec / 86400.0
        if elapsed_days >= 1.0:
            growth = 1.0 + total_return
            if growth <= 0.0:
                annualized_return = -1.0
            else:
                exponent = 365.25 / elapsed_days
                try:
                    # Prevent overflow on tiny durations with large returns
                    log_ann = math.log(growth) * exponent
                    if log_ann > 20.0:
                        annualized_return = math.exp(20.0) - 1.0
                    elif log_ann < -20.0:
                        annualized_return = -1.0
                    else:
                        annualized_return = math.exp(log_ann) - 1.0
                except (OverflowError, ValueError):
                    annualized_return = 0.0
        else:
            annualized_return = total_return

        # -- Calmar Ratio --
        drawdown_abs = abs(max_drawdown)
        if drawdown_abs > 0:
            calmar_ratio = annualized_return / drawdown_abs
        else:
            calmar_ratio = 0.0

        # -- Round-Trip Trade Metrics (Win Rate, Profit Factor, Total Trades, Fees) --
        win_rate = 0.0
        profit_factor = 0.0
        total_trades = 0
        total_fees = 0.0
        avg_win = 0.0
        avg_loss = 0.0

        if not self.trade_log.empty:
            if "fee" in self.trade_log.columns:
                total_fees = float(pd.to_numeric(self.trade_log["fee"], errors="coerce").fillna(0.0).sum())
            else:
                # Legacy estimate: open fees were negative pnl on BUY/SHORT
                if "action" in self.trade_log.columns and "pnl" in self.trade_log.columns:
                    opens = self.trade_log[self.trade_log["action"].isin(["BUY", "SHORT"])]
                    total_fees = float((-pd.to_numeric(opens["pnl"], errors="coerce").fillna(0.0)).sum()) * 2.0

            closed_trades = _extract_closed_trades(self.trade_log)
            total_trades = int(len(closed_trades))
            if total_trades > 0:
                pnl_col = "net_pnl" if ("net_pnl" in closed_trades.columns and closed_trades["net_pnl"].notna().any()) else "pnl"
                rt_pnls = pd.to_numeric(closed_trades[pnl_col], errors="coerce").fillna(0.0)
                wins = rt_pnls[rt_pnls > 0]
                losses = rt_pnls[rt_pnls < 0]
                win_rate = float(len(wins)) / float(total_trades)
                gross_profit = float(wins.sum()) if len(wins) else 0.0
                gross_loss = float(abs(losses.sum())) if len(losses) else 0.0
                if gross_loss > 0:
                    profit_factor = gross_profit / gross_loss
                elif gross_profit > 0:
                    profit_factor = 99.99
                avg_win = float(wins.mean()) if len(wins) else 0.0
                avg_loss = float(losses.mean()) if len(losses) else 0.0

        # -- Monthly Returns (including the first month relative to initial_capital) --
        df_monthly = (
            self.equity_curve.set_index("timestamp")["equity"]
            .resample("ME")
            .last()
            .dropna()
        )
        monthly_list: List[Dict[str, Any]] = []
        prev_val = self.initial_capital
        for idx, val in df_monthly.items():
            cur_val = float(val)
            m_ret = ((cur_val - prev_val) / prev_val * 100.0) if prev_val > 0 else 0.0
            monthly_list.append(
                {
                    "month": idx.strftime("%Y-%m"),
                    "return": _safe_round(m_ret, 2),
                }
            )
            prev_val = cur_val
        self.monthly_returns = monthly_list

        self.metrics = {
            "Total Return": _safe_round(total_return * 100.0, 2),
            "Annualized Return": _safe_round(annualized_return * 100.0, 2),
            "Buy & Hold Return": _safe_round(buy_hold_return * 100.0, 2),
            "Excess Return": _safe_round(excess_return * 100.0, 2),
            "Sharpe Ratio": _safe_round(sharpe_ratio, 2),
            "Sortino Ratio": _safe_round(sortino_ratio, 2),
            "Calmar Ratio": _safe_round(calmar_ratio, 2),
            "Max Drawdown": _safe_round(max_drawdown * 100.0, 2),
            "Final Equity": _safe_round(final_equity, 2),
            "Win Rate": _safe_round(win_rate * 100.0, 2),
            "Profit Factor": _safe_round(profit_factor, 2),
            "Total Trades": total_trades,
            "Total Fees": _safe_round(total_fees, 2),
            "Avg Win": _safe_round(avg_win, 2),
            "Avg Loss": _safe_round(avg_loss, 2),
        }

        return self.metrics

    def generate_html_report(self) -> str:
        """
        Generates a static HTML report string containing metrics and configuration.
        """
        metrics_html = "".join([f"<li><strong>{k}:</strong> {v}</li>" for k, v in self.metrics.items()])
        trades_html = ""
        if not self.trade_log.empty:
            for _, t in self.trade_log.tail(20).iterrows():
                pnl_val = t.get("net_pnl", t.get("pnl", 0.0))
                if pd.isna(pnl_val):
                    pnl_val = t.get("pnl", 0.0)
                trades_html += (
                    f"<tr><td>{t['timestamp']}</td><td>{t['action']}</td>"
                    f"<td>{t['price']}</td><td>{pnl_val}</td></tr>"
                )

        html = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <title>TRL Backtest Report</title>
            <style>
                body {{ font-family: Arial, sans-serif; margin: 40px; background-color: #f4f4f9; color: #333; }}
                h1, h2 {{ color: #2c3e50; }}
                .card {{ background: #fff; padding: 20px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); margin-bottom: 20px; }}
                ul {{ list-style-type: none; padding: 0; }}
                li {{ padding: 8px 0; border-bottom: 1px solid #eee; }}
                table {{ width: 100%; border-collapse: collapse; margin-top: 10px; }}
                th, td {{ padding: 10px; text-align: left; border-bottom: 1px solid #ddd; }}
                th {{ background-color: #2c3e50; color: white; }}
            </style>
        </head>
        <body>
            <h1>Trading Research Lab - Performance Report</h1>

            <div class="card">
                <h2>Key Metrics</h2>
                <ul>{metrics_html}</ul>
            </div>

            <div class="card">
                <h2>Recent Trades (Last 20)</h2>
                <table>
                    <thead>
                        <tr><th>Time</th><th>Action</th><th>Price</th><th>PnL</th></tr>
                    </thead>
                    <tbody>
                        {trades_html}
                    </tbody>
                </table>
            </div>
        </body>
        </html>
        """
        return html
