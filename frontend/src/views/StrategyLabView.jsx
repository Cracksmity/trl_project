import Editor from '@monaco-editor/react';
import CyclingMessages from '../components/CyclingMessages';
import LoadingSpinner from '../components/LoadingSpinner';
import { templateToDisplayName } from '../utils/strategyHelpers';

const AI_OVERLAY_MESSAGES = [
  'Connecting to AI model…',
  'Designing vectorized trading logic…',
  'Validating AST & sandbox security…',
  'Running synthetic OHLCV smoke test…',
];

export default function StrategyLabView({
  strategyCode,
  setStrategyCode,
  strategyTemplates,
  selectedTemplate,
  setSelectedTemplate,
  isCustomTemplate,
  setAiGeneratedStrategyName,
  aiGeneratedMeta,
  onDismissAiMeta,
  selectedTemplatePortfolioEntry,
  isAiGeneratingStrategy,
  demoMode = false,
  onOpenSaveModal,
  onDeleteCustomStrategy,
  onOpenAiModal,
  onOpenPortfolioSettings,
}) {
  return (
    <div className="animate-fade-in strategy-view">
      <div>
        <h1>Strategy Lab</h1>
        <p className="page-subtitle mb-md">
          Code your trading logic in Python. The BacktestEngine will compile it in real-time.
        </p>
      </div>

      <div className="glass-panel">
        <div className="strategy-toolbar">
          <div className="input-group input-group--flush strategy-toolbar__select">
            <label htmlFor="strategy-template-select">Strategy template</label>
            <select
              id="strategy-template-select"
              value={selectedTemplate}
              onChange={(e) => {
                const name = e.target.value;
                setSelectedTemplate(name);
                const tpl = strategyTemplates.find((t) => t.name === name);
                if (tpl) {
                  setStrategyCode(tpl.code);
                  setAiGeneratedStrategyName('');
                  onDismissAiMeta?.();
                }
              }}
            >
              <option value="">Custom / no template</option>
              {strategyTemplates.map((tpl) => (
                <option key={tpl.name} value={tpl.name}>
                  {tpl.name}
                  {isCustomTemplate(tpl.name) ? ' (saved)' : ''}
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            className="btn-primary btn-primary--compact"
            onClick={onOpenSaveModal}
          >
            Save strategy
          </button>

          {selectedTemplate && isCustomTemplate(selectedTemplate) && (
            <button
              type="button"
              className="btn-outline btn-outline--danger"
              aria-describedby="remove-template-hint"
              onClick={() => onDeleteCustomStrategy(selectedTemplate)}
            >
              Remove saved template
              <span className="visually-hidden"> ({selectedTemplate})</span>
            </button>
          )}

          <button
            type="button"
            className="btn-primary btn-primary--compact"
            onClick={onOpenAiModal}
            disabled={isAiGeneratingStrategy}
          >
            Generate AI Strategy
          </button>
        </div>

        {selectedTemplate && isCustomTemplate(selectedTemplate) && (
          <p id="remove-template-hint" className="field-hint mt-sm">
            Removing a saved template deletes the code from this browser only; saved backtest runs are preserved.
          </p>
        )}

        {selectedTemplatePortfolioEntry && (
          <p className="field-hint mt-sm">
            &ldquo;{templateToDisplayName(selectedTemplate)}&rdquo; has{' '}
            {selectedTemplatePortfolioEntry.run_count} backtest run(s) in history.{' '}
            <button type="button" className="btn-link" onClick={onOpenPortfolioSettings}>
              Manage in Lab settings
            </button>
          </p>
        )}

        {demoMode && (
          <p className="field-hint mt-sm">
            Public demo mode: the code editor is read-only for server safety. Pick any built-in template or click <strong>Generate AI Strategy</strong> to run backtests and hyper-optimization.
          </p>
        )}

        {aiGeneratedMeta && (
          <div
            role="status"
            aria-live="polite"
            className="mt-sm"
            style={{
              padding: '10px 14px',
              borderRadius: '8px',
              background: 'rgba(99, 102, 241, 0.12)',
              border: '1px solid rgba(99, 102, 241, 0.3)',
              display: 'flex',
              alignItems: 'flex-start',
              justifyContent: 'space-between',
              gap: '12px',
              fontSize: '0.85rem',
            }}
          >
            <div>
              <div
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  gap: '8px',
                  alignItems: 'center',
                  marginBottom: aiGeneratedMeta.summary ? '4px' : 0,
                }}
              >
                <strong>{aiGeneratedMeta.className || 'AI Strategy'}</strong>
                <span className="field-hint">· {aiGeneratedMeta.model}</span>
                {aiGeneratedMeta.verified && (
                  <span style={{ color: '#34d399', fontWeight: 600 }}>✓ Smoke-tested</span>
                )}
                {aiGeneratedMeta.attempts > 1 && (
                  <span className="field-hint">
                    (repaired in {aiGeneratedMeta.attempts} attempts)
                  </span>
                )}
              </div>
              {aiGeneratedMeta.summary && (
                <p className="field-hint" style={{ margin: 0, lineHeight: 1.45 }}>
                  {aiGeneratedMeta.summary}
                </p>
              )}
            </div>
            <button
              type="button"
              className="btn-link"
              onClick={onDismissAiMeta}
              aria-label="Dismiss AI strategy summary"
              style={{ flexShrink: 0 }}
            >
              Dismiss
            </button>
          </div>
        )}
      </div>

      <div className="editor-wrapper">
        <Editor
          height="100%"
          defaultLanguage="python"
          theme="vs-dark"
          value={strategyCode}
          onChange={(val) => setStrategyCode(val ?? '')}
          options={{
            readOnly: isAiGeneratingStrategy || demoMode,
            minimap: { enabled: false },
            fontSize: 14,
            fontFamily: "'JetBrains Mono', 'Menlo', monospace",
          }}
        />
        {isAiGeneratingStrategy && (
          <div className="editor-overlay" role="status" aria-live="polite">
            <LoadingSpinner label="Generating strategy code" size="lg" />
            <span className="loading-inline__text">
              <CyclingMessages messages={AI_OVERLAY_MESSAGES} interval={3000} />
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
