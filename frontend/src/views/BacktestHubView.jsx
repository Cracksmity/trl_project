import { useMemo, useRef, useState } from 'react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import CyclingMessages from '../components/CyclingMessages';
import LoadingSpinner from '../components/LoadingSpinner';
import {
  clampDateToBounds,
  formatFileSize,
  formatTooltipTimestamp,
  isOptimizationExecutionMode,
  pickCsvFile,
} from '../utils/strategyHelpers';

const BACKTEST_OPT_MESSAGES = [
  'Initializing backtest engine…',
  'Running optimization simulations…',
  'Crunching numbers…',
  'Finalizing results…',
];

export default function BacktestHubView({
  file,
  setFile,
  cacheOptions,
  selectedCacheFile,
  setSelectedCacheFile,
  startDate,
  setStartDate,
  endDate,
  setEndDate,
  datasetDateBounds,
  datasetPreviewSeries,
  datasetPreviewRowCount,
  datasetPreviewLoading,
  datasetPreviewError,
  capital,
  setCapital,
  commissionRate,
  setCommissionRate,
  slippagePct,
  setSlippagePct,
  allowShort,
  setAllowShort,
  executionTiming,
  setExecutionTiming,
  positionSizePct,
  setPositionSizePct,
  fundingRatePct,
  setFundingRatePct,
  stopLossPct,
  setStopLossPct,
  takeProfitPct,
  setTakeProfitPct,
  useRegimeFilter,
  setUseRegimeFilter,
  mode,
  setMode,
  canHyperOptimize,
  strategyOptimizationKind,
  trainRatio,
  setTrainRatio,
  optimizationAlgo,
  setOptimizationAlgo,
  objectiveMetric,
  setObjectiveMetric,
  optShortMin,
  setOptShortMin,
  optShortMax,
  setOptShortMax,
  optShortStep,
  setOptShortStep,
  optLongMin,
  setOptLongMin,
  optLongMax,
  setOptLongMax,
  optLongStep,
  setOptLongStep,
  optIterations,
  setOptIterations,
  earlyStoppingRounds,
  setEarlyStoppingRounds,
  gaPopulationSize,
  setGaPopulationSize,
  gaMutationRate,
  setGaMutationRate,
  failOnIrregularIntervals,
  setFailOnIrregularIntervals,
  isLoading,
  onRunBacktest,
  onAnnounce,
}) {
  const backtestCsvRef = useRef(null);
  const [isDragOver, setIsDragOver] = useState(false);
  const [touched, setTouched] = useState({});
  const [submitted, setSubmitted] = useState(false);

  const effectiveMode = canHyperOptimize ? mode : 'SIMPLE';

  const formRef = useRef(null);
  const FIELD_IDS = {
    capital: 'bt-capital',
    commission: 'bt-commission',
    slippage: 'bt-slippage',
    positionSize: 'bt-pos-size',
    stopLoss: 'bt-stop-loss',
    takeProfit: 'bt-take-profit',
    train: 'bt-train-ratio',
  };

  const datasetPreviewChartData = useMemo(() => {
    if (!Array.isArray(datasetPreviewSeries) || datasetPreviewSeries.length === 0) return [];
    return datasetPreviewSeries
      .map((p) => ({
        ts: p.timestamp,
        close: typeof p.close === 'number' ? p.close : Number(p.close),
      }))
      .filter((row) => row.ts != null && Number.isFinite(row.close));
  }, [datasetPreviewSeries]);

  const isFullBacktestDateRange = useMemo(() => {
    const { min, max } = datasetDateBounds;
    if (!min || !max) return false;
    return startDate === min && endDate === max;
  }, [datasetDateBounds, startDate, endDate]);

  const rawErrors = useMemo(() => {
    const parseNum = (v) => (v === '' || v == null ? Number.NaN : Number(v));
    const c = parseNum(capital);
    const com = parseNum(commissionRate);
    const slip = parseNum(slippagePct);
    const tr = parseNum(trainRatio);
    const pos = parseNum(positionSizePct);
    const sl = parseNum(stopLossPct);
    const tp = parseNum(takeProfitPct);
    return {
      capital: !Number.isFinite(c) || c <= 0 ? 'Enter a positive initial capital amount.' : '',
      commission:
        !Number.isFinite(com) || com < 0 || com > 0.2
          ? 'Use a commission fraction between 0 and 0.2.'
          : '',
      slippage:
        !Number.isFinite(slip) || slip < 0 || slip > 0.5
          ? 'Use a slippage fraction between 0 and 0.5 (e.g. 0.0005).'
          : '',
      positionSize:
        !Number.isFinite(pos) || pos < 1 || pos > 100
          ? 'Enter a position size between 1% and 100%.'
          : '',
      stopLoss:
        !Number.isFinite(sl) || sl < 0 || sl > 95
          ? 'Use a stop-loss value between 0% and 95%.'
          : '',
      takeProfit:
        !Number.isFinite(tp) || tp < 0 || tp > 1000
          ? 'Use a take-profit value between 0% and 1000%.'
          : '',
      train:
        isOptimizationExecutionMode(effectiveMode) &&
        (!Number.isFinite(tr) || tr < 0.1 || tr > 0.9)
          ? 'Use a train ratio between 0.1 and 0.9.'
          : '',
    };
  }, [
    capital,
    commissionRate,
    slippagePct,
    positionSizePct,
    stopLossPct,
    takeProfitPct,
    trainRatio,
    effectiveMode,
  ]);

  const markTouched = (field) => {
    setTouched((prev) => ({ ...prev, [field]: true }));
    if (rawErrors[field]) {
      onAnnounce?.(rawErrors[field]);
    }
  };

  const showError = (field) => Boolean((submitted || touched[field]) && rawErrors[field]);

  const resetBacktestDateRange = () => {
    const { min, max } = datasetDateBounds;
    if (!min || !max) return;
    setStartDate(min);
    setEndDate(max);
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    setSubmitted(true);
    const orderedFields = [
      'capital',
      'commission',
      'slippage',
      'positionSize',
      'stopLoss',
      'takeProfit',
      'train',
    ];
    for (const key of orderedFields) {
      if (rawErrors[key]) {
        const el = formRef.current?.querySelector(`#${FIELD_IDS[key]}`);
        if (el) {
          const parentDetails = el.closest('details');
          if (parentDetails && !parentDetails.open) parentDetails.open = true;
          el.focus();
        }
        onAnnounce?.(rawErrors[key]);
        return;
      }
    }
    onRunBacktest(effectiveMode);
  };

  return (
    <div className="animate-fade-in">
      <h1>Backtest Hub</h1>
      <p className="page-subtitle">Configure structural parameters and data sources.</p>

      <form
        ref={formRef}
        className="glass-panel glass-panel--narrow"
        onSubmit={handleSubmit}
        noValidate
        aria-label="Backtest configuration"
      >
        <details className="backtest-details" open>
          <summary className="backtest-details__summary">Data source</summary>

          <div className="input-group">
            <span className="field-hint" style={{ fontSize: 'var(--text-sm)', fontWeight: 500 }}>
              Historical CSV Dataset
            </span>
            <div className="file-dropzone-wrap">
              <label
                htmlFor="bt-csv-input"
                className={`file-dropzone${file ? ' has-file' : ''}${isDragOver ? ' file-dropzone--dragover' : ''}`}
                onDragOver={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setIsDragOver(true);
                }}
                onDragLeave={() => setIsDragOver(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setIsDragOver(false);
                  const f = e.dataTransfer.files?.[0];
                  if (f && pickCsvFile(f)) setFile(f);
                }}
              >
                <input
                  ref={backtestCsvRef}
                  id="bt-csv-input"
                  name="file"
                  type="file"
                  accept=".csv"
                  className="visually-hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f && pickCsvFile(f)) setFile(f);
                    e.target.value = '';
                  }}
                />
                {file ? (
                  <>
                    <span className="file-dropzone__filename">{file.name}</span>
                    <span className="file-dropzone__label">{formatFileSize(file.size)}</span>
                  </>
                ) : (
                  <>
                    <span className="file-dropzone__label">
                      Drag and drop a CSV here, or click to browse
                    </span>
                    <span className="file-dropzone__sub">
                      If empty, the engine uses the cached dataset or dummy data (.csv only).
                    </span>
                  </>
                )}
              </label>
              {file && (
                <div className="file-dropzone__actions">
                  <button
                    type="button"
                    className="file-dropzone__remove"
                    onClick={() => {
                      setFile(null);
                      if (backtestCsvRef.current) backtestCsvRef.current.value = '';
                    }}
                  >
                    Remove selected CSV ({file.name})
                  </button>
                </div>
              )}
            </div>
          </div>

          <div className="input-group">
            <label htmlFor="bt-cache-select">Cached Dataset (Parquet)</label>
            <span id="bt-cache-help" className="field-hint">
              Used when no CSV file is selected.
            </span>
            <select
              id="bt-cache-select"
              name="cache_file"
              aria-describedby="bt-cache-help"
              value={selectedCacheFile}
              onChange={(e) => setSelectedCacheFile(e.target.value)}
              disabled={cacheOptions.length === 0}
            >
              {cacheOptions.length === 0 ? (
                <option value="">No caches found</option>
              ) : (
                cacheOptions.map((cache) => (
                  <option key={cache.name} value={cache.name}>
                    {cache.name}
                  </option>
                ))
              )}
            </select>
          </div>

          <div className="form-row">
            <div className="input-group">
              <label htmlFor="bt-start-date">Start Date</label>
              <input
                id="bt-start-date"
                name="start_date"
                type="date"
                value={startDate}
                min={datasetDateBounds.min || undefined}
                max={datasetDateBounds.max || undefined}
                onChange={(e) => {
                  const v = e.target.value;
                  const { min, max } = datasetDateBounds;
                  const next = min && max && v ? clampDateToBounds(v, min, max) : v;
                  setStartDate(next);
                  setEndDate((prevE) => (prevE && next && prevE < next ? next : prevE));
                }}
              />
            </div>
            <div className="input-group">
              <label htmlFor="bt-end-date">End Date</label>
              <input
                id="bt-end-date"
                name="end_date"
                type="date"
                value={endDate}
                min={datasetDateBounds.min || undefined}
                max={datasetDateBounds.max || undefined}
                onChange={(e) => {
                  const v = e.target.value;
                  const { min, max } = datasetDateBounds;
                  const next = min && max && v ? clampDateToBounds(v, min, max) : v;
                  setEndDate(next);
                  setStartDate((prevS) => (prevS && next && prevS > next ? next : prevS));
                }}
              />
            </div>
          </div>

          {datasetDateBounds.min && datasetDateBounds.max && (
            <div className="date-range-badge">
              <span>
                <span aria-hidden="true">📅 </span>
                Available range: <strong>{datasetDateBounds.min}</strong> →{' '}
                <strong>{datasetDateBounds.max}</strong>
                {datasetPreviewRowCount != null && (
                  <span className="date-range-badge__candles">
                    {' '}
                    ({datasetPreviewRowCount} candles)
                  </span>
                )}
              </span>
              <button
                type="button"
                className="btn-secondary date-range-badge__reset"
                onClick={resetBacktestDateRange}
                disabled={isFullBacktestDateRange || datasetPreviewLoading}
                aria-label="Reset dates to full dataset range"
              >
                Full range
              </button>
            </div>
          )}

          {datasetPreviewLoading && (
            <p className="field-hint mt-sm" role="status">
              Loading dataset bounds…
            </p>
          )}
          {datasetPreviewError && !datasetPreviewLoading && (
            <p className="field-error-msg mt-sm" role="alert">
              {datasetPreviewError}
            </p>
          )}
          {!datasetPreviewLoading && !datasetPreviewError && datasetPreviewChartData.length > 0 && (
            <figure className="chart-figure mt-md">
              <figcaption className="chart-figure__caption">
                Close price preview (available history
                {datasetPreviewRowCount != null ? `, ${datasetPreviewRowCount} candles` : ''})
              </figcaption>
              <div className="chart-box chart-box--compact">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart
                    data={datasetPreviewChartData}
                    margin={{ top: 4, right: 8, left: 0, bottom: 0 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.08)" />
                    <XAxis
                      dataKey="ts"
                      tick={{ fontSize: 10, fill: '#9fb0c7' }}
                      tickFormatter={(v) => formatTooltipTimestamp(v)}
                      minTickGap={28}
                    />
                    <YAxis
                      dataKey="close"
                      domain={['auto', 'auto']}
                      tick={{ fontSize: 10, fill: '#9fb0c7' }}
                      width={56}
                    />
                    <Tooltip
                      labelFormatter={(v) => formatTooltipTimestamp(v)}
                      formatter={(value) => [Number(value).toFixed(4), 'Close']}
                      contentStyle={{ background: '#171a24', border: '1px solid rgba(255,255,255,0.12)' }}
                    />
                    <Line
                      type="monotone"
                      dataKey="close"
                      stroke="#38bdf8"
                      strokeWidth={1.4}
                      dot={false}
                      isAnimationActive={false}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </figure>
          )}
        </details>

        <details className="backtest-details" open>
          <summary className="backtest-details__summary">Capital &amp; costs</summary>

          <div className="input-group">
            <label htmlFor="bt-capital">Initial Capital (USD)</label>
            <input
              id="bt-capital"
              name="initial_capital"
              type="number"
              min="1"
              step="any"
              required
              aria-invalid={showError('capital') ? 'true' : 'false'}
              aria-describedby={showError('capital') ? 'bt-capital-err' : undefined}
              value={capital}
              onChange={(e) => setCapital(e.target.value)}
              onBlur={() => markTouched('capital')}
            />
            {showError('capital') && (
              <p id="bt-capital-err" className="field-error-msg">
                {rawErrors.capital}
              </p>
            )}
          </div>

          <div className="form-row">
            <div className="input-group">
              <label htmlFor="bt-commission">Commission Rate (fraction)</label>
              <span id="bt-commission-help" className="field-hint">
                0.001 = 0.1% Binance Spot
              </span>
              <input
                id="bt-commission"
                name="commission_rate"
                type="number"
                step="0.0001"
                min="0"
                max="0.2"
                required
                aria-invalid={showError('commission') ? 'true' : 'false'}
                aria-describedby={
                  showError('commission')
                    ? 'bt-commission-help bt-commission-err'
                    : 'bt-commission-help'
                }
                value={commissionRate}
                onChange={(e) => setCommissionRate(e.target.value)}
                onBlur={() => markTouched('commission')}
              />
              {showError('commission') && (
                <p id="bt-commission-err" className="field-error-msg">
                  {rawErrors.commission}
                </p>
              )}
            </div>

            <div className="input-group">
              <label htmlFor="bt-slippage">Slippage (fraction)</label>
              <span id="bt-slippage-help" className="field-hint">
                0.0005 = 0.05% per fill
              </span>
              <input
                id="bt-slippage"
                name="slippage_pct"
                type="number"
                step="0.0001"
                min="0"
                max="0.5"
                required
                aria-invalid={showError('slippage') ? 'true' : 'false'}
                aria-describedby={
                  showError('slippage') ? 'bt-slippage-help bt-slippage-err' : 'bt-slippage-help'
                }
                value={slippagePct}
                onChange={(e) => setSlippagePct(e.target.value)}
                onBlur={() => markTouched('slippage')}
              />
              {showError('slippage') && (
                <p id="bt-slippage-err" className="field-error-msg">
                  {rawErrors.slippage}
                </p>
              )}
            </div>
          </div>
        </details>

        <details className="backtest-details" open>
          <summary className="backtest-details__summary">Risk &amp; crypto execution</summary>

          <fieldset className="form-fieldset">
            <legend className="form-fieldset__legend">Market direction</legend>
            <div className="radio-group">
              <label htmlFor="dir-spot" className="choice-label">
                <input
                  id="dir-spot"
                  type="radio"
                  name="market_direction"
                  checked={!allowShort}
                  onChange={() => setAllowShort(false)}
                />
                Spot (Long Only)
              </label>
              <label htmlFor="dir-futures" className="choice-label">
                <input
                  id="dir-futures"
                  type="radio"
                  name="market_direction"
                  checked={allowShort}
                  onChange={() => setAllowShort(true)}
                />
                Futures (Long &amp; Short)
              </label>
            </div>
          </fieldset>

          <fieldset className="form-fieldset">
            <legend className="form-fieldset__legend">Order fill timing</legend>
            <div className="radio-group">
              <label htmlFor="timing-next-open" className="choice-label">
                <input
                  id="timing-next-open"
                  type="radio"
                  name="execution_timing"
                  value="next_open"
                  checked={executionTiming === 'next_open'}
                  onChange={() => setExecutionTiming('next_open')}
                />
                Next Bar Open (Realistic, no look-ahead)
              </label>
              <label htmlFor="timing-same-close" className="choice-label">
                <input
                  id="timing-same-close"
                  type="radio"
                  name="execution_timing"
                  value="same_close"
                  checked={executionTiming === 'same_close'}
                  onChange={() => setExecutionTiming('same_close')}
                />
                Same Bar Close (Legacy)
              </label>
            </div>
          </fieldset>

          <div className="form-row">
            <div className="input-group">
              <label htmlFor="bt-pos-size">Position Size (%)</label>
              <span id="bt-pos-help" className="field-hint">
                % of capital allocated per trade
              </span>
              <input
                id="bt-pos-size"
                name="position_size_pct"
                type="number"
                min="1"
                max="100"
                step="5"
                required
                aria-invalid={showError('positionSize') ? 'true' : 'false'}
                aria-describedby={
                  showError('positionSize') ? 'bt-pos-help bt-pos-err' : 'bt-pos-help'
                }
                value={positionSizePct}
                onChange={(e) => setPositionSizePct(e.target.value)}
                onBlur={() => markTouched('positionSize')}
              />
              {showError('positionSize') && (
                <p id="bt-pos-err" className="field-error-msg">
                  {rawErrors.positionSize}
                </p>
              )}
            </div>

            <div className="input-group">
              <label htmlFor="bt-funding">Perp Funding (% / 8h)</label>
              <span id="bt-funding-help" className="field-hint">
                0 for Spot; e.g. 0.01 for Perps
              </span>
              <input
                id="bt-funding"
                name="funding_rate_pct"
                type="number"
                min="-1"
                max="1"
                step="0.005"
                aria-describedby="bt-funding-help"
                value={fundingRatePct}
                onChange={(e) => setFundingRatePct(e.target.value)}
              />
            </div>
          </div>

          <div className="form-row">
            <div className="input-group">
              <label htmlFor="bt-stop-loss">Stop-Loss (%)</label>
              <span id="bt-sl-help" className="field-hint">
                0 = disabled (intrabar check)
              </span>
              <input
                id="bt-stop-loss"
                name="stop_loss_pct"
                type="number"
                min="0"
                max="95"
                step="0.5"
                required
                aria-invalid={showError('stopLoss') ? 'true' : 'false'}
                aria-describedby={showError('stopLoss') ? 'bt-sl-help bt-sl-err' : 'bt-sl-help'}
                value={stopLossPct}
                onChange={(e) => setStopLossPct(e.target.value)}
                onBlur={() => markTouched('stopLoss')}
              />
              {showError('stopLoss') && (
                <p id="bt-sl-err" className="field-error-msg">
                  {rawErrors.stopLoss}
                </p>
              )}
            </div>

            <div className="input-group">
              <label htmlFor="bt-take-profit">Take-Profit (%)</label>
              <span id="bt-tp-help" className="field-hint">
                0 = disabled (intrabar limit)
              </span>
              <input
                id="bt-take-profit"
                name="take_profit_pct"
                type="number"
                min="0"
                max="1000"
                step="1"
                required
                aria-invalid={showError('takeProfit') ? 'true' : 'false'}
                aria-describedby={showError('takeProfit') ? 'bt-tp-help bt-tp-err' : 'bt-tp-help'}
                value={takeProfitPct}
                onChange={(e) => setTakeProfitPct(e.target.value)}
                onBlur={() => markTouched('takeProfit')}
              />
              {showError('takeProfit') && (
                <p id="bt-tp-err" className="field-error-msg">
                  {rawErrors.takeProfit}
                </p>
              )}
            </div>
          </div>

          <div className="input-group input-group--flush">
            <label htmlFor="bt-regime-filter" className="choice-label--stacked">
              <span className="choice-label__main">
                <input
                  id="bt-regime-filter"
                  type="checkbox"
                  checked={useRegimeFilter}
                  onChange={(e) => setUseRegimeFilter(e.target.checked)}
                />
                Enable SMA-200 trend regime filter (entry-only)
              </span>
              <span className="field-hint">
                Symmetric filter: blocks new Long entries below SMA-200 and new Short entries above SMA-200 without force-closing open trades.
              </span>
            </label>
          </div>
        </details>

        <details className="backtest-details" open>
          <summary className="backtest-details__summary">Execution mode</summary>

          <div className="input-group">
            <label htmlFor="bt-exec-mode">Mode</label>
            <select
              id="bt-exec-mode"
              name="mode"
              value={effectiveMode}
              onChange={(e) => {
                const next = e.target.value;
                if (next === 'OPTIMIZE' && !canHyperOptimize) return;
                setMode(next);
              }}
            >
              <option value="SIMPLE">Simple Backtest</option>
              <option value="OPTIMIZE" disabled={!canHyperOptimize}>
                Hyper-optimization + Backtest
              </option>
            </select>
            {!canHyperOptimize && (
              <p className="field-error-msg mt-sm" role="status">
                The current strategy is not compatible with automatic optimization. Use a moving-average template (short/long) or RSI, or keep Simple Backtest.
              </p>
            )}
          </div>

          {isOptimizationExecutionMode(effectiveMode) && (
            <>
              <div className="input-group">
                <label htmlFor="bt-train-ratio">Walk-Forward Ratio (Train fraction)</label>
                <input
                  id="bt-train-ratio"
                  name="train_ratio"
                  type="number"
                  step="0.05"
                  min="0.1"
                  max="0.9"
                  required
                  aria-invalid={showError('train') ? 'true' : 'false'}
                  aria-describedby={showError('train') ? 'bt-train-err' : undefined}
                  value={trainRatio}
                  onChange={(e) => setTrainRatio(e.target.value)}
                  onBlur={() => markTouched('train')}
                />
                {showError('train') && (
                  <p id="bt-train-err" className="field-error-msg">
                    {rawErrors.train}
                  </p>
                )}
              </div>

              <details className="backtest-details" open>
                <summary className="backtest-details__summary">Optimization settings</summary>
                <div className="glass-panel glass-panel--nested">
                  <div className="input-group">
                    <label htmlFor="bt-opt-algo">Algorithm</label>
                    <select
                      id="bt-opt-algo"
                      name="optimization_algo"
                      value={optimizationAlgo}
                      onChange={(e) => setOptimizationAlgo(e.target.value)}
                    >
                      <option value="RANDOM">Random Search</option>
                      <option value="GRID">Grid Search</option>
                      <option value="GA">Genetic Algorithm</option>
                    </select>
                  </div>

                  <div className="input-group">
                    <label htmlFor="bt-opt-metric">Objective Metric</label>
                    <select
                      id="bt-opt-metric"
                      name="objective_metric"
                      value={objectiveMetric}
                      onChange={(e) => setObjectiveMetric(e.target.value)}
                    >
                      <option value="Total Return">Total Return</option>
                      <option value="Sharpe Ratio">Sharpe Ratio</option>
                      <option value="Calmar Ratio">Calmar Ratio</option>
                      <option value="Win Rate">Win Rate</option>
                      <option value="Max Drawdown">Max Drawdown</option>
                    </select>
                  </div>

                  {(strategyOptimizationKind === 'windows' ||
                    strategyOptimizationKind === 'ema') && (
                    <div className="form-row">
                      <fieldset className="form-fieldset">
                        <legend className="form-fieldset__legend">Short min / max / step</legend>
                        <div className="form-row form-row--compact">
                          <input
                            type="number"
                            placeholder="Min"
                            aria-label="Short window minimum"
                            value={optShortMin}
                            onChange={(e) => setOptShortMin(Number(e.target.value))}
                          />
                          <input
                            type="number"
                            placeholder="Max"
                            aria-label="Short window maximum"
                            value={optShortMax}
                            onChange={(e) => setOptShortMax(Number(e.target.value))}
                          />
                          <input
                            type="number"
                            placeholder="Step"
                            aria-label="Short window step"
                            min={1}
                            value={optShortStep}
                            onChange={(e) => setOptShortStep(Number(e.target.value))}
                          />
                        </div>
                      </fieldset>
                      <fieldset className="form-fieldset">
                        <legend className="form-fieldset__legend">Long min / max / step</legend>
                        <div className="form-row form-row--compact">
                          <input
                            type="number"
                            placeholder="Min"
                            aria-label="Long window minimum"
                            value={optLongMin}
                            onChange={(e) => setOptLongMin(Number(e.target.value))}
                          />
                          <input
                            type="number"
                            placeholder="Max"
                            aria-label="Long window maximum"
                            value={optLongMax}
                            onChange={(e) => setOptLongMax(Number(e.target.value))}
                          />
                          <input
                            type="number"
                            placeholder="Step"
                            aria-label="Long window step"
                            min={1}
                            value={optLongStep}
                            onChange={(e) => setOptLongStep(Number(e.target.value))}
                          />
                        </div>
                      </fieldset>
                    </div>
                  )}

                  {strategyOptimizationKind === 'bollinger' && (
                    <p className="field-hint mb-md">
                      bb_window (10–50) and bb_std (1.5–3.0) will be optimized on the server.
                    </p>
                  )}
                  {strategyOptimizationKind === 'rsi' && (
                    <p className="field-hint mb-md">
                      rsi_period will be optimized from 5 to 30 (server-side range).
                    </p>
                  )}

                  <div className="form-row">
                    <div className="input-group">
                      <label htmlFor="bt-opt-iterations">Max Iterations (Generations)</label>
                      <input
                        id="bt-opt-iterations"
                        type="number"
                        min="1"
                        max="1000"
                        value={optIterations}
                        onChange={(e) => setOptIterations(Number(e.target.value))}
                      />
                    </div>
                    <div className="input-group">
                      <label htmlFor="bt-early-stop">Early Stopping (Rounds)</label>
                      <span id="bt-early-stop-help" className="field-hint">
                        0 to disable
                      </span>
                      <input
                        id="bt-early-stop"
                        type="number"
                        min="0"
                        max="100"
                        aria-describedby="bt-early-stop-help"
                        value={earlyStoppingRounds}
                        onChange={(e) => setEarlyStoppingRounds(Number(e.target.value))}
                      />
                    </div>
                  </div>

                  {optimizationAlgo === 'GA' && (
                    <details className="backtest-details mt-sm">
                      <summary className="backtest-details__summary">
                        Advanced GA Configuration
                      </summary>
                      <div className="form-row">
                        <div className="input-group input-group--flush">
                          <label htmlFor="bt-ga-pop">Population Size</label>
                          <input
                            id="bt-ga-pop"
                            type="number"
                            min="2"
                            max="500"
                            value={gaPopulationSize}
                            onChange={(e) => setGaPopulationSize(Number(e.target.value))}
                          />
                        </div>
                        <div className="input-group input-group--flush">
                          <label htmlFor="bt-ga-mut">Mutation Rate</label>
                          <input
                            id="bt-ga-mut"
                            type="number"
                            step="0.01"
                            min="0.0"
                            max="1.0"
                            value={gaMutationRate}
                            onChange={(e) => setGaMutationRate(Number(e.target.value))}
                          />
                        </div>
                      </div>
                    </details>
                  )}
                </div>
              </details>
            </>
          )}

          <div className="input-group input-group--flush mt-md">
            <label htmlFor="bt-strict-spacing" className="choice-label--stacked">
              <span className="choice-label__main">
                <input
                  id="bt-strict-spacing"
                  type="checkbox"
                  checked={failOnIrregularIntervals}
                  onChange={(e) => setFailOnIrregularIntervals(e.target.checked)}
                />
                Strict timestamp spacing (reject uneven bar intervals)
              </span>
              <span className="field-hint">
                When enabled, the engine aborts if bar timestamps are not evenly spaced; no rows are silently dropped. Turn off to allow irregular spacing.
              </span>
            </label>
          </div>
        </details>

        <div className="backtest-form__footer">
          <button type="submit" disabled={isLoading} className="btn-primary w-full">
            {isLoading ? (
              isOptimizationExecutionMode(effectiveMode) ? (
                <div className="loading-inline">
                  <LoadingSpinner label="Running backtest optimization" />
                  <span className="loading-inline__text">
                    <CyclingMessages messages={BACKTEST_OPT_MESSAGES} interval={3000} />
                  </span>
                </div>
              ) : (
                <>
                  <LoadingSpinner label="Processing backtest pipeline" />
                  Processing Pipeline…
                </>
              )
            ) : (
              <>
                Launch Backtest Engine <span aria-hidden="true">🚀</span>
              </>
            )}
          </button>
        </div>
      </form>
    </div>
  );
}
