import { useRef, useState } from 'react';
import LoadingSpinner from '../components/LoadingSpinner';
import { formatFileSize } from '../utils/strategyHelpers';

export default function IngestionView({
  ingestSourceType,
  setIngestSourceType,
  ingestUri,
  setIngestUri,
  ingestTicker,
  setIngestTicker,
  ingestMaxCloseJumpPct,
  setIngestMaxCloseJumpPct,
  ingestUseCache,
  setIngestUseCache,
  ingestStrictTimestamps,
  setIngestStrictTimestamps,
  ingestFiles,
  addIngestCsvFiles,
  removeIngestFile,
  clearIngestFiles,
  ingestResult,
  isIngesting,
  demoMode = false,
  onRunIngestion,
  onOpenCacheSettings,
  onNavigateBacktest,
}) {
  const ingestFileRef = useRef(null);
  const [isDragOver, setIsDragOver] = useState(false);

  const handleSubmit = (e) => {
    e.preventDefault();
    onRunIngestion();
  };

  return (
    <div className="animate-fade-in">
      <h1>Data Ingestion Pipeline</h1>
      <p className="page-subtitle">
        ETL module for extraction, transformation, validation, and caching.
      </p>

      {demoMode && (
        <div
          className="glass-panel glass-panel--narrow mb-md"
          role="status"
          style={{
            borderColor: 'rgba(245, 158, 11, 0.35)',
            background: 'rgba(245, 158, 11, 0.08)',
            fontSize: '0.875rem',
          }}
        >
          Persistent warehouse ingestion is locked in public demo mode. You can immediately use the 4 preloaded market caches (BTC, ETH, AAPL, SOL) or upload a CSV directly in{' '}
          <button type="button" className="btn-link" onClick={onNavigateBacktest}>
            Backtest Hub
          </button>
          .
        </div>
      )}

      <form
        className="glass-panel glass-panel--narrow"
        onSubmit={handleSubmit}
        noValidate
        aria-label="Data ingestion configuration"
      >
        <div className="input-group">
          <label htmlFor="ingest-source-type">Source Type</label>
          <select
            id="ingest-source-type"
            name="source_type"
            value={ingestSourceType}
            onChange={(e) => setIngestSourceType(e.target.value)}
          >
            <option value="LOCAL_CSV">Local CSV File</option>
            <option value="HTTP_URL">HTTP API URL</option>
          </select>
        </div>

        {ingestSourceType === 'LOCAL_CSV' ? (
          <div className="input-group">
            <span id="ingest-files-heading" className="field-hint" style={{ fontSize: 'var(--text-sm)', fontWeight: 500 }}>
              Select CSV Files
            </span>
            <div className="file-dropzone-wrap">
              <label
                htmlFor="ingest-csv-input"
                className={`file-dropzone${ingestFiles.length > 0 ? ' has-file' : ''}${isDragOver ? ' file-dropzone--dragover' : ''}`}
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
                  addIngestCsvFiles(e.dataTransfer.files);
                }}
              >
                <input
                  ref={ingestFileRef}
                  id="ingest-csv-input"
                  name="files"
                  type="file"
                  accept=".csv"
                  multiple
                  className="visually-hidden"
                  onChange={(e) => {
                    addIngestCsvFiles(e.target.files);
                    e.target.value = '';
                  }}
                />
                {ingestFiles.length > 0 ? (
                  <>
                    <span className="file-dropzone__filename">
                      {ingestFiles.length} file{ingestFiles.length !== 1 ? 's' : ''} selected
                    </span>
                    <span className="file-dropzone__label">
                      Click or drop to add more Binance CSVs
                    </span>
                  </>
                ) : (
                  <>
                    <span className="file-dropzone__label">
                      Drag and drop one or more CSVs here, or click to browse
                    </span>
                    <span className="file-dropzone__sub">
                      Supports Binance headerless CSVs (ms/µs) and standard OHLCV CSVs with headers
                    </span>
                  </>
                )}
              </label>

              {ingestFiles.length > 0 && (
                <div className="file-dropzone__actions">
                  <button
                    type="button"
                    className="file-dropzone__remove"
                    onClick={() => {
                      clearIngestFiles();
                      if (ingestFileRef.current) ingestFileRef.current.value = '';
                    }}
                  >
                    Clear all selected CSVs
                  </button>
                </div>
              )}

              {ingestFiles.length > 0 && (
                <ul className="ingest-file-list" aria-labelledby="ingest-files-heading">
                  {ingestFiles.map((f, i) => (
                    <li key={`${f.name}-${f.size}-${i}`}>
                      <span className="ingest-file-list__name">{f.name}</span>
                      <span className="ingest-file-list__size">{formatFileSize(f.size)}</span>
                      <button
                        type="button"
                        className="file-dropzone__remove"
                        onClick={() => removeIngestFile(i)}
                      >
                        Remove
                        <span className="visually-hidden"> {f.name}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        ) : (
          <div className="input-group">
            <label htmlFor="ingest-api-url">API Endpoint URL</label>
            <input
              id="ingest-api-url"
              name="source_uri"
              type="url"
              placeholder="https://api.example.com/data.csv"
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              value={ingestUri}
              onChange={(e) => setIngestUri(e.target.value)}
            />
          </div>
        )}

        <div className="input-group">
          <label htmlFor="ingest-ticker">
            Ticker Symbol <span aria-hidden="true">*</span>
          </label>
          <input
            id="ingest-ticker"
            name="ticker"
            type="text"
            placeholder="e.g. BTCUSDT"
            required
            autoCorrect="off"
            autoCapitalize="characters"
            spellCheck={false}
            value={ingestTicker}
            onChange={(e) => setIngestTicker(e.target.value)}
          />
        </div>

        <div className="input-group">
          <label htmlFor="ingest-max-jump">Max close jump vs prev bar (sanitizer)</label>
          <span id="ingest-max-jump-hint" className="field-hint">
            1.0 = drop rows if |close − prev_close| &gt; 100% of prev_close (typical for BTC 4h). Use 0 to disable.
          </span>
          <input
            id="ingest-max-jump"
            name="max_close_jump_pct"
            type="number"
            min={0}
            max={5}
            step={0.05}
            aria-describedby="ingest-max-jump-hint"
            value={ingestMaxCloseJumpPct}
            onChange={(e) => setIngestMaxCloseJumpPct(Number(e.target.value))}
          />
        </div>

        <div className="input-group">
          <div className="checkbox-row">
            <label htmlFor="ingest-use-cache" className="choice-label">
              <input
                id="ingest-use-cache"
                type="checkbox"
                checked={ingestUseCache}
                onChange={(e) => setIngestUseCache(e.target.checked)}
              />
              Generate optimized cache (latest parquet)
            </label>
            <label htmlFor="ingest-strict-ts" className="choice-label">
              <input
                id="ingest-strict-ts"
                type="checkbox"
                checked={ingestStrictTimestamps}
                onChange={(e) => setIngestStrictTimestamps(e.target.checked)}
              />
              Strict bar intervals (fail if spacing inconsistent)
            </label>
          </div>
        </div>

        <button
          type="submit"
          disabled={isIngesting || demoMode}
          className="btn-primary btn-primary--purple w-full mt-md"
        >
          {demoMode ? (
            'Disabled in Public Demo Mode'
          ) : isIngesting ? (
            <>
              <LoadingSpinner label="Executing ingestion pipeline" />
              Executing Pipeline…
            </>
          ) : (
            'Run Ingestion Pipeline'
          )}
        </button>

        {ingestResult && (
          <section className="ingest-success-box" role="status" aria-live="polite">
            <h2 className="ingest-success-box__title">Pipeline Successful!</h2>
            <ul className="ingest-success-box__list">
              <li>Ticker: {ingestResult.ticker}</li>
              {ingestResult.files_merged != null && (
                <li>CSV files merged: {ingestResult.files_merged}</li>
              )}
              <li>Raw Rows Extracted: {ingestResult.initial_rows}</li>
              <li>Clean Rows Stored: {ingestResult.cleaned_rows}</li>
              <li>Optimized Parquet Cache Generated: {ingestResult.cache_generated ? 'Yes' : 'No'}</li>
              {ingestResult.sanitization && (
                <>
                  <li>Invalid OHLC rows dropped: {ingestResult.sanitization.invalid_ohlc_rows_dropped}</li>
                  <li>Close-jump outliers dropped: {ingestResult.sanitization.close_jump_outliers_dropped}</li>
                  <li>Duplicate timestamps dropped: {ingestResult.sanitization.duplicate_timestamp_rows_dropped}</li>
                  <li>
                    Jump threshold used:{' '}
                    {ingestResult.sanitization.max_close_jump_pct == null
                      ? 'disabled'
                      : ingestResult.sanitization.max_close_jump_pct}
                  </li>
                </>
              )}
            </ul>
          </section>
        )}
      </form>

      <p className="field-hint mt-lg">
        Market caches are managed in Lab settings (Cache tab).{' '}
        <button type="button" className="btn-link" onClick={onOpenCacheSettings}>
          Open cache settings
        </button>
      </p>
    </div>
  );
}
