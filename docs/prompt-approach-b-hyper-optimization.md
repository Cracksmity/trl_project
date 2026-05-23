# Agent prompt: Approach B — Per-strategy hyper-optimization search spaces

Copy everything below the line into a new agent session when you want to implement **Approach B** (extend hyper-optimization per strategy family). **Approach A** (block OPTIMIZE for incompatible strategies) is already shipped.

---

## Prompt (copy from here)

### Context

TRL Backtesting Lab is a FastAPI + React app. Hyper-optimization (walk-forward + Random/Grid/GA search) is implemented in the backend and exposed in Backtest Hub.

**Current backend behavior** (`api/main.py` ~1078–1087, OPTIMIZE mode):

- If `hasattr(strategy_instance, 'rsi_period')` → `search_space = {'rsi_period': range(5, 31)}` (hardcoded; UI shows an info message only).
- Else → `search_space = {'short_window': range(opt_short_min, opt_short_max, step), 'long_window': range(opt_long_min, opt_long_max, step)}`.
- Best params are applied via `strategy_instance.set_parameters(best_params)`.

**Current frontend** (`frontend/src/App.jsx`):

- `getStrategyOptimizationKind(strategyCode)` returns `'windows' | 'rsi' | 'unsupported'` by regex on `__init__` and `set_parameters` (`params.get('...')`).
- **Approach A (done):** `unsupported` strategies cannot select Hyper-optimization; `useEffect` forces `SIMPLE`; warning under Execution mode; README documents scope.
- Compatible strategies show Short/Long fields (`windows`) or RSI server-range note (`rsi`).

**Problem Approach B solves:** Built-in templates like `MeanReversionStrategy` (`bb_window`, `bb_std`, `sma_filter_window`) and `EMACrossoverStrategy` (`fast_ema`, `slow_ema`) in `strategies/predefined_strategies.py` / `FALLBACK_TEMPLATES` are marked `unsupported` because the optimizer never varies their real parameters. Approach A blocks the mode; Approach B should make optimization **actually change** those parameters.

**AI strategy contract** (`api/main.py` `_validate_ai_strategy_compat`, `prompts/strategy_system.txt`): today only `short_window`/`long_window` or `rsi_period` in `__init__`. Extending B may require updating AI validation and prompts if AI-generated strategies should support new families.

---

### Goal

Extend hyper-optimization so **each supported strategy family** has a matching backend `search_space` and frontend range inputs, and `set_parameters` applies optimized values.

Do **not** remove Approach A gating for truly unknown/custom code; widen `getStrategyOptimizationKind` (or replace with a richer detector) so built-in families become optimizable.

---

### Suggested architecture

1. **Strategy family detection** (frontend + ideally shared logic or mirrored on backend):
   - `'windows'` → `short_window`, `long_window`
   - `'rsi'` → `rsi_period`
   - `'mean_reversion'` → e.g. `bb_window`, `bb_std`, `sma_filter_window` (define sensible ranges)
   - `'ema_crossover'` → `fast_ema`, `slow_ema`
   - `'unsupported'` → custom / unknown

   Precedence: match the **most specific** family; align with how the backend will branch (do not use `hasattr(rsi_period)` alone if you add more branches—consider explicit family detection on parsed/init params or class name whitelist).

2. **Backend** (`api/main.py` backtest/optimize endpoint):
   - Add `Form(...)` fields for new ranges (e.g. `opt_bb_window_min/max/step`, `opt_fast_ema_min/max/step`) OR a single JSON `search_space_config` if you prefer one extensible payload.
   - Replace the binary `if hasattr(rsi_period) / else short-long` block with a `match` on detected family / strategy template key.
   - Validate ranges (min < max, step >= 1, sensible caps) before `opt.set_search_space(space)`.
   - Optional: reject `mode=OPTIMIZE` with 400 if family is `unsupported` (defense in depth; frontend already gates).

3. **Frontend** (`frontend/src/App.jsx`):
   - Extend `getStrategyOptimizationKind` (or rename to `getStrategyOptimizationFamily`).
   - When `canHyperOptimize`, show **dynamic** min/max/step fields per family (not only Short/Long).
   - Append new fields in `runBacktest` `formData`.
   - Update RSI note if ranges become configurable (`opt_rsi_min/max`).
   - Relax Approach A only for new families; keep block for `unsupported`.

4. **Templates / docs:**
   - Update `README.md` Hyper-optimization section.
   - Optionally align `strategies/predefined_strategies.py` with frontend `FALLBACK_TEMPLATES`.

5. **Tests:**
   - Unit tests for family detection (Python AST or JS helper).
   - API test: OPTIMIZE + MeanReversion returns different `best_params` keys (`bb_window`, etc.).
   - Manual checklist: each built-in template optimizes its **own** params, not `short_window`/`long_window`.

---

### Reference implementations

- Optimizer: `core/optimizer.py` — `set_search_space`, `set_parameters` on engine strategy.
- Mean reversion / EMA: `strategies/predefined_strategies.py`.
- Existing frontend detector: `getStrategyOptimizationKind` in `frontend/src/App.jsx`.

---

### Constraints

- Minimize breaking changes; keep Simple Backtest unchanged.
- Keep UI copy in **English**.
- Prefer small, explicit diffs over a fully generic “any param in __init__” optimizer (that’s a larger project).
- If implementing partial B, document which templates are supported; do not leave Mean Reversion on a fake `short_window` search space.

---

### Acceptance criteria

| Strategy | OPTIMIZE allowed | Search space keys | UI shows correct range inputs |
|----------|------------------|-------------------|-------------------------------|
| CustomStrategy (short/long) | Yes | short_window, long_window | Yes |
| MomentumV2 | Yes | rsi_period | Info or RSI ranges |
| MeanReversionStrategy | Yes | bb_window, bb_std, sma_filter_window (or subset) | Yes |
| EMACrossoverStrategy | Yes | fast_ema, slow_ema | Yes |
| Random custom code | No (unsupported) | — | Blocked + message |

After optimization, in-sample best params must change strategy behavior on out-of-sample run (verify via `set_parameters`).

---

### Out of scope (unless explicitly requested)

- Optimizing arbitrary user-pasted strategies without a known family.
- Full AST-driven generic search space from any `__init__` parameter.
- Changing core optimizer algorithms (GA/Grid/Random).

---

### Deliverables

1. Implementation plan (files + API contract).
2. Code changes (backend + frontend + tests + README).
3. Short demo script for presentation: which template to pick for each optimization type.

---

## Related docs

- Current scope (Approach A): `README.md` → **Hyper-optimization (alcance)**
- AI strategy generator: `docs/AI_STRATEGY_GENERATOR.md`
