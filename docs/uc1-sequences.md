# UC1 — Execute Backtest — Low-Level Sequence Diagrams

**Use case:** UC1 — Execute Backtest  
**SRS:** [TRL_UC1.pdf](../TRL_UC1.pdf)  
**High-level reference:** Researcher configures strategy and data → load and validate market data → run simulation → save metrics and trade logs → dashboard response.

**Scope note:** `POST /api/backtest` also supports `mode=OPTIMIZE` (UC3). Phase 2 shows both branches; **UC1 primary path** is **Simple Backtest** (`mode=SIMPLE`).

---

## 1. Structure decision: **Option B — 3 phases**

| Phase | Business concern | Why separate |
|-------|------------------|--------------|
| **1. LoadAndValidateData** | FR-1.1 and FR-1.1.1: `DataHandler` load, schema, timestamps, OHLCV, optional date filter | Ends with data ready or error JSON; no strategy compile yet. |
| **2. SimulateStrategy** | FR-1.2: strategy compile, `BacktestEngine`, optional UC3 optimize branch, `run_simulation` | Core engine loop; optimize branch is shared endpoint logic. |
| **3. ReportPersistRespond** | FR-1.3: `ReportGenerator`, DB, `data/results/` files, API JSON to UI | Persistence and dashboard handoff (UC2 can reload later). |

**MarkText Mermaid rules used in all diagrams:**

- No standalone `title` line (use Markdown headings below).
- No `actor` keyword; use `participant`.
- Never use participant id **`Opt`** (`->>Opt:` is parsed as keyword `opt`). Use **`Optimizer`**.
- Avoid `/` in arrow labels; use `POST api backtest`, `Parquet or CSV`.
- Prefer `Note right of X:` over `Note over A,B:`.
- One `else` per `alt`; no nested `alt`; no `loop` inside `alt`.

---

## 2. Entry points

| Path | Entry |
|------|--------|
| **Primary (UI)** | `runBacktest` in `frontend/src/App.jsx` → `POST /api/backtest` (`mode=SIMPLE` or `OPTIMIZE`) |
| **API handler** | `run_backtest` in `api/main.py` |
| **Data** | `DataHandler` in `core/data_handler.py`; `normalize_raw_csv_before_datahandler` in `core/dataset_preview.py` |
| **Simulation** | `BacktestEngine.run_simulation` in `core/engine.py` |
| **Strategy** | `Strategy` in `strategies/base.py`; `_validate_strategy_code` in `api/main.py` |
| **Metrics** | `ReportGenerator.calculate_metrics` in `core/report_generator.py` |
| **Persistence** | `_persist_exec_series`, `Backtest`, `PerformanceMetrics`, `Trade` in `api/main.py` / `db/models.py` |

---

## 3. Phase 1 — Market data load and validation

### 3.1 Detailed

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as App_jsx
    participant API as FastAPI_main
    participant DH as DataHandler
    participant FS as data_files

    R->>UI: Configure backtest and run
    UI->>UI: runBacktest FormData
    UI->>API: POST api backtest

    API->>API: run_backtest
    API->>DH: DataHandler init

    alt CSV upload
        API->>FS: read uploaded file pd read_csv
        API->>DH: load_dataframe raw_df ticker
    else Cache or parquet path
        API->>FS: resolve cache or filepath
        API->>DH: load_data filepath
    end

    DH->>DH: _normalize_market_schema
    DH->>DH: _validate_timestamps
    DH->>DH: _clean_data

    opt start_date or end_date
        API->>DH: slice data by date range
    end

    alt Invalid data ValueError
        API-->>UI: JSON success false error
        UI-->>R: showApiError
    else Data ready
        Note right of DH: is_ready proceed to Phase 2
    end
```

### 3.2 Presentation

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as App_jsx
    participant API as run_backtest
    participant DH as DataHandler
    participant FS as data_files

    R->>UI: Configure backtest and run
    UI->>API: POST api backtest

    API->>DH: DataHandler init

    alt CSV upload
        API->>FS: read uploaded file
        API->>DH: load_dataframe raw_df ticker
    else Cache or parquet path
        API->>FS: resolve data path
        API->>DH: load_data filepath
    end

    DH->>DH: normalize schema validate timestamps clean OHLCV
    opt Date range filter
        API->>API: filter start_date end_date
    end

    alt Invalid data
        API-->>UI: JSON error success false
        UI-->>R: show error and stop
    else Data ready
        Note right of DH: data ready proceed to Phase 2
    end
```

