import React, { useState, useEffect, useMemo } from 'react';
import Editor from '@monaco-editor/react';
import { 
  LineChart, Line, ScatterChart, Scatter, XAxis, YAxis, ZAxis, 
  Tooltip, ResponsiveContainer, CartesianGrid, Legend,
  BarChart, Bar, ComposedChart, Cell
} from 'recharts';
import axios from 'axios';
import { Activity, Code, Settings, BarChart2, PieChart, Database, GitCompare } from 'lucide-react';

/** Vacío en desarrollo: Vite reenvía `/api` al backend (vite.config.js). En build sin proxy, define VITE_API_URL. */
const API_BASE = import.meta.env.VITE_API_URL ?? '';
const apiUrl = (path) => `${API_BASE}${path}`;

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
const formatTooltipTimestamp = (value) => {
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return String(value);
  const pad = (n) => String(n).padStart(2, '0');
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())} ${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
};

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

export default function App() {
  const [activeTab, setActiveTab] = useState('dashboard');
  
  // Strategy State
  const [strategyCode, setStrategyCode] = useState(DEFAULT_STRATEGY);
  const [builtInTemplates, setBuiltInTemplates] = useState(FALLBACK_TEMPLATES);
  const [customStrategies, setCustomStrategies] = useState(() => readCustomStrategiesFromStorage());
  const [selectedTemplate, setSelectedTemplate] = useState('');
  const [saveStrategyModalOpen, setSaveStrategyModalOpen] = useState(false);
  const [saveStrategyNameInput, setSaveStrategyNameInput] = useState('');
  const [isAiGeneratingStrategy, setIsAiGeneratingStrategy] = useState(false);
  const [aiGeneratedStrategyName, setAiGeneratedStrategyName] = useState('');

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
  const [ingestTicker, setIngestTicker] = useState('UNKNOWN');
  const [ingestMaxCloseJumpPct, setIngestMaxCloseJumpPct] = useState(1);
  const [ingestUseCache, setIngestUseCache] = useState(true);
  const [ingestStrictTimestamps, setIngestStrictTimestamps] = useState(false);
  const [ingestFile, setIngestFile] = useState(null);
  const [ingestResult, setIngestResult] = useState(null);
  const [isIngesting, setIsIngesting] = useState(false);
  
  // Analytics State
  const [analyticsData, setAnalyticsData] = useState(null);
  const [portfolioWeights, setPortfolioWeights] = useState({});
  
  // Comparison State
  const [historicalRuns, setHistoricalRuns] = useState([]);
  const [selectedRuns, setSelectedRuns] = useState([]);
  const [comparisonData, setComparisonData] = useState(null);
  const [isComparing, setIsComparing] = useState(false);
  const [execStrategyFilter, setExecStrategyFilter] = useState('');
  const [execFromDate, setExecFromDate] = useState('');
  const [execToDate, setExecToDate] = useState('');

  const showApiError = (err, title = 'Error') => {
    setErrorTitle(title);
    let msg = err?.message ?? 'Error desconocido';
    const data = err?.response?.data;
    if (data && typeof data === 'object') {
      if (data.error != null) msg = String(data.error);
      else if (data.message != null) msg = String(data.message);
    } else if (typeof data === 'string') {
      msg = data;
    }
    if (!err?.response && (err?.code === 'ERR_NETWORK' || msg === 'Network Error')) {
      msg =
        'No hubo respuesta del servidor. Comprueba que la API esté en marcha (por ejemplo uvicorn en http://127.0.0.1:8000). Con CSV grandes el backtest puede tardar varios minutos: revisa la consola del backend. En desarrollo, usa `npm run dev` y el proxy de Vite hacia `/api`.';
    }
    setError(msg);
  };

  const handleTabChange = (tab) => {
    setError(null);
    setErrorTitle('Error');
    setActiveTab(tab);
  };

  useEffect(() => {
    if (activeTab === 'analytics' && !analyticsData) {
      fetchAnalytics();
    }
    if (activeTab === 'compare') {
      fetchHistoricalRuns();
    }
    if (activeTab === 'backtest') {
      fetchCacheOptions();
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

  const fetchAnalytics = async () => {
    try {
      const res = await axios.get(apiUrl('/api/analytics'));
      setAnalyticsData(res.data);
      
      // Init default weights equally
      const weights = {};
      res.data.portfolio_strategies.forEach(s => weights[s] = 20);
      setPortfolioWeights(weights);
    } catch (err) {
      console.error("Failed to fetch analytics", err);
    }
  };

  const fetchHistoricalRuns = async () => {
    try {
      const params = {};
      if (execStrategyFilter.trim()) params.strategy_name = execStrategyFilter.trim();
      if (execFromDate.trim()) params.from_date = execFromDate.trim();
      if (execToDate.trim()) params.to_date = execToDate.trim();
      const res = await axios.get(apiUrl('/api/executions'), { params });
      setHistoricalRuns(Array.isArray(res.data) ? res.data : []);
    } catch (err) {
      console.error("Failed to fetch historical runs", err);
      setHistoricalRuns([]);
    }
  };

  const loadExecutionToDashboard = async (id) => {
    setError(null);
    setErrorTitle('Error');
    try {
      const res = await axios.get(apiUrl(`/api/executions/${id}`));
      if (res.data?.success) {
        setResults(res.data);
        setActiveTab('dashboard');
      } else {
        setErrorTitle('Ejecución');
        setError(res.data?.error || 'No se pudo cargar la ejecución.');
      }
    } catch (err) {
      showApiError(err, 'Ejecución');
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

  const fetchCacheOptions = async () => {
    try {
      const res = await axios.get(apiUrl('/api/caches'));
      const caches = Array.isArray(res.data?.caches) ? res.data.caches : [];
      setCacheOptions(caches);
      if (caches.length > 0 && !selectedCacheFile) {
        setSelectedCacheFile(caches[0].name);
      }
    } catch (err) {
      console.error("Failed to fetch cache options", err);
      setCacheOptions([]);
    }
  };

  const runComparison = async () => {
    if (selectedRuns.length < 2) return;
    setIsComparing(true);
    setError(null);
    setErrorTitle('Error');
    try {
      const res = await axios.post(apiUrl('/api/compare'), { execution_ids: selectedRuns });
      setComparisonData(res.data);
    } catch (err) {
      showApiError(err, 'Comparación');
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
      } else {
        setErrorTitle('Backtest');
        setError(response.data.error || 'El motor devolvió un fallo.');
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

    if (ingestSourceType === 'LOCAL_CSV' && ingestFile) {
      formData.append('file', ingestFile);
    }

    try {
      const response = await axios.post(apiUrl('/api/ingest'), formData, { timeout: 300_000 });
      if (response.data.status === 'SUCCESS') {
        setIngestResult(response.data);
      } else {
        setErrorTitle('Ingestión de datos');
        setError(response.data.message || 'La ingesta falló.');
      }
    } catch (err) {
      showApiError(err, 'Ingestión de datos');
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

  const generateAiStrategy = async () => {
    setIsAiGeneratingStrategy(true);
    try {
      const response = await axios.post(
        apiUrl('/api/generate_ai_strategy'),
        {},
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
  const portfolioSimData = analyticsData?.monte_carlo.map(pt => {
    let combined = 0;
    Object.keys(portfolioWeights).forEach((strat, i) => {
      // Just visually combine Paths 0 to 4 weighted for the demo
      combined += (pt[`path_${i}`] || 10000) * (portfolioWeights[strat] / 100);
    });
    return { step: pt.step, portfolioEquity: combined };
  });

  const brandLogoSrc = `${import.meta.env.BASE_URL}trl-lab-logo.png`;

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
                  <input type="file" accept=".csv" onChange={(e) => setIngestFile(e.target.files[0])} style={{ padding: '8px' }} />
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
          </div>
        )}

        {/* --- COMPARE EXPERIMENTS --- */}
        {activeTab === 'compare' && (
          <div className="animate-fade-in">
            <h1>Compare Experiments</h1>
            <p style={{ color: 'var(--text-secondary)', marginBottom: '32px' }}>Analyze performance deltas across multiple historical executions.</p>
            
            <div style={{ display: 'flex', gap: '24px' }}>
              <div className="glass-panel" style={{ flex: '0 0 350px', maxHeight: '700px', overflowY: 'auto' }}>
                <h3>Historical Executions</h3>
                <p style={{ fontSize: '0.875rem', color: 'var(--text-secondary)', marginBottom: '12px' }}>Select 2 or more to compare</p>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', marginBottom: '12px' }}>
                  <input type="text" placeholder="Strategy name contains…" value={execStrategyFilter} onChange={(e) => setExecStrategyFilter(e.target.value)} style={{ padding: '8px' }} />
                  <input type="date" value={execFromDate} onChange={(e) => setExecFromDate(e.target.value)} style={{ padding: '8px' }} />
                  <input type="date" value={execToDate} onChange={(e) => setExecToDate(e.target.value)} style={{ padding: '8px' }} />
                  <button type="button" onClick={fetchHistoricalRuns} style={{ padding: '8px', background: 'var(--bg-secondary)', border: '1px solid var(--border-glass)', borderRadius: '4px', cursor: 'pointer' }}>
                    Apply filters
                  </button>
                </div>
                {historicalRuns.map(run => (
                  <div key={run.id} style={{ display: 'flex', alignItems: 'flex-start', gap: '10px', padding: '12px', borderBottom: '1px solid var(--border-glass)' }}>
                    <input 
                      type="checkbox" 
                      checked={selectedRuns.includes(run.id)} 
                      onChange={(e) => {
                        if (e.target.checked) setSelectedRuns([...selectedRuns, run.id]);
                        else setSelectedRuns(selectedRuns.filter(id => id !== run.id));
                      }}
                    />
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 'bold' }}>Run #{run.id}</div>
                      {run.strategy_name && (
                        <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>{run.strategy_name}</div>
                      )}
                      <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>{new Date(run.run_date).toLocaleString()}</div>
                      <div style={{ fontSize: '0.75rem', color: 'var(--accent-green)' }}>Return: {run.total_return}% | Sharpe: {run.sharpe_ratio}</div>
                      <button type="button" onClick={() => loadExecutionToDashboard(run.id)} style={{ marginTop: '6px', fontSize: '11px', padding: '4px 8px', cursor: 'pointer', borderRadius: '4px', border: '1px solid var(--accent-indigo)', background: 'transparent', color: 'var(--accent-indigo)' }}>
                        Open in dashboard
                      </button>
                    </div>
                  </div>
                ))}
                
                <button 
                  onClick={runComparison} 
                  disabled={selectedRuns.length < 2 || isComparing} 
                  style={{ marginTop: '16px', width: '100%' }}
                >
                  {isComparing ? 'Comparing...' : 'Compare Selected'}
                </button>
              </div>
              
              <div style={{ flex: 1 }}>
                {comparisonData && (
                  <div className="animate-fade-in">
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '24px', flexWrap: 'wrap', gap: '8px' }}>
                      <h2 style={{ margin: 0 }}>Comparison Results</h2>
                      <div style={{ display: 'flex', gap: '8px' }}>
                        <button onClick={exportComparison} style={{ background: 'var(--accent-purple)' }}>Export CSV</button>
                        <button onClick={exportComparisonXlsx} style={{ background: 'var(--accent-green)' }}>Export Excel</button>
                      </div>
                    </div>
                    
                    <div className="glass-panel" style={{ marginBottom: '24px' }}>
                      <h3 style={{ marginBottom: '16px' }}>Delta Metrics (vs Base Run #{comparisonData.executions[0].id})</h3>
                      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '0.875rem' }}>
                        <thead>
                          <tr style={{ borderBottom: '1px solid var(--border-glass)', textAlign: 'left' }}>
                            <th style={{ padding: '8px' }}>Run ID</th>
                            <th style={{ padding: '8px' }}>Return (%)</th>
                            <th style={{ padding: '8px' }}>Δ Ret</th>
                            <th style={{ padding: '8px' }}>Δ Ret %</th>
                            <th style={{ padding: '8px' }}>Sharpe</th>
                            <th style={{ padding: '8px' }}>Δ Sh</th>
                            <th style={{ padding: '8px' }}>Win%</th>
                            <th style={{ padding: '8px' }}>Δ Win</th>
                            <th style={{ padding: '8px' }}>DD</th>
                            <th style={{ padding: '8px' }}>Δ DD</th>
                          </tr>
                        </thead>
                        <tbody>
                          {comparisonData.executions.map(ex => (
                            <tr key={ex.id} style={{ borderBottom: '1px solid rgba(255,255,255,0.05)' }}>
                              <td style={{ padding: '8px', fontWeight: 'bold' }}>#{ex.id}</td>
                              <td style={{ padding: '8px' }}>{ex.metrics.total_return}</td>
                              <td style={{ padding: '8px', color: ex.deltas ? (ex.deltas.total_return >= 0 ? 'var(--accent-green)' : 'var(--accent-red)') : 'var(--text-secondary)' }}>
                                {ex.deltas ? (ex.deltas.total_return > 0 ? `+${ex.deltas.total_return}` : ex.deltas.total_return) : 'BASE'}
                              </td>
                              <td style={{ padding: '8px', fontSize: '11px' }}>{ex.deltas_pct ? `${ex.deltas_pct.total_return}%` : '—'}</td>
                              <td style={{ padding: '8px' }}>{ex.metrics.sharpe_ratio}</td>
                              <td style={{ padding: '8px', color: ex.deltas ? (ex.deltas.sharpe_ratio >= 0 ? 'var(--accent-green)' : 'var(--accent-red)') : 'var(--text-secondary)' }}>
                                {ex.deltas ? (ex.deltas.sharpe_ratio > 0 ? `+${ex.deltas.sharpe_ratio}` : ex.deltas.sharpe_ratio) : 'BASE'}
                              </td>
                              <td style={{ padding: '8px' }}>{ex.metrics.win_rate}</td>
                              <td style={{ padding: '8px', fontSize: '11px' }}>{ex.deltas ? ex.deltas.win_rate : '—'}</td>
                              <td style={{ padding: '8px' }}>{ex.metrics.max_drawdown}</td>
                              <td style={{ padding: '8px', color: ex.deltas ? (ex.deltas.max_drawdown <= 0 ? 'var(--accent-green)' : 'var(--accent-red)') : 'var(--text-secondary)' }}>
                                {ex.deltas ? (ex.deltas.max_drawdown > 0 ? `+${ex.deltas.max_drawdown}` : ex.deltas.max_drawdown) : 'BASE'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    {compareBarData.length > 0 && (
                      <div className="glass-panel" style={{ marginBottom: '24px' }}>
                        <h3 style={{ marginBottom: '16px' }}>Discrete metrics by run</h3>
                        <div style={{ width: '100%', height: 300 }}>
                          <ResponsiveContainer>
                            <BarChart data={compareBarData}>
                              <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                              <XAxis dataKey="label" stroke="var(--text-secondary)" tick={{ fontSize: 11 }} />
                              <YAxis yAxisId="left" stroke="var(--text-secondary)" tick={{ fontSize: 11 }} />
                              <YAxis yAxisId="right" orientation="right" stroke="var(--text-secondary)" tick={{ fontSize: 11 }} />
                              <Tooltip contentStyle={{ backgroundColor: 'var(--bg-secondary)', border: '1px solid var(--border-glass)' }} />
                              <Legend />
                              <Bar yAxisId="left" dataKey="total_return" name="Total return (%)" fill="var(--accent-indigo)" />
                              <Bar yAxisId="right" dataKey="win_rate" name="Win rate (%)" fill="var(--accent-green)" />
                            </BarChart>
                          </ResponsiveContainer>
                        </div>
                      </div>
                    )}
                    
                    <div className="glass-panel">
                      <h3 style={{ marginBottom: '16px' }}>Overlaid Equity Curves</h3>
                      <div style={{ width: '100%', height: 400 }}>
                        <ResponsiveContainer>
                          <LineChart>
                            <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                            <XAxis dataKey="timestamp" type="category" allowDuplicatedCategory={false} stroke="var(--text-secondary)" tick={{fontSize: 12}} />
                            <YAxis stroke="var(--text-secondary)" domain={['auto', 'auto']} tick={{fontSize: 12}} />
                            <Tooltip contentStyle={{ backgroundColor: 'var(--bg-secondary)', border: '1px solid var(--border-glass)' }} />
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
                                   strokeWidth={2} 
                                   dot={false} 
                                   name={`Run #${curve_obj.id}`} 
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
            
            {!analyticsData ? (
              <div style={{ textAlign: 'center', padding: '64px' }}><div className="loader" style={{margin: 'auto'}}></div><p>Aggregating Metrics...</p></div>
            ) : (
              <>
                <div className="analytics-row">
                  {/* 1. Risk vs Return Scatter Plot */}
                  <div className="glass-panel">
                    <h3>Risk vs Return Quadrant</h3>
                    <p style={{fontSize: '0.875rem', color: 'var(--text-secondary)', marginBottom: '16px'}}>Max Drawdown vs Annualized Return</p>
                    <div style={{ height: 300, width: '100%' }}>
                      <ResponsiveContainer>
                        <ScatterChart margin={{ top: 20, right: 20, bottom: 20, left: 0 }}>
                          <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                          <XAxis type="number" dataKey="risk" name="Max Drawdown (%)" stroke="var(--text-secondary)" tick={{fontSize: 12}} />
                          <YAxis type="number" dataKey="return" name="Annual Return (%)" stroke="var(--text-secondary)" tick={{fontSize: 12}} />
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

                  {/* 2. Correlation Matrix Heatmap */}
                  <div className="glass-panel" style={{ overflowX: 'auto' }}>
                    <h3>Correlation Matrix</h3>
                    <p style={{fontSize: '0.875rem', color: 'var(--text-secondary)', marginBottom: '16px'}}>Pearson correlations between strategies.</p>
                    <div className="heatmap-grid">
                      {analyticsData.portfolio_strategies.map((rowName, i) => (
                        <div key={rowName} className="heatmap-row">
                          <div className="heatmap-label">{rowName}</div>
                          {analyticsData.portfolio_strategies.map((colName, j) => {
                            const cell = analyticsData.correlation.find(c => c.x === rowName && c.y === colName);
                            return (
                              <div 
                                key={`${rowName}-${colName}`} 
                                className="heatmap-cell"
                                style={{ backgroundColor: getHeatmapColor(cell?.value || 0) }}
                                title={`${rowName} vs ${colName}: ${cell?.value}`}
                              >
                                {cell?.value}
                              </div>
                            )
                          })}
                        </div>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="analytics-row">
                  {/* 3. Portfolio Simulator */}
                  <div className="glass-panel">
                    <h3>Portfolio Simulator</h3>
                    <p style={{fontSize: '0.875rem', color: 'var(--text-secondary)', marginBottom: '16px'}}>Select strategies and assign capital weights.</p>
                    
                    <div style={{ display: 'flex', gap: '16px' }}>
                      <div style={{ minWidth: '150px' }}>
                        {analyticsData.portfolio_strategies.map(strat => (
                          <div key={strat} style={{ marginBottom: '8px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                            <span style={{ fontSize: '0.875rem' }}>{strat}</span>
                            <input 
                              type="number" 
                              style={{ width: '60px', padding: '4px' }} 
                              value={portfolioWeights[strat]} 
                              onChange={(e) => setPortfolioWeights({...portfolioWeights, [strat]: Number(e.target.value)})} 
                            />
                          </div>
                        ))}
                      </div>
                      
                      <div style={{ height: 250, width: '100%' }}>
                        <ResponsiveContainer>
                          <LineChart data={portfolioSimData}>
                            <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                            <XAxis dataKey="step" stroke="var(--text-secondary)" tick={false} />
                            <YAxis stroke="var(--text-secondary)" domain={['auto', 'auto']} tick={{fontSize: 12}} />
                            <Tooltip contentStyle={{ backgroundColor: 'var(--bg-secondary)', border: '1px solid var(--border-glass)' }} />
                            <Line type="monotone" dataKey="portfolioEquity" stroke="var(--accent-green)" strokeWidth={3} dot={false} name="Aggregated Equity"/>
                          </LineChart>
                        </ResponsiveContainer>
                      </div>
                    </div>
                  </div>

                  {/* 4. Monte Carlo Stress Test */}
                  <div className="glass-panel">
                    <h3>Monte Carlo Simulations</h3>
                    <p style={{fontSize: '0.875rem', color: 'var(--text-secondary)', marginBottom: '16px'}}>20 paths. Shaded area maps 5th to 95th Percentile.</p>
                    <div style={{ height: 250, width: '100%' }}>
                      <ResponsiveContainer>
                        <LineChart data={analyticsData.monte_carlo}>
                          <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" />
                          <XAxis dataKey="step" stroke="var(--text-secondary)" tick={false} />
                          <YAxis stroke="var(--text-secondary)" domain={['auto', 'auto']} tick={{fontSize: 12}} />
                          {/* Render all 20 paths */}
                          {Array.from({ length: 20 }).map((_, i) => (
                            <Line 
                              key={i} 
                              type="monotone" 
                              dataKey={`path_${i}`} 
                              stroke={i === 0 ? "var(--accent-purple)" : "rgba(139, 92, 246, 0.15)"} 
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
              </>
            )}
          </div>
        )}

        {/* --- DASHBOARD --- */}
        {activeTab === 'dashboard' && (
          <div className="animate-fade-in">
            <h1>Performance Dashboard</h1>
            
            {!results ? (
              <div className="glass-panel" style={{ textAlign: 'center', padding: '64px' }}>
                <BarChart2 size={48} color="var(--text-secondary)" style={{ marginBottom: '16px' }} />
                <h3>No Data Available</h3>
                <p style={{ color: 'var(--text-secondary)', marginTop: '8px' }}>Run a backtest in the Hub to view metrics.</p>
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
                  <div className="metric-card">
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
                        La gráfica usa una muestra de puntos para reducir el tamaño de la respuesta; las métricas corresponden a la simulación completa.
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
                <button
                  type="button"
                  onClick={generateAiStrategy}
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
                  <span style={{ color: '#e2e8f0', fontWeight: 600 }}>Generating strategy…</span>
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

              <div className="input-group">
                <label>Historical CSV Dataset</label>
                <input 
                  type="file" 
                  accept=".csv"
                  onChange={(e) => setFile(e.target.files[0])}
                  style={{ padding: '8px' }}
                />
                <span style={{ fontSize: '12px', color: 'var(--text-secondary)'}}>If empty, Engine falls back to dummy data.</span>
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
                    onChange={(e) => setStartDate(e.target.value)}
                    style={{
                      background: '#1e1e24',
                      color: '#fff',
                      border: 'none',
                      colorScheme: 'dark',
                    }}
                  />
                </div>
                <div className="input-group" style={{ flex: 1 }}>
                  <label>End Date</label>
                  <input
                    type="date"
                    value={endDate}
                    onChange={(e) => setEndDate(e.target.value)}
                    style={{
                      background: '#1e1e24',
                      color: '#fff',
                      border: 'none',
                      colorScheme: 'dark',
                    }}
                  />
                </div>
              </div>

              <div className="input-group">
                <label>Initial Capital (USD)</label>
                <input 
                  type="number"
                  value={capital}
                  onChange={(e) => setCapital(parseFloat(e.target.value))}
                />
              </div>
              <div style={{ display: 'flex', gap: '16px' }}>
                <div className="input-group" style={{ flex: 1 }}>
                  <label>Commission Rate</label>
                  <input
                    type="number"
                    step="0.0001"
                    min="0"
                    value={commissionRate}
                    onChange={(e) => setCommissionRate(parseFloat(e.target.value))}
                  />
                </div>
                <div className="input-group" style={{ flex: 1 }}>
                  <label>Slippage (%)</label>
                  <input
                    type="number"
                    step="0.0001"
                    min="0"
                    value={slippagePct}
                    onChange={(e) => setSlippagePct(parseFloat(e.target.value))}
                  />
                </div>
              </div>

              <div className="input-group" style={{ marginTop: '24px' }}>
                <label>Execution Mode</label>
                <select value={mode} onChange={(e) => setMode(e.target.value)}>
                  <option value="SIMPLE">Simple Backtest</option>
                  <option value="OPTIMIZE">Hyper-optimization + Backtest</option>
                </select>
              </div>

              {isOptimizationExecutionMode(mode) && (
                <div className="input-group">
                  <label>Walk-Forward Ratio (Train %)</label>
                  <input
                    type="number"
                    step="0.05"
                    min="0.1"
                    max="0.9"
                    value={trainRatio}
                    onChange={(e) => setTrainRatio(parseFloat(e.target.value))}
                  />
                </div>
              )}

              {isOptimizationExecutionMode(mode) && (
                <div className="glass-panel" style={{ marginTop: '16px', padding: '16px', background: 'var(--bg-secondary)' }}>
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

                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px', marginTop: '12px' }}>
                    <div className="input-group">
                      <label>Short min / max / step</label>
                      <div style={{ display: 'flex', gap: '6px' }}>
                        <input type="number" value={optShortMin} onChange={(e) => setOptShortMin(Number(e.target.value))} style={{ width: '100%' }} />
                        <input type="number" value={optShortMax} onChange={(e) => setOptShortMax(Number(e.target.value))} style={{ width: '100%' }} />
                        <input type="number" min={1} value={optShortStep} onChange={(e) => setOptShortStep(Number(e.target.value))} style={{ width: '100%' }} />
                      </div>
                    </div>
                    <div className="input-group">
                      <label>Long min / max / step</label>
                      <div style={{ display: 'flex', gap: '6px' }}>
                        <input type="number" value={optLongMin} onChange={(e) => setOptLongMin(Number(e.target.value))} style={{ width: '100%' }} />
                        <input type="number" value={optLongMax} onChange={(e) => setOptLongMax(Number(e.target.value))} style={{ width: '100%' }} />
                        <input type="number" min={1} value={optLongStep} onChange={(e) => setOptLongStep(Number(e.target.value))} style={{ width: '100%' }} />
                      </div>
                    </div>
                  </div>
                  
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
              )}

              <div className="input-group" style={{ marginTop: '20px' }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: '10px', cursor: 'pointer' }}>
                  <input type="checkbox" checked={failOnIrregularIntervals} onChange={(e) => setFailOnIrregularIntervals(e.target.checked)} />
                  Strict timestamp spacing (reject uneven bar intervals)
                </label>
              </div>

              <button 
                onClick={runBacktest} 
                disabled={isLoading}
                style={{ marginTop: '32px', width: '100%' }}
              >
                {isLoading ? (
                  <><div className="loader"></div> Processing Pipeline...</>
                ) : (
                  'Launch Backtest Engine 🚀'
                )}
              </button>
              
            </div>
          </div>
        )}
      </main>
      </div>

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
              <button type="button" onClick={() => setSaveStrategyModalOpen(false)}>
                Cancel
              </button>
              <button
                type="button"
                onClick={confirmSaveStrategy}
                style={{
                  padding: '10px 18px',
                  fontWeight: 600,
                  border: 'none',
                  borderRadius: '8px',
                  cursor: 'pointer',
                  background: 'linear-gradient(135deg, var(--accent-indigo), #6366f1)',
                  color: '#fff',
                }}
              >
                Save
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
