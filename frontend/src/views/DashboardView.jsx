import { useMemo } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Scatter,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { BarChart2, Code, Database, Settings } from 'lucide-react';
import { apiUrl } from '../utils/api';
import { formatTooltipTimestamp } from '../utils/strategyHelpers';

export default function DashboardView({ results, onNavigateTab }) {
  const tradeOverlayChartData = useMemo(() => {
    const curve = results?.equity_curve;
    if (!Array.isArray(curve) || curve.length === 0) return [];
    const trades = Array.isArray(results?.trade_log) ? results.trade_log : [];
    const byTs = new Map();
    for (const t of trades) {
      const ms = Date.parse(t.timestamp);
      const key = Number.isFinite(ms) ? ms : String(t.timestamp);
      let entry = byTs.get(key);
      if (!entry) {
        entry = { buy: false, sell: false };
        byTs.set(key, entry);
      }
      const act = String(t.action || '');
      if (act.includes('BUY') || act.includes('COVER')) entry.buy = true;
      else entry.sell = true;
    }
    return curve.map((pt) => {
      const ms = Date.parse(pt.timestamp);
      const key = Number.isFinite(ms) ? ms : String(pt.timestamp);
      const hit = byTs.get(key);
      return {
        ...pt,
        buy_marker: hit?.buy ? pt.close : null,
        sell_marker: hit?.sell ? pt.close : null,
      };
    });
  }, [results]);

  return (
    <div className="animate-fade-in">
      <h1>Performance Dashboard</h1>

      {!results ? (
        <section className="glass-panel onboarding-panel" aria-labelledby="onboarding-title">
          <BarChart2 size={40} color="var(--text-secondary)" aria-hidden="true" />
          <h2 id="onboarding-title" className="mt-sm">
            Welcome to Trading Research Lab
          </h2>
          <p className="onboarding-panel__desc">
            Follow these steps to run your first backtest:
          </p>
          <div className="onboarding-grid">
            <button
              type="button"
              className="onboarding-card"
              onClick={() => onNavigateTab('ingestion')}
            >
              <span className="onboarding-card__icon" aria-hidden="true">
                <Database size={26} color="var(--accent-purple)" />
              </span>
              <span className="onboarding-card__title">1. Load Data</span>
              <span className="onboarding-card__desc">Upload a CSV or use a cached dataset</span>
            </button>
            <button
              type="button"
              className="onboarding-card"
              onClick={() => onNavigateTab('strategy')}
            >
              <span className="onboarding-card__icon" aria-hidden="true">
                <Code size={26} color="var(--accent-indigo-text)" />
              </span>
              <span className="onboarding-card__title">2. Design Strategy</span>
              <span className="onboarding-card__desc">Code your logic or pick a template</span>
            </button>
            <button
              type="button"
              className="onboarding-card"
              onClick={() => onNavigateTab('backtest')}
            >
              <span className="onboarding-card__icon" aria-hidden="true">
                <Settings size={26} color="var(--accent-green-text)" />
              </span>
              <span className="onboarding-card__title">3. Launch Backtest</span>
              <span className="onboarding-card__desc">Configure parameters and execute</span>
            </button>
          </div>
        </section>
      ) : (
        <>
          <div className="section-header-bar">
            <h2>Execution Results</h2>
            {results.backtest_id && (
              <a
                href={apiUrl(`/api/export/${results.backtest_id}`)}
                target="_blank"
                rel="noopener noreferrer"
                className="btn-export-purple"
              >
                Export HTML Report
              </a>
            )}
          </div>

          <section aria-label="Key performance metrics" className="metrics-grid">
            <div className="metric-card metric-card--primary">
              <span className="metric-label">Final Equity</span>
              <span className="metric-value">${results.metrics?.['Final Equity']?.toFixed(2)}</span>
            </div>
            <div
              className={`metric-card${Number(results.metrics?.['Total Return'] ?? 0) < 0 ? ' negative' : ''}`}
            >
              <span className="metric-label">Total Return</span>
              <span className="metric-value">
                {Number(results.metrics?.['Total Return'] ?? 0) > 0 ? '+' : ''}
                {results.metrics?.['Total Return']?.toFixed(2)}%
              </span>
            </div>
            {results.metrics?.['Buy & Hold Return'] != null && (
              <div className="metric-card">
                <span className="metric-label">Buy &amp; Hold</span>
                <span className="metric-value">
                  {results.metrics['Buy & Hold Return'].toFixed(2)}%
                </span>
                {results.metrics?.['Excess Return'] != null && (
                  <span
                    className={`metric-sub ${
                      results.metrics['Excess Return'] >= 0
                        ? 'metric-sub--positive'
                        : 'metric-sub--negative'
                    }`}
                  >
                    Alpha: {results.metrics['Excess Return'] >= 0 ? '+' : ''}
                    {results.metrics['Excess Return'].toFixed(2)}%
                  </span>
                )}
              </div>
            )}
            <div className="metric-card">
              <span className="metric-label">Ann. Return</span>
              <span className="metric-value">
                {results.metrics?.['Annualized Return']?.toFixed(2)}%
              </span>
            </div>
            <div className="metric-card">
              <span className="metric-label">Sharpe Ratio</span>
              <span className="metric-value">
                {results.metrics?.['Sharpe Ratio']?.toFixed(2)}
              </span>
              {results.metrics?.['Sortino Ratio'] != null && (
                <span className="metric-sub">
                  Sortino: {results.metrics['Sortino Ratio'].toFixed(2)}
                </span>
              )}
            </div>
            <div className="metric-card negative">
              <span className="metric-label">Max Drawdown</span>
              <span className="metric-value">
                {results.metrics?.['Max Drawdown']?.toFixed(2)}%
              </span>
            </div>
            <div className="metric-card">
              <span className="metric-label">Win Rate</span>
              <span className="metric-value">{results.metrics?.['Win Rate']?.toFixed(2)}%</span>
              {results.metrics?.['Total Trades'] != null && (
                <span className="metric-sub">
                  {results.metrics['Total Trades']} round-trips
                </span>
              )}
            </div>
            {results.metrics?.['Profit Factor'] != null && (
              <div className="metric-card">
                <span className="metric-label">Profit Factor</span>
                <span className="metric-value">
                  {results.metrics['Profit Factor'].toFixed(2)}
                </span>
                {results.metrics?.['Total Fees'] != null && (
                  <span className="metric-sub">
                    Fees: ${results.metrics['Total Fees'].toFixed(2)}
                  </span>
                )}
              </div>
            )}
          </section>

          <div className="analytics-row analytics-row--weighted mb-lg">
            <figure className="glass-panel chart-figure">
              <h3>Equity Curve vs Buy &amp; Hold</h3>
              {results.series_truncated && (
                <figcaption className="chart-figure__caption">
                  The chart uses a sampled subset of points to reduce payload size; metrics reflect the full simulation.
                </figcaption>
              )}
              <div className="chart-box">
                <ResponsiveContainer>
                  <LineChart data={results.equity_curve}>
                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                    <XAxis dataKey="timestamp" stroke="var(--text-secondary)" tick={{ fontSize: 12 }} />
                    <YAxis stroke="var(--text-secondary)" domain={['auto', 'auto']} tick={{ fontSize: 12 }} />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: 'var(--bg-secondary)',
                        border: '1px solid var(--border-glass)',
                      }}
                      formatter={(value, name) => {
                        if (name === 'Strategy Equity' || name === 'equity') {
                          return [`$${Number(value).toFixed(2)}`, 'Strategy Equity'];
                        }
                        if (name === 'Buy & Hold' || name === 'benchmark_equity') {
                          return [`$${Number(value).toFixed(2)}`, 'Buy & Hold'];
                        }
                        return [value, name];
                      }}
                      labelFormatter={formatTooltipTimestamp}
                    />
                    <Legend />
                    <Line
                      type="monotone"
                      dataKey="equity"
                      name="Strategy Equity"
                      stroke="var(--accent-indigo)"
                      strokeWidth={2.2}
                      dot={false}
                    />
                    {results.equity_curve?.[0]?.benchmark_equity != null && (
                      <Line
                        type="monotone"
                        dataKey="benchmark_equity"
                        name="Buy & Hold"
                        stroke="#94a3b8"
                        strokeWidth={1.6}
                        strokeDasharray="5 5"
                        dot={false}
                      />
                    )}
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </figure>

            <figure className="glass-panel chart-figure">
              <h3>Monthly Returns (%)</h3>
              <figcaption className="visually-hidden">
                Bar chart showing monthly percentage returns for the executed backtest.
              </figcaption>
              <div className="chart-box">
                <ResponsiveContainer>
                  <BarChart data={results.monthly_returns}>
                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                    <XAxis dataKey="month" stroke="var(--text-secondary)" tick={{ fontSize: 12 }} />
                    <YAxis stroke="var(--text-secondary)" tick={{ fontSize: 12 }} />
                    <Tooltip
                      cursor={{ fill: 'rgba(255,255,255,0.05)' }}
                      contentStyle={{
                        backgroundColor: 'var(--bg-secondary)',
                        border: '1px solid var(--border-glass)',
                      }}
                      labelStyle={{ color: '#f8fafc' }}
                      itemStyle={{ color: '#f8fafc' }}
                      formatter={(value, name) => [Number(value).toFixed(2), name]}
                    />
                    <Bar dataKey="return">
                      {results.monthly_returns?.map((entry, index) => (
                        <Cell
                          key={`cell-${index}`}
                          fill={entry.return >= 0 ? 'var(--accent-green)' : 'var(--accent-red)'}
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </figure>
          </div>

          <figure className="glass-panel chart-figure">
            <h3>Asset Price &amp; Trade Execution</h3>
            <figcaption className="chart-figure__caption">
              Close price curve overlaid with Buy/Cover and Sell/Short execution markers.
            </figcaption>
            <div className="chart-box chart-box--tall">
              <ResponsiveContainer>
                <ComposedChart data={tradeOverlayChartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                  <XAxis dataKey="timestamp" stroke="var(--text-secondary)" tick={{ fontSize: 12 }} />
                  <YAxis stroke="var(--text-secondary)" domain={['auto', 'auto']} tick={{ fontSize: 12 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: 'var(--bg-secondary)',
                      border: '1px solid var(--border-glass)',
                    }}
                    labelFormatter={formatTooltipTimestamp}
                  />
                  <Legend />
                  <Line
                    type="monotone"
                    dataKey="close"
                    stroke="#94a3b8"
                    strokeWidth={1.5}
                    dot={false}
                    name="Asset Price"
                  />
                  <Scatter dataKey="buy_marker" fill="var(--accent-green)" name="Buy/Cover" />
                  <Scatter dataKey="sell_marker" fill="var(--accent-red)" name="Sell/Short" />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          </figure>
        </>
      )}
    </div>
  );
}