### 3.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Initiate backtest (FR-1.0) | `frontend/src/App.jsx` | `runBacktest` |
| HTTP entry | `api/main.py` | `POST /api/backtest` → `run_backtest` |
| Load data (FR-1.1) | `core/data_handler.py` | `load_data` / `load_dataframe` |
| Validate data (FR-1.1.1) | `core/data_handler.py` | `_validate_timestamps`, `_clean_data` |
| CSV normalize | `core/dataset_preview.py` | `normalize_raw_csv_before_datahandler` |
| Date filter | `api/main.py` | slice on `dh.data` in `run_backtest` |
| Halt on error | `api/main.py` | `JSONResponse` `success: false` |

---

## 4. Phase 2 — Simulation and optimization

### 4.1 Detailed

```mermaid
sequenceDiagram
    participant API as FastAPI_main
    participant DH as DataHandler
    participant Strat as UserStrategy
    participant Eng as BacktestEngine
    participant Optimizer as BaseOptimizer

    Note right of API: Continues from Phase 1 validated data

    API->>API: _validate_strategy_code
    API->>API: exec strategy_code find StrategyClass
    API->>Strat: StrategyClass init
    API->>Eng: BacktestEngine init
    API->>Eng: set_strategy strategy_instance

    alt mode OPTIMIZE UC3 branch
        API->>DH: walk_forward_split train_ratio
        API->>Optimizer: GridSearch or GA or RandomSearchOptimizer
        API->>Optimizer: set_search_space
        Optimizer->>Optimizer: optimize train_data
        Note right of Optimizer: threaded _evaluate_fitness loop
        Optimizer-->>API: best_params best_score
        API->>Strat: set_parameters best_params
        Note right of API: backtest_data equals test_data
    else mode SIMPLE UC1
        Note right of API: backtest_data equals full dh.data
    end

    API->>Eng: run_simulation backtest_data
    Eng->>Strat: generate_signals
    Eng->>Eng: bar simulation trades equity risk rules
    Eng-->>API: final_balance
```

### 4.2 Presentation

```mermaid
sequenceDiagram
    participant API as run_backtest
    participant DH as DataHandler
    participant Strat as UserStrategy
    participant Eng as BacktestEngine
    participant Optimizer as BaseOptimizer

    Note right of API: Continues from Phase 1 validated data

    API->>API: validate strategy code and compile Strategy class
    API->>Strat: instantiate strategy and set window params
    API->>Eng: BacktestEngine init and set_strategy

    alt Optimize mode UC3
        API->>DH: walk_forward_split train_ratio
        API->>Optimizer: create optimizer Random Grid or GA
        API->>Optimizer: set_search_space
        Note right of Optimizer: loop run_simulation on train data
        Optimizer-->>API: best_params best_score
        API->>Strat: set_parameters best_params
        Note right of API: final run on test split
    else Simple mode UC1
        Note right of API: backtest on full dataset
    end

    API->>Eng: run_simulation backtest_data
    Eng->>Strat: generate_signals
    Eng->>Eng: bar-by-bar execution trades equity risk
    Eng-->>API: return final_balance

    Note right of API: end Phase 2 proceed to Phase 3
```

### 4.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Configure parameters (FR-1.2) | `frontend/src/App.jsx` | capital, commission, slippage, windows, mode |
| Strategy security | `api/main.py` | `_validate_strategy_code` |
| Compile strategy | `api/main.py` | `exec(strategy_code)` |
| Engine setup | `core/engine.py` | `BacktestEngine.__init__`, `set_strategy` |
| Simple backtest data | `api/main.py` | `backtest_data = dh.data.copy()` |
| Optimize branch (UC3) | `core/optimizer.py` | `optimize`, `core/engine.py` inner `run_simulation` |
| Final simulation (FR-1.0) | `core/engine.py` | `run_simulation(backtest_data)` |
| Signals | `strategies/base.py` | `generate_signals` |

---

## 5. Phase 3 — Reports and persistence

