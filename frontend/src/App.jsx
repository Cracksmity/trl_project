import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import {
  Activity,
  Code,
  Database,
  GitCompare,
  Menu,
  PieChart,
  Settings,
  X,
} from 'lucide-react';
import WorkspaceSettingsDrawer from './components/WorkspaceSettingsDrawer';
import ConfirmDialog from './components/ConfirmDialog';
import AiStrategyModal from './components/AiStrategyModal';
import SaveStrategyModal from './components/SaveStrategyModal';
import LoadingSpinner from './components/LoadingSpinner';
import { apiUrl, downloadBlobSafely, formatApiError, isAbortLikeError } from './utils/api';
import {
  AI_DEFAULT_MODEL,
  DEFAULT_STRATEGY,
  FALLBACK_TEMPLATES,
  formatFileSize,
  getStrategyOptimizationKind,
  inferTickerFromCacheName,
  ingestFileKey,
  pickCsvFile,
  readCustomStrategiesFromStorage,
  reconcileBacktestDates,
  stripMarkdownCodeFences,
  templateToDisplayName,
  writeCustomStrategiesToStorage,
} from './utils/strategyHelpers';

const DashboardView = lazy(() => import('./views/DashboardView'));
const IngestionView = lazy(() => import('./views/IngestionView'));
const StrategyLabView = lazy(() => import('./views/StrategyLabView'));
const BacktestHubView = lazy(() => import('./views/BacktestHubView'));
const AnalyticsView = lazy(() => import('./views/AnalyticsView'));
const CompareRunsView = lazy(() => import('./views/CompareRunsView'));

const PIPELINE_STEPS = [
  { label: 'Data', tab: 'ingestion' },
  { label: 'Strategy', tab: 'strategy' },
  { label: 'Config', tab: 'backtest' },
  { label: 'Execute', tab: 'backtest' },
  { label: 'Results', tab: 'dashboard' },
];

const NAV_ITEMS = [
  { id: 'dashboard', label: 'Dashboard', icon: Activity },
  { id: 'ingestion', label: 'Data Ingestion', icon: Database },
  { id: 'strategy', label: 'Strategy Lab', icon: Code },
  { id: 'backtest', label: 'Backtest Hub', icon: Settings },
  { id: 'analytics', label: 'Analytics & Risk', icon: PieChart },
  { id: 'compare', label: 'Compare Runs', icon: GitCompare },
];

const TAB_TITLES = {
  dashboard: 'Performance Dashboard | Trading Research Lab',
  ingestion: 'Data Ingestion | Trading Research Lab',
  strategy: 'Strategy Lab | Trading Research Lab',
  backtest: 'Backtest Hub | Trading Research Lab',
  analytics: 'Portfolio Analytics | Trading Research Lab',
  compare: 'Compare Runs | Trading Research Lab',
};

