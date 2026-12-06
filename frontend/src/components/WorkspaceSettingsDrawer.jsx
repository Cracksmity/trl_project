import { useEffect, useRef } from 'react';
import { X } from 'lucide-react';
import {
  attachLightDismissFallback,
  closeDialogAnimated,
  handleTablistKeyDown,
} from '../utils/dialogHelpers';

const TABS = [
  { id: 'portfolio', label: 'Portfolio' },
  { id: 'cache', label: 'Cache' },
  { id: 'history', label: 'Run history' },
];

export default function WorkspaceSettingsDrawer({
  id = 'lab-settings-drawer',
  open,
  onClose,
  activeTab = 'portfolio',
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
  demoMode = false,
}) {
  const dialogRef = useRef(null);
  const tabRefs = useRef({});
  const currentTab = TABS.some((t) => t.id === activeTab) ? activeTab : 'portfolio';

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (open && !dialog.open) {
      dialog.showModal();
    } else if (!open && dialog.open) {
      closeDialogAnimated(dialog);
    }
  }, [open]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    const handleCancel = (e) => {
      e.preventDefault();
      onClose();
    };

    const handleClose = () => {
      if (open) onClose();
    };

    const detachLightDismiss = attachLightDismissFallback(dialog, onClose);
    dialog.addEventListener('cancel', handleCancel);
    dialog.addEventListener('close', handleClose);

    return () => {
      detachLightDismiss();
      dialog.removeEventListener('cancel', handleCancel);
      dialog.removeEventListener('close', handleClose);
    };
  }, [open, onClose]);

  const selectTab = (tabId) => {
    onTabChange?.(tabId);
  };

  return (
    <dialog
      id={id}
      ref={dialogRef}
      className="settings-drawer"
      closedby="any"
      aria-labelledby="settings-drawer-title"
    >
      <header className="settings-drawer__header">
        <h1 id="settings-drawer-title" className="settings-drawer__title">
          Lab Settings
        </h1>
        <button
          type="button"
          className="settings-drawer__close"
          onClick={onClose}
          aria-label="Close lab settings"
          autoFocus
        >
          <X size={20} aria-hidden="true" />
        </button>
      </header>

      <div
        className="settings-drawer__tabs"
        role="tablist"
        aria-label="Settings sections"
        onKeyDown={(e) => handleTablistKeyDown(e, TABS, currentTab, selectTab, tabRefs)}
      >
        {TABS.map((t) => {
          const isSelected = currentTab === t.id;
          return (
            <button
              key={t.id}
              ref={(el) => {
                tabRefs.current[t.id] = el;
              }}
              id={`settings-tab-${t.id}`}
              type="button"
              role="tab"
              aria-selected={isSelected}
              tabIndex={isSelected ? 0 : -1}
              className="settings-drawer__tab"
              onClick={() => selectTab(t.id)}
            >
              {t.label}
            </button>
          );
        })}
      </div>

      <div className="settings-drawer__body scroll-surface">
        {demoMode && (
          <p
            className="settings-drawer__hint"
            role="status"
            style={{
              padding: '8px 12px',
              borderRadius: '8px',
              background: 'rgba(245, 158, 11, 0.1)',
              border: '1px solid rgba(245, 158, 11, 0.3)',
            }}
          >
            Public demo mode is active: destructive delete and global hide actions are disabled.
          </p>
        )}
        {currentTab === 'portfolio' && (
          <div role="tabpanel" aria-labelledby="settings-tab-portfolio">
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
                          disabled={demoMode}
                          onClick={() => onUnexcludeStrategy(s.display_name)}
                        >
                          Show in matrix
                          <span className="visually-hidden"> ({s.display_name})</span>
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="btn-outline"
                          disabled={demoMode}
                          onClick={() => onExcludeStrategy(s.display_name)}
                        >
                          Hide from matrix
                          <span className="visually-hidden"> ({s.display_name})</span>
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn-outline btn-outline--danger"
                        disabled={demoMode}
                        onClick={() => onHardDeleteStrategyRuns(s.display_name)}
                      >
                        Delete all runs
                        <span className="visually-hidden"> for {s.display_name}</span>
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
            <button
              type="button"
              className="btn-secondary settings-drawer__footer-btn"
              onClick={onRefreshAnalytics}
            >
              Refresh analytics
            </button>
          </div>
        )}

        {currentTab === 'cache' && (
          <div role="tabpanel" aria-labelledby="settings-tab-cache">
            <p className="settings-drawer__hint">
              Remove optimized parquet caches. Optionally include yearly partitions or temp upload files.
            </p>
            <div className="settings-drawer__checkboxes">
              <label htmlFor="cache-include-partitions" className="choice-label">
                <input
                  id="cache-include-partitions"
                  type="checkbox"
                  checked={clearCacheIncludePartitions}
                  onChange={(e) => setClearCacheIncludePartitions(e.target.checked)}
                />
                Also delete partition warehouse folders
              </label>
              <label htmlFor="cache-include-temp" className="choice-label">
                <input
                  id="cache-include-temp"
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
                      disabled={isClearingCache || demoMode}
                      onClick={() => onClearCache(null, cache.name)}
                    >
                      Delete
                      <span className="visually-hidden"> cache {cache.name}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <button
              type="button"
              className="btn-outline btn-outline--danger settings-drawer__footer-btn"
              disabled={isClearingCache || demoMode || cacheOptions.length === 0}
              onClick={() => onClearCache('*')}
            >
              {isClearingCache ? 'Clearing…' : 'Clear all caches'}
            </button>
          </div>
        )}

        {currentTab === 'history' && (
          <div role="tabpanel" aria-labelledby="settings-tab-history">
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
              disabled={demoMode}
              onClick={onClearAllExecutions}
            >
              Clear all run history
            </button>
          </div>
        )}
      </div>
    </dialog>
  );
}
