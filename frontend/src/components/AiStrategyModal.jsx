import { useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { X } from 'lucide-react';
import CyclingMessages from './CyclingMessages';
import LoadingSpinner from './LoadingSpinner';
import { attachLightDismissFallback, closeDialogAnimated } from '../utils/dialogHelpers';
import {
  AI_MODEL_KACHING_VALUE,
  AI_OPENAI_MODEL_OPTIONS,
  inferTickerFromCacheName,
  playKachingSound,
  preloadKachingSound,
} from '../utils/strategyHelpers';

const API_BASE = import.meta.env.VITE_API_URL ?? '';
const apiUrl = (path) => `${API_BASE}${path}`;

const AI_LOADING_MESSAGES = [
  'Connecting to AI model…',
  'Designing vectorized trading logic…',
  'Validating AST & sandbox security…',
  'Running synthetic OHLCV smoke test…',
];

export default function AiStrategyModal({
  open,
  onClose,
  isGenerating,
  aiOpenAiModel,
  setAiOpenAiModel,
  aiStrategyBrief,
  setAiStrategyBrief,
  aiStrategyFamily,
  setAiStrategyFamily,
  aiStrategyTimeframe,
  setAiStrategyTimeframe,
  aiStrategyTicker,
  setAiStrategyTicker,
  aiStrategyRegime,
  setAiStrategyRegime,
  aiStrategyRiskNotes,
  setAiStrategyRiskNotes,
  aiUseBacktestContext,
  setAiUseBacktestContext,
  selectedCacheFile,
  onSubmit,
}) {
  const dialogRef = useRef(null);
  const [modelOptions, setModelOptions] = useState(AI_OPENAI_MODEL_OPTIONS);
  const [providersStatus, setProvidersStatus] = useState(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (open && !dialog.open) {
      dialog.showModal();
      preloadKachingSound();
    } else if (!open && dialog.open) {
      closeDialogAnimated(dialog);
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    axios
      .get(apiUrl('/api/ai-models'))
      .then((res) => {
        if (cancelled) return;
        const data = res?.data;
        if (Array.isArray(data?.models) && data.models.length > 0) {
          const normalized = data.models.map((m) => ({ ...m, value: m.id }));
          setModelOptions(normalized);
          setProvidersStatus(data.providers || null);
          const current = normalized.find((m) => m.value === aiOpenAiModel);
          if ((!current || current.configured === false) && data.default_model) {
            const defSpec = normalized.find((m) => m.value === data.default_model);
            if (defSpec && (defSpec.configured || !current)) {
              setAiOpenAiModel(data.default_model);
            }
          }
        }
      })
      .catch(() => {
        // Keep fallback catalog when offline
      });
    return () => {
      cancelled = true;
    };
  }, [open, aiOpenAiModel, setAiOpenAiModel]);

  const selectedModelMeta = useMemo(
    () => modelOptions.find((m) => m.value === aiOpenAiModel) || modelOptions[0],
    [modelOptions, aiOpenAiModel],
  );

  const modelGroups = useMemo(() => {
    const groups = [];
    for (const opt of modelOptions) {
      const key = opt.provider_label || opt.provider || 'AI';
      let group = groups.find((g) => g.label === key);
      if (!group) {
        group = { label: key, options: [] };
        groups.push(group);
      }
      group.options.push(opt);
    }
    return groups;
  }, [modelOptions]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    const handleCancel = (e) => {
      e.preventDefault();
      if (!isGenerating) onClose();
    };

    const handleClose = () => {
      if (open && !isGenerating) onClose();
    };

    const detachLightDismiss = attachLightDismissFallback(dialog, () => {
      if (!isGenerating) onClose();
    });

    dialog.addEventListener('cancel', handleCancel);
    dialog.addEventListener('close', handleClose);
    return () => {
      detachLightDismiss();
      dialog.removeEventListener('cancel', handleCancel);
      dialog.removeEventListener('close', handleClose);
    };
  }, [open, isGenerating, onClose]);

  const aiHasStructuredWithoutBrief =
    !aiStrategyBrief.trim() &&
    (aiUseBacktestContext ||
      (aiStrategyFamily && aiStrategyFamily !== 'auto') ||
      aiStrategyTimeframe.trim() ||
      aiStrategyRegime.trim() ||
      aiStrategyTicker.trim());

  const handleModelChange = (e) => {
    const next = e.target.value;
    setAiOpenAiModel(next);
    if (next === AI_MODEL_KACHING_VALUE) {
      playKachingSound();
    }
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!isGenerating) onSubmit();
  };

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog"
      closedby={isGenerating ? 'none' : 'any'}
      aria-labelledby="ai-generate-title"
      aria-describedby="ai-generate-desc"
    >
      <div className="app-dialog__inner scroll-surface">
        <div className="app-dialog__header">
          <h1 id="ai-generate-title" className="app-dialog__title">
            Generate AI Strategy
          </h1>
          <button
            type="button"
            className="settings-drawer__close"
            onClick={onClose}
            disabled={isGenerating}
            aria-label="Close AI strategy dialog"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <p id="ai-generate-desc" className="app-dialog__desc">
          Describe your idea for a focused strategy, or leave blank for a generic one. Generated code is verified via AST, sandbox security, and runtime smoke tests.
        </p>

        <form onSubmit={handleSubmit}>
          <div className="input-group">
            <label htmlFor="ai-openai-model">AI model</label>
            <select
              id="ai-openai-model"
              name="ai_model"
              value={aiOpenAiModel}
              onChange={handleModelChange}
              disabled={isGenerating}
              aria-describedby="ai-model-status-hint"
            >
              {modelGroups.map((group) => (
                <optgroup key={group.label} label={group.label}>
                  {group.options.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                      {opt.configured === false ? ' [API key missing]' : ''}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
            <p
              id="ai-model-status-hint"
              className="field-hint"
              style={selectedModelMeta?.configured === false ? { color: '#f59e0b' } : undefined}
            >
              {selectedModelMeta?.configured === true
                ? `${selectedModelMeta.provider_label} ready on server.`
                : selectedModelMeta?.configured === false
                  ? `Missing key for ${selectedModelMeta.provider_label}: set ${(
                      providersStatus?.[selectedModelMeta.provider]?.env_vars || []
                    ).join(' or ')} in .env.`
                  : 'Default: Gemini 4 Hydrogen (Google Gemini). Also supports GPT-6.1 Terra & GPT-6.2 Sol (OpenAI).'}
            </p>
          </div>

          <div className="input-group">
            <label htmlFor="ai-strategy-brief">Strategy brief</label>
            <textarea
              id="ai-strategy-brief"
              name="brief"
              value={aiStrategyBrief}
              onChange={(e) => setAiStrategyBrief(e.target.value)}
              placeholder="e.g. Mean reversion for BTC on 1H bars from 2023–2024"
              rows={4}
              autoFocus
              disabled={isGenerating}
            />
          </div>

          {aiHasStructuredWithoutBrief && (
            <p className="field-hint mb-md" style={{ color: 'var(--accent-indigo-text)' }}>
              Structured fields will still tailor the strategy even without a brief.
            </p>
          )}

          <div className="form-row">
            <div className="input-group">
              <label htmlFor="ai-strategy-family">Strategy family</label>
              <select
                id="ai-strategy-family"
                name="strategy_family"
                value={aiStrategyFamily}
                onChange={(e) => setAiStrategyFamily(e.target.value)}
                disabled={isGenerating}
              >
                <option value="auto">Auto</option>
                <option value="mean_reversion">Mean reversion</option>
                <option value="trend">Trend</option>
                <option value="momentum">Momentum</option>
                <option value="breakout">Breakout</option>
              </select>
            </div>
            <div className="input-group">
              <label htmlFor="ai-strategy-timeframe">Timeframe</label>
              <input
                id="ai-strategy-timeframe"
                name="timeframe"
                type="text"
                placeholder="e.g. 1H"
                autoCorrect="off"
                spellCheck={false}
                value={aiStrategyTimeframe}
                onChange={(e) => setAiStrategyTimeframe(e.target.value)}
                disabled={isGenerating}
              />
            </div>
          </div>

          <div className="input-group">
            <label htmlFor="ai-strategy-ticker">Ticker (optional)</label>
            <input
              id="ai-strategy-ticker"
              name="ticker"
              type="text"
              placeholder="e.g. BTC"
              autoCorrect="off"
              autoCapitalize="characters"
              spellCheck={false}
              value={aiStrategyTicker}
              onChange={(e) => setAiStrategyTicker(e.target.value)}
              disabled={isGenerating || (aiUseBacktestContext && !!inferTickerFromCacheName(selectedCacheFile))}
            />
          </div>

          <div className="input-group">
            <label htmlFor="ai-strategy-regime">Market regime (optional)</label>
            <input
              id="ai-strategy-regime"
              name="market_regime"
              type="text"
              placeholder="e.g. high volatility, ranging"
              value={aiStrategyRegime}
              onChange={(e) => setAiStrategyRegime(e.target.value)}
              disabled={isGenerating}
            />
          </div>

          {typeof setAiStrategyRiskNotes === 'function' && (
            <div className="input-group">
              <label htmlFor="ai-strategy-risk">Risk notes (optional)</label>
              <input
                id="ai-strategy-risk"
                name="risk_notes"
                type="text"
                placeholder="e.g. long-only in uptrends, stay flat during chop"
                value={aiStrategyRiskNotes || ''}
                onChange={(e) => setAiStrategyRiskNotes(e.target.value)}
                disabled={isGenerating}
              />
            </div>
          )}

          <label htmlFor="ai-use-backtest-ctx" className="choice-label mb-md">
            <input
              id="ai-use-backtest-ctx"
              type="checkbox"
              checked={aiUseBacktestContext}
              onChange={(e) => setAiUseBacktestContext(e.target.checked)}
              disabled={isGenerating}
            />
            <span>
              Use dataset from Backtest tab
              {aiUseBacktestContext && selectedCacheFile ? (
                <span className="field-hint"> ({selectedCacheFile})</span>
              ) : null}
            </span>
          </label>

          <div className="app-dialog__actions">
            <button type="button" className="btn-secondary" onClick={onClose} disabled={isGenerating}>
              Cancel
            </button>
            <button type="submit" className="btn-primary btn-primary--compact" disabled={isGenerating}>
              Generate
            </button>
          </div>

          {isGenerating && (
            <div className="loading-inline mt-md" role="status" aria-live="polite">
              <LoadingSpinner label="Generating AI strategy" size="lg" />
              <span className="loading-inline__text">
                <CyclingMessages messages={AI_LOADING_MESSAGES} interval={3000} />
              </span>
            </div>
          )}
        </form>
      </div>
    </dialog>
  );
}
