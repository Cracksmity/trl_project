# UC3 — Execute Optimization — Low-Level Sequence Diagrams

**Use case:** UC3 — Execute Optimization  
**SRS:** [TRL_UC3.pdf](../TRL_UC3.pdf)  
**High-level reference:** Researcher configures search space, objective, and algorithm → optimization loop (repeated backtests) → optimal parameters → optional out-of-sample validation.

---

## 1. Structure decision: **Option B — 3 phases**

| Phase | Business concern | Why separate |
|-------|------------------|--------------|
| **1. ConfigureAndInitiate** | FR-3.0 to FR-3.3: UI form, `POST /api/backtest`, data load, strategy compile, engine setup, walk-forward split, search space and optimizer wiring | Distinct from the iteration loop; includes validation errors and algorithm selection (`alt`). |
| **2. OptimizationLoop** | FR-3.3 execution: `optimize()` over train split, threaded fitness via `_evaluate_fitness` | Hot path with `loop` and early stopping; same endpoint but different classes than Phase 1. |
| **3. ValidatePersistRespond** | FR-3.4 OOS run on test split, metrics, DB persistence, API JSON | Always follows optimize in `OPTIMIZE` mode (not a separate API); persistence is UC3 postcondition plus handoff to UC2 dashboard. |

Not Option A: configure + hundreds of inner backtests + OOS + DB exceeds ~20 arrows. Not Option C alone: the optimizer loop deserves its own detailed diagram without cluttering configuration.

**SRS vs code (called out in diagrams):**

- High-level box **Metaheuristics Module** maps to `core/optimizer.py` (`RandomSearchOptimizer`, `GridSearchOptimizer`, `GeneticAlgorithmOptimizer`), not a separate package.
- FR-3.4 optional validation trigger: code **always** runs `walk_forward_split` and a final `run_simulation` on `test_data` when `mode=OPTIMIZE` (no separate validate flag).
- SRS mentions Particle Swarm and custom objective functions; code exposes **Random / Grid / GA** and preset metrics from `ReportGenerator.calculate_metrics` only.
- FR-3.3 multiprocessing: implementation uses `ThreadPoolExecutor` in `core/optimizer.py` (`_pool_workers`), not `multiprocessing`.
- All exposed objectives are scored as **maximize** via `_score_from_metrics` (including Max Drawdown stored as negative percent).
- **MarkText Mermaid:** do not use participant id `Opt` (the lexer reads `->>Opt:` as the `opt` keyword). Use `Optimizer` instead.

---

## 2. Entry points

| Path | Entry |
|------|--------|
| **Primary (UI)** | `runBacktest` in `frontend/src/App.jsx` → `POST /api/backtest` with `mode=OPTIMIZE` |
| **API handler** | `run_backtest` in `api/main.py` (`@app.post("/api/backtest")`) |
| **Data** | `DataHandler` in `core/data_handler.py` (`load_data`, `load_dataframe`, `walk_forward_split`) |
| **Optimization** | `BaseOptimizer.optimize` / `_evaluate_fitness` in `core/optimizer.py` |
| **Simulation** | `BacktestEngine.run_simulation` in `core/engine.py` |
| **Strategy params** | `Strategy.set_parameters` in `strategies/base.py` |
| **Metrics** | `ReportGenerator.calculate_metrics` in `core/report_generator.py` |
| **Persistence** | `_persist_exec_series`, SQLAlchemy `Backtest` / `PerformanceMetrics` / `Trade` in `api/main.py` and `db/models.py` |
| **Automated test** | `test_api.py` POST with `mode=OPTIMIZE`, `optimization_algo=GA` |

---

## 3. Phase 1 — Configure and initiate

