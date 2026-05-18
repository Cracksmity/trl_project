import React, { useEffect, useState } from 'react';
import { X } from 'lucide-react';

const TABS = [
  { id: 'portfolio', label: 'Portfolio' },
  { id: 'cache', label: 'Cache' },
  { id: 'history', label: 'Run history' },
];

export default function WorkspaceSettingsDrawer({
  open,
  onClose,
  activeTab,
  onTabChange,
  portfolioStrategies,
  onExcludeStrategy,
  onUnexcludeStrategy,
  onHardDeleteStrategyRuns,
  onRefreshAnalytics,
  cacheOptions,
  clearCacheIncludePartitions,
  setClearCacheIncludePartitions,
  clearCacheIncludeTemp,
  setClearCacheIncludeTemp,
  isClearingCache,
  onClearCache,
  formatFileSize,
  runCount,
  onClearAllExecutions,
}) {
  const [tab, setTab] = useState(activeTab || 'portfolio');

  useEffect(() => {
    if (open && activeTab) setTab(activeTab);
  }, [open, activeTab]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const setTabAndNotify = (id) => {
    setTab(id);
    onTabChange?.(id);
  };

  return (
    <div
      className="settings-drawer-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="settings-drawer-title"
      onClick={onClose}
    >
      <div
        className="settings-drawer-panel glass-panel"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="settings-drawer__header">
          <h2 id="settings-drawer-title" className="settings-drawer__title">
            Lab Settings
          </h2>
          <button type="button" className="settings-drawer__close" onClick={onClose} aria-label="Close">
            <X size={20} />
          </button>
        </header>

        <div className="settings-drawer__tabs" role="tablist">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={tab === t.id}
              className={`settings-drawer__tab${tab === t.id ? ' settings-drawer__tab--active' : ''}`}
              onClick={() => setTabAndNotify(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>

        <div className="settings-drawer__body">
          {tab === 'portfolio' && (
            <div role="tabpanel">
              <p className="settings-drawer__hint">
                Hide strategies from the correlation matrix or permanently delete all their backtest runs.
              </p>
              {portfolioStrategies.length === 0 ? (
                <p className="settings-drawer__empty">No strategies with saved backtests yet.</p>
              ) : (
                <ul className="lifecycle-portfolio-list">
                  {portfolioStrategies.map((s) => (
                    <li key={s.display_name} className="lifecycle-portfolio-list__item">
                      <span>
                        {s.display_name}
                        <span className="lifecycle-portfolio-list__meta">
                          {' '}
                          · {s.run_count} run(s){s.excluded ? ' · hidden' : ''}
                        </span>
                      </span>
                      <div className="lifecycle-portfolio-list__actions">
                        {s.excluded ? (
                          <button
                            type="button"
                            className="btn-outline"
                            onClick={() => onUnexcludeStrategy(s.display_name)}
                          >
                            Show in matrix
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="btn-outline"
                            onClick={() => onExcludeStrategy(s.display_name)}
                          >
                            Hide from matrix
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn-outline btn-outline--danger"
                          onClick={() => onHardDeleteStrategyRuns(s.display_name)}
                        >
                          Delete all runs
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
              <button type="button" className="btn-secondary settings-drawer__footer-btn" onClick={onRefreshAnalytics}>
                Refresh analytics
              </button>
            </div>
          )}

          {tab === 'cache' && (
            <div role="tabpanel">
              <p className="settings-drawer__hint">
                Remove optimized parquet caches. Optionally include yearly partitions or temp upload files.
              </p>
              <div className="settings-drawer__checkboxes">
                <label>
                  <input
                    type="checkbox"
                    checked={clearCacheIncludePartitions}
                    onChange={(e) => setClearCacheIncludePartitions(e.target.checked)}
                  />
                  Also delete partition warehouse folders
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={clearCacheIncludeTemp}
                    onChange={(e) => setClearCacheIncludeTemp(e.target.checked)}
                  />
                  Also delete temp upload files
                </label>
              </div>
              {cacheOptions.length === 0 ? (
                <p className="settings-drawer__empty">No parquet caches on disk.</p>
              ) : (
                <ul className="lifecycle-cache-list">
                  {cacheOptions.map((cache) => (
                    <li key={cache.name} className="lifecycle-cache-list__item">
                      <span>
                        {cache.name}
                        {cache.size_bytes != null && (
                          <span className="lifecycle-cache-list__meta">
                            {' '}
                            · {formatFileSize(cache.size_bytes)}
                          </span>
                        )}
                      </span>
                      <button
                        type="button"
                        className="btn-outline btn-outline--danger"
                        disabled={isClearingCache}
                        onClick={() => onClearCache(null, cache.name)}
                      >
                        Delete
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              <button
                type="button"
                className="btn-outline btn-outline--danger settings-drawer__footer-btn"
                disabled={isClearingCache || cacheOptions.length === 0}
                onClick={() => onClearCache('*')}
              >
                {isClearingCache ? 'Clearing…' : 'Clear all caches'}
              </button>
            </div>
          )}

          {tab === 'history' && (
            <div role="tabpanel">
              <p className="settings-drawer__hint">
                Permanently removes all saved backtest runs and their result files (database rows and parquet).
              </p>
              {runCount != null && (
                <p className="settings-drawer__stat">
                  <strong>{runCount}</strong> run(s) currently stored.
                </p>
              )}
              <button
                type="button"
                className="btn-outline btn-outline--danger settings-drawer__footer-btn"
                onClick={onClearAllExecutions}
              >
                Clear all run history
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
