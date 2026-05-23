import React, { useState, useEffect, useMemo, useRef } from 'react';
import Editor from '@monaco-editor/react';
import { 
  LineChart, Line, ScatterChart, Scatter, XAxis, YAxis, ZAxis, 
  Tooltip, ResponsiveContainer, CartesianGrid, Legend,
  BarChart, Bar, ComposedChart, Cell
} from 'recharts';
import axios from 'axios';
import { Activity, Code, Settings, BarChart2, PieChart, Database, GitCompare } from 'lucide-react';
import WorkspaceSettingsDrawer from './components/WorkspaceSettingsDrawer';

/** Empty in dev: Vite proxies `/api` to the backend (see vite.config.js). For production builds without a proxy, set VITE_API_URL. */
const API_BASE = import.meta.env.VITE_API_URL ?? '';
const apiUrl = (path) => `${API_BASE}${path}`;

function CyclingMessages({ messages, interval = 3000 }) {
  const [index, setIndex] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => {
      setIndex((prev) => (prev + 1) % messages.length);
    }, interval);
    return () => clearInterval(timer);
  }, [messages, interval]);
  return <span className="cycling-messages">{messages[index]}</span>;
}

const AI_OPENAI_MODEL_OPTIONS = [
  { value: 'gpt-5.5', label: 'GPT-5.5 (Most Capable)' },
  { value: 'o3', label: 'o3 (Reasoning & Complex Logic)' },
  { value: 'gpt-4o-mini', label: 'GPT-4o-mini (Fast & Efficient)' },
];
const AI_MODEL_KACHING_VALUE = 'gpt-5.5';
const KACHING_AUDIO_SRC = `${import.meta.env.BASE_URL}sounds/kaching.mp3`;

let kachingAudioCache = null;

function playKachingSound() {
  try {
    if (!kachingAudioCache) {
      kachingAudioCache = new Audio(KACHING_AUDIO_SRC);
      kachingAudioCache.preload = 'auto';
    }
    kachingAudioCache.pause();
    kachingAudioCache.currentTime = 0;
    const playPromise = kachingAudioCache.play();
    if (playPromise?.catch) {
      playPromise.catch((err) => {
        console.warn('Ka-ching audio failed to play:', err);
      });
    }
  } catch (err) {
    console.warn('Ka-ching audio unavailable:', err);
  }
}

const CUSTOM_STRATEGIES_STORAGE_KEY = 'trl_lab_custom_strategies_v1';

function readCustomStrategiesFromStorage() {
  try {
    const raw = localStorage.getItem(CUSTOM_STRATEGIES_STORAGE_KEY);
    if (!raw) return [];
    const arr = JSON.parse(raw);
    if (!Array.isArray(arr)) return [];
    return arr.filter((x) => x && typeof x.name === 'string' && typeof x.code === 'string');
  } catch {
    return [];
  }
}

function writeCustomStrategiesToStorage(items) {
  localStorage.setItem(CUSTOM_STRATEGIES_STORAGE_KEY, JSON.stringify(items));
}

/** Strip ```python ... ``` or ``` ... ``` wrappers if the model ignores instructions. */
function stripMarkdownCodeFences(text) {
  if (text == null || typeof text !== 'string') return '';
  let s = text.trim();
  if (!s.startsWith('```')) return s;
  const newline = s.indexOf('\n');
  if (newline === -1) return s.slice(3).replace(/`/g, '').trim();
  let body = s.slice(newline + 1);
  const trimmedEnd = body.trimEnd();
  if (trimmedEnd.endsWith('```')) {
    body = trimmedEnd.slice(0, -3).trimEnd();
  }
  return body.trim();
}

/** Matches backend optimization modes (see api/main.py). */
function isOptimizationExecutionMode(modeValue) {
  const m = (modeValue || '').trim().toUpperCase();
  return (
    m === 'OPTIMIZE' ||
    m === 'HYPER-OPTIMIZATION + BACKTEST' ||
    m === 'HYPER-OPTIMIZATION+BACKTEST'
  );
}

/**
 * Detect optimizer search-space compatibility from strategy source (api/main.py OPTIMIZE branch).
 * @returns {'windows' | 'rsi' | 'unsupported'}
 */
function getStrategyOptimizationKind(strategyCode) {
  if (!strategyCode || typeof strategyCode !== 'string') return 'unsupported';

  const initMatch = strategyCode.match(/def\s+__init__\s*\(([\s\S]*?)\)\s*:/);
  if (!initMatch) return 'unsupported';
  const initSig = initMatch[1];
  const hasInitParam = (name) => new RegExp(`\\b${name}\\b`).test(initSig);

  const setParamsMatch = strategyCode.match(
    /def\s+set_parameters\s*\([^)]*\)\s*:[\s\S]*?(?=\n    def |\nclass |\s*$)/,
  );
  if (!setParamsMatch) return 'unsupported';
  const setParamsBody = setParamsMatch[0];
  const hasSetParam = (name) =>
    new RegExp(`params\\.get\\(['"]${name}['"]`).test(setParamsBody);

  if (hasInitParam('rsi_period') && hasSetParam('rsi_period')) return 'rsi';
  if (hasInitParam('short_window') && hasInitParam('long_window') && hasSetParam('short_window') && hasSetParam('long_window')) {
    return 'windows';
  }
  return 'unsupported';
}

const formatTooltipTimestamp = (value) => {
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return String(value);
  const pad = (n) => String(n).padStart(2, '0');
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())} ${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
};

function clampDateToBounds(value, minD, maxD) {
  if (!minD || !maxD || !value) return value;
  if (value < minD) return minD;
  if (value > maxD) return maxD;
  return value;
}

function reconcileBacktestDates(start, end, minD, maxD) {
  let s = start;
  let e = end;
  if (minD && maxD) {
    if (s) s = clampDateToBounds(s, minD, maxD);
    if (e) e = clampDateToBounds(e, minD, maxD);
    if (s && e && s > e) e = s;
  }
  return { start: s, end: e };
}