### 3.1 Detailed

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as App_jsx
    participant API as FastAPI_main
    participant DH as DataHandler
    participant Strat as Strategy_subclass
    participant Eng as BacktestEngine
    participant Optimizer as BaseOptimizer

    R->>UI: Set OPTIMIZE mode and optimization form
    Note right of UI: FR-3.1 search space FR-3.2 objective FR-3.3 algo
    R->>UI: Launch Backtest Engine
    UI->>UI: runBacktest build FormData
    UI->>API: POST api backtest mode OPTIMIZE

    API->>API: run_backtest
    API->>DH: DataHandler init
    alt Upload CSV file
        API->>DH: load_dataframe
    else Cache or path
        API->>DH: load_data filepath
    end

    opt start_date or end_date
        API->>DH: filter slice on timestamp
    end

    API->>API: is_optimize_mode check
    alt Unsupported mode
        API-->>UI: JSON success false unsupported mode
    else OPTIMIZE mode
        API->>API: _validate_strategy_code
        API->>API: exec strategy_code find StrategyClass
        API->>Strat: StrategyClass init
        API->>Eng: BacktestEngine init
        API->>Eng: set_strategy strategy_instance
        API->>DH: walk_forward_split train_ratio
        Note right of DH: FR-3.4 train and test split
        API->>Optimizer: create optimizer from algorithm field
        Note right of Optimizer: GRID GA or RANDOM plus GA population settings
        API->>Optimizer: set_search_space space dict
        Note right of API: short_window long_window ranges or rsi_period
    end
```

### 3.2 Presentation

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as Backtest_form
    participant API as POST_api_backtest
    participant DH as DataHandler
    participant Optimizer as Optimizer_factory

    R->>UI: Configure optimization FR-3.0 FR-3.3
    UI->>API: Submit strategy and optimizer settings
    API->>DH: Load and filter market data
    API->>DH: walk_forward_split
    API->>Optimizer: Create optimizer and search space
```

### 3.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Initiate optimization (FR-3.0) | `frontend/src/App.jsx` | `runBacktest`, `mode=OPTIMIZE` |
| Define search space (FR-3.1) | `frontend/src/App.jsx` | `optShortMin/Max/Step`, `optLongMin/Max/Step` → Form fields |
| Select objective (FR-3.2) | `frontend/src/App.jsx` | `objectiveMetric` → `objective_metric` form field |
| Configure algorithm (FR-3.3) | `frontend/src/App.jsx` | `optimizationAlgo`, `optIterations`, `earlyStoppingRounds`, GA fields |
| Walk-forward ratio | `frontend/src/App.jsx` | `trainRatio` → `train_ratio` |
| HTTP entry | `api/main.py` | `POST /api/backtest` → `run_backtest` |
| Load dataset | `core/data_handler.py` | `DataHandler.load_data` / `load_dataframe` |
| Date range filter | `api/main.py` | slice on `dh.data` inside `run_backtest` |
| Strategy security | `api/main.py` | `_validate_strategy_code` |
| Discover strategy class | `api/main.py` | `exec(strategy_code)` + `issubclass(..., Strategy)` |
| Engine wiring | `core/engine.py` | `BacktestEngine.__init__`, `set_strategy` |
| Train or test split | `core/data_handler.py` | `walk_forward_split(train_ratio)` |
| Pick optimizer | `api/main.py` | `GridSearchOptimizer` / `GeneticAlgorithmOptimizer` / `RandomSearchOptimizer` |
| Map search space | `api/main.py` | `opt.set_search_space(space)` |

---

## 4. Phase 2 — Optimization loop

### 4.1 Detailed

```mermaid
sequenceDiagram
    participant API as FastAPI_main
    participant Optimizer as BaseOptimizer
    participant Eng as BacktestEngine
    participant Strat as Strategy_subclass
    participant RG as ReportGenerator

    API->>Optimizer: optimize train_data
    Note right of Optimizer: RANDOM samples tasks GRID product GA generations

    loop Optimization iterations
        Optimizer->>Optimizer: _evaluate_fitness train_data params
        Optimizer->>Eng: BacktestEngine copy from base_engine
        Optimizer->>Strat: deepcopy active_strategy
        Optimizer->>Eng: set_strategy local_strategy
        Optimizer->>Eng: run_simulation train_data params
        Eng->>Strat: set_parameters params
        Eng->>Strat: generate_signals
        Eng-->>Optimizer: equity_curve trade_log
        Optimizer->>RG: calculate_metrics
        Optimizer->>Optimizer: _score_from_metrics objective_metric
        Optimizer->>Optimizer: update best_params best_score
        opt early_stopping exceeded
            Optimizer->>Optimizer: cancel pending futures break
        end
    end

    Optimizer-->>API: best_params best_score
    API->>Strat: set_parameters best_params
```

