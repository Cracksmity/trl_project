import pandas as pd
import numpy as np
from typing import List, Dict, Any, Optional

# Seconds per Gregorian year (mean tropical year approximation for annualization).
_SECONDS_PER_YEAR = 365.25 * 24 * 3600


def infer_periods_per_year(timestamps: pd.Series) -> float:
    """
    Estimate bar frequency from median delta-t between sorted timestamps.
    Returns equivalent bars per year for Sharpe sqrt annualization (min 1).
    """
    ts = pd.to_datetime(timestamps, errors="coerce", utc=True).dropna()
    if len(ts) < 2:
        return 252.0
    deltas_sec = ts.sort_values().diff().dt.total_seconds().dropna()
    deltas_sec = deltas_sec[deltas_sec > 0]
    if deltas_sec.empty:
        return 252.0
    median_sec = float(deltas_sec.median())
    if median_sec <= 0:
        return 252.0
    periods = _SECONDS_PER_YEAR / median_sec
    return max(float(periods), 1.0)


class ReportGenerator:
    """
    Consumes output from BacktestEngine to calculate metrics and generate reports.
    """
    def __init__(self, engine_output: List[Dict[str, Any]], initial_capital: float = 10000.0, trade_log: List[Dict[str, Any]] = None):
        self.equity_curve = pd.DataFrame(engine_output) # From engine.equity_curve
        self.initial_capital = initial_capital
        self.trade_log = pd.DataFrame(trade_log) if trade_log else pd.DataFrame()
        self.metrics = {}
        self.monthly_returns = []
        self.periods_per_year: Optional[float] = None

    def calculate_metrics(self):
        """
        Calculates Sharpe Ratio, Max Drawdown, Total Return.
        """
        if self.equity_curve.empty:
            self.periods_per_year = None
            return self.metrics

        # Convert timestamp to datetime if not already
        self.equity_curve['timestamp'] = pd.to_datetime(self.equity_curve['timestamp'])
        self.periods_per_year = infer_periods_per_year(self.equity_curve["timestamp"])

        # Calculate periodic returns
        self.equity_curve['pct_change'] = self.equity_curve['equity'].pct_change()
        self.equity_curve['pct_change'] = self.equity_curve['pct_change'].fillna(0)

        final_equity = self.equity_curve['equity'].iloc[-1]
        
        # -- Total Return --
        total_return = (final_equity - self.initial_capital) / self.initial_capital
        
        # -- Sharpe Ratio --
        # Assuming proxy risk-free rate = 0; annualize using inferred bar frequency.
        mean_return = self.equity_curve['pct_change'].mean()
        std_return = self.equity_curve['pct_change'].std()
        
        if std_return > 0:
            sharpe_ratio = (mean_return / std_return) * np.sqrt(self.periods_per_year)
        else:
            sharpe_ratio = 0.0

        # -- Max Drawdown --
        cumulative_max = self.equity_curve['equity'].cummax()
        drawdowns = (self.equity_curve['equity'] - cumulative_max) / cumulative_max
        max_drawdown = drawdowns.min()
        
        # -- Annualized Return --
        days = (self.equity_curve['timestamp'].iloc[-1] - self.equity_curve['timestamp'].iloc[0]).days
        if days > 0:
            annualized_return = (1 + total_return) ** (365.25 / days) - 1
        else:
            annualized_return = 0.0
            
        # -- Calmar Ratio --
        drawdown_abs = abs(max_drawdown)
        if drawdown_abs > 0:
            calmar_ratio = annualized_return / drawdown_abs
        else:
            calmar_ratio = 0.0

        # -- Win Rate --
        win_rate = 0.0
        if not self.trade_log.empty:
            winning_trades = len(self.trade_log[self.trade_log['pnl'] > 0])
            total_trades = len(self.trade_log)
            if total_trades > 0:
                win_rate = winning_trades / total_trades
                
        # -- Monthly Returns --
        df_monthly = self.equity_curve.set_index('timestamp').resample('ME').last()
        df_monthly['monthly_return'] = df_monthly['equity'].pct_change()
        df_monthly.dropna(subset=['monthly_return'], inplace=True)
        self.monthly_returns = [
            {'month': idx.strftime('%Y-%m'), 'return': round(val * 100, 2)}
            for idx, val in df_monthly['monthly_return'].items()
        ]

        self.metrics = {
            'Total Return': round(total_return * 100, 2),
            'Annualized Return': round(annualized_return * 100, 2),
            'Sharpe Ratio': round(sharpe_ratio, 2),
            'Calmar Ratio': round(calmar_ratio, 2),
            'Max Drawdown': round(max_drawdown * 100, 2),
            'Final Equity': round(final_equity, 2),
            'Win Rate': round(win_rate * 100, 2)
        }
        
        return self.metrics



    def generate_html_report(self) -> str:
        """
        Generates a static HTML report string containing metrics and configuration.
        """
        metrics_html = "".join([f"<li><strong>{k}:</strong> {v}</li>" for k,v in self.metrics.items()])
        trades_html = ""
        if not self.trade_log.empty:
            for _, t in self.trade_log.tail(20).iterrows():
                trades_html += f"<tr><td>{t['timestamp']}</td><td>{t['action']}</td><td>{t['price']}</td><td>{t['pnl']}</td></tr>"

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