export default function App() {
  const [activeTab, setActiveTab] = useState('backtest');
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [liveAnnouncement, setLiveAnnouncement] = useState('');
  const [demoMode, setDemoMode] = useState(false);
  const [demoBannerDismissed, setDemoBannerDismissed] = useState(false);

  // Confirm Dialog state (replaces window.confirm)
  const [confirmState, setConfirmState] = useState({
    open: false,
    title: '',
    message: '',
    confirmLabel: 'Confirm',
    destructive: true,
  });
  const confirmCallbackRef = useRef(null);

  const requestConfirm = useCallback(
    ({ title, message, confirmLabel = 'Delete', destructive = true, onConfirm }) => {
      confirmCallbackRef.current = onConfirm;
      setConfirmState({ open: true, title, message, confirmLabel, destructive });
    },
    [],
  );

  const closeConfirmDialog = useCallback(() => {
    confirmCallbackRef.current = null;
    setConfirmState((prev) => ({ ...prev, open: false }));
  }, []);

  const handleConfirmAccepted = useCallback(() => {
    const fn = confirmCallbackRef.current;
    confirmCallbackRef.current = null;
    setConfirmState((prev) => ({ ...prev, open: false }));
    fn?.();
  }, []);

  // Strategy State
  const [strategyCode, setStrategyCode] = useState(DEFAULT_STRATEGY);
  const [builtInTemplates, setBuiltInTemplates] = useState(FALLBACK_TEMPLATES);
  const [customStrategies, setCustomStrategies] = useState(() => readCustomStrategiesFromStorage());
  const [selectedTemplate, setSelectedTemplate] = useState('');
  const [saveStrategyModalOpen, setSaveStrategyModalOpen] = useState(false);
  const [saveStrategyNameInput, setSaveStrategyNameInput] = useState('');
  const [isAiGeneratingStrategy, setIsAiGeneratingStrategy] = useState(false);
  const [aiGeneratedStrategyName, setAiGeneratedStrategyName] = useState('');
  const [aiGeneratedMeta, setAiGeneratedMeta] = useState(null);
  const [aiGenerateModalOpen, setAiGenerateModalOpen] = useState(false);
  const [aiOpenAiModel, setAiOpenAiModel] = useState(AI_DEFAULT_MODEL);
  const [aiStrategyBrief, setAiStrategyBrief] = useState('');
  const [aiStrategyFamily, setAiStrategyFamily] = useState('auto');
  const [aiStrategyTimeframe, setAiStrategyTimeframe] = useState('');
  const [aiStrategyRegime, setAiStrategyRegime] = useState('');
  const [aiStrategyTicker, setAiStrategyTicker] = useState('');
  const [aiStrategyRiskNotes, setAiStrategyRiskNotes] = useState('');
  const [aiUseBacktestContext, setAiUseBacktestContext] = useState(false);

  const strategyTemplates = useMemo(() => {
    const customNames = new Set(customStrategies.map((c) => c.name));
    const filteredBuilt = builtInTemplates.filter((b) => !customNames.has(b.name));
    return [...filteredBuilt, ...customStrategies];
  }, [builtInTemplates, customStrategies]);

  // Config State
  const [trainRatio, setTrainRatio] = useState('0.75');
  const [mode, setMode] = useState('SIMPLE');
  const [capital, setCapital] = useState('10000');
  const [positionSizePct, setPositionSizePct] = useState('100');
  const [allowShort, setAllowShort] = useState(false);
  const [executionTiming, setExecutionTiming] = useState('next_open');
  const [stopLossPct, setStopLossPct] = useState('0');
  const [takeProfitPct, setTakeProfitPct] = useState('0');
  const [fundingRatePct, setFundingRatePct] = useState('0');
  const [useRegimeFilter, setUseRegimeFilter] = useState(false);
  const [file, setFile] = useState(null);
  const [cacheOptions, setCacheOptions] = useState([]);
  const [selectedCacheFile, setSelectedCacheFile] = useState('');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const backtestDatesRef = useRef({ start: '', end: '' });

  useEffect(() => {
    backtestDatesRef.current = { start: startDate, end: endDate };
  }, [startDate, endDate]);

  const [datasetDateBounds, setDatasetDateBounds] = useState({ min: '', max: '' });
  const [datasetPreviewSeries, setDatasetPreviewSeries] = useState([]);
  const [datasetPreviewRowCount, setDatasetPreviewRowCount] = useState(null);
  const [datasetPreviewLoading, setDatasetPreviewLoading] = useState(false);
  const [datasetPreviewError, setDatasetPreviewError] = useState(null);

  const [commissionRate, setCommissionRate] = useState('0.001');
  const [slippagePct, setSlippagePct] = useState('0.0005');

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

  // Result & Error State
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

  // Analytics & Drawer State
  const [analyticsData, setAnalyticsData] = useState(null);
  const [analyticsLoading, setAnalyticsLoading] = useState(false);
  const [analyticsError, setAnalyticsError] = useState(null);
  const [analyticsPanel, setAnalyticsPanel] = useState('scatter');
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
  const [sidebarRecentRuns, setSidebarRecentRuns] = useState([]);

  const analyticsLoadingRef = useRef(false);

  const announce = useCallback((text) => {
    setLiveAnnouncement('');
    requestAnimationFrame(() => setLiveAnnouncement(text));
  }, []);

  const showApiError = useCallback((err, title = 'Error') => {
    if (isAbortLikeError(err)) return;
    setErrorTitle(title);
    setError(formatApiError(err));
  }, []);

  // Keep document.title synchronized with the active SPA view (WCAG 2.4.2)
  useEffect(() => {
    document.title = TAB_TITLES[activeTab] ?? 'Trading Research Lab';
  }, [activeTab]);

  // Data Fetchers (declared before effects)
  const fetchCacheOptions = useCallback(async (signal) => {
    try {
      const res = await axios.get(apiUrl('/api/caches'), { signal });
      const caches = Array.isArray(res.data?.caches) ? res.data.caches : [];
      setCacheOptions(caches);
      const names = new Set(caches.map((c) => c.name));
      setSelectedCacheFile((prev) => {
        if (prev && !names.has(prev)) return caches[0]?.name ?? '';
        if (!prev && caches.length > 0) return caches[0].name;
        return prev;
      });
    } catch (err) {
      if (isAbortLikeError(err)) return;
      console.error('Failed to fetch cache options', err);
      setCacheOptions([]);
    }
  }, []);

  const fetchPortfolioStrategies = useCallback(async (signal) => {
    try {
      const res = await axios.get(apiUrl('/api/strategies/portfolio'), { signal });
      setPortfolioStrategies(Array.isArray(res.data?.strategies) ? res.data.strategies : []);
    } catch (err) {
      if (isAbortLikeError(err)) return;
      console.error('Failed to fetch portfolio strategies', err);
    }
  }, []);

  const fetchAnalytics = useCallback(async (force = false, signal) => {
    if (analyticsLoadingRef.current && !force) return;
    analyticsLoadingRef.current = true;
    setAnalyticsLoading(true);
    setAnalyticsError(null);
    try {
      const res = await axios.get(apiUrl('/api/analytics'), { signal });
      setAnalyticsData(res.data);
      const weights = {};
      (res.data.portfolio_strategies || []).forEach((s) => {
        weights[s] = 20;
      });
      setPortfolioWeights(weights);
    } catch (err) {
      if (isAbortLikeError(err)) return;
      console.error('Failed to fetch analytics', err);
      setAnalyticsError(formatApiError(err));
    } finally {
      analyticsLoadingRef.current = false;
      setAnalyticsLoading(false);
    }
  }, []);

  const fetchHistoricalRuns = useCallback(
    async (signal) => {
      try {
        const params = {};
        if (execFromDate.trim()) params.from_date = execFromDate.trim();
        if (execToDate.trim()) params.to_date = execToDate.trim();
        const res = await axios.get(apiUrl('/api/executions'), { params, signal });
        setHistoricalRuns(Array.isArray(res.data) ? res.data : []);
      } catch (err) {
        if (isAbortLikeError(err)) return;
        console.error('Failed to fetch historical runs', err);
        setHistoricalRuns([]);
      }
    },
    [execFromDate, execToDate],
  );

  const fetchSidebarRecents = useCallback(async (signal) => {
    try {
      const res = await axios.get(apiUrl('/api/executions'), { signal });
      if (Array.isArray(res.data)) setSidebarRecentRuns(res.data.slice(0, 5));
    } catch {
      /* non-blocking */
    }
  }, []);

  const invalidateAnalytics = useCallback(() => {
    setAnalyticsData(null);
    setAnalyticsError(null);
  }, []);

  const refreshAnalytics = useCallback(async () => {
    invalidateAnalytics();
    await fetchAnalytics(true);
    await fetchPortfolioStrategies();
  }, [invalidateAnalytics, fetchAnalytics, fetchPortfolioStrategies]);

  // Initial load of server mode, templates & recent runs
  useEffect(() => {
    const controller = new AbortController();
    axios
      .get(apiUrl('/api/status'), { signal: controller.signal })
      .then((res) => {
        if (res.data?.demo_mode) {
          setDemoMode(true);
        }
      })
      .catch(() => {
        /* non-blocking */
      });
    axios
      .get(apiUrl('/api/strategy-templates'), { signal: controller.signal })
      .then((res) => {
        if (Array.isArray(res.data?.templates) && res.data.templates.length > 0) {
          setBuiltInTemplates(res.data.templates);
        }
      })
      .catch((err) => {
        if (!isAbortLikeError(err)) {
          console.warn('Using fallback strategy templates.', err);
        }
      });
    axios
      .get(apiUrl('/api/executions'), { signal: controller.signal })
      .then((res) => {
        if (Array.isArray(res.data)) setSidebarRecentRuns(res.data.slice(0, 5));
      })
      .catch(() => {
        /* non-blocking */
      });
    return () => controller.abort();
  }, []);

  // Refresh sidebar recents after a new backtest completes
  useEffect(() => {
    if (!results?.backtest_id) return;
    const controller = new AbortController();
    axios
      .get(apiUrl('/api/executions'), { signal: controller.signal })
      .then((res) => {
        if (Array.isArray(res.data)) setSidebarRecentRuns(res.data.slice(0, 5));
      })
      .catch(() => {
        /* non-blocking */
      });
    return () => controller.abort();
  }, [results?.backtest_id]);

  // Tab-triggered data loading with AbortController
  useEffect(() => {
    const controller = new AbortController();
    const run = async () => {
      await Promise.resolve();
      if (controller.signal.aborted) return;
      if (activeTab === 'analytics') {
        if (!analyticsData && !analyticsLoadingRef.current) {
          fetchAnalytics(false, controller.signal);
        }
        fetchPortfolioStrategies(controller.signal);
      }
      if (activeTab === 'compare') {
        fetchHistoricalRuns(controller.signal);
      }
      if (activeTab === 'backtest' || activeTab === 'ingestion') {
        fetchCacheOptions(controller.signal);
      }
      if (activeTab === 'strategy') {
        fetchPortfolioStrategies(controller.signal);
      }
    };
    run();
    return () => controller.abort();
  }, [
    activeTab,
    analyticsData,
    fetchAnalytics,
    fetchCacheOptions,
    fetchHistoricalRuns,
    fetchPortfolioStrategies,
  ]);

  // Dataset preview with real request abort on file/cache change
  useEffect(() => {
    const controller = new AbortController();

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
          signal: controller.signal,
        });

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
        if (isAbortLikeError(err)) return;
        clearDatasetPreview();
        setDatasetPreviewError(formatApiError(err));
      } finally {
        if (!controller.signal.aborted) setDatasetPreviewLoading(false);
      }
    };

    run();
    return () => controller.abort();
  }, [file, selectedCacheFile]);

  const handleTabChange = useCallback((tab) => {
    setError(null);
    setErrorTitle('Error');
    setActiveTab(tab);
    setMobileNavOpen(false);
  }, []);

  const openSettingsDrawer = useCallback(
    (tab = 'portfolio') => {
      setSettingsDrawerTab(tab);
      setSettingsDrawerOpen(true);
      setMobileNavOpen(false);
      if (tab === 'portfolio') fetchPortfolioStrategies();
      if (tab === 'cache') fetchCacheOptions();
      if (tab === 'history') fetchHistoricalRuns();
    },
    [fetchCacheOptions, fetchHistoricalRuns, fetchPortfolioStrategies],
  );

  const isCustomTemplate = useCallback(
    (name) => customStrategies.some((c) => c.name === name),
    [customStrategies],
  );

  const selectedTemplatePortfolioEntry = useMemo(() => {
    if (!selectedTemplate) return null;
    const display = templateToDisplayName(selectedTemplate);
    return portfolioStrategies.find((s) => s.display_name === display) || null;
  }, [selectedTemplate, portfolioStrategies]);

  // Destructive actions using native <ConfirmDialog>
  const handleClearCache = useCallback(
    (target = '*', cacheName = null) => {
      const label = cacheName || target || 'all caches';
      requestConfirm({
        title: 'Delete market cache?',
        message: `Delete market data cache for ${label}?`,
        confirmLabel: 'Delete cache',
        destructive: true,
        onConfirm: async () => {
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
                `Removed ${res.data.deleted?.length ?? 0} item(s); ${res.data.failed.length} could not be deleted (file may be locked).`,
              );
            } else {
              announce(`Deleted cache ${label}.`);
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
        },
      });
    },
    [
      announce,
      clearCacheIncludePartitions,
      clearCacheIncludeTemp,
      fetchCacheOptions,
      requestConfirm,
      selectedCacheFile,
      showApiError,
    ],
  );

  const handleDeleteExecution = useCallback(
    (executionId) => {
      requestConfirm({
        title: `Delete run #${executionId}?`,
        message: `Permanently delete run #${executionId} and its result files?`,
        confirmLabel: 'Delete run',
        destructive: true,
        onConfirm: async () => {
          try {
            await axios.delete(apiUrl(`/api/executions/${executionId}`));
            setSelectedRuns((prev) => prev.filter((id) => id !== executionId));
            setResults((prev) => (prev?.backtest_id === executionId ? null : prev));
            setComparisonData((prev) =>
              prev?.executions?.some((ex) => ex.id === executionId) ? null : prev,
            );
            await fetchHistoricalRuns();
            await fetchSidebarRecents();
            await refreshAnalytics();
            announce(`Deleted run #${executionId}.`);
          } catch (err) {
            showApiError(err, 'Delete execution');
          }
        },
      });
    },
    [announce, fetchHistoricalRuns, fetchSidebarRecents, refreshAnalytics, requestConfirm, showApiError],
  );

  const handleClearAllExecutions = useCallback(() => {
    requestConfirm({
      title: 'Clear all run history?',
      message: 'Delete ALL saved backtest runs and result files? This cannot be undone.',
      confirmLabel: 'Clear all history',
      destructive: true,
      onConfirm: async () => {
        try {
          await axios.delete(apiUrl('/api/executions'), { params: { confirm: true } });
          setSelectedRuns([]);
          setComparisonData(null);
          setResults(null);
          await fetchHistoricalRuns();
          await fetchSidebarRecents();
          await refreshAnalytics();
          announce('Cleared all saved backtest runs.');
        } catch (err) {
          showApiError(err, 'Clear run history');
        }
      },
    });
  }, [announce, fetchHistoricalRuns, fetchSidebarRecents, refreshAnalytics, requestConfirm, showApiError]);

  const handleExcludeStrategy = useCallback(
    async (displayName) => {
      try {
        await axios.post(apiUrl('/api/strategies/exclude'), { display_name: displayName });
        await refreshAnalytics();
        announce(`Hidden ${displayName} from correlation matrix.`);
      } catch (err) {
        showApiError(err, 'Hide strategy');
      }
    },
    [announce, refreshAnalytics, showApiError],
  );

  const handleUnexcludeStrategy = useCallback(
    async (displayName) => {
      try {
        await axios.delete(apiUrl(`/api/strategies/exclude/${encodeURIComponent(displayName)}`));
        await refreshAnalytics();
        announce(`Restored ${displayName} to correlation matrix.`);
      } catch (err) {
        showApiError(err, 'Show strategy');
      }
    },
    [announce, refreshAnalytics, showApiError],
  );

  const handleHardDeleteStrategyRuns = useCallback(
    (displayName) => {
      requestConfirm({
        title: `Delete all runs for "${displayName}"?`,
        message: `Delete ALL backtest runs for "${displayName}" and remove from analytics? This cannot be undone.`,
        confirmLabel: 'Delete all runs',
        destructive: true,
        onConfirm: async () => {
          try {
            const res = await axios.delete(
              apiUrl(`/api/strategies/${encodeURIComponent(displayName)}/runs`),
              { params: { confirm: true } },
            );
            const deletedIds = res.data?.deleted_ids || [];
            setSelectedRuns((prev) => prev.filter((id) => !deletedIds.includes(id)));
            setComparisonData(null);
            setResults((prev) =>
              prev?.backtest_id && deletedIds.includes(prev.backtest_id) ? null : prev,
            );
            await fetchHistoricalRuns();
            await fetchSidebarRecents();
            await refreshAnalytics();
            announce(`Deleted all runs for ${displayName}.`);
          } catch (err) {
            showApiError(err, 'Delete strategy runs');
          }
        },
      });
    },
    [announce, fetchHistoricalRuns, fetchSidebarRecents, refreshAnalytics, requestConfirm, showApiError],
  );

  const deleteCustomStrategy = useCallback(
    (name) => {
      requestConfirm({
        title: `Remove "${name}"?`,
        message: `Remove custom strategy "${name}" from your browser library? Saved backtest runs will not be deleted.`,
        confirmLabel: 'Remove template',
        destructive: true,
        onConfirm: () => {
          setCustomStrategies((prev) => {
            const next = prev.filter((c) => c.name !== name);
            writeCustomStrategiesToStorage(next);
            return next;
          });
          setSelectedTemplate((prev) => (prev === name ? '' : prev));
          announce(`Removed custom strategy ${name}.`);
        },
      });
    },
    [announce, requestConfirm],
  );

  const loadExecutionToDashboard = useCallback(
    async (id) => {
      setError(null);
      setErrorTitle('Error');
      try {
        const res = await axios.get(apiUrl(`/api/executions/${id}`));
        if (res.data?.success) {
          setResults(res.data);
          setActiveTab('dashboard');
          setMobileNavOpen(false);
        } else {
          setErrorTitle('Execution');
          setError(res.data?.error || 'Could not load that execution.');
        }
      } catch (err) {
        if (err?.response?.status === 404) {
          setErrorTitle('Execution');
          setError('That run was deleted or no longer exists.');
          setResults((prev) => (prev?.backtest_id === id ? null : prev));
        } else {
          showApiError(err, 'Execution');
        }
      }
    },
    [showApiError],
  );

  const runComparison = useCallback(async () => {
    if (selectedRuns.length < 2) return;
    setIsComparing(true);
    setError(null);
    setErrorTitle('Error');
    try {
      const res = await axios.post(apiUrl('/api/compare'), { execution_ids: selectedRuns });
      setComparisonData(res.data);
      announce(`Loaded comparison for ${selectedRuns.length} runs.`);
    } catch (err) {
      showApiError(err, 'Comparison');
    } finally {
      setIsComparing(false);
    }
  }, [announce, selectedRuns, showApiError]);

  const exportComparisonCsv = useCallback(async () => {
    if (selectedRuns.length < 2) return;
    try {
      const res = await axios.post(
        apiUrl('/api/export-comparison'),
        { execution_ids: selectedRuns },
        { responseType: 'blob' },
      );
      downloadBlobSafely(res.data, 'comparison_export.csv', 'text/csv;charset=utf-8');
    } catch (err) {
      showApiError(err, 'Export CSV');
    }
  }, [selectedRuns, showApiError]);

  const exportComparisonXlsx = useCallback(async () => {
    if (selectedRuns.length < 2) return;
    try {
      const res = await axios.post(
        apiUrl('/api/export-comparison-xlsx'),
        { execution_ids: selectedRuns },
        { responseType: 'blob' },
      );
      downloadBlobSafely(
        res.data,
        'comparison_export.xlsx',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      );
    } catch (err) {
      const raw = err?.response?.data;
      if (raw instanceof Blob) {
        try {
          const text = await raw.text();
          const parsed = JSON.parse(text);
          showApiError({ ...err, response: { ...err.response, data: parsed } }, 'Export Excel');
          return;
        } catch {
          /* fall through */
        }
      }
      showApiError(err, 'Export Excel');
    }
  }, [selectedRuns, showApiError]);

  const toggleRunSelection = useCallback((id) => {
    setSelectedRuns((prev) =>
      prev.includes(id) ? prev.filter((r) => r !== id) : [...prev, id],
    );
  }, []);

  const runBacktest = useCallback(
    async (effectiveMode) => {
      setIsLoading(true);
      setError(null);
      setErrorTitle('Error');

      const formData = new FormData();
      formData.append('strategy_code', strategyCode);
      formData.append('train_ratio', trainRatio);
      formData.append('mode', effectiveMode);
      formData.append('initial_capital', capital);
      formData.append('commission_rate', commissionRate);
      formData.append('slippage_pct', slippagePct);
      formData.append('funding_rate', Number(fundingRatePct) / 100);
      formData.append('stop_loss_pct', Number(stopLossPct) / 100);
      formData.append('take_profit_pct', Number(takeProfitPct) / 100);
      formData.append('hard_stop_loss_pct', 0);
      formData.append('position_size_fraction', Number(positionSizePct) / 100);
      formData.append('use_regime_filter', useRegimeFilter);
      formData.append('allow_short', allowShort);
      formData.append('execution_timing', executionTiming);
      formData.append('optimization_algo', optimizationAlgo);
      formData.append('objective_metric', objectiveMetric);
      formData.append('opt_iterations', optIterations);
      formData.append('early_stopping_rounds', earlyStoppingRounds);

      if (optimizationAlgo === 'GA') {
        formData.append('ga_population_size', gaPopulationSize);
        formData.append('ga_mutation_rate', gaMutationRate);
      }

      formData.append('opt_short_min', optShortMin);
      formData.append('opt_short_max', optShortMax);
      formData.append('opt_short_step', optShortStep);
      formData.append('opt_long_min', optLongMin);
      formData.append('opt_long_max', optLongMax);
      formData.append('opt_long_step', optLongStep);
      formData.append('fail_on_irregular_intervals', failOnIrregularIntervals);

      if (file) {
        formData.append('file', file);
      } else if (selectedCacheFile) {
        formData.append('cache_file', selectedCacheFile);
      }
      if (startDate) formData.append('start_date', startDate);
      if (endDate) formData.append('end_date', endDate);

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
          announce('Backtest finished. Displaying performance dashboard.');
        } else {
          setErrorTitle('Backtest');
          setError(response.data.error || 'The backtest engine returned an error.');
        }
      } catch (err) {
        showApiError(err, 'Backtest');
      } finally {
        setIsLoading(false);
      }
    },
    [
      allowShort,
      announce,
      capital,
      commissionRate,
      earlyStoppingRounds,
      endDate,
      executionTiming,
      failOnIrregularIntervals,
      fetchAnalytics,
      fetchPortfolioStrategies,
      file,
      fundingRatePct,
      gaMutationRate,
      gaPopulationSize,
      invalidateAnalytics,
      objectiveMetric,
      optIterations,
      optLongMax,
      optLongMin,
      optLongStep,
      optShortMax,
      optShortMin,
      optShortStep,
      optimizationAlgo,
      positionSizePct,
      selectedCacheFile,
      showApiError,
      slippagePct,
      startDate,
      stopLossPct,
      strategyCode,
      takeProfitPct,
      trainRatio,
      useRegimeFilter,
    ],
  );

  const runIngestion = useCallback(async () => {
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
        announce(`Data ingestion completed for ${response.data.ticker}.`);
      } else {
        setErrorTitle('Data ingestion');
        setError(response.data.message || 'Ingestion failed.');
      }
    } catch (err) {
      showApiError(err, 'Data ingestion');
    } finally {
      setIsIngesting(false);
    }
  }, [
    announce,
    fetchCacheOptions,
    fetchSidebarRecents,
    ingestFiles,
    ingestMaxCloseJumpPct,
    ingestSourceType,
    ingestStrictTimestamps,
    ingestTicker,
    ingestUri,
    ingestUseCache,
    showApiError,
  ]);

  const commitSaveStrategy = useCallback(
    (name) => {
      setCustomStrategies((prev) => {
        const next = [...prev.filter((c) => c.name !== name), { name, code: strategyCode }];
        writeCustomStrategiesToStorage(next);
        return next;
      });
      setSelectedTemplate(name);
      setSaveStrategyModalOpen(false);
      setAiGeneratedStrategyName('');
      announce(`Saved custom strategy ${name}.`);
    },
    [announce, strategyCode],
  );

  const handleSaveStrategySubmit = useCallback(
    (name) => {
      const existingCustom = customStrategies.find((c) => c.name === name);
      if (existingCustom) {
        setSaveStrategyModalOpen(false);
        requestConfirm({
          title: `Replace "${name}"?`,
          message: `Replace existing custom strategy "${name}" with the current editor code?`,
          confirmLabel: 'Replace',
          destructive: false,
          onConfirm: () => commitSaveStrategy(name),
        });
        return;
      }
      if (builtInTemplates.some((b) => b.name === name)) {
        setSaveStrategyModalOpen(false);
        requestConfirm({
          title: `Override built-in "${name}"?`,
          message: `"${name}" matches a built-in template. Saving will store a custom browser version that appears instead of the built-in entry for that name.`,
          confirmLabel: 'Save custom version',
          destructive: false,
          onConfirm: () => commitSaveStrategy(name),
        });
        return;
      }
      commitSaveStrategy(name);
    },
    [builtInTemplates, commitSaveStrategy, customStrategies, requestConfirm],
  );

  const submitAiStrategyGeneration = useCallback(async () => {
    setIsAiGeneratingStrategy(true);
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
    const riskNotes = aiStrategyRiskNotes.trim();
    if (riskNotes) payload.risk_notes = riskNotes;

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

    try {
      const response = await axios.post(apiUrl('/api/generate_ai_strategy'), payload, {
        timeout: 150_000,
      });
      const data = response.data;
      if (!data?.success) {
        showApiError({ response: { data } }, 'AI Strategy');
        return;
      }
      const cleaned = stripMarkdownCodeFences(data.code ?? '');
      setStrategyCode(cleaned);
      setSelectedTemplate('');
      setAiGeneratedStrategyName(typeof data.class_name === 'string' ? data.class_name : '');
      setAiGeneratedMeta({
        className: typeof data.class_name === 'string' ? data.class_name : '',
        summary: typeof data.summary === 'string' ? data.summary : '',
        model: typeof data.model === 'string' ? data.model : aiOpenAiModel,
        provider: typeof data.provider === 'string' ? data.provider : '',
        attempts: typeof data.attempts === 'number' ? data.attempts : 1,
        verified: Boolean(data.verified),
      });
      setAiGenerateModalOpen(false);
      announce('AI strategy generated and verified in the editor.');
    } catch (err) {
      showApiError(err, 'AI Strategy');
    } finally {
      setIsAiGeneratingStrategy(false);
    }
  }, [
    aiOpenAiModel,
    aiStrategyBrief,
    aiStrategyFamily,
    aiStrategyRegime,
    aiStrategyRiskNotes,
    aiStrategyTicker,
    aiStrategyTimeframe,
    aiUseBacktestContext,
    announce,
    endDate,
    ingestTicker,
    selectedCacheFile,
    showApiError,
    startDate,
  ]);

  const addIngestCsvFiles = useCallback((fileList) => {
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
  }, []);

  const removeIngestFile = useCallback((index) => {
    setIngestFiles((prev) => prev.filter((_, i) => i !== index));
  }, []);

  const clearIngestFiles = useCallback(() => {
    setIngestFiles([]);
  }, []);

  const strategyOptimizationKind = useMemo(
    () => getStrategyOptimizationKind(strategyCode),
    [strategyCode],
  );
  const canHyperOptimize = strategyOptimizationKind !== 'unsupported';

  const pipelineStepIndex = useMemo(() => {
    if (activeTab === 'ingestion') return 0;
    if (activeTab === 'strategy') return 1;
    if (activeTab === 'backtest') return 3;
    if (activeTab === 'dashboard' && results) return 4;
    if (activeTab === 'analytics' || activeTab === 'compare') return 4;
    return 0;
  }, [activeTab, results]);

  const brandLogoSrc = `${import.meta.env.BASE_URL}trl-lab-logo.png`;

  return (
    <div className="app-layout">
      <a href="#main-content" className="skip-link visually-hidden">
        Skip to main content
      </a>

      <div aria-live="polite" className="visually-hidden">
        {liveAnnouncement}
      </div>

      <header className="site-header">
        <div className="site-header__left">
          <button
            type="button"
            className="site-header__menu-btn"
            aria-label={mobileNavOpen ? 'Close navigation menu' : 'Open navigation menu'}
            aria-expanded={mobileNavOpen}
            aria-controls="primary-sidebar"
            onClick={() => setMobileNavOpen((prev) => !prev)}
          >
            {mobileNavOpen ? <X size={20} aria-hidden="true" /> : <Menu size={20} aria-hidden="true" />}
          </button>
          <div className="site-header__brand">
            <img
              className="site-header__logo"
              src={brandLogoSrc}
              alt=""
              width="542"
              height="225"
              decoding="async"
              fetchPriority="high"
            />
            <span className="site-header__wordmark">TRADING RESEARCH LAB</span>
          </div>
        </div>

        <nav className="pipeline-strip" aria-label="Research workflow">
          {PIPELINE_STEPS.map((step, i) => (
            <React.Fragment key={`${step.label}-${i}`}>
              {i > 0 && <span className="pipeline-strip__sep" aria-hidden="true" />}
              <button
                type="button"
                className={`pipeline-step${i === pipelineStepIndex ? ' pipeline-step--current' : ''}${i < pipelineStepIndex ? ' pipeline-step--past' : ''}`}
                aria-current={i === pipelineStepIndex ? 'step' : undefined}
                onClick={() => handleTabChange(step.tab)}
              >
                <span className="pipeline-step__idx" aria-hidden="true">
                  {i + 1}
                </span>
                {step.label}
              </button>
            </React.Fragment>
          ))}
        </nav>
      </header>

      <div className="app-container">
        {mobileNavOpen && (
          <button
            type="button"
            className="sidebar-mobile-backdrop"
            aria-label="Dismiss navigation menu"
            onClick={() => setMobileNavOpen(false)}
          />
        )}

        <aside
          id="primary-sidebar"
          className={`sidebar scroll-surface${mobileNavOpen ? ' sidebar--mobile-open' : ''}`}
        >
          <div>
            <p className="sidebar__eyebrow">Workspace</p>
            <p className="sidebar__version">
              Laboratory v2.0{demoMode ? ' · Demo' : ''}
            </p>
          </div>

          <nav aria-label="Primary">
            <ul className="sidebar__nav-list">
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const isActive = activeTab === item.id;
                return (
                  <li key={item.id}>
                    <button
                      type="button"
                      className={`sidebar-nav__btn${isActive ? ' sidebar-nav__btn--active' : ''}`}
                      aria-current={isActive ? 'page' : undefined}
                      onClick={() => handleTabChange(item.id)}
                    >
                      <Icon size={18} aria-hidden="true" />
                      {item.label}
                    </button>
                  </li>
                );
              })}
            </ul>
          </nav>

          {sidebarRecentRuns.length > 0 && (
            <section aria-labelledby="sidebar-recents-heading">
              <p id="sidebar-recents-heading" className="sidebar__eyebrow">
                Recent runs
              </p>
              <ul className="sidebar-recents__list">
                {sidebarRecentRuns.map((run) => (
                  <li key={run.id}>
                    <button
                      type="button"
                      className="sidebar-recents__btn"
                      onClick={() => loadExecutionToDashboard(run.id)}
                    >
                      <span className="sidebar-recents__id">#{run.id}</span>
                      {run.strategy_name ? (
                        <span className="sidebar-recents__name">{run.strategy_name}</span>
                      ) : null}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <div className="sidebar-footer">
            <div className="sidebar-settings-divider" />
            <button
              type="button"
              className={`sidebar-nav__btn${settingsDrawerOpen ? ' sidebar-nav__btn--active' : ''}`}
              aria-expanded={settingsDrawerOpen}
              aria-controls="lab-settings-drawer"
              onClick={() => openSettingsDrawer('portfolio')}
            >
              <Settings size={18} aria-hidden="true" />
              Lab Settings
              {portfolioStrategies.length > 0 && (
                <span className="sidebar-settings-badge" aria-label={`${portfolioStrategies.length} strategies`}>
                  {portfolioStrategies.length}
                </span>
              )}
            </button>
          </div>
        </aside>

        <main id="main-content" className="main-content scroll-surface" tabIndex={-1}>
          {demoMode && !demoBannerDismissed && (
            <div
              className="glass-panel animate-fade-in"
              role="status"
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: '12px',
                padding: '10px 16px',
                marginBottom: '16px',
                borderColor: 'rgba(99, 102, 241, 0.35)',
                background: 'rgba(99, 102, 241, 0.1)',
                fontSize: '0.85rem',
              }}
            >
              <span>
                <strong>Public Demo Mode</strong> — 4 preloaded market datasets (BTC, ETH, AAPL, SOL) and showcase runs ready to explore. Built-in templates &amp; verified AI strategies can be backtested and optimized; destructive deletions and arbitrary Python edits are locked.
              </span>
              <button
                type="button"
                className="settings-drawer__close"
                onClick={() => setDemoBannerDismissed(true)}
                aria-label="Dismiss public demo notice"
              >
                <X size={16} aria-hidden="true" />
              </button>
            </div>
          )}
          {error && (
            <div className="glass-panel glass-panel--error animate-fade-in" role="alert">
              <div className="error-banner__header">
                <h2 className="error-banner__title">{errorTitle}</h2>
                <button
                  type="button"
                  className="settings-drawer__close"
                  onClick={() => setError(null)}
                  aria-label="Dismiss error"
                >
                  <X size={18} aria-hidden="true" />
                </button>
              </div>
              <p>{error}</p>
            </div>
          )}

          <Suspense
            fallback={
              <div className="loading-state-center" role="status">
                <LoadingSpinner label="Loading workspace module" size="lg" />
                <p>Loading module…</p>
              </div>
            }
          >
            {activeTab === 'dashboard' && (
              <DashboardView results={results} onNavigateTab={handleTabChange} />
            )}

            {activeTab === 'ingestion' && (
              <IngestionView
                ingestSourceType={ingestSourceType}
                setIngestSourceType={setIngestSourceType}
                ingestUri={ingestUri}
                setIngestUri={setIngestUri}
                ingestTicker={ingestTicker}
                setIngestTicker={setIngestTicker}
                ingestMaxCloseJumpPct={ingestMaxCloseJumpPct}
                setIngestMaxCloseJumpPct={setIngestMaxCloseJumpPct}
                ingestUseCache={ingestUseCache}
                setIngestUseCache={setIngestUseCache}
                ingestStrictTimestamps={ingestStrictTimestamps}
                setIngestStrictTimestamps={setIngestStrictTimestamps}
                ingestFiles={ingestFiles}
                addIngestCsvFiles={addIngestCsvFiles}
                removeIngestFile={removeIngestFile}
                clearIngestFiles={clearIngestFiles}
                ingestResult={ingestResult}
                isIngesting={isIngesting}
                demoMode={demoMode}
                onRunIngestion={runIngestion}
                onOpenCacheSettings={() => openSettingsDrawer('cache')}
                onNavigateBacktest={() => handleTabChange('backtest')}
              />
            )}

            {activeTab === 'strategy' && (
              <StrategyLabView
                strategyCode={strategyCode}
                setStrategyCode={setStrategyCode}
                strategyTemplates={strategyTemplates}
                selectedTemplate={selectedTemplate}
                setSelectedTemplate={setSelectedTemplate}
                isCustomTemplate={isCustomTemplate}
                setAiGeneratedStrategyName={setAiGeneratedStrategyName}
                aiGeneratedMeta={aiGeneratedMeta}
                onDismissAiMeta={() => setAiGeneratedMeta(null)}
                selectedTemplatePortfolioEntry={selectedTemplatePortfolioEntry}
                isAiGeneratingStrategy={isAiGeneratingStrategy}
                demoMode={demoMode}
                onOpenSaveModal={() => {
                  setSaveStrategyNameInput(aiGeneratedStrategyName || '');
                  setSaveStrategyModalOpen(true);
                }}
                onDeleteCustomStrategy={deleteCustomStrategy}
                onOpenAiModal={() => setAiGenerateModalOpen(true)}
                onOpenPortfolioSettings={() => openSettingsDrawer('portfolio')}
              />
            )}

            {activeTab === 'backtest' && (
              <BacktestHubView
                file={file}
                setFile={setFile}
                cacheOptions={cacheOptions}
                selectedCacheFile={selectedCacheFile}
                setSelectedCacheFile={setSelectedCacheFile}
                startDate={startDate}
                setStartDate={setStartDate}
                endDate={endDate}
                setEndDate={setEndDate}
                datasetDateBounds={datasetDateBounds}
                datasetPreviewSeries={datasetPreviewSeries}
                datasetPreviewRowCount={datasetPreviewRowCount}
                datasetPreviewLoading={datasetPreviewLoading}
                datasetPreviewError={datasetPreviewError}
                capital={capital}
                setCapital={setCapital}
                commissionRate={commissionRate}
                setCommissionRate={setCommissionRate}
                slippagePct={slippagePct}
                setSlippagePct={setSlippagePct}
                allowShort={allowShort}
                setAllowShort={setAllowShort}
                executionTiming={executionTiming}
                setExecutionTiming={setExecutionTiming}
                positionSizePct={positionSizePct}
                setPositionSizePct={setPositionSizePct}
                fundingRatePct={fundingRatePct}
                setFundingRatePct={setFundingRatePct}
                stopLossPct={stopLossPct}
                setStopLossPct={setStopLossPct}
                takeProfitPct={takeProfitPct}
                setTakeProfitPct={setTakeProfitPct}
                useRegimeFilter={useRegimeFilter}
                setUseRegimeFilter={setUseRegimeFilter}
                mode={mode}
                setMode={setMode}
                canHyperOptimize={canHyperOptimize}
                strategyOptimizationKind={strategyOptimizationKind}
                trainRatio={trainRatio}
                setTrainRatio={setTrainRatio}
                optimizationAlgo={optimizationAlgo}
                setOptimizationAlgo={setOptimizationAlgo}
                objectiveMetric={objectiveMetric}
                setObjectiveMetric={setObjectiveMetric}
                optShortMin={optShortMin}
                setOptShortMin={setOptShortMin}
                optShortMax={optShortMax}
                setOptShortMax={setOptShortMax}
                optShortStep={optShortStep}
                setOptShortStep={setOptShortStep}
                optLongMin={optLongMin}
                setOptLongMin={setOptLongMin}
                optLongMax={optLongMax}
                setOptLongMax={setOptLongMax}
                optLongStep={optLongStep}
                setOptLongStep={setOptLongStep}
                optIterations={optIterations}
                setOptIterations={setOptIterations}
                earlyStoppingRounds={earlyStoppingRounds}
                setEarlyStoppingRounds={setEarlyStoppingRounds}
                gaPopulationSize={gaPopulationSize}
                setGaPopulationSize={setGaPopulationSize}
                gaMutationRate={gaMutationRate}
                setGaMutationRate={setGaMutationRate}
                failOnIrregularIntervals={failOnIrregularIntervals}
                setFailOnIrregularIntervals={setFailOnIrregularIntervals}
                isLoading={isLoading}
                onRunBacktest={runBacktest}
                onAnnounce={announce}
              />
            )}

            {activeTab === 'analytics' && (
              <AnalyticsView
                analyticsData={analyticsData}
                analyticsLoading={analyticsLoading}
                analyticsError={analyticsError}
                analyticsPanel={analyticsPanel}
                setAnalyticsPanel={setAnalyticsPanel}
                portfolioStrategies={portfolioStrategies}
                portfolioWeights={portfolioWeights}
                setPortfolioWeights={setPortfolioWeights}
                onRetryAnalytics={() => fetchAnalytics(true)}
                onOpenPortfolioSettings={() => openSettingsDrawer('portfolio')}
              />
            )}

            {activeTab === 'compare' && (
              <CompareRunsView
                historicalRuns={historicalRuns}
                selectedRuns={selectedRuns}
                comparisonData={comparisonData}
                isComparing={isComparing}
                execStrategyFilter={execStrategyFilter}
                setExecStrategyFilter={setExecStrategyFilter}
                execFromDate={execFromDate}
                setExecFromDate={setExecFromDate}
                execToDate={execToDate}
                setExecToDate={setExecToDate}
                onApplyFilters={() => fetchHistoricalRuns()}
                onToggleRunSelection={toggleRunSelection}
                onOpenInDashboard={loadExecutionToDashboard}
                onDeleteExecution={handleDeleteExecution}
                onRunComparison={runComparison}
                onClearAllExecutions={handleClearAllExecutions}
                onExportComparisonCsv={exportComparisonCsv}
                onExportComparisonXlsx={exportComparisonXlsx}
                demoMode={demoMode}
              />
            )}
          </Suspense>
        </main>
      </div>

      <WorkspaceSettingsDrawer
        id="lab-settings-drawer"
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
        demoMode={demoMode}
      />

      <AiStrategyModal
        open={aiGenerateModalOpen}
        onClose={() => setAiGenerateModalOpen(false)}
        isGenerating={isAiGeneratingStrategy}
        aiOpenAiModel={aiOpenAiModel}
        setAiOpenAiModel={setAiOpenAiModel}
        aiStrategyBrief={aiStrategyBrief}
        setAiStrategyBrief={setAiStrategyBrief}
        aiStrategyFamily={aiStrategyFamily}
        setAiStrategyFamily={setAiStrategyFamily}
        aiStrategyTimeframe={aiStrategyTimeframe}
        setAiStrategyTimeframe={setAiStrategyTimeframe}
        aiStrategyTicker={aiStrategyTicker}
        setAiStrategyTicker={setAiStrategyTicker}
        aiStrategyRegime={aiStrategyRegime}
        setAiStrategyRegime={setAiStrategyRegime}
        aiStrategyRiskNotes={aiStrategyRiskNotes}
        setAiStrategyRiskNotes={setAiStrategyRiskNotes}
        aiUseBacktestContext={aiUseBacktestContext}
        setAiUseBacktestContext={setAiUseBacktestContext}
        selectedCacheFile={selectedCacheFile}
        onSubmit={submitAiStrategyGeneration}
      />

      <SaveStrategyModal
        open={saveStrategyModalOpen}
        nameValue={saveStrategyNameInput}
        onNameChange={setSaveStrategyNameInput}
        onClose={() => setSaveStrategyModalOpen(false)}
        onSave={handleSaveStrategySubmit}
      />

      <ConfirmDialog
        open={confirmState.open}
        title={confirmState.title}
        message={confirmState.message}
        confirmLabel={confirmState.confirmLabel}
        destructive={confirmState.destructive}
        onConfirm={handleConfirmAccepted}
        onCancel={closeConfirmDialog}
      />
    </div>
  );
}