### 4.2 Presentation

```mermaid
sequenceDiagram
    participant API as run_backtest
    participant Optimizer as Optimizer
    participant Eng as BacktestEngine
    participant RG as ReportGenerator

    API->>Optimizer: optimize on train split
    loop Many parameter sets FR-3.3
        Optimizer->>Eng: run_simulation train params
        Eng-->>Optimizer: trades and equity
        Optimizer->>RG: fitness from objective metric
    end
    Optimizer-->>API: best parameter set
```

### 4.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Run optimization | `api/main.py` | `opt.optimize(train_data)` |
| Random search trials | `core/optimizer.py` | `RandomSearchOptimizer.optimize`, `_sample_parameters` |
| Grid enumeration | `core/optimizer.py` | `GridSearchOptimizer.optimize`, `itertools.product` |
| Genetic algorithm | `core/optimizer.py` | `GeneticAlgorithmOptimizer.optimize`, `_crossover`, `_mutate` |
| Thread pool | `core/optimizer.py` | `ThreadPoolExecutor`, `_pool_workers()` |
| Fitness evaluation | `core/optimizer.py` | `BaseOptimizer._evaluate_fitness` |
| Inner backtest | `core/engine.py` | `BacktestEngine.run_simulation(train_data, params)` |
| Apply candidate params | `strategies/base.py` | `Strategy.set_parameters` |
| Objective scoring (FR-3.2) | `core/optimizer.py` | `_score_from_metrics(metrics, objective_metric)` |
| Inner metrics | `core/report_generator.py` | `ReportGenerator.calculate_metrics` |
| Early stopping | `core/optimizer.py` | `early_stopping_rounds` in each `optimize` |
| Apply winner to live strategy | `strategies/base.py` | `strategy_instance.set_parameters(best_params)` |

---

## 5. Phase 3 — Validate, persist, and respond

### 5.1 Detailed

```mermaid
sequenceDiagram
    autonumber
    participant R as Researcher
    participant UI as App_jsx
    participant API as FastAPI_main
    participant Eng as BacktestEngine
    participant RG as ReportGenerator
    participant Sess as SQLAlchemy_Session
    participant DB as SQLite_trl_database
    participant FS as data_results

    Note right of API: FR-3.4 OOS always on test_data not optional flag

    API->>Eng: run_simulation backtest_data
    Note right of Eng: backtest_data is test_data from walk_forward_split
    Eng->>Eng: generate_signals and simulate
    Eng-->>API: final_balance

    API->>RG: ReportGenerator engine curves trades
    API->>RG: calculate_metrics
    API->>API: build run_config_json with best_params

    API->>Sess: Session db_engine
    Sess->>DB: add Backtest flush
    API->>FS: _persist_exec_series equity and trades
    Sess->>DB: add PerformanceMetrics
    Sess->>DB: add Trade rows from trade_log
    Sess->>DB: commit

    API->>API: _downsample_equity_curve _trim_trade_log_for_api
    API->>API: _sanitize_for_json
    API-->>UI: JSONResponse success metrics best_params backtest_id

    alt success false validation
        API-->>UI: JSON success false error
        UI-->>R: showApiError
    else success true
        UI->>UI: setResults setActiveTab dashboard
        UI-->>R: optimal params and OOS metrics FR-3.0 post
    end
```

### 5.2 Presentation

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as React_UI
    participant API as POST_api_backtest
    participant Eng as BacktestEngine
    participant Store as DB_and_files

    API->>Eng: Final backtest on test split FR-3.4
    Eng-->>API: OOS performance
    API->>Store: Save Backtest metrics series
    API-->>UI: best_params and dashboard payload
    UI-->>R: Show results
