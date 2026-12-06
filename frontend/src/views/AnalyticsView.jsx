import { useMemo, useRef } from 'react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from 'recharts';
import LoadingSpinner from '../components/LoadingSpinner';
import { handleTablistKeyDown } from '../utils/dialogHelpers';

function getHeatmapColor(val) {
  if (val === 1.0) return '#1e293b';
  if (val > 0.5) return `rgba(220, 38, 38, ${Math.min(0.92, Math.max(0.45, val))})`;
  if (val < -0.5) return `rgba(5, 150, 105, ${Math.min(0.92, Math.max(0.45, Math.abs(val)))})`;
  return `rgba(37, 99, 235, ${Math.min(0.85, Math.max(0.35, 1 - Math.abs(val)))})`;
}

export default function AnalyticsView({
  analyticsData,
  analyticsLoading,
  analyticsError,
  analyticsPanel,
  setAnalyticsPanel,
  portfolioStrategies,
  portfolioWeights,
  setPortfolioWeights,
  onRetryAnalytics,
  onOpenPortfolioSettings,
}) {
  const tabRefs = useRef({});

  const tabs = useMemo(
    () => [
      { id: 'scatter', label: 'Risk vs return' },
      {
        id: 'correlation',
        label:
          (analyticsData?.excluded_strategies?.length ?? 0) > 0
            ? `Correlations (${analyticsData.excluded_strategies.length} hidden)`
            : 'Correlations',
      },
      { id: 'portfolio', label: 'Portfolio' },
      { id: 'monte', label: 'Monte Carlo' },
    ],
    [analyticsData?.excluded_strategies?.length],
  );

  const portfolioSimData = useMemo(() => {
    const curves = analyticsData?.portfolio_curves;
    if (!Array.isArray(curves) || curves.length === 0) return [];
    const activeEntries = Object.entries(portfolioWeights).filter(([, w]) => Number(w) > 0);
    const totalWeight = activeEntries.reduce((acc, [, w]) => acc + Number(w), 0);
    if (totalWeight <= 0) {
      return curves.map((pt) => ({ step: pt.step, portfolioEquity: 10000 }));
    }
    return curves.map((pt) => {
      let combined = 0;
      for (const [strat, w] of activeEntries) {
        const val = Number(pt[strat] ?? 10000);
        combined += val * (Number(w) / totalWeight);
      }
      return { step: pt.step, portfolioEquity: Number(combined.toFixed(2)) };
    });
  }, [analyticsData, portfolioWeights]);

  return (
    <div className="animate-fade-in analytics-grid-main">
      <h1>Advanced Portfolio Analytics</h1>

      <div className="analytics-toolbar">
        <span className="analytics-toolbar__summary">
          {analyticsData?.portfolio_strategies?.length ?? portfolioStrategies.length ?? 0} strategies
          {(analyticsData?.excluded_strategies?.length ?? 0) > 0 && (
            <> · {analyticsData.excluded_strategies.length} hidden from matrix</>
          )}
        </span>
        <button type="button" className="btn-secondary" onClick={onOpenPortfolioSettings}>
          Manage portfolio
        </button>
      </div>

      {analyticsLoading ? (
        <div className="loading-state-center" role="status" aria-live="polite">
          <LoadingSpinner label="Aggregating portfolio metrics" size="lg" />
          <p>Aggregating Metrics…</p>
        </div>
      ) : analyticsError ? (
        <div className="glass-panel loading-state-center" role="alert">
          <p className="error-banner__title">{analyticsError}</p>
          <button type="button" className="btn-primary btn-primary--compact" onClick={onRetryAnalytics}>
            Retry
          </button>
        </div>
      ) : !analyticsData ? (
        <div className="loading-state-center">
          <p>No analytics data yet. Run backtests to populate metrics.</p>
        </div>
      ) : (
        <>
          <div
            className="analytics-subtabs"
            role="tablist"
            aria-label="Analytics views"
            onKeyDown={(e) =>
              handleTablistKeyDown(e, tabs, analyticsPanel, setAnalyticsPanel, tabRefs)
            }
          >
            {tabs.map((t) => {
              const isSelected = analyticsPanel === t.id;
              return (
                <button
                  key={t.id}
                  ref={(el) => {
                    tabRefs.current[t.id] = el;
                  }}
                  id={`analytics-tab-${t.id}`}
                  type="button"
                  role="tab"
                  aria-selected={isSelected}
                  tabIndex={isSelected ? 0 : -1}
                  className="analytics-subtab"
                  onClick={() => setAnalyticsPanel(t.id)}
                >
                  {t.label}
                </button>
              );
            })}
          </div>

          {analyticsPanel === 'scatter' && (
            <div
              className="analytics-row analytics-row--single"
              role="tabpanel"
              aria-labelledby="analytics-tab-scatter"
            >
              <figure className="glass-panel chart-figure">
                <h2>Risk vs Return Quadrant</h2>
                <figcaption className="chart-figure__caption">
                  Max Drawdown (%) vs Annualized Return (%), sized by Sharpe Ratio.
                </figcaption>
                <div className="chart-box">
                  <ResponsiveContainer>
                    <ScatterChart margin={{ top: 20, right: 20, bottom: 20, left: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                      <XAxis
                        type="number"
                        dataKey="risk"
                        name="Max Drawdown (%)"
                        stroke="var(--text-secondary)"
                        tick={{ fontSize: 12 }}
                      />
                      <YAxis
                        type="number"
                        dataKey="return"
                        name="Annual Return (%)"
                        stroke="var(--text-secondary)"
                        tick={{ fontSize: 12 }}
                      />
                      <ZAxis type="number" dataKey="sharpe" range={[50, 400]} name="Sharpe Ratio" />
                      <Tooltip
                        cursor={{ strokeDasharray: '3 3' }}
                        contentStyle={{
                          backgroundColor: 'var(--bg-secondary)',
                          border: '1px solid var(--border-glass)',
                          borderRadius: '8px',
                        }}
                        formatter={(value, name) => [value, name]}
                      />
                      <Scatter name="Strategies" data={analyticsData.scatter} fill="var(--accent-indigo)" />
                    </ScatterChart>
                  </ResponsiveContainer>
                </div>
              </figure>
            </div>
          )}

          {analyticsPanel === 'correlation' && (
            <div
              className="analytics-row analytics-row--single"
              role="tabpanel"
              aria-labelledby="analytics-tab-correlation"
            >
              <section className="glass-panel" aria-labelledby="corr-matrix-heading">
                <h2 id="corr-matrix-heading">Correlation Matrix</h2>
                <p className="chart-figure__caption mt-sm mb-md">
                  Pearson correlation coefficients between saved portfolio strategies (−1 negative to +1 positive).
                </p>
                <div
                  className="table-wrapper scroll-surface"
                  role="region"
                  aria-labelledby="corr-matrix-heading"
                  tabIndex={0}
                >
                  <table className="heatmap-table">
                    <caption className="visually-hidden">
                      Pearson correlation matrix between portfolio strategies
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col">Strategy</th>
                        {analyticsData.portfolio_strategies.map((colName) => (
                          <th key={colName} scope="col">
                            {colName}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {analyticsData.portfolio_strategies.map((rowName) => (
                        <tr key={rowName}>
                          <th scope="row">{rowName}</th>
                          {analyticsData.portfolio_strategies.map((colName) => {
                            const cell = analyticsData.correlation.find(
                              (c) => c.x === rowName && c.y === colName,
                            );
                            const val = cell?.value ?? 0;
                            return (
                              <td
                                key={`${rowName}-${colName}`}
                                className="heatmap-cell"
                                style={{ backgroundColor: getHeatmapColor(val) }}
                              >
                                {cell?.value ?? '—'}
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          )}

          {analyticsPanel === 'portfolio' && (
            <div
              className="analytics-row analytics-row--single"
              role="tabpanel"
              aria-labelledby="analytics-tab-portfolio"
            >
              <section className="glass-panel" aria-labelledby="portfolio-sim-heading">
                <h2 id="portfolio-sim-heading">Portfolio Simulator</h2>
                <p className="chart-figure__caption mt-sm mb-md">
                  Assign relative capital weights to simulate an aggregated portfolio equity curve.
                </p>
                <div className="portfolio-sim-layout">
                  <div>
                    {analyticsData.portfolio_strategies.map((strat) => {
                      const inputId = `weight-${strat.replace(/[^a-zA-Z0-9_-]/g, '_')}`;
                      return (
                        <div key={strat} className="portfolio-weight-row">
                          <label htmlFor={inputId} className="field-hint" style={{ color: 'var(--text-primary)', fontSize: 'var(--text-sm)' }}>
                            {strat}
                          </label>
                          <input
                            id={inputId}
                            type="number"
                            min={0}
                            className="portfolio-weight-input"
                            value={portfolioWeights[strat] ?? 0}
                            onChange={(e) =>
                              setPortfolioWeights({
                                ...portfolioWeights,
                                [strat]: Number(e.target.value),
                              })
                            }
                          />
                        </div>
                      );
                    })}
                  </div>
                  <figure className="chart-figure">
                    <figcaption className="visually-hidden">
                      Simulated aggregated equity curve based on selected strategy weights.
                    </figcaption>
                    <div className="chart-box chart-box--medium">
                      <ResponsiveContainer>
                        <LineChart data={portfolioSimData}>
                          <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                          <XAxis dataKey="step" stroke="var(--text-secondary)" tick={false} />
                          <YAxis
                            stroke="var(--text-secondary)"
                            domain={['auto', 'auto']}
                            tick={{ fontSize: 12 }}
                          />
                          <Tooltip
                            contentStyle={{
                              backgroundColor: 'var(--bg-secondary)',
                              border: '1px solid var(--border-glass)',
                            }}
                          />
                          <Line
                            type="monotone"
                            dataKey="portfolioEquity"
                            stroke="var(--accent-green)"
                            strokeWidth={3}
                            dot={false}
                            name="Aggregated Equity"
                          />
                        </LineChart>
                      </ResponsiveContainer>
                    </div>
                  </figure>
                </div>
              </section>
            </div>
          )}

          {analyticsPanel === 'monte' && (
            <div
              className="analytics-row analytics-row--single"
              role="tabpanel"
              aria-labelledby="analytics-tab-monte"
            >
              <figure className="glass-panel chart-figure">
                <h2>Monte Carlo Simulations</h2>
                <figcaption className="chart-figure__caption">
                  20 simulated equity paths illustrating distribution spread from the 5th to 95th percentile.
                </figcaption>
                <div className="chart-box">
                  <ResponsiveContainer>
                    <LineChart data={analyticsData.monte_carlo}>
                      <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                      <XAxis dataKey="step" stroke="var(--text-secondary)" tick={false} />
                      <YAxis
                        stroke="var(--text-secondary)"
                        domain={['auto', 'auto']}
                        tick={{ fontSize: 12 }}
                      />
                      {Array.from({ length: 20 }).map((_, i) => (
                        <Line
                          key={i}
                          type="monotone"
                          dataKey={`path_${i}`}
                          stroke={i === 0 ? 'var(--accent-purple)' : 'rgba(167, 139, 250, 0.22)'}
                          strokeWidth={i === 0 ? 3 : 1}
                          dot={false}
                          isAnimationActive={false}
                        />
                      ))}
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </figure>
            </div>
          )}
        </>
      )}
    </div>
  );
}
