export const AI_DEFAULT_MODEL = 'gemini-4-hydrogen';

export const AI_OPENAI_MODEL_OPTIONS = [
  {
    value: 'gemini-4-hydrogen',
    id: 'gemini-4-hydrogen',
    provider: 'gemini',
    provider_label: 'Google Gemini',
    label: 'Gemini 4 Hydrogen (Default · Fast & Free-Tier)',
    tier: 'default',
    configured: null,
  },
  {
    value: 'gpt-6.1-terra',
    id: 'gpt-6.1-terra',
    provider: 'openai',
    provider_label: 'OpenAI',
    label: 'GPT-6.1 Terra (OpenAI · Fast & Capable)',
    tier: 'standard',
    configured: null,
  },
  {
    value: 'gpt-6.2-sol',
    id: 'gpt-6.2-sol',
    provider: 'openai',
    provider_label: 'OpenAI',
    label: 'GPT-6.2 Sol (OpenAI · Flagship Coding)',
    tier: 'flagship',
    configured: null,
  },
];

export const AI_MODEL_KACHING_VALUE = 'gpt-6.2-sol';
const KACHING_AUDIO_SRC = `${import.meta.env.BASE_URL}sounds/kaching.mp3`;

let kachingAudioCache = null;

export function preloadKachingSound() {
  try {
    if (!kachingAudioCache) {
      kachingAudioCache = new Audio(KACHING_AUDIO_SRC);
      kachingAudioCache.preload = 'metadata';
    }
    kachingAudioCache.load();
  } catch {
    // ignore preload errors
  }
}