```

### 5.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Out-of-sample validation (FR-3.4) | `api/main.py` | `backtest_data = test_data` then `engine.run_simulation(backtest_data)` |
| Final metrics | `core/report_generator.py` | `ReportGenerator.calculate_metrics` |
| Persist execution | `api/main.py` | `_persist_exec_series` → `data/results/exec_{id}_*` |
| ORM records | `db/models.py` | `Backtest`, `PerformanceMetrics`, `Trade` |
| Config snapshot | `api/main.py` | `run_config` JSON includes `best_params`, `optimization_algo`, search bounds |
| API payload trim | `api/main.py` | `_downsample_equity_curve`, `_trim_trade_log_for_api`, `_sanitize_for_json` |
| UI handoff | `frontend/src/App.jsx` | `setResults`, `setActiveTab('dashboard')` |
| Error path | `api/main.py` | `ValueError` / `Exception` → `JSONResponse` `success: false` |

---

## 6. End-to-end flow (reference)

```mermaid
graph LR
    subgraph phase1 [Phase 1 Configure]
        A[Researcher form] --> B[POST api backtest]
        B --> C[DataHandler load split]
        C --> D[Optimizer plus search space]
    end
    subgraph phase2 [Phase 2 Loop]
        D --> E[optimize train_data]
        E --> F[run_simulation per params]
        F --> E
        E --> G[best_params]
    end
    subgraph phase3 [Phase 3 OOS and Save]
        G --> H[run_simulation test_data]
        H --> I[DB and data results]
        I --> J[JSON to dashboard]
    end
```

---

## 7. SRS vs code

- **Particle Swarm Optimization:** mentioned in SRS scope (§1.2); **not implemented**. Only `RANDOM`, `GRID`, `GA` in `api/main.py` and `App.jsx`.
- **FR-3.4 optional validation:** SRS allows researcher-triggered validation method; code applies **fixed walk-forward** via `train_ratio` whenever `mode=OPTIMIZE` (no separate validate toggle).
- **Minimize vs maximize objective:** SRS examples include minimize drawdown; `_score_from_metrics` always picks the **higher** float (Max Drawdown is negative percent in metrics).
- **Custom objective functions:** SRS assumes advanced users may write custom objectives; fitness uses **named keys** from `ReportGenerator.calculate_metrics` only.
- **Multiprocessing (§3.3):** SRS wording; code uses **`ThreadPoolExecutor`** (`_pool_workers`), GIL-limited for CPU-bound Python.
- **Intermediate generation storage:** SRS RAM concern for all iterations; code keeps only **best_params** in memory and persists **one** final OOS run (not every trial).
- **Standalone Metaheuristics Module:** logical SRS component; physical code is **`core/optimizer.py`** orchestrating **`core/engine.py`**.
- **High-level diagram actor Researcher:** maps to `App.jsx` user actions, not a server-side actor class.
- **Train-period-only optimization:** `_evaluate_fitness` always passes **`train_data`**; final reported metrics in API are from **test (OOS)** simulation unless user misreads `best_params` as OOS score (train `best_score` is not returned in JSON).

---

## 8. Preconditions and postconditions (TRL_UC3.pdf)

| SRS | Implementation |
|-----|----------------|
| Pre: strategy has configurable parameters | `Strategy.set_parameters`; search space from form ranges or hardcoded `rsi_period` range when strategy has `rsi_period` |
| Pre: historical data for training period available | `DataHandler.load_data` / `load_dataframe`; optional date filter; fallback dummy CSV if path missing |
| Post: optimal parameter set and achieved metrics | `best_params` in JSON; OOS `metrics` from final `run_simulation` on `test_data` |
| FR-3.1: min, max, step per parameter | `opt_short_*`, `opt_long_*` form fields → `range(min, max, step)` in `run_backtest` |
| FR-3.2: select objective metric | `objective_metric` form → `objective_metric` on optimizer |
| FR-3.3: algorithm settings (population, mutation, generations) | `opt_iterations`, `ga_population_size`, `ga_mutation_rate`, `early_stopping_rounds` |
| FR-3.4: optional robustness validation | Always-on OOS leg via `walk_forward_split` + test backtest (not optional in UI) |
| §3.3: concurrent evaluation | `ThreadPoolExecutor` in each optimizer `optimize` |
| §3.6: early stopping | `early_stopping_rounds` on all three optimizer classes |
| §3.4: Strategy pattern for algorithms | `BaseOptimizer` + concrete classes in `core/optimizer.py` |