function formatFileSize(bytes) {
  if (bytes == null || !Number.isFinite(bytes)) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Match Strategy Lab template names to analytics portfolio display names. */
function templateToDisplayName(templateName) {
  if (!templateName) return '';
  let name = String(templateName).replace(/_/g, ' ').trim();
  if (name.endsWith('Strategy') && name.length > 'Strategy'.length) {
    name = name.slice(0, -'Strategy'.length).trim();
  }
  return name;
}

const DEFAULT_STRATEGY = `class CustomStrategy(Strategy):
    def __init__(self, short_window=50, long_window=200):
        self.short_window = short_window
        self.long_window = long_window
        
    def generate_signals(self, data):
        df = data.copy()
        df['short_ma'] = df['close'].rolling(window=self.short_window).mean()
        df['long_ma'] = df['close'].rolling(window=self.long_window).mean()
        df['signal'] = 0
        df.loc[df['short_ma'] > df['long_ma'], 'signal'] = 1
        df.loc[df['short_ma'] <= df['long_ma'], 'signal'] = -1
        return df
        
    def set_parameters(self, params):
        self.short_window = params.get('short_window', self.short_window)
        self.long_window = params.get('long_window', self.long_window)
`;

const FALLBACK_TEMPLATES = [
  { name: 'EMACrossoverStrategy', code: `class EMACrossoverStrategy(Strategy):
    def __init__(self, fast_ema=20, slow_ema=50):
        self.fast_ema = fast_ema
        self.slow_ema = slow_ema

    def generate_signals(self, data):
        df = data.copy()
        df['ema_fast'] = df['close'].ewm(span=self.fast_ema, adjust=False).mean()
        df['ema_slow'] = df['close'].ewm(span=self.slow_ema, adjust=False).mean()
        df['signal'] = 0
        df.loc[df['ema_fast'] > df['ema_slow'], 'signal'] = 1
        df.loc[df['ema_fast'] < df['ema_slow'], 'signal'] = -1
        return df

    def set_parameters(self, params):
        self.fast_ema = params.get('fast_ema', self.fast_ema)
        self.slow_ema = params.get('slow_ema', self.slow_ema)
` },
  { name: 'MeanReversionStrategy', code: `class MeanReversionStrategy(Strategy):
    def __init__(self, bb_window=20, bb_std=2.0, sma_filter_window=200):
        self.bb_window = bb_window
        self.bb_std = bb_std
        self.sma_filter_window = sma_filter_window

    def generate_signals(self, data):
        df = data.copy()
        df['sma'] = df['close'].rolling(window=self.bb_window).mean()
        df['std'] = df['close'].rolling(window=self.bb_window).std()
        df['bb_upper'] = df['sma'] + self.bb_std * df['std']
        df['bb_lower'] = df['sma'] - self.bb_std * df['std']
        df['sma200'] = df['close'].rolling(window=self.sma_filter_window).mean()
        df['signal'] = 0
        buy_cond = (df['close'] < df['bb_lower']) & (df['close'] > df['sma200'])
        sell_cond = df['close'] > df['bb_upper']
        df.loc[buy_cond, 'signal'] = 1
        df.loc[sell_cond, 'signal'] = -1
        df['signal'] = df['signal'].replace(0, np.nan).ffill().fillna(0)
        return df

    def set_parameters(self, params):
        self.bb_window = params.get('bb_window', self.bb_window)
        self.bb_std = params.get('bb_std', self.bb_std)
        self.sma_filter_window = params.get('sma_filter_window', self.sma_filter_window)
` },
  { name: 'MomentumV2Strategy', code: `class MomentumV2Strategy(Strategy):
    def __init__(self, rsi_period=14):
        self.rsi_period = rsi_period

    def _rsi(self, series, period):
        delta = series.diff()
        gain = delta.clip(lower=0).rolling(window=period).mean()
        loss = (-delta.clip(upper=0)).rolling(window=period).mean()
        rs = gain / loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))

    def generate_signals(self, data):
        df = data.copy()
        df['rsi'] = self._rsi(df['close'], self.rsi_period)
        prev_rsi = df['rsi'].shift(1)
        cross_above_30 = (prev_rsi <= 30) & (df['rsi'] > 30)
        cross_below_70 = (prev_rsi >= 70) & (df['rsi'] < 70)
        df['signal'] = 0
        df.loc[cross_above_30, 'signal'] = 1
        df.loc[cross_below_70, 'signal'] = -1
        df['signal'] = df['signal'].replace(0, np.nan).ffill().fillna(0)
        return df

    def set_parameters(self, params):
        self.rsi_period = params.get('rsi_period', self.rsi_period)
` }
];

const PIPELINE_STEPS = [
  { label: 'Data', tab: 'ingestion' },
  { label: 'Strategy', tab: 'strategy' },
  { label: 'Config', tab: 'backtest' },
  { label: 'Execute', tab: 'backtest' },
  { label: 'Results', tab: 'dashboard' },
];

export default function App() {
  const [activeTab, setActiveTab] = useState('backtest');
  
  // Strategy State
  const [strategyCode, setStrategyCode] = useState(DEFAULT_STRATEGY);
  const [builtInTemplates, setBuiltInTemplates] = useState(FALLBACK_TEMPLATES);
  const [customStrategies, setCustomStrategies] = useState(() => readCustomStrategiesFromStorage());
  const [selectedTemplate, setSelectedTemplate] = useState('');
  const [saveStrategyModalOpen, setSaveStrategyModalOpen] = useState(false);
  const [saveStrategyNameInput, setSaveStrategyNameInput] = useState('');
  const [isAiGeneratingStrategy, setIsAiGeneratingStrategy] = useState(false);
  const [aiGeneratedStrategyName, setAiGeneratedStrategyName] = useState('');
  const [aiGenerateModalOpen, setAiGenerateModalOpen] = useState(false);
  const [aiOpenAiModel, setAiOpenAiModel] = useState('gpt-5.5');
  const [aiStrategyBrief, setAiStrategyBrief] = useState('');
  const [aiStrategyFamily, setAiStrategyFamily] = useState('auto');
  const [aiStrategyTimeframe, setAiStrategyTimeframe] = useState('');
  const [aiStrategyRegime, setAiStrategyRegime] = useState('');
  const [aiStrategyTicker, setAiStrategyTicker] = useState('');
  const [aiUseBacktestContext, setAiUseBacktestContext] = useState(false);

  const strategyTemplates = useMemo(() => {
    const customNames = new Set(customStrategies.map((c) => c.name));
    const filteredBuilt = builtInTemplates.filter((b) => !customNames.has(b.name));
    return [...filteredBuilt, ...customStrategies];
  }, [builtInTemplates, customStrategies]);
  
  // Config State
  const [trainRatio, setTrainRatio] = useState(0.75);
  const [mode, setMode] = useState('OPTIMIZE');
  const [capital, setCapital] = useState(10000);
  const [file, setFile] = useState(null);
  const [cacheOptions, setCacheOptions] = useState([]);
  const [selectedCacheFile, setSelectedCacheFile] = useState('');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const backtestDatesRef = useRef({ start: '', end: '' });
  backtestDatesRef.current = { start: startDate, end: endDate };

  const [datasetDateBounds, setDatasetDateBounds] = useState({ min: '', max: '' });
  const [datasetPreviewSeries, setDatasetPreviewSeries] = useState([]);
  const [datasetPreviewRowCount, setDatasetPreviewRowCount] = useState(null);
  const [datasetPreviewLoading, setDatasetPreviewLoading] = useState(false);
  const [datasetPreviewError, setDatasetPreviewError] = useState(null);

  const [commissionRate, setCommissionRate] = useState(0.001);
  const [slippagePct, setSlippagePct] = useState(0.0005);
  
  const [optimizationAlgo, setOptimizationAlgo] = useState('RANDOM');
  const [objectiveMetric, setObjectiveMetric] = useState('Total Return');
  const [optIterations, setOptIterations] = useState(50);
  const [earlyStoppingRounds, setEarlyStoppingRounds] = useState(0);
  const [optShortMin, setOptShortMin] = useState(10);
  const [optShortMax, setOptShortMax] = useState(100);
  const [optShortStep, setOptShortStep] = useState(10);
  const [optLongMin, setOptLongMin] = useState(100);
  const [optLongMax, setOptLongMax] = useState(300);
  const [optLongStep, setOptLongStep] = useState(20);
  const [failOnIrregularIntervals, setFailOnIrregularIntervals] = useState(false);
  
  const [gaPopulationSize, setGaPopulationSize] = useState(20);
  const [gaMutationRate, setGaMutationRate] = useState(0.1);
  const [showAdvanced, setShowAdvanced] = useState(false);
  
  // Result State
  const [isLoading, setIsLoading] = useState(false);
  const [results, setResults] = useState(null);
  const [error, setError] = useState(null);
  const [errorTitle, setErrorTitle] = useState('Error');
  
  // Ingestion State
  const [ingestSourceType, setIngestSourceType] = useState('LOCAL_CSV');
  const [ingestUri, setIngestUri] = useState('');
  const [ingestTicker, setIngestTicker] = useState('');
  const [ingestMaxCloseJumpPct, setIngestMaxCloseJumpPct] = useState(1);
  const [ingestUseCache, setIngestUseCache] = useState(true);
  const [ingestStrictTimestamps, setIngestStrictTimestamps] = useState(false);
  const [ingestFiles, setIngestFiles] = useState([]);
  const [ingestResult, setIngestResult] = useState(null);
  const [isIngesting, setIsIngesting] = useState(false);
  
  // Analytics State
  const [analyticsData, setAnalyticsData] = useState(null);
  const [analyticsLoading, setAnalyticsLoading] = useState(false);
  const [analyticsError, setAnalyticsError] = useState(null);
  const [portfolioWeights, setPortfolioWeights] = useState({});
  const [portfolioStrategies, setPortfolioStrategies] = useState([]);
  const [clearCacheIncludePartitions, setClearCacheIncludePartitions] = useState(false);
  const [clearCacheIncludeTemp, setClearCacheIncludeTemp] = useState(false);
  const [isClearingCache, setIsClearingCache] = useState(false);
  const [settingsDrawerOpen, setSettingsDrawerOpen] = useState(false);
  const [settingsDrawerTab, setSettingsDrawerTab] = useState('portfolio');

  // Comparison State
  const [historicalRuns, setHistoricalRuns] = useState([]);
  const [selectedRuns, setSelectedRuns] = useState([]);
  const [comparisonData, setComparisonData] = useState(null);
  const [isComparing, setIsComparing] = useState(false);
  const [execStrategyFilter, setExecStrategyFilter] = useState('');
  const [execFromDate, setExecFromDate] = useState('');
  const [execToDate, setExecToDate] = useState('');

  const filteredHistoricalRuns = useMemo(() => {
    const q = execStrategyFilter.trim().toLowerCase();
    return historicalRuns.filter((run) => {
      if (q && !(run.strategy_name ?? '').toLowerCase().includes(q)) return false;
      return true;
    });
  }, [historicalRuns, execStrategyFilter]);

  const [sidebarRecentRuns, setSidebarRecentRuns] = useState([]);
  const [analyticsPanel, setAnalyticsPanel] = useState('scatter');

  const ingestFileRef = useRef(null);
  const backtestCsvRef = useRef(null);

  const showApiError = (err, title = 'Error') => {
    setErrorTitle(title);
    let msg = err?.message ?? 'Unknown error';
    const data = err?.response?.data;
    if (data && typeof data === 'object') {
      if (data.error != null) msg = String(data.error);
      else if (data.message != null) msg = String(data.message);
      else if (data.detail != null)
        msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
    } else if (typeof data === 'string') {
      msg = data;
    }
    if (!err?.response && (err?.code === 'ERR_NETWORK' || msg === 'Network Error')) {
      msg =
        'No response from the server. Check that the API is running (e.g. uvicorn on http://127.0.0.1:8000). Large CSV backtests may take several minutes — check the backend console. In development, use `npm run dev` and the Vite proxy to `/api`.';
    }
    setError(msg);
  };

  const handleTabChange = (tab) => {
    setError(null);
    setErrorTitle('Error');
    setActiveTab(tab);
  };

  useEffect(() => {
    if (activeTab === 'analytics' && !analyticsData && !analyticsLoading) {
      fetchAnalytics();
    }
    if (activeTab === 'compare') {
      fetchHistoricalRuns();
    }
    if (activeTab === 'backtest' || activeTab === 'ingestion') {
      fetchCacheOptions();
    }
    if (activeTab === 'analytics') {
      fetchPortfolioStrategies();
    }
    if (activeTab === 'strategy') {
      fetchPortfolioStrategies();
    }
  }, [activeTab]);

  useEffect(() => {
    const loadTemplates = async () => {
      try {
        const res = await axios.get(apiUrl('/api/strategy-templates'));
        if (Array.isArray(res.data?.templates) && res.data.templates.length > 0) {
          setBuiltInTemplates(res.data.templates);
        }
      } catch (err) {
        console.warn('Using fallback strategy templates.', err);
      }
    };
    loadTemplates();
  }, []);

  const invalidateAnalytics = () => {
    setAnalyticsData(null);
    setAnalyticsError(null);
  };

  const fetchAnalytics = async (force = false) => {
    if (analyticsLoading && !force) return;
    setAnalyticsLoading(true);
    setAnalyticsError(null);
    try {
      const res = await axios.get(apiUrl('/api/analytics'));
      setAnalyticsData(res.data);
      const weights = {};
      (res.data.portfolio_strategies || []).forEach((s) => {
        weights[s] = 20;
      });
      setPortfolioWeights(weights);
    } catch (err) {
      console.error('Failed to fetch analytics', err);
      let msg = err?.message ?? 'Failed to load analytics';
      const data = err?.response?.data;
      if (data?.detail) msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
      setAnalyticsError(msg);
    } finally {
      setAnalyticsLoading(false);
    }
  };

  const refreshAnalytics = async () => {
    invalidateAnalytics();
    await fetchAnalytics(true);
    await fetchPortfolioStrategies();
  };

  const fetchPortfolioStrategies = async () => {
    try {
      const res = await axios.get(apiUrl('/api/strategies/portfolio'));
      setPortfolioStrategies(Array.isArray(res.data?.strategies) ? res.data.strategies : []);
    } catch (err) {
      console.error('Failed to fetch portfolio strategies', err);
    }
  };

  const openSettingsDrawer = (tab = 'portfolio') => {
    setSettingsDrawerTab(tab);
    setSettingsDrawerOpen(true);
    if (tab === 'portfolio') fetchPortfolioStrategies();
    if (tab === 'cache') fetchCacheOptions();
    if (tab === 'history') fetchHistoricalRuns();
  };

  const isCustomTemplate = (name) => customStrategies.some((c) => c.name === name);

  const selectedTemplatePortfolioEntry = useMemo(() => {
    if (!selectedTemplate) return null;
    const display = templateToDisplayName(selectedTemplate);
    return portfolioStrategies.find((s) => s.display_name === display) || null;
  }, [selectedTemplate, portfolioStrategies]);

  const handleClearCache = async (target = '*', cacheName = null) => {
    const label = cacheName || target || 'all caches';
    if (!window.confirm(`Delete market data cache for ${label}?`)) return;
    setIsClearingCache(true);
    setError(null);
    try {
      const params = {
        include_partitions: clearCacheIncludePartitions,
        include_temp: clearCacheIncludeTemp,
      };
      const url = cacheName
        ? apiUrl(`/api/caches/${encodeURIComponent(cacheName)}`)
        : apiUrl('/api/caches');
      if (!cacheName) params.target = target;
      const res = await axios.delete(url, { params });
      if (res.data?.failed?.length) {
        setErrorTitle('Cache cleanup');
        setError(
          `Removed ${res.data.deleted?.length ?? 0} item(s); ${res.data.failed.length} could not be deleted (file may be locked).`
        );
      }
      if (cacheName && selectedCacheFile === cacheName) {
        setSelectedCacheFile('');
      }
      await fetchCacheOptions();
    } catch (err) {
      showApiError(err, 'Cache cleanup');
    } finally {
      setIsClearingCache(false);
    }
  };

  const handleDeleteExecution = async (executionId, e) => {
    if (e) e.stopPropagation();
    if (!window.confirm(`Permanently delete run #${executionId} and its result files?`)) return;
    try {
      await axios.delete(apiUrl(`/api/executions/${executionId}`));
      setSelectedRuns((prev) => prev.filter((id) => id !== executionId));
      if (results?.backtest_id === executionId) {
        setResults(null);
      }
      if (comparisonData?.executions?.some((ex) => ex.id === executionId)) {
        setComparisonData(null);
      }
      await fetchHistoricalRuns();
      await fetchSidebarRecents();
      await refreshAnalytics();
    } catch (err) {
      showApiError(err, 'Delete execution');
    }
  };

  const handleClearAllExecutions = async () => {
    if (!window.confirm('Delete ALL saved backtest runs and result files? This cannot be undone.')) return;
    try {
      await axios.delete(apiUrl('/api/executions'), { params: { confirm: true } });
      setSelectedRuns([]);
      setComparisonData(null);
      setResults(null);
      await fetchHistoricalRuns();
      await fetchSidebarRecents();
      await refreshAnalytics();
    } catch (err) {
      showApiError(err, 'Clear run history');
    }
  };

  const handleExcludeStrategy = async (displayName) => {
    try {
      await axios.post(apiUrl('/api/strategies/exclude'), { display_name: displayName });
      await refreshAnalytics();
    } catch (err) {
      showApiError(err, 'Hide strategy');
    }
  };

  const handleUnexcludeStrategy = async (displayName) => {
    try {
      await axios.delete(apiUrl(`/api/strategies/exclude/${encodeURIComponent(displayName)}`));
      await refreshAnalytics();
    } catch (err) {
      showApiError(err, 'Show strategy');
    }
  };

  const handleHardDeleteStrategyRuns = async (displayName) => {
    if (
      !window.confirm(
        `Delete ALL backtest runs for "${displayName}" and remove from analytics? This cannot be undone.`
      )
    ) {
      return;
    }
    try {
      const res = await axios.delete(apiUrl(`/api/strategies/${encodeURIComponent(displayName)}/runs`), {
        params: { confirm: true },
      });
      const deletedIds = res.data?.deleted_ids || [];
      setSelectedRuns((prev) => prev.filter((id) => !deletedIds.includes(id)));
      setComparisonData(null);
      if (results?.backtest_id && deletedIds.includes(results.backtest_id)) {
        setResults(null);
      }
      await fetchHistoricalRuns();
      await fetchSidebarRecents();
      await refreshAnalytics();
    } catch (err) {
      showApiError(err, 'Delete strategy runs');
    }
  };

  const deleteCustomStrategy = (name) => {
    if (!window.confirm(`Remove custom strategy "${name}" from your library?`)) return;
    setCustomStrategies((prev) => {
      const next = prev.filter((c) => c.name !== name);
      writeCustomStrategiesToStorage(next);
      return next;
    });
    if (selectedTemplate === name) {
      setSelectedTemplate('');
    }
  };

  const fetchHistoricalRuns = async () => {
    try {
      const params = {};
      if (execFromDate.trim()) params.from_date = execFromDate.trim();
      if (execToDate.trim()) params.to_date = execToDate.trim();
      const res = await axios.get(apiUrl('/api/executions'), { params });
      setHistoricalRuns(Array.isArray(res.data) ? res.data : []);
    } catch (err) {
      console.error("Failed to fetch historical runs", err);
      setHistoricalRuns([]);
    }
  };

  const fetchSidebarRecents = async () => {
    try {
      const res = await axios.get(apiUrl('/api/executions'));
      if (Array.isArray(res.data)) setSidebarRecentRuns(res.data.slice(0, 5));
    } catch {
      /* non-blocking */
    }
  };

  useEffect(() => {
    fetchSidebarRecents();
  }, []);

  useEffect(() => {
    if (results?.backtest_id) fetchSidebarRecents();
  }, [results?.backtest_id]);

  const loadExecutionToDashboard = async (id) => {
    setError(null);
    setErrorTitle('Error');
    try {
      const res = await axios.get(apiUrl(`/api/executions/${id}`));
      if (res.data?.success) {
        setResults(res.data);
        setActiveTab('dashboard');
      } else {
        setErrorTitle('Execution');
        setError(res.data?.error || 'Could not load that execution.');
      }
    } catch (err) {
      if (err?.response?.status === 404) {
        setErrorTitle('Execution');
        setError('That run was deleted or no longer exists.');
        if (results?.backtest_id === id) setResults(null);
      } else {
        showApiError(err, 'Execution');
      }
    }
  };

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
    let bestReturn = exs[0], bestSharpe = exs[0], lowestDD = exs[0];
    exs.forEach((ex) => {
      if (Number(ex.metrics?.total_return ?? -Infinity) > Number(bestReturn.metrics?.total_return ?? -Infinity)) bestReturn = ex;
      if (Number(ex.metrics?.sharpe_ratio ?? -Infinity) > Number(bestSharpe.metrics?.sharpe_ratio ?? -Infinity)) bestSharpe = ex;
      if (Number(ex.metrics?.max_drawdown ?? Infinity) < Number(lowestDD.metrics?.max_drawdown ?? Infinity)) lowestDD = ex;
    });
    return { bestReturn, bestSharpe, lowestDD };
  }, [comparisonData]);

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

  const resetBacktestDateRange = () => {
    const { min, max } = datasetDateBounds;
    if (!min || !max) return;
    setStartDate(min);
    setEndDate(max);
  };

  const fetchCacheOptions = async () => {
    try {
      const res = await axios.get(apiUrl('/api/caches'));
      const caches = Array.isArray(res.data?.caches) ? res.data.caches : [];
      setCacheOptions(caches);
      const names = new Set(caches.map((c) => c.name));
      if (selectedCacheFile && !names.has(selectedCacheFile)) {
        setSelectedCacheFile('');
      }
      if (caches.length > 0 && !selectedCacheFile) {
        setSelectedCacheFile(caches[0].name);
      }
    } catch (err) {
      console.error("Failed to fetch cache options", err);
      setCacheOptions([]);
    }
  };

  useEffect(() => {
    let cancelled = false;

    const clearDatasetPreview = () => {
      setDatasetDateBounds({ min: '', max: '' });
      setDatasetPreviewSeries([]);
      setDatasetPreviewRowCount(null);
      setDatasetPreviewError(null);
      setDatasetPreviewLoading(false);
    };

    const run = async () => {
      if (!file && !selectedCacheFile) {
        clearDatasetPreview();
        return;
      }

      setDatasetPreviewLoading(true);
      setDatasetPreviewError(null);

      try {
        const fd = new FormData();
        if (file) fd.append('file', file);
        else fd.append('cache_file', selectedCacheFile);

        const res = await axios.post(apiUrl('/api/dataset-preview'), fd, {
          headers: { 'Content-Type': 'multipart/form-data' },
        });

        if (cancelled) return;

        const d = res.data;
        if (!d?.success) {
          clearDatasetPreview();
          setDatasetPreviewError(d?.error ? String(d.error) : 'Could not load the dataset preview.');
          return;
        }

        const minD = String(d.min_date || '');
        const maxD = String(d.max_date || '');
        setDatasetDateBounds({ min: minD, max: maxD });
        setDatasetPreviewSeries(Array.isArray(d.preview) ? d.preview : []);
        setDatasetPreviewRowCount(typeof d.row_count === 'number' ? d.row_count : null);

        const { start: rStart, end: rEnd } = reconcileBacktestDates(
          backtestDatesRef.current.start,
          backtestDatesRef.current.end,
          minD,
          maxD,
        );
        setStartDate(rStart);
        setEndDate(rEnd);
      } catch (err) {
        if (cancelled) return;
        clearDatasetPreview();
        const data = err?.response?.data;
        const msg =
          data && typeof data === 'object' && data.error != null
            ? String(data.error)
            : err?.message || 'Could not read the dataset.';
        setDatasetPreviewError(msg);
      } finally {
        if (!cancelled) setDatasetPreviewLoading(false);
      }
    };

    run();
    return () => {
      cancelled = true;
    };
  }, [file, selectedCacheFile]);

  const runComparison = async () => {
    if (selectedRuns.length < 2) return;
    setIsComparing(true);
    setError(null);
    setErrorTitle('Error');
    try {
      const res = await axios.post(apiUrl('/api/compare'), { execution_ids: selectedRuns });
      setComparisonData(res.data);
    } catch (err) {
      showApiError(err, 'Comparison');
    } finally {
      setIsComparing(false);
    }
  };

  const exportComparison = async () => {
    if (selectedRuns.length < 2) return;
    try {
      const res = await axios.post(apiUrl('/api/export-comparison'), { execution_ids: selectedRuns }, { responseType: 'blob' });
      const url = window.URL.createObjectURL(new Blob([res.data]));
      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', 'comparison_export.csv');
      document.body.appendChild(link);
      link.click();
    } catch (err) {
      console.error("Failed to export comparison", err);
    }
  };

  const exportComparisonXlsx = async () => {
    if (selectedRuns.length < 2) return;
    try {
      const res = await axios.post(apiUrl('/api/export-comparison-xlsx'), { execution_ids: selectedRuns }, { responseType: 'blob' });
      const url = window.URL.createObjectURL(new Blob([res.data]));
      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', 'comparison_export.xlsx');
      document.body.appendChild(link);
      link.click();
    } catch (err) {
      const raw = err?.response?.data;
      if (raw instanceof Blob) {
        try {
          const text = await raw.text();
          const parsed = JSON.parse(text);
          showApiError({ ...err, response: { ...err.response, data: parsed } }, 'Export Excel');
          return;
        } catch (_) {
          /* fall through */
        }
      }
      showApiError(err, 'Export Excel');
    }
  };

  const toggleRunSelection = (id) => {
    if (selectedRuns.includes(id)) {
      setSelectedRuns(selectedRuns.filter(r => r !== id));
    } else {
      setSelectedRuns([...selectedRuns, id]);
    }
  };

  const runBacktest = async () => {
    setIsLoading(true);
    setError(null);
    setErrorTitle('Error');
    
    const formData = new FormData();
    formData.append('strategy_code', strategyCode);
    formData.append('train_ratio', trainRatio);
    formData.append('mode', mode);
    formData.append('initial_capital', capital);
    formData.append('commission_rate', commissionRate);
    formData.append('slippage_pct', slippagePct);
    
    formData.append('optimization_algo', optimizationAlgo);
    formData.append('objective_metric', objectiveMetric);
    formData.append('opt_iterations', optIterations);
    formData.append('early_stopping_rounds', earlyStoppingRounds);
    
    if (optimizationAlgo === 'GA') {
      formData.append('ga_population_size', gaPopulationSize);
      formData.append('ga_mutation_rate', gaMutationRate);
    }
    
    // Add default values for windows
    formData.append('short_window', 50);
    formData.append('long_window', 200);
    formData.append('opt_short_min', optShortMin);
    formData.append('opt_short_max', optShortMax);
    formData.append('opt_short_step', optShortStep);
    formData.append('opt_long_min', optLongMin);
    formData.append('opt_long_max', optLongMax);
    formData.append('opt_long_step', optLongStep);
    formData.append('fail_on_irregular_intervals', failOnIrregularIntervals);
    formData.append('hard_stop_loss_pct', 0.03);
    formData.append('position_size_fraction', 0.2);
    formData.append('use_regime_filter', true);
    
    if (file) {
      formData.append('file', file);
    } else if (selectedCacheFile) {
      formData.append('cache_file', selectedCacheFile);
    }
    if (startDate) {
      formData.append('start_date', startDate);
    }
    if (endDate) {
      formData.append('end_date', endDate);
    }

    try {
      const response = await axios.post(apiUrl('/api/backtest'), formData, {
        timeout: 600_000,
      });
      if (response.data.success) {
        setResults(response.data);
        setActiveTab('dashboard');
        invalidateAnalytics();
        fetchAnalytics(true);
        fetchPortfolioStrategies();
      } else {
        setErrorTitle('Backtest');
        setError(response.data.error || 'The backtest engine returned an error.');
      }
    } catch (err) {
      showApiError(err, 'Backtest');
    } finally {
      setIsLoading(false);
    }
  };

  const exportReport = () => {
    if (results?.backtest_id) {
      window.open(apiUrl(`/api/export/${results.backtest_id}`), '_blank');
    }
  };

  const runIngestion = async () => {
    if (!ingestTicker.trim()) {
      setErrorTitle('Data ingestion');
      setError('Please enter a ticker symbol.');
      return;
    }
    if (ingestSourceType === 'LOCAL_CSV' && ingestFiles.length === 0) {
      setErrorTitle('Data ingestion');
      setError('Please select at least one CSV file.');
      return;
    }
    setIsIngesting(true);
    setError(null);
    setErrorTitle('Error');
    setIngestResult(null);
    
    const formData = new FormData();
    formData.append('source_type', ingestSourceType);
    formData.append('source_uri', ingestUri);
    formData.append('ticker', ingestTicker);
    formData.append('max_close_jump_pct', String(ingestMaxCloseJumpPct));
    formData.append('use_cache', String(ingestUseCache));
    formData.append('fail_on_irregular_intervals', String(ingestStrictTimestamps));

    if (ingestSourceType === 'LOCAL_CSV') {
      ingestFiles.forEach((f) => formData.append('files', f));
    }

    try {
      const response = await axios.post(apiUrl('/api/ingest'), formData, { timeout: 300_000 });
      if (response.data.status === 'SUCCESS') {
        setIngestResult(response.data);
        fetchSidebarRecents();
        fetchCacheOptions();
      } else {
        setErrorTitle('Data ingestion');
        setError(response.data.message || 'Ingestion failed.');
      }
    } catch (err) {
      showApiError(err, 'Data ingestion');
    } finally {
      setIsIngesting(false);
    }
  };

  const openSaveStrategyModal = () => {
    setSaveStrategyNameInput(aiGeneratedStrategyName || '');
    setSaveStrategyModalOpen(true);
  };

  const confirmSaveStrategy = () => {
    const name = saveStrategyNameInput.trim();
    if (!name) {
      window.alert('Please enter a strategy name.');
      return;
    }
    const existingCustom = customStrategies.find((c) => c.name === name);
    if (existingCustom) {
      if (!window.confirm(`Replace existing custom strategy "${name}"?`)) return;
    } else if (builtInTemplates.some((b) => b.name === name)) {
      if (
        !window.confirm(
          `"${name}" matches a built-in template. Saving will add a custom version that appears in the list instead of the built-in entry for that name. Continue?`
        )
      ) {
        return;
      }
    }
    setCustomStrategies((prev) => {
      const next = [...prev.filter((c) => c.name !== name), { name, code: strategyCode }];
      writeCustomStrategiesToStorage(next);
      return next;
    });
    setSelectedTemplate(name);
    setSaveStrategyModalOpen(false);
    setAiGeneratedStrategyName('');
  };

  const inferTickerFromCacheName = (cacheName) => {
    if (!cacheName) return '';
    const m = String(cacheName).match(/^([A-Za-z0-9]+)_latest\.parquet$/i);
    return m ? m[1].toUpperCase() : '';
  };

  useEffect(() => {
    if (!aiGenerateModalOpen) return;
    try {
      if (!kachingAudioCache) {
        kachingAudioCache = new Audio(KACHING_AUDIO_SRC);
        kachingAudioCache.preload = 'auto';
      }
      kachingAudioCache.load();
    } catch {
      // ignore preload errors
    }
  }, [aiGenerateModalOpen]);

  const handleAiOpenAiModelChange = (e) => {
    const next = e.target.value;
    setAiOpenAiModel(next);
    if (next === AI_MODEL_KACHING_VALUE) {
      playKachingSound();
    }
  };

  const handleAiModelSelectMouseDown = (e) => {
    const option = e.target;
    if (
      option?.tagName === 'OPTION' &&
      option.value === AI_MODEL_KACHING_VALUE &&
      aiOpenAiModel === AI_MODEL_KACHING_VALUE
    ) {
      playKachingSound();
    }
  };

  const buildAiStrategyPayload = () => {
    const payload = { model: aiOpenAiModel };
    const brief = aiStrategyBrief.trim();
    if (brief) payload.brief = brief;
    if (aiStrategyFamily && aiStrategyFamily !== 'auto') {
      payload.strategy_family = aiStrategyFamily;
    }
    const timeframe = aiStrategyTimeframe.trim();
    if (timeframe) payload.timeframe = timeframe;
    const regime = aiStrategyRegime.trim();
    if (regime) payload.market_regime = regime;

    if (aiUseBacktestContext) {
      if (selectedCacheFile) payload.cache_file = selectedCacheFile;
      if (startDate) payload.start_date = startDate;
      if (endDate) payload.end_date = endDate;
      const fromCache = inferTickerFromCacheName(selectedCacheFile);
      const ticker = (fromCache || ingestTicker.trim() || aiStrategyTicker.trim()).toUpperCase();
      if (ticker) payload.ticker = ticker;
    } else {
      const manualTicker = aiStrategyTicker.trim();
      if (manualTicker) payload.ticker = manualTicker.toUpperCase();
    }
    return payload;
  };

  const aiHasStructuredWithoutBrief =
    !aiStrategyBrief.trim() &&
    (aiUseBacktestContext ||
      (aiStrategyFamily && aiStrategyFamily !== 'auto') ||
      aiStrategyTimeframe.trim() ||
      aiStrategyRegime.trim() ||
      aiStrategyTicker.trim());

  const submitAiStrategyGeneration = async () => {
    setIsAiGeneratingStrategy(true);
    try {
      const response = await axios.post(
        apiUrl('/api/generate_ai_strategy'),
        buildAiStrategyPayload(),
        { timeout: 120_000 },
      );
      const data = response.data;
      if (!data?.success) {
        showApiError({ response: { data } }, 'AI Strategy');
        return;
      }
      const cleaned = stripMarkdownCodeFences(data.code ?? '');
      setStrategyCode(cleaned);
      setSelectedTemplate('');
      setAiGeneratedStrategyName(typeof data.class_name === 'string' ? data.class_name : '');
      setAiGenerateModalOpen(false);
    } catch (err) {
      showApiError(err, 'AI Strategy');
    } finally {
      setIsAiGeneratingStrategy(false);
    }
  };

  const getHeatmapColor = (val) => {
    if (val === 1.0) return '#1e293b'; // neutral diagonal
    if (val > 0.5) return `rgba(239, 68, 68, ${val})`; // red for high pos correlation
    if (val < -0.5) return `rgba(16, 185, 129, ${Math.abs(val)})`; // green for neg correlation
    return `rgba(59, 130, 246, ${1 - Math.abs(val)})`; // blueish for zeroes
  };

  // Dummy portfolio line calculation based on weights & monte_carlo step 1 path_0 for demo shapes
  const portfolioSimData =
    analyticsData?.monte_carlo?.map((pt) => {
      let combined = 0;
      Object.keys(portfolioWeights).forEach((strat, i) => {
        combined += (pt[`path_${i}`] || 10000) * (portfolioWeights[strat] / 100);
      });
      return { step: pt.step, portfolioEquity: combined };
    }) ?? [];

  const brandLogoSrc = `${import.meta.env.BASE_URL}trl-lab-logo.png`;

  const pipelineStepIndex = useMemo(() => {
    if (activeTab === 'ingestion') return 0;
    if (activeTab === 'strategy') return 1;
    if (activeTab === 'backtest') return 3;
    if (activeTab === 'dashboard' && results) return 4;
    if (activeTab === 'analytics' || activeTab === 'compare') return 4;
    return 0;
  }, [activeTab, results]);

  const backtestFieldErrors = useMemo(() => {
    const c = Number(capital);
    const com = Number(commissionRate);
    const slip = Number(slippagePct);
    const tr = Number(trainRatio);
    return {
      capital: !Number.isFinite(c) || c <= 0,
      commission: !Number.isFinite(com) || com < 0 || com > 0.2,
      slippage: !Number.isFinite(slip) || slip < 0 || slip > 0.5,
      train: isOptimizationExecutionMode(mode) && (!Number.isFinite(tr) || tr < 0.1 || tr > 0.9),
    };
  }, [capital, commissionRate, slippagePct, trainRatio, mode]);

  const backtestFormInvalid = useMemo(
    () => Object.values(backtestFieldErrors).some(Boolean),
    [backtestFieldErrors],
  );

  const strategyOptimizationKind = useMemo(
    () => getStrategyOptimizationKind(strategyCode),
    [strategyCode],
  );

  const canHyperOptimize = strategyOptimizationKind !== 'unsupported';

  useEffect(() => {
    if (!canHyperOptimize && isOptimizationExecutionMode(mode)) {
      setMode('SIMPLE');
    }
  }, [canHyperOptimize, mode]);

  const handleExecutionModeChange = (e) => {
    const next = e.target.value;
    if (next === 'OPTIMIZE' && !canHyperOptimize) return;
    setMode(next);
  };

  const pickCsvFile = (f) => {
    if (!f) return false;
    const name = (f.name || '').toLowerCase();
    if (f.type === 'text/csv' || name.endsWith('.csv')) return true;
    return false;
  };

  const ingestFileKey = (f) => `${f.name}-${f.size}-${f.lastModified}`;

  const addIngestCsvFiles = (fileList) => {
    if (!fileList?.length) return;
    const incoming = Array.from(fileList).filter(pickCsvFile);
    if (!incoming.length) return;
    setIngestFiles((prev) => {
      const keys = new Set(prev.map(ingestFileKey));
      const next = [...prev];
      for (const f of incoming) {
        const key = ingestFileKey(f);
        if (!keys.has(key)) {
          keys.add(key);
          next.push(f);
        }
      }
      return next;
    });
  };

  const removeIngestFile = (index) => {
    setIngestFiles((prev) => prev.filter((_, i) => i !== index));
  };

  const clearIngestFiles = () => {
    setIngestFiles([]);
    if (ingestFileRef.current) ingestFileRef.current.value = '';
  };

  return (
    <div className="app-layout">
      <header className="site-header" role="banner">
        <div className="site-header__brand">
          <img
            className="site-header__logo"
            src={brandLogoSrc}
            alt=""
            decoding="async"
            fetchPriority="high"
          />
          <span className="site-header__wordmark">TRADING RESEARCH LAB</span>
        </div>
      </header>

      <nav className="pipeline-strip" aria-label="Research workflow">
        {PIPELINE_STEPS.map((step, i) => (
          <React.Fragment key={`${step.label}-${i}`}>
            {i > 0 && <span className="pipeline-strip__sep" aria-hidden="true" />}
            <button
              type="button"
              className={`pipeline-step${i === pipelineStepIndex ? ' pipeline-step--current' : ''}${i < pipelineStepIndex ? ' pipeline-step--past' : ''}`}
              onClick={() => handleTabChange(step.tab)}
            >
              <span className="pipeline-step__idx">{i + 1}</span>
              {step.label}
            </button>
          </React.Fragment>
        ))}
      </nav>

      <div className="app-container">
      <aside className="sidebar">
        <div>
          <p
            style={{
              fontSize: '0.6875rem',
              fontWeight: 600,
              letterSpacing: '0.14em',
              textTransform: 'uppercase',
              color: 'var(--text-secondary)',
              marginBottom: '6px',
            }}
          >
            Workspace
          </p>
          <p style={{ color: 'var(--text-secondary)', fontSize: '0.8125rem' }}>Laboratory v2.0</p>
        </div>
        
        <nav style={{ display: 'flex', flexDirection: 'column', gap: '8px', marginTop: '24px' }}>
          <div 
            className={`tab ${activeTab === 'dashboard' ? 'active' : ''}`}
            onClick={() => handleTabChange('dashboard')}
            style={{ display: 'flex', alignItems: 'center', gap: '12px' }}
          >
            <Activity size={18} /> Dashboard
          </div>
          <div 
            className={`tab ${activeTab === 'ingestion' ? 'active' : ''}`}
            onClick={() => handleTabChange('ingestion')}
            style={{ display: 'flex', alignItems: 'center', gap: '12px' }}
          >
            <Database size={18} /> Data Ingestion
          </div>
          <div 
            className={`tab ${activeTab === 'strategy' ? 'active' : ''}`}
            onClick={() => handleTabChange('strategy')}
            style={{ display: 'flex', alignItems: 'center', gap: '12px' }}
          >
            <Code size={18} /> Strategy Lab
          </div>
          <div 
            className={`tab ${activeTab === 'backtest' ? 'active' : ''}`}
            onClick={() => handleTabChange('backtest')}
            style={{ display: 'flex', alignItems: 'center', gap: '12px' }}
          >
            <Settings size={18} /> Backtest Hub
          </div>
          <div 
            className={`tab ${activeTab === 'analytics' ? 'active' : ''}`}
            onClick={() => handleTabChange('analytics')}
            style={{ display: 'flex', alignItems: 'center', gap: '12px' }}
          >
            <PieChart size={18} /> Analytics & Risk
          </div>
          <div 
            className={`tab ${activeTab === 'compare' ? 'active' : ''}`}
            onClick={() => handleTabChange('compare')}
            style={{ display: 'flex', alignItems: 'center', gap: '12px' }}
          >
            <GitCompare size={18} /> Compare Runs
          </div>
        </nav>

        {sidebarRecentRuns.length > 0 && (
          <div className="sidebar-recents" style={{ marginTop: '28px' }}>
            <p
              style={{
                fontSize: '0.6875rem',
                fontWeight: 600,
                letterSpacing: '0.12em',
                textTransform: 'uppercase',
                color: 'var(--text-secondary)',
                marginBottom: '10px',
              }}
            >
              Recent runs
            </p>
            <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: '6px' }}>
              {sidebarRecentRuns.map((run) => (
                <li key={run.id}>
                  <button
                    type="button"
                    className="sidebar-recents__btn"
                    onClick={() => loadExecutionToDashboard(run.id)}
                  >
                    <span style={{ color: 'var(--accent-indigo)' }}>#{run.id}</span>
                    {run.strategy_name ? (
                      <span style={{ color: 'var(--text-secondary)', fontWeight: 400 }}> {run.strategy_name}</span>
                    ) : null}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div style={{ marginTop: 'auto' }}>
          <div className="sidebar-settings-divider" />
          <div
            className={`tab sidebar-settings-tab${settingsDrawerOpen ? ' sidebar-settings-tab--open' : ''}`}
            onClick={() => openSettingsDrawer('portfolio')}
            style={{ display: 'flex', alignItems: 'center', gap: '12px' }}
          >
            <Settings size={18} /> Lab Settings
            {portfolioStrategies.length > 0 && (
              <span className="sidebar-settings-badge">{portfolioStrategies.length}</span>
            )}
          </div>
        </div>
      </aside>

      <main className="main-content">
        {error && (
          <div className="glass-panel animate-fade-in" style={{ borderColor: 'var(--accent-red)' }}>
            <h3 style={{ color: 'var(--accent-red)', marginBottom: '8px' }}>{errorTitle}</h3>
            <p>{error}</p>
          </div>
        )}

        {/* --- DATA INGESTION --- */}
        {activeTab === 'ingestion' && (
          <div className="animate-fade-in">
            <h1>Data Ingestion Pipeline</h1>
            <p style={{ color: 'var(--text-secondary)', marginBottom: '32px' }}>ETL module for extraction, transformation, validation, and caching.</p>
            
            <div className="glass-panel" style={{ maxWidth: '600px' }}>
              <div className="input-group">
                <label>Source Type</label>
                <select value={ingestSourceType} onChange={(e) => setIngestSourceType(e.target.value)}>
                  <option value="LOCAL_CSV">Local CSV File</option>
                  <option value="HTTP_URL">HTTP API URL</option>
                </select>
              </div>
              
              {ingestSourceType === 'LOCAL_CSV' ? (
                <div className="input-group">
                  <label>Select File</label>
                  <input
                    ref={ingestFileRef}
                    type="file"
                    accept=".csv"
                    multiple
                    style={{ display: 'none' }}
                    onChange={(e) => {
                      addIngestCsvFiles(e.target.files);
                      e.target.value = '';
                    }}
                  />
                  <div
                    role="button"
                    tabIndex={0}
                    className={`file-dropzone${ingestFiles.length > 0 ? ' has-file' : ''}`}
                    onClick={() => ingestFileRef.current?.click()}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        ingestFileRef.current?.click();
                      }
                    }}
                    onDragOver={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                    }}
                    onDrop={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      addIngestCsvFiles(e.dataTransfer.files);
                    }}
                  >
                    {ingestFiles.length > 0 ? (
                      <>
                        <span className="file-dropzone__filename">
                          {ingestFiles.length} file{ingestFiles.length !== 1 ? 's' : ''} selected
                        </span>
                        <span className="file-dropzone__label">Click or drop to add more Binance CSVs</span>
                        <button
                          type="button"
                          className="file-dropzone__remove"
                          onClick={(e) => {
                            e.stopPropagation();
                            clearIngestFiles();
                          }}
                        >
                          Clear all
                        </button>
                      </>
                    ) : (
                      <>
                        <span className="file-dropzone__label">Drag and drop one or more Binance CSVs here, or click to browse</span>
                        <span className="file-dropzone__label" style={{ fontSize: 'var(--text-xs)' }}>
                          Raw headerless .csv exports only
                        </span>
                      </>
                    )}
                  </div>
                  {ingestFiles.length > 0 && (
                    <ul className="ingest-file-list">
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
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ) : (
                <div className="input-group">
                  <label>API Endpoint URL</label>
                  <input type="text" placeholder="https://api.example.com/data.csv" value={ingestUri} onChange={(e) => setIngestUri(e.target.value)} />
                </div>
              )}
              
              <div className="input-group">
                <label>Ticker Symbol</label>
                <input type="text" placeholder="e.g. BTCUSDT" value={ingestTicker} onChange={(e) => setIngestTicker(e.target.value)} />
              </div>

              <div className="input-group">
                <label>Max close jump vs prev bar (sanitizer)</label>
                <input
                  type="number"
                  min={0}
                  max={5}
                  step={0.05}
                  value={ingestMaxCloseJumpPct}
                  onChange={(e) => setIngestMaxCloseJumpPct(Number(e.target.value))}
                />
                <p style={{ fontSize: '0.8rem', color: 'var(--text-secondary)', marginTop: '6px', marginBottom: 0 }}>
                  1.0 = drop rows if |close − prev_close| &gt; 100% of prev_close (typical for BTC 4h). Use 0 to disable.
                </p>
              </div>

              <div className="input-group" style={{ display: 'flex', gap: '16px', flexWrap: 'wrap', alignItems: 'center' }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: '8px', cursor: 'pointer' }}>
                  <input type="checkbox" checked={ingestUseCache} onChange={(e) => setIngestUseCache(e.target.checked)} />
                  Generate optimized cache (latest parquet)
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: '8px', cursor: 'pointer' }}>
                  <input type="checkbox" checked={ingestStrictTimestamps} onChange={(e) => setIngestStrictTimestamps(e.target.checked)} />
                  Strict bar intervals (fail if spacing inconsistent)
                </label>
              </div>

              <button onClick={runIngestion} disabled={isIngesting} style={{ marginTop: '32px', width: '100%', background: 'var(--accent-purple)' }}>
                {isIngesting ? <><div className="loader"></div> Executing Pipeline...</> : 'Run Ingestion Pipeline'}
              </button>
              
              {ingestResult && (
                <div style={{ marginTop: '24px', padding: '16px', border: '1px solid var(--accent-green)', borderRadius: '8px', background: 'rgba(16, 185, 129, 0.1)' }}>
                  <h4 style={{ color: 'var(--accent-green)', marginTop: 0 }}>Pipeline Successful!</h4>
                  <ul style={{ margin: 0, paddingLeft: '20px', color: 'var(--text-secondary)' }}>
                    <li>Ticker: {ingestResult.ticker}</li>
                    {ingestResult.files_merged != null && (
                      <li>CSV files merged: {ingestResult.files_merged}</li>
                    )}
                    <li>Raw Rows Extracted: {ingestResult.initial_rows}</li>
                    <li>Clean Rows Stored: {ingestResult.cleaned_rows}</li>
                    <li>Optimized Parquet Cache Generated: {ingestResult.cache_generated ? 'Yes' : 'No'}</li>
                    {ingestResult.sanitization && (
                      <>
                        <li style={{ marginTop: '8px', color: 'var(--text-primary)' }}>Sanitization</li>
                        <li>Invalid OHLC rows dropped: {ingestResult.sanitization.invalid_ohlc_rows_dropped}</li>
                        <li>Close-jump outliers dropped: {ingestResult.sanitization.close_jump_outliers_dropped}</li>
                        <li>Duplicate timestamps dropped: {ingestResult.sanitization.duplicate_timestamp_rows_dropped}</li>
                        <li>Jump threshold used: {ingestResult.sanitization.max_close_jump_pct == null ? 'disabled' : ingestResult.sanitization.max_close_jump_pct}</li>
                      </>
                    )}
                  </ul>
                </div>
              )}
            </div>

            <p className="ingestion-cache-link" style={{ marginTop: '24px', fontSize: '0.875rem', color: 'var(--text-secondary)' }}>
              Market caches are managed in Lab settings (Cache tab).
              <button
                type="button"
                className="btn-link"
                style={{ marginLeft: '8px' }}
                onClick={() => openSettingsDrawer('cache')}
              >
                Open cache settings
              </button>
            </p>
          </div>
        )}

        {/* --- COMPARE EXPERIMENTS --- */}
        {activeTab === 'compare' && (
          <div className="animate-fade-in">
            <h1>Compare Experiments</h1>
            <p style={{ color: 'var(--text-secondary)', marginBottom: '32px' }}>Analyze performance deltas across multiple historical executions.</p>
            
            <div className="compare-layout">
              <div className="glass-panel compare-sidebar compare-layout__sidebar">
                <div className="compare-sidebar__header">
                  <div className="compare-sidebar__title">Historical Executions</div>
                  <div className="compare-sidebar__subtitle">
                    Select 2 or more to compare
                    {selectedRuns.length > 0 && (
                      <span className="compare-selection-count">{selectedRuns.length} selected</span>
                    )}
                  </div>
                </div>

                <form
                  className="compare-filters"
                  onSubmit={(e) => {
                    e.preventDefault();
                    fetchHistoricalRuns();
                  }}
                >
                  <div className="compare-filters__title">
                    <span>🔍</span> Filters
                  </div>
                  <div className="compare-filters__field">
                    <label>Strategy name</label>
                    <input type="text" placeholder="Contains…" value={execStrategyFilter} onChange={(e) => setExecStrategyFilter(e.target.value)} />
                  </div>
                  <div className="compare-filters__dates">
                    <div className="compare-filters__field">
                      <label>From</label>
                      <input type="date" value={execFromDate} onChange={(e) => setExecFromDate(e.target.value)} />
                    </div>
                    <div className="compare-filters__field">
                      <label>To</label>
                      <input type="date" value={execToDate} onChange={(e) => setExecToDate(e.target.value)} />
                    </div>
                  </div>
                  <button type="submit" className="btn-secondary" style={{ padding: '8px', borderRadius: '6px', fontSize: 'var(--text-sm)' }}>
                    Apply filters
                  </button>
                </form>

                <div className="compare-sidebar__runs">
                  {filteredHistoricalRuns.map(run => {
                    const ret = Number(run.total_return ?? 0);
                    const isSelected = selectedRuns.includes(run.id);
                    const isNeg = ret < 0;
                    return (
                      <div
                        key={run.id}
                        className={`compare-run-card${isNeg ? ' compare-run-card--negative' : ''}${isSelected ? ' compare-run-card--selected' : ''}`}
                        onClick={() => toggleRunSelection(run.id)}
                      >
                        <input
                          type="checkbox"
                          className="compare-run-card__checkbox"
                          checked={isSelected}
                          onChange={() => {}}
                          tabIndex={-1}
                        />
                        <div className="compare-run-card__body">
                          <div className="compare-run-card__header">
                            <span className="compare-run-card__id">Run #{run.id}</span>
                            {run.strategy_name && (
                              <span className="compare-run-card__badge">{run.strategy_name}</span>
                            )}
                          </div>
                          <div className="compare-run-card__date">{new Date(run.run_date).toLocaleString()}</div>
                          <div className="compare-run-card__metrics">
                            <span className={`compare-run-card__metric ${ret >= 0 ? 'compare-run-card__metric--positive' : 'compare-run-card__metric--negative'}`}>
                              {ret >= 0 ? '▲' : '▼'} {run.total_return}%
                            </span>
                            <span className="compare-run-card__metric" style={{ color: 'var(--text-secondary)' }}>
                              Sharpe {run.sharpe_ratio}
                            </span>
                          </div>
                          <div className="compare-run-card__actions">
                            <button type="button" className="btn-outline" onClick={(e) => { e.stopPropagation(); loadExecutionToDashboard(run.id); }}>
                              Open in dashboard
                            </button>
                            <button
                              type="button"
                              className="btn-outline btn-outline--danger"
                              onClick={(e) => handleDeleteExecution(run.id, e)}
                            >
                              Delete
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>

                <div className="compare-sidebar__footer">
                  <button 
                    onClick={runComparison} 
                    disabled={selectedRuns.length < 2 || isComparing} 
                    style={{ width: '100%' }}
                  >
                    {isComparing ? <><div className="loader"></div> Comparing...</> : `Compare Selected (${selectedRuns.length})`}
                  </button>
                  <button
                    type="button"
                    className="btn-outline btn-outline--danger"
                    style={{ width: '100%', marginTop: '10px' }}
                    onClick={handleClearAllExecutions}
                  >
                    Clear all run history
                  </button>
                </div>
              </div>
              
              <div className="compare-layout__main">
                {!comparisonData && (
                  <div className="glass-panel compare-empty-premium" style={{ height: '100%' }}>
                    <div className="compare-empty-premium__icon">
                      <GitCompare size={28} color="var(--accent-indigo)" />
                    </div>
                    <div className="compare-empty-premium__title">Comparison Workspace</div>
                    <div className="compare-empty-premium__desc">
                      Visualize performance deltas, overlaid equity curves, and identify winning strategies across runs.
                    </div>
                    <div className="compare-empty-premium__steps">
                      <div className="compare-empty-premium__step"><span className="compare-empty-premium__step-num">1</span> Select runs</div>
                      <div className="compare-empty-premium__step"><span className="compare-empty-premium__step-num">2</span> Compare</div>
                      <div className="compare-empty-premium__step"><span className="compare-empty-premium__step-num">3</span> Analyze</div>
                    </div>
                  </div>
                )}
                {comparisonData && (
                  <div className="compare-results-enter">
                    <div className="compare-header">
                      <div className="compare-header__title">
                        <h2 style={{ margin: 0 }}>Comparison Results</h2>
                        <span className="compare-selection-count">{comparisonData.executions.length} runs</span>
                      </div>
                      <div className="compare-header__exports">
                        <button type="button" className="btn-export-purple" onClick={exportComparison}>Export CSV</button>
                        <button type="button" className="btn-export-green" onClick={exportComparisonXlsx}>Export Excel</button>
                      </div>
                    </div>

                    {compareWinners && (
                      <div className="compare-kpi-strip">
                        <div className="compare-kpi-card">
                          <div className="compare-kpi-card__icon compare-kpi-card__icon--gold">🏆</div>
                          <div className="compare-kpi-card__text">
                            <span className="compare-kpi-card__label">Best Return</span>
                            <span className="compare-kpi-card__value">Run #{compareWinners.bestReturn.id} — {compareWinners.bestReturn.metrics?.total_return}%</span>
                          </div>
                        </div>
                        <div className="compare-kpi-card">
                          <div className="compare-kpi-card__icon compare-kpi-card__icon--blue">📊</div>
                          <div className="compare-kpi-card__text">
                            <span className="compare-kpi-card__label">Best Sharpe</span>
                            <span className="compare-kpi-card__value">Run #{compareWinners.bestSharpe.id} — {compareWinners.bestSharpe.metrics?.sharpe_ratio}</span>
                          </div>
                        </div>
                        <div className="compare-kpi-card">
                          <div className="compare-kpi-card__icon compare-kpi-card__icon--green">🛡️</div>
                          <div className="compare-kpi-card__text">
                            <span className="compare-kpi-card__label">Lowest Drawdown</span>
                            <span className="compare-kpi-card__value">Run #{compareWinners.lowestDD.id} — {compareWinners.lowestDD.metrics?.max_drawdown}%</span>
                          </div>
                        </div>
                      </div>
                    )}
                    
                    <div className="glass-panel" style={{ marginBottom: '24px', overflowX: 'auto' }}>
                      <div className="compare-chart-title">
                        <span className="compare-chart-title__dot"></span>
                        Delta Metrics (vs Base Run #{comparisonData.executions[0].id})
                      </div>
                      <table className="compare-table">
                        <thead>
                          <tr>
                            <th>Run ID</th>
                            <th>Return (%)</th>
                            <th>Δ Ret</th>
                            <th>Δ Ret %</th>
                            <th>Sharpe</th>
                            <th>Δ Sharpe</th>
                            <th>Win%</th>
                            <th>Δ Win</th>
                            <th>DD</th>
                            <th>Δ DD</th>
                          </tr>
                        </thead>
                        <tbody>
                          {comparisonData.executions.map(ex => {
                            const isBase = !ex.deltas;
                            const renderDelta = (val, invertColor = false) => {
                              if (isBase) return <span className="delta-pill delta-pill--neutral">—</span>;
                              if (val == null) return <span className="delta-pill delta-pill--neutral">—</span>;
                              const num = Number(val);
                              const isPos = invertColor ? num <= 0 : num >= 0;
                              return (
                                <span className={`delta-pill ${isPos ? 'delta-pill--positive' : 'delta-pill--negative'}`}>
                                  <span className="delta-pill__arrow">{num > 0 ? '▲' : num < 0 ? '▼' : ''}</span>
                                  {num > 0 ? `+${val}` : val}
                                </span>
                              );
                            };
                            return (
                              <tr key={ex.id} className={isBase ? 'compare-table__row--base' : ''}>
                                <td style={{ fontWeight: 700 }}>#{ex.id}</td>
                                <td>{ex.metrics.total_return}</td>
                                <td>{renderDelta(ex.deltas?.total_return)}</td>
                                <td>{ex.deltas_pct ? <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>{ex.deltas_pct.total_return}%</span> : <span className="delta-pill delta-pill--neutral">—</span>}</td>
                                <td>{ex.metrics.sharpe_ratio}</td>
                                <td>{renderDelta(ex.deltas?.sharpe_ratio)}</td>
                                <td>{ex.metrics.win_rate}</td>
                                <td>{renderDelta(ex.deltas?.win_rate)}</td>
                                <td>{ex.metrics.max_drawdown}</td>
                                <td>{renderDelta(ex.deltas?.max_drawdown, true)}</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>

                    {compareBarData.length > 0 && (
                      <div className="glass-panel compare-chart-panel" style={{ marginBottom: '24px' }}>
                        <div className="compare-chart-title">
                          <span className="compare-chart-title__dot"></span>
                          Discrete Metrics by Run
                        </div>
                        <div style={{ width: '100%', height: 300 }}>
                          <ResponsiveContainer>
                            <BarChart data={compareBarData} barCategoryGap="20%">
                              <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                              <XAxis dataKey="label" stroke="var(--text-secondary)" tick={{ fontSize: 12 }} />
                              <YAxis yAxisId="left" stroke="var(--text-secondary)" tick={{ fontSize: 12 }} />
                              <YAxis yAxisId="right" orientation="right" stroke="var(--text-secondary)" tick={{ fontSize: 12 }} />
                              <Tooltip
                                contentStyle={{ backgroundColor: 'rgba(18, 20, 28, 0.95)', border: '1px solid var(--border-glass)', borderRadius: '10px', backdropFilter: 'blur(8px)' }}
                                cursor={{ fill: 'rgba(99, 102, 241, 0.06)' }}
                              />
                              <Legend />
                              <Bar yAxisId="left" dataKey="total_return" name="Total return (%)" fill="var(--accent-indigo)" radius={[4, 4, 0, 0]} />
                              <Bar yAxisId="right" dataKey="win_rate" name="Win rate (%)" fill="var(--accent-green)" radius={[4, 4, 0, 0]} />
                            </BarChart>
                          </ResponsiveContainer>
                        </div>
                      </div>
                    )}
                    
                    <div className="glass-panel compare-chart-panel">
                      <div className="compare-chart-title">
                        <span className="compare-chart-title__dot"></span>
                        Overlaid Equity Curves
                      </div>
                      <div style={{ width: '100%', height: 400 }}>
                        <ResponsiveContainer>
                          <LineChart>
                            <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                            <XAxis dataKey="timestamp" type="category" allowDuplicatedCategory={false} stroke="var(--text-secondary)" tick={{fontSize: 12}} />
                            <YAxis stroke="var(--text-secondary)" domain={['auto', 'auto']} tick={{fontSize: 12}} />
                            <Tooltip
                              contentStyle={{ backgroundColor: 'rgba(18, 20, 28, 0.95)', border: '1px solid var(--border-glass)', borderRadius: '10px', backdropFilter: 'blur(8px)' }}
                            />
                            <Legend />
                            {comparisonData.curves.map((curve_obj, idx) => {
                               const colors = ['#8b5cf6', '#10b981', '#3b82f6', '#f59e0b', '#ef4444'];
                               return (
                                 <Line 
                                   key={curve_obj.id} 
                                   data={curve_obj.curve} 
                                   type="monotone" 
                                   dataKey="equity" 
                                   stroke={colors[idx % colors.length]} 
                                   strokeWidth={2.5} 
                                   dot={false} 
                                   name={`Run #${curve_obj.id}`}
                                   animationDuration={800}
                                   animationBegin={idx * 200}
                                 />
                               );
                            })}
                          </LineChart>
                        </ResponsiveContainer>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        )}

        {/* --- ANALYTICS --- */}
        {activeTab === 'analytics' && (
          <div className="animate-fade-in analytics-grid-main">
            <h1>Advanced Portfolio Analytics</h1>

            <div className="analytics-toolbar">
              <span className="analytics-toolbar__summary">
                {analyticsData?.portfolio_strategies?.length ?? portfolioStrategies.length ?? 0} strategies
                {(analyticsData?.excluded_strategies?.length ?? 0) > 0 && (
                  <> · {analyticsData.excluded_strategies.length} hidden from matrix</>
                )}
              </span>
              <button type="button" className="btn-secondary" onClick={() => openSettingsDrawer('portfolio')}>
                Manage portfolio
              </button>
            </div>
            
            {analyticsLoading ? (
              <div style={{ textAlign: 'center', padding: '64px' }}><div className="loader" style={{margin: 'auto'}}></div><p>Aggregating Metrics...</p></div>
            ) : analyticsError ? (
              <div className="glass-panel" style={{ padding: '32px', textAlign: 'center' }}>
                <p style={{ color: 'var(--accent-red)', marginBottom: '16px' }}>{analyticsError}</p>
                <button type="button" className="btn-primary" onClick={() => fetchAnalytics(true)}>Retry</button>
              </div>
            ) : !analyticsData ? (
              <div style={{ textAlign: 'center', padding: '64px' }}><p style={{ color: 'var(--text-secondary)' }}>No analytics data yet. Run backtests to populate metrics.</p></div>
            ) : (
              <>
                <div className="analytics-subtabs" role="tablist" aria-label="Analytics views">
                  {[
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
                  ].map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      role="tab"
                      aria-selected={analyticsPanel === t.id}
                      className={`analytics-subtab${analyticsPanel === t.id ? ' analytics-subtab--active' : ''}`}
                      onClick={() => setAnalyticsPanel(t.id)}
                    >
                      {t.label}
                    </button>
                  ))}
                </div>

                {analyticsPanel === 'scatter' && (
                  <div className="analytics-row">
                    <div className="glass-panel" style={{ flex: 1 }}>
                      <h3>Risk vs Return Quadrant</h3>
                      <p style={{ fontSize: '0.875rem', color: 'var(--text-secondary)', marginBottom: '16px' }}>Max Drawdown vs Annualized Return</p>
                      <div style={{ height: 320, width: '100%' }}>
                        <ResponsiveContainer>
                          <ScatterChart margin={{ top: 20, right: 20, bottom: 20, left: 0 }}>
                            <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                            <XAxis type="number" dataKey="risk" name="Max Drawdown (%)" stroke="var(--text-secondary)" tick={{ fontSize: 12 }} />
                            <YAxis type="number" dataKey="return" name="Annual Return (%)" stroke="var(--text-secondary)" tick={{ fontSize: 12 }} />
                            <ZAxis type="number" dataKey="sharpe" range={[50, 400]} name="Sharpe Ratio" />
                            <Tooltip
                              cursor={{ strokeDasharray: '3 3' }}
                              contentStyle={{ backgroundColor: 'var(--bg-secondary)', border: '1px solid var(--border-glass)', borderRadius: '8px' }}
                              formatter={(value, name) => [value, name]}
                            />
                            <Scatter name="Strategies" data={analyticsData.scatter} fill="var(--accent-indigo)" />
                          </ScatterChart>
                        </ResponsiveContainer>
                      </div>
                    </div>
                  </div>
                )}

                {analyticsPanel === 'correlation' && (
                  <div className="analytics-row">
                    <div className="glass-panel" style={{ flex: 1, overflowX: 'auto' }}>
                      <h3>Correlation Matrix</h3>
                      <p style={{ fontSize: '0.875rem', color: 'var(--text-secondary)', marginBottom: '16px' }}>Pearson correlations between strategies.</p>
                      <div className="heatmap-grid">
                        {analyticsData.portfolio_strategies.map((rowName) => (
                          <div key={rowName} className="heatmap-row">
                            <div className="heatmap-label">{rowName}</div>
                            {analyticsData.portfolio_strategies.map((colName) => {
                              const cell = analyticsData.correlation.find((c) => c.x === rowName && c.y === colName);
                              return (
                                <div
                                  key={`${rowName}-${colName}`}
                                  className="heatmap-cell"
                                  style={{ backgroundColor: getHeatmapColor(cell?.value || 0) }}
                                  title={`${rowName} vs ${colName}: ${cell?.value}`}
                                >
                                  {cell?.value}
                                </div>
                              );
                            })}
                          </div>
                        ))}
                      </div>
                    </div>
                  </div>
                )}

                {analyticsPanel === 'portfolio' && (
                  <div className="analytics-row">
                    <div className="glass-panel" style={{ flex: 1 }}>
                      <h3>Portfolio Simulator</h3>
                      <p style={{ fontSize: '0.875rem', color: 'var(--text-secondary)', marginBottom: '16px' }}>Select strategies and assign capital weights.</p>
                      <div style={{ display: 'flex', gap: '16px' }}>
                        <div style={{ minWidth: '150px' }}>
                          {analyticsData.portfolio_strategies.map((strat) => (
                            <div key={strat} style={{ marginBottom: '8px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                              <span style={{ fontSize: '0.875rem' }}>{strat}</span>
                              <input
                                type="number"
                                style={{ width: '60px', padding: '4px' }}
                                value={portfolioWeights[strat]}
                                onChange={(e) => setPortfolioWeights({ ...portfolioWeights, [strat]: Number(e.target.value) })}
                              />
                            </div>
                          ))}
                        </div>
                        <div style={{ height: 280, width: '100%' }}>
                          <ResponsiveContainer>
                            <LineChart data={portfolioSimData}>
                              <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                              <XAxis dataKey="step" stroke="var(--text-secondary)" tick={false} />
                              <YAxis stroke="var(--text-secondary)" domain={['auto', 'auto']} tick={{ fontSize: 12 }} />
                              <Tooltip contentStyle={{ backgroundColor: 'var(--bg-secondary)', border: '1px solid var(--border-glass)' }} />
                              <Line type="monotone" dataKey="portfolioEquity" stroke="var(--accent-green)" strokeWidth={3} dot={false} name="Aggregated Equity" />
                            </LineChart>
                          </ResponsiveContainer>
                        </div>
                      </div>
                    </div>
                  </div>
                )}

                {analyticsPanel === 'monte' && (
                  <div className="analytics-row">
                    <div className="glass-panel" style={{ flex: 1 }}>
                      <h3>Monte Carlo Simulations</h3>
                      <p style={{ fontSize: '0.875rem', color: 'var(--text-secondary)', marginBottom: '16px' }}>20 paths. Shaded area maps 5th to 95th Percentile.</p>
                      <div style={{ height: 320, width: '100%' }}>
                        <ResponsiveContainer>
                          <LineChart data={analyticsData.monte_carlo}>
                            <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                            <XAxis dataKey="step" stroke="var(--text-secondary)" tick={false} />
                            <YAxis stroke="var(--text-secondary)" domain={['auto', 'auto']} tick={{ fontSize: 12 }} />
                            {Array.from({ length: 20 }).map((_, i) => (
                              <Line
                                key={i}
                                type="monotone"
                                dataKey={`path_${i}`}
                                stroke={i === 0 ? 'var(--accent-purple)' : 'rgba(139, 92, 246, 0.15)'}
                                strokeWidth={i === 0 ? 3 : 1}
                                dot={false}
                                isAnimationActive={false}
                              />
                            ))}
                          </LineChart>
                        </ResponsiveContainer>
                      </div>
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        )}

        {/* --- DASHBOARD --- */}
        {activeTab === 'dashboard' && (
          <div className="animate-fade-in">
            <h1>Performance Dashboard</h1>
            
            {!results ? (
              <div className="glass-panel" style={{ textAlign: 'center', padding: '48px' }}>
                <BarChart2 size={40} color="var(--text-secondary)" style={{ marginBottom: '12px' }} />
                <h3>Welcome to Trading Research Lab</h3>
                <p style={{ color: 'var(--text-secondary)', marginTop: '8px', marginBottom: '32px' }}>
                  Follow these steps to run your first backtest:
                </p>
                <div className="onboarding-grid">
                  <div className="onboarding-card" onClick={() => handleTabChange('ingestion')}>
                    <div className="onboarding-card__icon"><Database size={26} color="var(--accent-purple)" /></div>
                    <div className="onboarding-card__title">1. Load Data</div>
                    <div className="onboarding-card__desc">Upload a CSV or use a cached dataset</div>
                  </div>
                  <div className="onboarding-card" onClick={() => handleTabChange('strategy')}>
                    <div className="onboarding-card__icon"><Code size={26} color="var(--accent-indigo)" /></div>
                    <div className="onboarding-card__title">2. Design Strategy</div>
                    <div className="onboarding-card__desc">Code your logic or pick a template</div>
                  </div>
                  <div className="onboarding-card" onClick={() => handleTabChange('backtest')}>
                    <div className="onboarding-card__icon"><Settings size={26} color="var(--accent-green)" /></div>
                    <div className="onboarding-card__title">3. Launch Backtest</div>
                    <div className="onboarding-card__desc">Configure parameters and execute</div>
                  </div>
                </div>
              </div>
            ) : (
              <>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '24px' }}>
                  <h2 style={{margin: 0}}>Execution Results</h2>
                  {results.backtest_id && (
                    <button onClick={exportReport} style={{ padding: '8px 16px', background: 'var(--accent-indigo)', color: 'white', border: 'none', borderRadius: '4px', cursor: 'pointer' }}>
                      Export HTML Report
                    </button>
                  )}
                </div>
                <div className="metrics-grid" style={{ marginBottom: '32px' }}>
                  <div className="metric-card metric-card--primary">
                    <span className="metric-label">Final Equity</span>
                    <span className="metric-value">${results.metrics?.['Final Equity']?.toFixed(2)}</span>
                  </div>
                  <div className="metric-card">
                    <span className="metric-label">Total Return</span>
                    <span className="metric-value">{results.metrics?.['Total Return']?.toFixed(2)}%</span>
                  </div>
                  <div className="metric-card">
                    <span className="metric-label">Ann. Return</span>
                    <span className="metric-value">{results.metrics?.['Annualized Return']?.toFixed(2)}%</span>
                  </div>
                  <div className="metric-card">
                    <span className="metric-label">Sharpe Ratio</span>
                    <span className="metric-value">{results.metrics?.['Sharpe Ratio']?.toFixed(2)}</span>
                  </div>
                  <div className="metric-card negative">
                    <span className="metric-label">Max Drawdown</span>
                    <span className="metric-value">{results.metrics?.['Max Drawdown']?.toFixed(2)}%</span>
                  </div>
                  <div className="metric-card">
                    <span className="metric-label">Win Rate</span>
                    <span className="metric-value">{results.metrics?.['Win Rate']?.toFixed(2)}%</span>
                  </div>
                </div>

                <div className="analytics-row" style={{ marginBottom: '32px' }}>
                  <div className="glass-panel" style={{ flex: 2 }}>
                    <h3 style={{ marginBottom: results.series_truncated ? '8px' : '24px' }}>Equity Curve</h3>
                    {results.series_truncated && (
                      <p style={{ fontSize: '12px', color: 'var(--text-secondary)', marginBottom: '16px', marginTop: 0 }}>
                        The chart uses a sampled subset of points to reduce payload size; metrics reflect the full simulation.
                      </p>
                    )}
                    <div style={{ width: '100%', height: 350 }}>
                      <ResponsiveContainer>
                        <LineChart data={results.equity_curve}>
                          <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                          <XAxis dataKey="timestamp" stroke="var(--text-secondary)" tick={{fontSize: 12}} />
                          <YAxis stroke="var(--text-secondary)" domain={['auto', 'auto']} tick={{fontSize: 12}}/>
                          <Tooltip
                            contentStyle={{ backgroundColor: 'var(--bg-secondary)', border: '1px solid var(--border-glass)' }}
                            formatter={(value, name) => {
                              if (name === 'equity') return [Number(value).toFixed(2), 'Equity'];
                              return [value, name];
                            }}
                            labelFormatter={formatTooltipTimestamp}
                          />
                          <Line type="monotone" dataKey="equity" stroke="var(--accent-indigo)" strokeWidth={2} dot={false} />
                        </LineChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                  
                  <div className="glass-panel" style={{ flex: 1 }}>
                    <h3 style={{ marginBottom: '24px' }}>Monthly Returns (%)</h3>
                    <div style={{ width: '100%', height: 350 }}>
                      <ResponsiveContainer>
                        <BarChart data={results.monthly_returns}>
                          <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                          <XAxis dataKey="month" stroke="var(--text-secondary)" tick={{fontSize: 12}} />
                          <YAxis stroke="var(--text-secondary)" tick={{fontSize: 12}} />
                          <Tooltip
                            cursor={{fill: 'rgba(255,255,255,0.05)'}}
                            contentStyle={{ backgroundColor: 'var(--bg-secondary)', border: '1px solid var(--border-glass)' }}
                            labelStyle={{ color: '#f8fafc' }}
                            itemStyle={{ color: '#f8fafc' }}
                            formatter={(value, name) => [Number(value).toFixed(2), name]}
                          />
                          <Bar dataKey="return">
                            {results.monthly_returns?.map((entry, index) => (
                              <Cell key={`cell-${index}`} fill={entry.return >= 0 ? 'var(--accent-green)' : 'var(--accent-red)'} />
                            ))}
                          </Bar>
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                </div>
                
                <div className="glass-panel">
                  <h3 style={{ marginBottom: '24px' }}>Asset Price & Trade Execution</h3>
                  <div style={{ width: '100%', height: 400 }}>
                    <ResponsiveContainer>
                      <ComposedChart data={
                        results.equity_curve.map(pt => {
                          const dtStr = new Date(pt.timestamp).toISOString();
                          const trade = results.trade_log.find(t => new Date(t.timestamp).toISOString() === dtStr);
                          let buy_marker = null;
                          let sell_marker = null;
                          if (trade) {
                            if (trade.action.includes('BUY') || trade.action.includes('COVER')) buy_marker = pt.close;
                            else sell_marker = pt.close;
                          }
                          return { ...pt, buy_marker, sell_marker };
                        })
                      }>
                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                        <XAxis dataKey="timestamp" stroke="var(--text-secondary)" tick={{fontSize: 12}} />
                        <YAxis stroke="var(--text-secondary)" domain={['auto', 'auto']} tick={{fontSize: 12}} />
                        <Tooltip contentStyle={{ backgroundColor: 'var(--bg-secondary)', border: '1px solid var(--border-glass)' }} />
                        <Line type="monotone" dataKey="close" stroke="#94a3b8" strokeWidth={1.5} dot={false} name="Asset Price" />
                        <Scatter dataKey="buy_marker" fill="var(--accent-green)" name="Buy/Cover" />
                        <Scatter dataKey="sell_marker" fill="var(--accent-red)" name="Sell/Short" />
                      </ComposedChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              </>
            )}
          </div>
        )}

        {/* --- STRATEGY LAB --- */}
        {activeTab === 'strategy' && (
          <div className="animate-fade-in" style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
            <div style={{ marginBottom: '24px' }}>
              <h1>Strategy Lab</h1>
              <p style={{ color: 'var(--text-secondary)' }}>Code your trading logic in Python. The BacktestEngine will compile it in real-time.</p>
            </div>
            <div className="glass-panel" style={{ marginBottom: '16px' }}>
              <div
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  alignItems: 'flex-end',
                  gap: '16px',
                  marginBottom: 0,
                }}
              >
                <div className="input-group" style={{ flex: '1 1 220px', marginBottom: 0 }}>
                  <label>Strategy template</label>
                  <select
                    value={selectedTemplate}
                    onChange={(e) => {
                      const name = e.target.value;
                      setSelectedTemplate(name);
                      const tpl = strategyTemplates.find((t) => t.name === name);
                      if (tpl) {
                        setStrategyCode(tpl.code);
                        setAiGeneratedStrategyName('');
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
                  onClick={openSaveStrategyModal}
                  style={{
                    flex: '0 0 auto',
                    padding: '10px 20px',
                    fontWeight: 600,
                    borderRadius: '8px',
                    border: 'none',
                    cursor: 'pointer',
                    background: 'linear-gradient(135deg, var(--accent-indigo), #6366f1)',
                    color: '#fff',
                    boxShadow: '0 2px 12px rgba(99, 102, 241, 0.35)',
                  }}
                >
                  Save strategy
                </button>
                {selectedTemplate && isCustomTemplate(selectedTemplate) && (
                  <button
                    type="button"
                    className="btn-outline btn-outline--danger"
                    title="Removes code from this browser only. Does not delete backtest runs."
                    onClick={() => deleteCustomStrategy(selectedTemplate)}
                    style={{ flex: '0 0 auto', padding: '10px 16px', borderRadius: '8px' }}
                  >
                    Remove saved template
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setAiGenerateModalOpen(true)}
                  disabled={isAiGeneratingStrategy}
                  style={{
                    flex: '0 0 auto',
                    padding: '10px 20px',
                    fontWeight: 600,
                    borderRadius: '8px',
                    border: 'none',
                    cursor: isAiGeneratingStrategy ? 'not-allowed' : 'pointer',
                    opacity: isAiGeneratingStrategy ? 0.75 : 1,
                    background: 'linear-gradient(135deg, var(--accent-indigo), #6366f1)',
                    color: '#fff',
                    boxShadow: '0 2px 12px rgba(99, 102, 241, 0.35)',
                  }}
                >
                  Generate AI Strategy
                </button>
              </div>
              {selectedTemplatePortfolioEntry && (
                <p className="strategy-lab-portfolio-hint" style={{ marginTop: '12px', marginBottom: 0, fontSize: '0.875rem', color: 'var(--text-secondary)' }}>
                  &quot;{templateToDisplayName(selectedTemplate)}&quot; has {selectedTemplatePortfolioEntry.run_count} backtest run(s) in history.{' '}
                  <button type="button" className="btn-link" onClick={() => openSettingsDrawer('portfolio')}>
                    Manage in Lab settings
                  </button>
                </p>
              )}
            </div>
            
            <div
              className="editor-wrapper"
              style={{ flexGrow: 1, minHeight: '500px', position: 'relative' }}
            >
              <Editor
                height="100%"
                defaultLanguage="python"
                theme="vs-dark"
                value={strategyCode}
                onChange={(val) => setStrategyCode(val)}
                options={{
                  readOnly: isAiGeneratingStrategy,
                  minimap: { enabled: false },
                  fontSize: 14,
                  fontFamily: "'JetBrains Mono', 'Menlo', monospace",
                }}
              />
              {isAiGeneratingStrategy && (
                <div
                  role="status"
                  aria-live="polite"
                  style={{
                    position: 'absolute',
                    inset: 0,
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: '16px',
                    background: 'rgba(15, 23, 42, 0.72)',
                    backdropFilter: 'blur(4px)',
                    borderRadius: 'inherit',
                    zIndex: 5,
                  }}
                >
                  <div className="loader" />
                  <span style={{ color: '#e2e8f0', fontWeight: 600 }}>
                    <CyclingMessages messages={[
                      "Connecting to AI model...",
                      "Designing trading logic...",
                      "Writing Python code...",
                      "Almost done..."
                    ]} interval={3000} />
                  </span>
                </div>
              )}
            </div>
          </div>
        )}

        {/* --- BACKTEST HUB --- */}
        {activeTab === 'backtest' && (
          <div className="animate-fade-in">
            <h1>Backtest Hub</h1>
            <p style={{ color: 'var(--text-secondary)', marginBottom: '32px' }}>Configure structural parameters and data sources.</p>
            
            <div className="glass-panel" style={{ maxWidth: '600px' }}>

              <details className="backtest-details" open>
                <summary className="backtest-details__summary">
                  <span className="form-section-title" style={{ marginTop: 0 }}>Data source</span>
                </summary>
              <div className="input-group">
                <label>Historical CSV Dataset</label>
                <input
                  ref={backtestCsvRef}
                  type="file"
                  accept=".csv"
                  style={{ display: 'none' }}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f && pickCsvFile(f)) setFile(f);
                    e.target.value = '';
                  }}
                />
                <div
                  role="button"
                  tabIndex={0}
                  className={`file-dropzone${file ? ' has-file' : ''}`}
                  onClick={() => backtestCsvRef.current?.click()}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      backtestCsvRef.current?.click();
                    }
                  }}
                  onDragOver={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                  }}
                  onDrop={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    const f = e.dataTransfer.files?.[0];
                    if (f && pickCsvFile(f)) setFile(f);
                  }}
                >
                  {file ? (
                    <>
                      <span className="file-dropzone__filename">{file.name}</span>
                      <span className="file-dropzone__label">{formatFileSize(file.size)}</span>
                      <button
                        type="button"
                        className="file-dropzone__remove"
                        onClick={(e) => {
                          e.stopPropagation();
                          setFile(null);
                          if (backtestCsvRef.current) backtestCsvRef.current.value = '';
                        }}
                      >
                        Remove
                      </button>
                    </>
                  ) : (
                    <>
                      <span className="file-dropzone__label">Drag and drop a CSV here, or click to browse</span>
                      <span className="file-dropzone__label" style={{ fontSize: 'var(--text-xs)' }}>
                        If empty, the engine uses the cached dataset or dummy data. .csv only
                      </span>
                    </>
                  )}
                </div>
              </div>

              <div className="input-group">
                <label>Cached Dataset (Parquet)</label>
                <select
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
                <span style={{ fontSize: '12px', color: 'var(--text-secondary)' }}>
                  Used when no CSV file is selected.
                </span>
              </div>

              <div style={{ display: 'flex', gap: '16px' }}>
                <div className="input-group" style={{ flex: 1 }}>
                  <label>Start Date</label>
                  <input
                    type="date"
                    value={startDate}
                    min={datasetDateBounds.min || undefined}
                    max={datasetDateBounds.max || undefined}
                    onChange={(e) => {
                      const v = e.target.value;
                      const { min, max } = datasetDateBounds;
                      let next = v;
                      if (min && max && v) next = clampDateToBounds(v, min, max);
                      setStartDate(next);
                      setEndDate((prevE) => (prevE && next && prevE < next ? next : prevE));
                    }}
                    className="input-date-backtest"
                  />
                </div>
                <div className="input-group" style={{ flex: 1 }}>
                  <label>End Date</label>
                  <input
                    type="date"
                    value={endDate}
                    min={datasetDateBounds.min || undefined}
                    max={datasetDateBounds.max || undefined}
                    onChange={(e) => {
                      const v = e.target.value;
                      const { min, max } = datasetDateBounds;
                      let next = v;
                      if (min && max && v) next = clampDateToBounds(v, min, max);
                      setEndDate(next);
                      setStartDate((prevS) => (prevS && next && prevS > next ? next : prevS));
                    }}
                    className="input-date-backtest"
                  />
                </div>
              </div>

              {datasetDateBounds.min && datasetDateBounds.max && (
                <div className="date-range-badge">
                  <span>
                    📅 Available range: <strong>{datasetDateBounds.min}</strong> → <strong>{datasetDateBounds.max}</strong>
                    {datasetPreviewRowCount != null && <span className="badge-candles"> ({datasetPreviewRowCount} candles)</span>}
                  </span>
                  <button
                    type="button"
                    className="btn-secondary date-range-badge__reset"
                    onClick={resetBacktestDateRange}
                    disabled={isFullBacktestDateRange || datasetPreviewLoading}
                    title="Restablecer fechas al rango completo del dataset"
                  >
                    Full range
                  </button>
                </div>
              )}

              {datasetPreviewLoading && (
                <p style={{ fontSize: '13px', color: 'var(--text-secondary)', marginTop: '8px' }}>
                  Loading dataset bounds…
                </p>
              )}
              {datasetPreviewError && !datasetPreviewLoading && (
                <p style={{ fontSize: '13px', color: '#f87171', marginTop: '8px' }} role="alert">
                  {datasetPreviewError}
                </p>
              )}
              {!datasetPreviewLoading && !datasetPreviewError && datasetPreviewChartData.length > 0 && (
                <div style={{ marginTop: '16px' }}>
                  <label style={{ display: 'block', marginBottom: '8px', fontSize: '13px', color: 'var(--text-secondary)' }}>
                    Close price preview (available history
                    {datasetPreviewRowCount != null ? `, ${datasetPreviewRowCount} candles` : ''})
                  </label>
                  <div style={{ width: '100%', height: 200 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={datasetPreviewChartData} margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#333" />
                        <XAxis
                          dataKey="ts"
                          tick={{ fontSize: 10, fill: '#94a3b8' }}
                          tickFormatter={(v) => formatTooltipTimestamp(v)}
                          minTickGap={28}
                        />
                        <YAxis
                          dataKey="close"
                          domain={['auto', 'auto']}
                          tick={{ fontSize: 10, fill: '#94a3b8' }}
                          width={56}
                        />
                        <Tooltip
                          labelFormatter={(v) => formatTooltipTimestamp(v)}
                          formatter={(value) => [Number(value).toFixed(4), 'Close']}
                          contentStyle={{ background: '#1e1e24', border: '1px solid #333' }}
                        />
                        <Line type="monotone" dataKey="close" stroke="#38bdf8" strokeWidth={1.2} dot={false} isAnimationActive={false} />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              )}
              </details>

              <details className="backtest-details" open>
                <summary className="backtest-details__summary">
                  <span className="form-section-title">Capital & costs</span>
                </summary>
              <div className="input-group">
                <label>Initial Capital (USD)</label>
                <input
                  type="number"
                  className={backtestFieldErrors.capital ? 'input-invalid' : ''}
                  value={capital}
                  onChange={(e) => setCapital(parseFloat(e.target.value))}
                />
                {backtestFieldErrors.capital && (
                  <p className="field-error-msg">Enter a positive number.</p>
                )}
              </div>
              <div style={{ display: 'flex', gap: '16px' }}>
                <div className="input-group" style={{ flex: 1 }}>
                  <label>Commission Rate</label>
                  <input
                    type="number"
                    step="0.0001"
                    min="0"
                    className={backtestFieldErrors.commission ? 'input-invalid' : ''}
                    value={commissionRate}
                    onChange={(e) => setCommissionRate(parseFloat(e.target.value))}
                  />
                  {backtestFieldErrors.commission && (
                    <p className="field-error-msg">Use 0–0.2 (fraction of trade).</p>
                  )}
                </div>
                <div className="input-group" style={{ flex: 1 }}>
                  <label>Slippage (%)</label>
                  <input
                    type="number"
                    step="0.0001"
                    min="0"
                    className={backtestFieldErrors.slippage ? 'input-invalid' : ''}
                    value={slippagePct}
                    onChange={(e) => setSlippagePct(parseFloat(e.target.value))}
                  />
                  {backtestFieldErrors.slippage && (
                    <p className="field-error-msg">Use 0–0.5 (as fraction, e.g. 0.0005).</p>
                  )}
                </div>
              </div>
              </details>

              <details className="backtest-details" open>
                <summary className="backtest-details__summary">
                  <span className="form-section-title">Execution mode</span>
                </summary>
              <div className="input-group" style={{ marginTop: '0' }}>
                <select
                  value={mode}
                  onChange={handleExecutionModeChange}
                  aria-label="Execution mode"
                >
                  <option value="SIMPLE">Simple Backtest</option>
                  <option value="OPTIMIZE" disabled={!canHyperOptimize}>Hyper-optimization + Backtest</option>
                </select>
                {!canHyperOptimize && (
                  <p className="field-error-msg" role="alert" style={{ marginTop: '8px' }}>
                    The current strategy is not compatible with automatic optimization. Use a moving-average template (short/long) or RSI, or switch to simple backtest.
                  </p>
                )}
              </div>

              {isOptimizationExecutionMode(mode) && (
                <div className="input-group">
                  <label>Walk-Forward Ratio (Train %)</label>
                  <input
                    type="number"
                    step="0.05"
                    min="0.1"
                    max="0.9"
                    className={backtestFieldErrors.train ? 'input-invalid' : ''}
                    value={trainRatio}
                    onChange={(e) => setTrainRatio(parseFloat(e.target.value))}
                  />
                  {backtestFieldErrors.train && (
                    <p className="field-error-msg">Use a value between 0.1 and 0.9.</p>
                  )}
                </div>
              )}

              {isOptimizationExecutionMode(mode) && (
                <details className="backtest-details" open>
                  <summary className="backtest-details__summary">
                    <span className="form-section-title">Optimization</span>
                  </summary>
                <div className="glass-panel" style={{ marginTop: '8px', padding: '16px', background: 'var(--bg-secondary)' }}>
                  <h4 style={{marginTop: 0, marginBottom: '16px'}}>Optimization Settings</h4>
                  
                  <div className="input-group" style={{ marginBottom: '12px' }}>
                    <label>Algorithm</label>
                    <select value={optimizationAlgo} onChange={(e) => setOptimizationAlgo(e.target.value)}>
                      <option value="RANDOM">Random Search</option>
                      <option value="GRID">Grid Search</option>
                      <option value="GA">Genetic Algorithm</option>
                    </select>
                  </div>
                  
                  <div className="input-group" style={{ marginBottom: '12px' }}>
                    <label>Objective Metric</label>
                    <select value={objectiveMetric} onChange={(e) => setObjectiveMetric(e.target.value)}>
                      <option value="Total Return">Total Return</option>
                      <option value="Sharpe Ratio">Sharpe Ratio</option>
                      <option value="Calmar Ratio">Calmar Ratio</option>
                      <option value="Win Rate">Win Rate</option>
                      <option value="Max Drawdown">Max Drawdown</option>
                    </select>
                  </div>

                  {strategyOptimizationKind === 'windows' && (
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px', marginTop: '12px' }}>
                      <div className="input-group">
                        <label>Short min / max / step</label>
                        <div style={{ display: 'flex', gap: '6px' }}>
                          <input type="number" placeholder="Min" aria-label="Short window minimum" value={optShortMin} onChange={(e) => setOptShortMin(Number(e.target.value))} style={{ width: '100%' }} />
                          <input type="number" placeholder="Max" aria-label="Short window maximum" value={optShortMax} onChange={(e) => setOptShortMax(Number(e.target.value))} style={{ width: '100%' }} />
                          <input type="number" placeholder="Step" aria-label="Short window step" min={1} value={optShortStep} onChange={(e) => setOptShortStep(Number(e.target.value))} style={{ width: '100%' }} />
                        </div>
                      </div>
                      <div className="input-group">
                        <label>Long min / max / step</label>
                        <div style={{ display: 'flex', gap: '6px' }}>
                          <input type="number" placeholder="Min" aria-label="Long window minimum" value={optLongMin} onChange={(e) => setOptLongMin(Number(e.target.value))} style={{ width: '100%' }} />
                          <input type="number" placeholder="Max" aria-label="Long window maximum" value={optLongMax} onChange={(e) => setOptLongMax(Number(e.target.value))} style={{ width: '100%' }} />
                          <input type="number" placeholder="Step" aria-label="Long window step" min={1} value={optLongStep} onChange={(e) => setOptLongStep(Number(e.target.value))} style={{ width: '100%' }} />
                        </div>
                      </div>
                    </div>
                  )}
                  {strategyOptimizationKind === 'rsi' && (
                    <p style={{ fontSize: '13px', color: 'var(--text-secondary)', marginTop: '12px', marginBottom: 0 }}>
                      rsi_period will be optimized from 5 to 30 (server-side range).
                    </p>
                  )}
                  
                  <div style={{ display: 'flex', gap: '16px' }}>
                    <div className="input-group" style={{ flex: 1 }}>
                      <label>Max Iterations (Generations)</label>
                      <input type="number" min="1" max="1000" value={optIterations} onChange={(e) => setOptIterations(Number(e.target.value))} />
                    </div>
                    
                    <div className="input-group" style={{ flex: 1 }}>
                      <label>Early Stopping (Rounds)</label>
                      <input type="number" min="0" max="100" value={earlyStoppingRounds} onChange={(e) => setEarlyStoppingRounds(Number(e.target.value))} />
                      <span style={{ fontSize: '10px', color: 'var(--text-secondary)'}}>0 to disable</span>
                    </div>
                  </div>
                  
                  {optimizationAlgo === 'GA' && (
                    <div style={{ marginTop: '16px' }}>
                      <div 
                        onClick={() => setShowAdvanced(!showAdvanced)} 
                        style={{ cursor: 'pointer', color: 'var(--accent-indigo)', fontSize: '0.875rem', marginBottom: '8px', display: 'inline-block' }}
                      >
                        {showAdvanced ? '▼ Hide Advanced Configuration' : '▶ Show Advanced Configuration'}
                      </div>
                      
                      {showAdvanced && (
                        <div style={{ display: 'flex', gap: '16px', background: 'rgba(0,0,0,0.2)', padding: '12px', borderRadius: '8px' }}>
                          <div className="input-group" style={{ flex: 1 }}>
                            <label>Population Size</label>
                            <input type="number" min="2" max="500" value={gaPopulationSize} onChange={(e) => setGaPopulationSize(Number(e.target.value))} />
                          </div>
                          
                          <div className="input-group" style={{ flex: 1 }}>
                            <label>Mutation Rate</label>
                            <input type="number" step="0.01" min="0.0" max="1.0" value={gaMutationRate} onChange={(e) => setGaMutationRate(Number(e.target.value))} />
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </div>
                </details>
              )}

              <div className="input-group" style={{ marginTop: '20px' }}>
                <label style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: '10px', cursor: 'pointer' }}>
                  <span style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <input type="checkbox" checked={failOnIrregularIntervals} onChange={(e) => setFailOnIrregularIntervals(e.target.checked)} />
                    Strict timestamp spacing (reject uneven bar intervals)
                  </span>
                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)', fontWeight: 400, lineHeight: 1.45, cursor: 'default' }}>
                    When enabled, the engine aborts if bar timestamps are not evenly spaced; no rows are silently dropped. Turn off to allow irregular spacing.
                  </span>
                </label>
              </div>
              </details>

              <div className="backtest-form__footer">
                <button
                  type="button"
                  onClick={runBacktest}
                  disabled={
                    isLoading ||
                    backtestFormInvalid ||
                    (isOptimizationExecutionMode(mode) && !canHyperOptimize)
                  }
                  style={{ width: '100%' }}
                >
                  {isLoading ? (
                    isOptimizationExecutionMode(mode) ? (
                      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '8px', padding: '4px 0' }}>
                        <div className="loader"></div>
                        <div style={{ fontSize: '13px', fontWeight: 'normal', opacity: 0.9 }}>
                          <CyclingMessages messages={[
                            "Initializing backtest engine...",
                            "Running optimization simulations...",
                            "Crunching numbers...",
                            "Finalizing results..."
                          ]} interval={3000} />
                        </div>
                      </div>
                    ) : (
                      <><div className="loader"></div> Processing Pipeline...</>
                    )
                  ) : (
                    'Launch Backtest Engine 🚀'
                  )}
                </button>
              </div>
              
            </div>
          </div>
        )}
      </main>
      </div>

      <WorkspaceSettingsDrawer
        open={settingsDrawerOpen}
        onClose={() => setSettingsDrawerOpen(false)}
        activeTab={settingsDrawerTab}
        onTabChange={setSettingsDrawerTab}
        portfolioStrategies={portfolioStrategies}
        onExcludeStrategy={handleExcludeStrategy}
        onUnexcludeStrategy={handleUnexcludeStrategy}
        onHardDeleteStrategyRuns={handleHardDeleteStrategyRuns}
        onRefreshAnalytics={refreshAnalytics}
        cacheOptions={cacheOptions}
        clearCacheIncludePartitions={clearCacheIncludePartitions}
        setClearCacheIncludePartitions={setClearCacheIncludePartitions}
        clearCacheIncludeTemp={clearCacheIncludeTemp}
        setClearCacheIncludeTemp={setClearCacheIncludeTemp}
        isClearingCache={isClearingCache}
        onClearCache={handleClearCache}
        formatFileSize={formatFileSize}
        runCount={historicalRuns.length}
        onClearAllExecutions={handleClearAllExecutions}
      />

      {aiGenerateModalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="ai-generate-title"
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(0,0,0,0.55)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 1000,
            padding: '24px',
          }}
          onClick={() => {
            if (!isAiGeneratingStrategy) setAiGenerateModalOpen(false);
          }}
        >
          <div
            className="glass-panel"
            style={{ maxWidth: '520px', width: '100%', padding: '24px', maxHeight: '90vh', overflowY: 'auto' }}
            onClick={(e) => e.stopPropagation()}
          >
            <h3 id="ai-generate-title" style={{ marginTop: 0 }}>
              Generate AI Strategy
            </h3>
            <p style={{ color: 'var(--text-secondary)', fontSize: '0.875rem', marginBottom: '16px' }}>
              Describe your idea for a focused strategy, or leave blank for a generic one.
            </p>
            <div className="input-group">
              <label htmlFor="ai-openai-model">AI model</label>
              <select
                id="ai-openai-model"
                value={aiOpenAiModel}
                onChange={handleAiOpenAiModelChange}
                onMouseDown={handleAiModelSelectMouseDown}
                disabled={isAiGeneratingStrategy}
                style={{ width: '100%' }}
              >
                {AI_OPENAI_MODEL_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="input-group">
              <label>Strategy brief</label>
              <textarea
                value={aiStrategyBrief}
                onChange={(e) => setAiStrategyBrief(e.target.value)}
                placeholder="e.g. Mean reversion for BTC on 1H bars from 2023–2024"
                rows={4}
                autoFocus
                style={{
                  width: '100%',
                  background: '#1e1e24',
                  color: '#fff',
                  border: '1px solid var(--border-glass)',
                  borderRadius: '8px',
                  padding: '10px 12px',
                  resize: 'vertical',
                  fontFamily: 'inherit',
                }}
              />
            </div>
            {aiHasStructuredWithoutBrief && (
              <p style={{ color: 'var(--accent-indigo)', fontSize: '0.8rem', margin: '0 0 12px' }}>
                Structured fields will still tailor the strategy even without a brief.
              </p>
            )}
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
              <div className="input-group" style={{ marginBottom: 0 }}>
                <label>Strategy family</label>
                <select
                  value={aiStrategyFamily}
                  onChange={(e) => setAiStrategyFamily(e.target.value)}
                  style={{ width: '100%' }}
                >
                  <option value="auto">Auto</option>
                  <option value="mean_reversion">Mean reversion</option>
                  <option value="trend">Trend</option>
                  <option value="momentum">Momentum</option>
                  <option value="breakout">Breakout</option>
                </select>
              </div>
              <div className="input-group" style={{ marginBottom: 0 }}>
                <label>Timeframe</label>
                <input
                  type="text"
                  placeholder="e.g. 1H"
                  value={aiStrategyTimeframe}
                  onChange={(e) => setAiStrategyTimeframe(e.target.value)}
                  style={{
                    width: '100%',
                    background: '#1e1e24',
                    color: '#fff',
                    border: '1px solid var(--border-glass)',
                    borderRadius: '8px',
                    padding: '10px 12px',
                  }}
                />
              </div>
            </div>
            <div className="input-group" style={{ marginTop: '12px' }}>
              <label>Ticker (optional)</label>
              <input
                type="text"
                placeholder="e.g. BTC"
                value={aiStrategyTicker}
                onChange={(e) => setAiStrategyTicker(e.target.value)}
                disabled={aiUseBacktestContext && !!inferTickerFromCacheName(selectedCacheFile)}
                style={{
                  width: '100%',
                  background: '#1e1e24',
                  color: '#fff',
                  border: '1px solid var(--border-glass)',
                  borderRadius: '8px',
                  padding: '10px 12px',
                }}
              />
            </div>
            <div className="input-group">
              <label>Market regime (optional)</label>
              <input
                type="text"
                placeholder="e.g. high volatility, ranging"
                value={aiStrategyRegime}
                onChange={(e) => setAiStrategyRegime(e.target.value)}
                style={{
                  width: '100%',
                  background: '#1e1e24',
                  color: '#fff',
                  border: '1px solid var(--border-glass)',
                  borderRadius: '8px',
                  padding: '10px 12px',
                }}
              />
            </div>
            <label
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '8px',
                cursor: 'pointer',
                fontSize: '0.875rem',
                marginBottom: '16px',
                flexWrap: 'wrap',
              }}
            >
              <input
                type="checkbox"
                checked={aiUseBacktestContext}
                onChange={(e) => setAiUseBacktestContext(e.target.checked)}
              />
              Use dataset from Backtest tab
              {aiUseBacktestContext && selectedCacheFile && (
                <span style={{ color: 'var(--text-secondary)' }}>({selectedCacheFile})</span>
              )}
            </label>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
              <div style={{ display: 'flex', gap: '12px', justifyContent: 'flex-end' }}>
                <button type="button" className="btn-secondary" onClick={() => setAiGenerateModalOpen(false)} disabled={isAiGeneratingStrategy}>
                  Cancel
                </button>
                <button
                  type="button"
                  className="btn-primary btn-primary--compact"
                  onClick={submitAiStrategyGeneration}
                  disabled={isAiGeneratingStrategy}
                >
                  Generate
                </button>
              </div>
              {isAiGeneratingStrategy && (
                <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '8px', padding: '8px 0' }}>
                  <div className="loader" style={{ width: '24px', height: '24px', borderWidth: '3px' }} />
                  <span style={{ fontSize: '14px', color: 'var(--text-secondary)' }}>
                    <CyclingMessages messages={[
                      "Connecting to AI model...",
                      "Designing trading logic...",
                      "Writing Python code...",
                      "Almost done..."
                    ]} interval={3000} />
                  </span>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {saveStrategyModalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="save-strategy-title"
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(0,0,0,0.55)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 1000,
            padding: '24px',
          }}
          onClick={() => setSaveStrategyModalOpen(false)}
        >
          <div
            className="glass-panel"
            style={{ maxWidth: '420px', width: '100%', padding: '24px' }}
            onClick={(e) => e.stopPropagation()}
          >
            <h3 id="save-strategy-title" style={{ marginTop: 0 }}>
              Save custom strategy
            </h3>
            <p style={{ color: 'var(--text-secondary)', fontSize: '0.875rem', marginBottom: '16px' }}>
              Enter a name to store the current editor code in this browser. It will appear under Strategy template.
            </p>
            <div className="input-group">
              <label>Strategy name</label>
              <input
                type="text"
                value={saveStrategyNameInput}
                onChange={(e) => setSaveStrategyNameInput(e.target.value)}
                placeholder="e.g. My RSI breakout"
                autoFocus
                style={{
                  width: '100%',
                  background: '#1e1e24',
                  color: '#fff',
                  border: '1px solid var(--border-glass)',
                  borderRadius: '8px',
                  padding: '10px 12px',
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') confirmSaveStrategy();
                  if (e.key === 'Escape') setSaveStrategyModalOpen(false);
                }}
              />
            </div>
            <div style={{ display: 'flex', gap: '12px', justifyContent: 'flex-end', marginTop: '20px' }}>
              <button type="button" className="btn-secondary" onClick={() => setSaveStrategyModalOpen(false)}>
                Cancel
              </button>
              <button type="button" className="btn-primary btn-primary--compact" onClick={confirmSaveStrategy}>
                Save
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
