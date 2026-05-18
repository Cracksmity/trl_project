# Sequence Diagrams — Presentation View

Simplified sequence diagrams for all TRL use cases (UC1–UC5), one per phase. Each section shows the presentation-level flow only; see `uc*-sequences.md` for detailed diagrams and traceability.

---

## UC1 — Execute Backtest

### Phase 1 — Market data load and validation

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

The researcher submits backtest configuration from the UI. The API loads market data from an uploaded CSV, cache, or parquet path, then normalizes and validates OHLCV through `DataHandler`. Invalid data returns an error to the UI; otherwise the dataset is ready for simulation in Phase 2.

### Phase 2 — Simulation and optimization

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

With validated data, the API compiles the strategy and runs `BacktestEngine` bar by bar. In Simple mode (UC1 primary path) the simulation uses the full dataset; in Optimize mode (UC3) parameters are searched on the train split before the final run. Phase 2 ends when simulation returns results to the API.

### Phase 3 — Reports and persistence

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

After simulation, `ReportGenerator` computes performance metrics. The execution is persisted to SQLite and `data/results/`, then a JSON payload is sent to the UI to open the dashboard. UC2 can reload the same run later via `GET /api/executions/{id}`.

---

## UC2 — Visualize Results

### Phase 1 — Load persisted results

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as React_Dashboard
    participant API as GET_executions_id
    participant Store as DB_and_data_results

    R->>UI: Select saved backtest
    UI->>API: Request execution detail
    API->>Store: Load Backtest and series files
    API->>API: Recompute metrics ReportGenerator
    API-->>UI: Dashboard payload
    UI-->>R: Ready to render charts
```

The researcher selects a completed backtest from the UI. The server loads database records and equity/trade series from `data/results/`, recomputes KPIs, and returns a dashboard payload. The UI is then ready to render charts in Phase 2 (post-backtest runs may skip this phase when results come directly from `POST /api/backtest`).

### Phase 2 — Render dashboard and export

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as React_Dashboard
    participant API as GET_api_export

    R->>UI: View Performance Dashboard
    UI->>UI: Render metric cards and Recharts
    UI-->>R: Interactive charts FR-2.2

    opt Export formal report
        R->>UI: Export HTML Report
        UI->>API: GET /api/export/backtest_id
        API-->>R: Static HTML summary FR-2.3
    end
```

The client renders metric cards and Recharts charts from in-memory results (FR-2.2). Optionally, the researcher exports a static HTML report via a separate export endpoint (FR-2.3); chart rendering stays on the client, not in the export file.

---

## UC3 — Execute Optimization

### Phase 1 — Configure and initiate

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

The researcher configures search space, objective metric, and algorithm (FR-3.0–FR-3.3) and submits the job. The API loads market data, applies walk-forward split, and wires the chosen optimizer before entering the iteration loop in Phase 2.

### Phase 2 — Optimization loop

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

The optimizer runs many backtests on the train split (FR-3.3), scoring each trial via `ReportGenerator` against the selected objective. The loop ends with the best parameter set passed back to the API for out-of-sample validation in Phase 3.

### Phase 3 — Validate, persist, and respond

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

A final backtest runs on the test split (FR-3.4 out-of-sample validation). Results and `best_params` are persisted and returned to the UI, completing the optimization use case and handing off to the dashboard (UC2).

---

## UC4 — Execute Ingestion Pipeline

### Phase 1 — Initiate and extract

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as Ingestion_form
    participant API as POST_api_ingest
    participant Pipe as IngestionPipeline

    R->>UI: Configure source and ticker FR-4.0
    UI->>API: Submit ingestion job FR-4.1
    API->>Pipe: extract raw market data
    Pipe-->>API: raw DataFrame row count
```

The researcher configures source type and ticker (FR-4.0) and starts ingestion (FR-4.1). The pipeline extracts raw market data from a local CSV or HTTP URL and returns row counts to the API before validation in Phase 2.

### Phase 2 — Validate integrity

```mermaid
sequenceDiagram
    participant Pipe as IngestionPipeline
    participant DH as DataHandler
    participant API as POST_api_ingest

    Pipe->>DH: Validate schema timestamps OHLCV FR-4.2
    alt Critical failure
        DH-->>API: Error JSON halt
    else Success
        DH-->>Pipe: cleaned data plus sanitization stats
    end
```

`DataHandler` validates schema, timestamps, and OHLCV (FR-4.2). Critical failures halt the pipeline with an error response; successful validation yields cleaned data and stats for the load step in Phase 3.

### Phase 3 — Load partitions, cache, and respond

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as Ingestion_form
    participant Pipe as IngestionPipeline
    participant Store as partitions_and_cache

    Pipe->>Store: Save parquet partitions FR-4.3
    opt Generate optimized cache
        Pipe->>Store: TICKER_latest.parquet FR-4.4
    end
    Pipe-->>UI: SUCCESS row counts
    UI-->>R: Data ready for backtest modules
```

Clean data is written to yearly parquet partitions (FR-4.3) and optionally to an optimized latest cache (FR-4.4). The UI shows a success summary; downstream backtest and ingestion modules can use the new partitions and cache files.

---

## UC5 — Compare Experiments

### Phase 1 — Select executions

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as Compare_tab
    participant API as GET_api_executions

    R->>UI: Filter and pick 2 or more runs FR-5.1
    UI->>API: List historical executions
    API-->>UI: Run summaries
    UI-->>R: Selection ready for compare
```

On the Compare tab, the researcher filters and selects two or more historical runs (FR-5.1). The UI loads execution summaries via `GET /api/executions` only; no deltas or charts are computed until Phase 2.

### Phase 2 — Fetch metrics and calculate deltas

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as Compare_tab
    participant API as POST_api_compare
    participant CP as build_comparison_payload
    participant Store as DB_and_series_files

    R->>UI: Compare Selected
    UI->>API: execution_ids
    API->>CP: Load metrics and curves
    CP->>Store: Backtest PerformanceMetrics parquet
    CP->>CP: Absolute and percent deltas FR-5.2
    API-->>UI: Comparison JSON
```

The user triggers compare; the server loads metrics and equity series, then computes absolute and percent deltas (FR-5.2) against the baseline run (lowest ID). Comparison JSON is returned to the UI for rendering in Phase 3.

### Phase 3 — Render charts and export

```mermaid
sequenceDiagram
    participant R as Researcher
    participant UI as Compare_dashboard
    participant RC as Recharts
    participant API as export_endpoints

    R->>UI: View comparison results FR-5.3
    UI->>RC: Delta table bar chart overlay lines
    UI-->>R: Visual comparative dashboard

    opt Export comparison table
        R->>UI: Export CSV or Excel FR-5.4
        UI->>API: POST export-comparison or xlsx
        API-->>R: Structured file download
    end
```

The client renders the comparative dashboard with Recharts (FR-5.3): delta table, bar chart, and overlaid equity curves. Optionally, the researcher exports the comparison as CSV or Excel (FR-5.4) via dedicated POST export endpoints.