export function playKachingSound() {
  try {
    if (!kachingAudioCache) {
      kachingAudioCache = new Audio(KACHING_AUDIO_SRC);
      kachingAudioCache.preload = 'metadata';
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

export function readCustomStrategiesFromStorage() {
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

export function writeCustomStrategiesToStorage(items) {
  try {
    localStorage.setItem(CUSTOM_STRATEGIES_STORAGE_KEY, JSON.stringify(items));
  } catch (err) {
    console.warn('Could not persist custom strategies:', err);
  }
}

/** Strip ```python ... ``` or ``` ... ``` wrappers if the model ignores instructions. */
export function stripMarkdownCodeFences(text) {
  if (text == null || typeof text !== 'string') return '';
  const s = text.trim();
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
export function isOptimizationExecutionMode(modeValue) {
  const m = (modeValue || '').trim().toUpperCase();
  return (
    m === 'OPTIMIZE' ||
    m === 'HYPER-OPTIMIZATION + BACKTEST' ||
    m === 'HYPER-OPTIMIZATION+BACKTEST'
  );
}

/**
 * Detect optimizer search-space compatibility from strategy source (api/main.py OPTIMIZE branch).
 * @returns {'windows' | 'ema' | 'bollinger' | 'rsi' | 'unsupported'}
 */
export function getStrategyOptimizationKind(strategyCode) {
  if (!strategyCode || typeof strategyCode !== 'string') return 'unsupported';

  const initMatch = strategyCode.match(/def\s+__init__\s*\(([\s\S]*?)\)\s*:/);
  if (!initMatch) return 'unsupported';
  const initSig = initMatch[1];
  const hasInitParam = (name) => new RegExp(`\\b${name}\\b`).test(initSig);

  const setParamsMatch = strategyCode.match(
    /def\s+set_parameters\s*\([^)]*\)\s*:[\s\S]*?(?=\n {4}def |\nclass |\s*$)/,
  );
  if (!setParamsMatch) return 'unsupported';
  const setParamsBody = setParamsMatch[0];
  const hasSetParam = (name) =>
    new RegExp(`params\\.get\\(['"]${name}['"]`).test(setParamsBody);

  if (hasInitParam('rsi_period') && hasSetParam('rsi_period')) return 'rsi';
  if (
    hasInitParam('short_window') &&
    hasInitParam('long_window') &&
    hasSetParam('short_window') &&
    hasSetParam('long_window')
  ) {
    return 'windows';
  }
  if (
    hasInitParam('fast_ema') &&
    hasInitParam('slow_ema') &&
    hasSetParam('fast_ema') &&
    hasSetParam('slow_ema')
  ) {
    return 'ema';
  }
  if (
    hasInitParam('bb_window') &&
    hasInitParam('bb_std') &&
    hasSetParam('bb_window') &&
    hasSetParam('bb_std')
  ) {
    return 'bollinger';
  }
  return 'unsupported';
}

export function formatTooltipTimestamp(value) {
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return String(value);
  const pad = (n) => String(n).padStart(2, '0');
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())} ${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
}

export function clampDateToBounds(value, minD, maxD) {
  if (!minD || !maxD || !value) return value;
  if (value < minD) return minD;
  if (value > maxD) return maxD;
  return value;
}

export function reconcileBacktestDates(start, end, minD, maxD) {
  let s = start;
  let e = end;
  if (minD && maxD) {
    if (s) s = clampDateToBounds(s, minD, maxD);
    if (e) e = clampDateToBounds(e, minD, maxD);
    if (s && e && s > e) e = s;
  }
  return { start: s, end: e };
}

export function formatFileSize(bytes) {
  if (bytes == null || !Number.isFinite(bytes)) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Match Strategy Lab template names to analytics portfolio display names. */
export function templateToDisplayName(templateName) {
  if (!templateName) return '';
  let name = String(templateName).replace(/_/g, ' ').trim();
  if (name.endsWith('Strategy') && name.length > 'Strategy'.length) {
    name = name.slice(0, -'Strategy'.length).trim();
  }
  return name;
}

export function inferTickerFromCacheName(cacheName) {
  if (!cacheName) return '';
  const m = String(cacheName).match(/^([A-Za-z0-9]+)_latest\.parquet$/i);
  return m ? m[1].toUpperCase() : '';
}

export function pickCsvFile(f) {
  if (!f) return false;
  const name = (f.name || '').toLowerCase();
  return f.type === 'text/csv' || name.endsWith('.csv');
}

export function ingestFileKey(f) {
  return `${f.name}-${f.size}-${f.lastModified}`;
}

export const DEFAULT_STRATEGY = `class CryptoTrendStrategy(Strategy):
    def __init__(self, short_window=20, long_window=60):
        self.short_window = short_window
        self.long_window = long_window

    def generate_signals(self, data):
        df = data.copy()
        fast = max(int(self.short_window), 2)
        slow = max(int(self.long_window), fast + 1)
        df['ema_fast'] = df['close'].ewm(span=fast, adjust=False).mean()
        df['ema_slow'] = df['close'].ewm(span=slow, adjust=False).mean()
        df['trend_ma'] = df['close'].rolling(window=200, min_periods=slow).mean()
        df['signal'] = 0
        df.loc[df['ema_fast'] > df['ema_slow'], 'signal'] = 1
        df.loc[(df['ema_fast'] < df['ema_slow']) & (df['close'] < df['trend_ma']), 'signal'] = -1
        df.iloc[:slow, df.columns.get_loc('signal')] = 0
        return df

    def set_parameters(self, params):
        self.short_window = params.get('short_window', self.short_window)
        self.long_window = params.get('long_window', self.long_window)
`;

export const FALLBACK_TEMPLATES = [
  { name: 'CryptoTrendStrategy', code: DEFAULT_STRATEGY },
  {
    name: 'EMACrossoverStrategy',
    code: `class EMACrossoverStrategy(Strategy):
    def __init__(self, fast_ema=20, slow_ema=50):
        self.fast_ema = fast_ema
        self.slow_ema = slow_ema

    def generate_signals(self, data):
        df = data.copy()
        fast = max(int(self.fast_ema), 2)
        slow = max(int(self.slow_ema), fast + 1)
        df['ema_fast'] = df['close'].ewm(span=fast, adjust=False).mean()
        df['ema_slow'] = df['close'].ewm(span=slow, adjust=False).mean()
        df['signal'] = 0
        df.loc[df['ema_fast'] > df['ema_slow'], 'signal'] = 1
        df.loc[df['ema_fast'] < df['ema_slow'], 'signal'] = -1
        df.iloc[:slow, df.columns.get_loc('signal')] = 0
        return df

    def set_parameters(self, params):
        self.fast_ema = params.get('fast_ema', self.fast_ema)
        self.slow_ema = params.get('slow_ema', self.slow_ema)
`,
  },
  {
    name: 'MeanReversionStrategy',
    code: `class MeanReversionStrategy(Strategy):
    def __init__(self, bb_window=20, bb_std=2.0, sma_filter_window=200):
        self.bb_window = bb_window
        self.bb_std = bb_std
        self.sma_filter_window = sma_filter_window

    def generate_signals(self, data):
        df = data.copy()
        win = max(int(self.bb_window), 2)
        df['sma'] = df['close'].rolling(window=win).mean()
        df['std'] = df['close'].rolling(window=win).std()
        df['bb_upper'] = df['sma'] + float(self.bb_std) * df['std']
        df['bb_lower'] = df['sma'] - float(self.bb_std) * df['std']
        df['sma200'] = df['close'].rolling(window=max(int(self.sma_filter_window), win), min_periods=win).mean()

        close = df['close'].to_numpy(dtype=float)
        sma = df['sma'].to_numpy(dtype=float)
        upper = df['bb_upper'].to_numpy(dtype=float)
        lower = df['bb_lower'].to_numpy(dtype=float)
        sma200 = df['sma200'].to_numpy(dtype=float)
        sig = np.zeros(len(df), dtype=int)
        state = 0
        for i in range(len(df)):
            if np.isnan(sma[i]) or np.isnan(lower[i]) or np.isnan(upper[i]) or np.isnan(sma200[i]):
                sig[i] = 0
                continue
            if state == 0:
                if close[i] < lower[i] and close[i] > sma200[i]:
                    state = 1
                elif close[i] > upper[i] and close[i] < sma200[i]:
                    state = -1
            elif state == 1 and close[i] >= sma[i]:
                state = 0
            elif state == -1 and close[i] <= sma[i]:
                state = 0
            sig[i] = state
        df['signal'] = sig
        return df

    def set_parameters(self, params):
        self.bb_window = params.get('bb_window', self.bb_window)
        self.bb_std = params.get('bb_std', self.bb_std)
        self.sma_filter_window = params.get('sma_filter_window', self.sma_filter_window)
`,
  },
  {
    name: 'MomentumV2Strategy',
    code: `class MomentumV2Strategy(Strategy):
    def __init__(self, rsi_period=14):
        self.rsi_period = rsi_period

    def _rsi(self, series, period):
        p = max(int(period), 2)
        delta = series.diff()
        gain = delta.clip(lower=0.0).ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
        loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
        rs = gain / loss.replace(0.0, np.nan)
        rsi = 100.0 - (100.0 / (1.0 + rs))
        return rsi.where(loss != 0.0, np.where(gain > 0.0, 100.0, 50.0))

    def generate_signals(self, data):
        df = data.copy()
        df['rsi'] = self._rsi(df['close'], self.rsi_period)
        prev_rsi = df['rsi'].shift(1)
        cross_above_30 = (prev_rsi <= 30) & (df['rsi'] > 30)
        cross_below_70 = (prev_rsi >= 70) & (df['rsi'] < 70)
        df['signal'] = np.nan
        df.loc[cross_above_30, 'signal'] = 1
        df.loc[cross_below_70, 'signal'] = -1
        df['signal'] = df['signal'].ffill().fillna(0).astype(int)
        return df

    def set_parameters(self, params):
        self.rsi_period = params.get('rsi_period', self.rsi_period)
`,
  },
];