### 5.1 Detailed

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as App_jsx
    participant API as FastAPI_main
    participant RG as ReportGenerator
    participant FS as data_results
    participant Sess as SQLAlchemy_Session
    participant DB as SQLite_trl_database

    Note right of API: Continues from Phase 2 simulation complete

    API->>RG: ReportGenerator equity_curve trade_log
    API->>RG: calculate_metrics
    RG-->>API: metrics dict

    API->>Sess: Session db_engine
    Sess->>DB: add Backtest flush
    API->>FS: _persist_exec_series
    Sess->>DB: add PerformanceMetrics
    Sess->>DB: add Trade rows
    Sess->>DB: commit

    API->>API: _downsample_equity_curve _trim_trade_log_for_api
    API->>API: _sanitize_for_json
    API-->>UI: JSONResponse success true
    UI->>UI: setResults setActiveTab dashboard
    UI-->>R: show dashboard results
```

### 5.2 Presentation

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as App_jsx
    participant API as run_backtest
    participant RG as ReportGenerator
    participant FS as data_results
    participant DB as SQLite_database

    Note right of API: Continues from Phase 2 simulation complete

    API->>RG: ReportGenerator equity_curve trade_log
    API->>RG: calculate_metrics
    RG-->>API: performance metrics

    API->>DB: save Backtest flush
    API->>FS: persist equity curve and trade log Parquet or CSV
    API->>DB: save PerformanceMetrics and Trade rows
    API->>DB: commit

    API->>API: build JSON response metrics curves backtest_id
    API-->>UI: JSONResponse success true
    UI-->>R: show dashboard results
```

### 5.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Calculate metrics | `core/report_generator.py` | `ReportGenerator.calculate_metrics` |
| Save results (FR-1.3) | `api/main.py` | `_persist_exec_series` |
| ORM persistence | `db/models.py` | `Backtest`, `PerformanceMetrics`, `Trade` |
| API response | `api/main.py` | `response_data` with `metrics`, `equity_curve`, `trade_log` |
| UI dashboard | `frontend/src/App.jsx` | `setResults`, `setActiveTab('dashboard')` |
| Reload later (UC2) | `frontend/src/App.jsx` | `GET /api/executions/{id}` optional |

---

## 6. End-to-end flow (reference)

```mermaid
graph LR
    subgraph phase1 [Phase 1 Data]
        A[runBacktest] --> B[DataHandler load]
        B --> C{Valid?}
        C -->|no| D[Error JSON]
        C -->|yes| E[Ready]
    end
    subgraph phase2 [Phase 2 Simulate]
        E --> F[Strategy plus Engine]
        F --> G[run_simulation]
        G --> H[final_balance]
    end
    subgraph phase3 [Phase 3 Save]
        H --> I[ReportGenerator]
        I --> J[DB and data results]
        J --> K[Dashboard JSON]
    end
```

---

## 7. SRS vs code

- **CLI-only interface (§3.1):** SRS mentions CLI; implementation is **FastAPI** + **React** (`App.jsx`).
- **FR-1.1 inputs (tickers, timeframe):** UI uses **cache file or CSV upload** plus optional `start_date` / `end_date`; no separate timeframe field.
- **Dummy data fallback:** if no upload and no cache file, `run_backtest` generates **`data/dummy_internal.csv`** (not in SRS).
- **UC3 on same endpoint:** `mode=OPTIMIZE` runs optimizer before final `run_simulation` (see Phase 2 `alt`); documented as UC3 overlap.
- **§3.3 load 10 years minute data in 10s:** informative; see `tests/test_perf_sla.py` for related checks.

---

## 8. Preconditions and postconditions (TRL_UC1.pdf)

| SRS | Implementation |
|-----|----------------|
| Pre: market data available | `DataHandler.load_data` / `load_dataframe` or cache under `data/db/cache` |
| Pre: strategy defined | `strategy_code` form field required |
| Post: results stored | `Backtest` + `PerformanceMetrics` + `Trade` + files in `data/results/` |
| FR-1.0: initiate backtest | `POST /api/backtest` |
| FR-1.1: load data | Phase 1 load paths |
| FR-1.1.1: validate and halt if invalid | `ValueError` → `success: false` JSON |
| FR-1.2: configure parameters | Form fields in `run_backtest` signature |
| FR-1.3: save trades and equity | `_persist_exec_series` + ORM rows |
