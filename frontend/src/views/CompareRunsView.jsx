import { useMemo } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { GitCompare } from 'lucide-react';
import LoadingSpinner from '../components/LoadingSpinner';

const CURVE_COLORS = ['#a78bfa', '#34d399', '#60a5fa', '#fbbf24', '#f87171'];

function DeltaBadge({ isBase, val, invertColor = false }) {
  if (isBase || val == null) {
    return <span className="delta-pill delta-pill--neutral">—</span>;
  }
  const num = Number(val);
  const isPos = invertColor ? num <= 0 : num >= 0;
  return (
    <span className={`delta-pill ${isPos ? 'delta-pill--positive' : 'delta-pill--negative'}`}>
      <span aria-hidden="true">{num > 0 ? '▲' : num < 0 ? '▼' : ''}</span>
      {num > 0 ? `+${val}` : val}
    </span>
  );
}

export default function CompareRunsView({
  historicalRuns,
  selectedRuns,
  comparisonData,
  isComparing,
  execStrategyFilter,
  setExecStrategyFilter,
  execFromDate,
  setExecFromDate,
  execToDate,
  setExecToDate,
  onApplyFilters,
  onToggleRunSelection,
  onOpenInDashboard,
  onDeleteExecution,
  onRunComparison,
  onClearAllExecutions,
  onExportComparisonCsv,
  onExportComparisonXlsx,
  demoMode = false,
}) {
  const filteredHistoricalRuns = useMemo(() => {
    const q = execStrategyFilter.trim().toLowerCase();
    return historicalRuns.filter((run) => {
      if (q && !(run.strategy_name ?? '').toLowerCase().includes(q)) return false;
      return true;
    });
  }, [historicalRuns, execStrategyFilter]);

  const compareBarData = useMemo(() => {
    if (!comparisonData?.executions?.length) return [];
    return comparisonData.executions.map((ex) => ({
      label: `#${ex.id}`,
      total_return: Number(ex.metrics?.total_return ?? 0),
      win_rate: Number(ex.metrics?.win_rate ?? 0),
    }));
  }, [comparisonData]);

  const compareWinners = useMemo(() => {
    if (!comparisonData?.executions?.length) return null;
    const exs = comparisonData.executions;
    let bestReturn = exs[0];
    let bestSharpe = exs[0];
    let lowestDD = exs[0];
    exs.forEach((ex) => {
      if (
        Number(ex.metrics?.total_return ?? -Infinity) >
        Number(bestReturn.metrics?.total_return ?? -Infinity)
      ) {
        bestReturn = ex;
      }
      if (
        Number(ex.metrics?.sharpe_ratio ?? -Infinity) >
        Number(bestSharpe.metrics?.sharpe_ratio ?? -Infinity)
      ) {
        bestSharpe = ex;
      }
      if (
        Math.abs(Number(ex.metrics?.max_drawdown ?? Infinity)) <
        Math.abs(Number(lowestDD.metrics?.max_drawdown ?? Infinity))
      ) {
        lowestDD = ex;
      }
    });
    return { bestReturn, bestSharpe, lowestDD };
  }, [comparisonData]);

  return (
    <div className="animate-fade-in">
      <h1>Compare Experiments</h1>
      <p className="page-subtitle">
        Analyze performance deltas across multiple historical executions.
      </p>

      <div className="compare-layout">
        <section
          className="glass-panel compare-layout__sidebar"
          aria-labelledby="historical-executions-heading"
        >
          <div className="compare-sidebar__header">
            <h2 id="historical-executions-heading" className="compare-sidebar__title">
              Historical Executions
            </h2>
            <div className="compare-sidebar__subtitle">
              Select 2 or more to compare
              {selectedRuns.length > 0 && (
                <span className="compare-selection-count">{selectedRuns.length} selected</span>
              )}
            </div>
          </div>

          <search>
            <form
              className="compare-filters"
              aria-label="Filter historical runs"
              onSubmit={(e) => {
                e.preventDefault();
                onApplyFilters();
              }}
            >
              <div className="compare-filters__title">
                <span aria-hidden="true">🔍</span> Filters
              </div>
              <div className="compare-filters__field">
                <label htmlFor="compare-filter-strategy">Strategy name</label>
                <input
                  id="compare-filter-strategy"
                  type="search"
                  placeholder="Contains…"
                  value={execStrategyFilter}
                  onChange={(e) => setExecStrategyFilter(e.target.value)}
                />
              </div>
              <div className="compare-filters__dates">
                <div className="compare-filters__field">
                  <label htmlFor="compare-filter-from">From</label>
                  <input
                    id="compare-filter-from"
                    type="date"
                    value={execFromDate}
                    onChange={(e) => setExecFromDate(e.target.value)}
                  />
                </div>
                <div className="compare-filters__field">
                  <label htmlFor="compare-filter-to">To</label>
                  <input
                    id="compare-filter-to"
                    type="date"
                    value={execToDate}
                    onChange={(e) => setExecToDate(e.target.value)}
                  />
                </div>
              </div>
              <button type="submit" className="btn-secondary w-full">
                Apply filters
              </button>
            </form>
          </search>

          <ul className="compare-sidebar__runs scroll-surface" aria-label="Saved backtest runs">
            {filteredHistoricalRuns.map((run, idx) => {
              const ret = Number(run.total_return ?? 0);
              const isSelected = selectedRuns.includes(run.id);
              const isNeg = ret < 0;
              const checkboxId = `compare-run-checkbox-${run.id}`;
              return (
                <li
                  key={run.id}
                  className={`compare-run-card${isNeg ? ' compare-run-card--negative' : ''}${isSelected ? ' compare-run-card--selected' : ''}`}
                  style={{ '--sibling-index': Math.min(idx, 8) }}
                >
                  <label htmlFor={checkboxId} className="compare-run-card__select-label">
                    <input
                      id={checkboxId}
                      type="checkbox"
                      className="compare-run-card__checkbox"
                      checked={isSelected}
                      onChange={() => onToggleRunSelection(run.id)}
                    />
                    <span className="compare-run-card__body">
                      <span className="compare-run-card__header">
                        <span className="compare-run-card__id">Run #{run.id}</span>
                        {run.strategy_name && (
                          <span className="compare-run-card__badge">{run.strategy_name}</span>
                        )}
                      </span>
                      <span className="compare-run-card__date">
                        {new Date(run.run_date).toLocaleString()}
                      </span>
                      <span className="compare-run-card__metrics">
                        <span
                          className={`compare-run-card__metric ${
                            ret >= 0
                              ? 'compare-run-card__metric--positive'
                              : 'compare-run-card__metric--negative'
                          }`}
                        >
                          <span aria-hidden="true">{ret >= 0 ? '▲ ' : '▼ '}</span>
                          {run.total_return}%
                        </span>
                        <span className="compare-run-card__metric compare-run-card__metric--muted">
                          Sharpe {run.sharpe_ratio}
                        </span>
                      </span>
                    </span>
                  </label>
                  <div className="compare-run-card__actions">
                    <button
                      type="button"
                      className="btn-outline"
                      onClick={() => onOpenInDashboard(run.id)}
                    >
                      Open in dashboard
                      <span className="visually-hidden"> (Run #{run.id})</span>
                    </button>
                    {!demoMode && (
                      <button
                        type="button"
                        className="btn-outline btn-outline--danger"
                        onClick={() => onDeleteExecution(run.id)}
                      >
                        Delete
                        <span className="visually-hidden"> Run #{run.id}</span>
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>

          <div className="compare-sidebar__footer">
            <button
              type="button"
              onClick={onRunComparison}
              disabled={selectedRuns.length < 2 || isComparing}
              className="btn-primary w-full"
            >
              {isComparing ? (
                <>
                  <LoadingSpinner label="Comparing selected runs" />
                  Comparing…
                </>
              ) : (
                `Compare Selected (${selectedRuns.length})`
              )}
            </button>
            {!demoMode && (
              <button
                type="button"
                className="btn-outline btn-outline--danger w-full"
                onClick={onClearAllExecutions}
              >
                Clear all run history
              </button>
            )}
          </div>
        </section>

        <div className="compare-layout__main">
          {!comparisonData ? (
            <section className="glass-panel compare-empty-premium" aria-labelledby="compare-empty-title">
              <div className="compare-empty-premium__icon" aria-hidden="true">
                <GitCompare size={28} color="var(--accent-indigo-text)" />
              </div>
              <h2 id="compare-empty-title" className="compare-empty-premium__title">
                Comparison Workspace
              </h2>
              <p className="compare-empty-premium__desc">
                Visualize performance deltas, overlaid equity curves, and identify winning strategies across runs.
              </p>
              <ol className="compare-empty-premium__steps">
                <li className="compare-empty-premium__step">
                  <span className="compare-empty-premium__step-num" aria-hidden="true">1</span>
                  Select runs
                </li>
                <li className="compare-empty-premium__step">
                  <span className="compare-empty-premium__step-num" aria-hidden="true">2</span>
                  Compare
                </li>
                <li className="compare-empty-premium__step">
                  <span className="compare-empty-premium__step-num" aria-hidden="true">3</span>
                  Analyze
                </li>
              </ol>
            </section>
          ) : (
            <div className="compare-results-enter">
              <div className="compare-header">
                <div className="compare-header__title">
                  <h2>Comparison Results</h2>
                  <span className="compare-selection-count">
                    {comparisonData.executions.length} runs
                  </span>
                </div>
                <div className="compare-header__exports">
                  <button
                    type="button"
                    className="btn-export-purple"
                    onClick={onExportComparisonCsv}
                  >
                    Export CSV
                  </button>
                  <button
                    type="button"
                    className="btn-export-green"
                    onClick={onExportComparisonXlsx}
                  >
                    Export Excel
                  </button>
                </div>
              </div>

              {compareWinners && (
                <div className="compare-kpi-strip">
                  <div className="compare-kpi-card" style={{ '--sibling-index': 1 }}>
                    <div className="compare-kpi-card__icon compare-kpi-card__icon--gold" aria-hidden="true">
                      🏆
                    </div>
                    <div className="compare-kpi-card__text">
                      <span className="compare-kpi-card__label">Best Return</span>
                      <span className="compare-kpi-card__value">
                        Run #{compareWinners.bestReturn.id} — {compareWinners.bestReturn.metrics?.total_return}%
                      </span>
                    </div>
                  </div>
                  <div className="compare-kpi-card" style={{ '--sibling-index': 2 }}>
                    <div className="compare-kpi-card__icon compare-kpi-card__icon--blue" aria-hidden="true">
                      📊
                    </div>
                    <div className="compare-kpi-card__text">
                      <span className="compare-kpi-card__label">Best Sharpe</span>
                      <span className="compare-kpi-card__value">
                        Run #{compareWinners.bestSharpe.id} — {compareWinners.bestSharpe.metrics?.sharpe_ratio}
                      </span>
                    </div>
                  </div>
                  <div className="compare-kpi-card" style={{ '--sibling-index': 3 }}>
                    <div className="compare-kpi-card__icon compare-kpi-card__icon--green" aria-hidden="true">
                      🛡️
                    </div>
                    <div className="compare-kpi-card__text">
                      <span className="compare-kpi-card__label">Lowest Drawdown</span>
                      <span className="compare-kpi-card__value">
                        Run #{compareWinners.lowestDD.id} — {compareWinners.lowestDD.metrics?.max_drawdown}%
                      </span>
                    </div>
                  </div>
                </div>
              )}

              <section className="glass-panel mb-lg" aria-labelledby="delta-metrics-heading">
                <h3 id="delta-metrics-heading" className="compare-chart-title">
                  <span className="compare-chart-title__dot" aria-hidden="true" />
                  Delta Metrics (vs Base Run #{comparisonData.executions[0].id})
                </h3>
                <div
                  className="table-wrapper scroll-surface"
                  role="region"
                  aria-labelledby="delta-metrics-heading"
                  tabIndex={0}
                >
                  <table className="compare-table">
                    <caption className="visually-hidden">
                      Performance comparison and deltas relative to base run #{comparisonData.executions[0].id}
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col">Run ID</th>
                        <th scope="col">Return (%)</th>
                        <th scope="col">Δ Ret</th>
                        <th scope="col">Δ Ret %</th>
                        <th scope="col">Sharpe</th>
                        <th scope="col">Δ Sharpe</th>
                        <th scope="col">Win%</th>
                        <th scope="col">Δ Win</th>
                        <th scope="col">DD</th>
                        <th scope="col">Δ DD</th>
                      </tr>
                    </thead>
                    <tbody>
                      {comparisonData.executions.map((ex) => {
                        const isBase = !ex.deltas;
                        return (
                          <tr key={ex.id} className={isBase ? 'compare-table__row--base' : ''}>
                            <th scope="row">
                              #{ex.id}
                              {isBase && <span className="base-badge">BASE</span>}
                            </th>
                            <td data-label="Return (%)">{ex.metrics.total_return}</td>
                            <td data-label="Δ Ret">
                              <DeltaBadge isBase={isBase} val={ex.deltas?.total_return} />
                            </td>
                            <td data-label="Δ Ret %">
                              {ex.deltas_pct ? (
                                <span className="field-hint">{ex.deltas_pct.total_return}%</span>
                              ) : (
                                <span className="delta-pill delta-pill--neutral">—</span>
                              )}
                            </td>
                            <td data-label="Sharpe">{ex.metrics.sharpe_ratio}</td>
                            <td data-label="Δ Sharpe">
                              <DeltaBadge isBase={isBase} val={ex.deltas?.sharpe_ratio} />
                            </td>
                            <td data-label="Win%">{ex.metrics.win_rate}</td>
                            <td data-label="Δ Win">
                              <DeltaBadge isBase={isBase} val={ex.deltas?.win_rate} />
                            </td>
                            <td data-label="DD">{ex.metrics.max_drawdown}</td>
                            <td data-label="Δ DD">
                              <DeltaBadge
                                isBase={isBase}
                                val={ex.deltas?.max_drawdown}
                                invertColor={false}
                              />
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </section>

              {compareBarData.length > 0 && (
                <figure className="glass-panel chart-figure mb-lg">
                  <h3 className="compare-chart-title">
                    <span className="compare-chart-title__dot" aria-hidden="true" />
                    Discrete Metrics by Run
                  </h3>
                  <figcaption className="visually-hidden">
                    Grouped bar chart comparing Total Return and Win Rate across selected runs.
                  </figcaption>
                  <div className="chart-box chart-box--medium">
                    <ResponsiveContainer>
                      <BarChart data={compareBarData} barCategoryGap="20%">
                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                        <XAxis dataKey="label" stroke="var(--text-secondary)" tick={{ fontSize: 12 }} />
                        <YAxis yAxisId="left" stroke="var(--text-secondary)" tick={{ fontSize: 12 }} />
                        <YAxis
                          yAxisId="right"
                          orientation="right"
                          stroke="var(--text-secondary)"
                          tick={{ fontSize: 12 }}
                        />
                        <Tooltip
                          contentStyle={{
                            backgroundColor: 'rgba(18, 20, 28, 0.96)',
                            border: '1px solid var(--border-glass)',
                            borderRadius: '10px',
                          }}
                          cursor={{ fill: 'rgba(99, 102, 241, 0.08)' }}
                        />
                        <Legend />
                        <Bar
                          yAxisId="left"
                          dataKey="total_return"
                          name="Total return (%)"
                          fill="var(--accent-indigo)"
                          radius={[4, 4, 0, 0]}
                        />
                        <Bar
                          yAxisId="right"
                          dataKey="win_rate"
                          name="Win rate (%)"
                          fill="var(--accent-green)"
                          radius={[4, 4, 0, 0]}
                        />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </figure>
              )}

              <figure className="glass-panel chart-figure">
                <h3 className="compare-chart-title">
                  <span className="compare-chart-title__dot" aria-hidden="true" />
                  Overlaid Equity Curves
                </h3>
                <figcaption className="visually-hidden">
                  Line chart overlaying normalized equity curves for each selected execution.
                </figcaption>
                <div className="chart-box chart-box--tall">
                  <ResponsiveContainer>
                    <LineChart>
                      <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                      <XAxis
                        dataKey="timestamp"
                        type="category"
                        allowDuplicatedCategory={false}
                        stroke="var(--text-secondary)"
                        tick={{ fontSize: 12 }}
                      />
                      <YAxis
                        stroke="var(--text-secondary)"
                        domain={['auto', 'auto']}
                        tick={{ fontSize: 12 }}
                      />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: 'rgba(18, 20, 28, 0.96)',
                          border: '1px solid var(--border-glass)',
                          borderRadius: '10px',
                        }}
                      />
                      <Legend />
                      {comparisonData.curves.map((curveObj, idx) => (
                        <Line
                          key={curveObj.id}
                          data={curveObj.curve}
                          type="monotone"
                          dataKey="equity"
                          stroke={CURVE_COLORS[idx % CURVE_COLORS.length]}
                          strokeWidth={2.5}
                          dot={false}
                          name={`Run #${curveObj.id}`}
                          animationDuration={650}
                          animationBegin={idx * 150}
                        />
                      ))}
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </figure>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
