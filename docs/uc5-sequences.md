# UC5 — Compare Experiments — Low-Level Sequence Diagrams

**Use case:** UC5 — Compare Experiments  
**SRS:** [TRL_UC5.pdf](../TRL_UC5.pdf)  
**High-level reference:** Researcher initiates comparison → selects historical executions → fetch metrics and logs → calculate deltas → overlaid charts → optional CSV or Excel export.

---

## 1. Structure decision: **Option B — 3 phases**

| Phase | Business concern | Why separate |
|-------|------------------|--------------|
| **1. SelectExecutions** | FR-5.0 and FR-5.1: Compare tab, filter list, checkbox selection | Uses `GET /api/executions` only; no deltas or charts yet. |
| **2. FetchMetricsAndDeltas** | FR-5.2: `POST /api/compare`, DB read, `build_comparison_payload`, equity series load | Server-side join and delta math; distinct from client rendering. |
| **3. RenderChartsAndExport** | FR-5.3 Recharts dashboard; FR-5.4 optional `export-comparison` or `export-comparison-xlsx` | Charts are **client-rendered**; export reuses payload builder via separate POST endpoints. |

Not Option A: selection filters, ORM join, parquet curve IO, delta table, two chart types, and two export formats exceed ~20 arrows. Not Option C: Phase 2 is the only non-trivial server hot path and merits its own detailed diagram.

**SRS vs code (called out in diagrams):**

- High-level **Reports and Comparison Module** maps to `core/comparison_payload.py` plus compare routes in `api/main.py` and the Compare tab in `App.jsx`.
- **Execution Logs Database** is SQLite (`Backtest`, `PerformanceMetrics`) plus equity files under `data/results/`.
- Delta **base run** is the execution with the **lowest ID** after sorting (`order_by(Backtest.id.asc())`), not necessarily the first checkbox selected.
- FR-5.5 metric-type consistency checks are **not** implemented as a separate validation step.

---

## 2. Entry points

| Path | Entry |
|------|--------|
| **Primary (UI)** | Compare tab in `frontend/src/App.jsx` → `fetchHistoricalRuns` → `runComparison` |
| **List or filter runs (FR-5.1)** | `GET /api/executions` → `get_executions` in `api/main.py` |
| **Compare (FR-5.2 and curves)** | `POST /api/compare` → `compare_executions` → `build_comparison_payload` |
| **Export CSV (FR-5.4)** | `exportComparison` → `POST /api/export-comparison` → `export_comparison` |
| **Export Excel (FR-5.4)** | `exportComparisonXlsx` → `POST /api/export-comparison-xlsx` → `export_comparison_xlsx` |
| **Open single run (UC2 shortcut)** | `loadExecutionToDashboard` → `GET /api/executions/{id}` (not UC5 compare path) |
| **Tests** | `tests/test_comparison_export.py`, `tests/test_perf_sla.py` (`test_compare_payload_build_under_five_seconds`) |

---

## 3. Phase 1 — Select executions

### 3.1 Detailed

```mermaid
sequenceDiagram
    autonumber
    participant R as Researcher
    participant UI as App_jsx
    participant API as FastAPI_main
    participant Sess as SQLAlchemy_Session
    participant DB as SQLite_trl_database

    R->>UI: Open Compare Experiments tab
    UI->>UI: handleTabChange compare
    UI->>UI: fetchHistoricalRuns

    UI->>API: GET /api/executions
    Note right of UI: optional strategy_name from_date to_date
    API->>API: get_executions
    API->>Sess: Session db_engine
    Sess->>DB: query Backtest join PerformanceMetrics
    opt strategy_name filter
        API->>Sess: filter strategy_name like
    end
    opt from_date or to_date
        API->>Sess: filter run_date range
    end
    API-->>UI: JSON array id run_date metrics summary
    UI->>UI: setHistoricalRuns

    loop Researcher selects runs FR-5.1
        R->>UI: Toggle checkbox on run id
        UI->>UI: setSelectedRuns execution ids
    end

    Note right of UI: minimum 2 ids required to compare
```

### 3.2 Presentation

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

### 3.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Initiate comparison (FR-5.0) | `frontend/src/App.jsx` | Compare tab, `activeTab === 'compare'` |
| Load execution list | `frontend/src/App.jsx` | `fetchHistoricalRuns` on tab open |
| Filter by strategy name | `frontend/src/App.jsx` | `execStrategyFilter` → query `strategy_name` |
| Filter by date range | `frontend/src/App.jsx` | `execFromDate`, `execToDate` → `from_date`, `to_date` |
| HTTP list entry | `api/main.py` | `GET /api/executions` → `get_executions` |
| ORM read | `db/models.py` | `Backtest`, `PerformanceMetrics` join |
| Multi-select UI | `frontend/src/App.jsx` | checkboxes, `selectedRuns` state |
| Open one run in dashboard | `frontend/src/App.jsx` | `loadExecutionToDashboard` (UC2, not compare) |

---

## 4. Phase 2 — Fetch metrics and calculate deltas

### 4.1 Detailed

```mermaid
sequenceDiagram
    autonumber
    participant R as Researcher
    participant UI as App_jsx
    participant API as FastAPI_main
    participant CP as comparison_payload
    participant Sess as SQLAlchemy_Session
    participant DB as SQLite_trl_database
    participant FS as data_results

    R->>UI: Compare Selected
    UI->>UI: runComparison selectedRuns length at least 2
    UI->>API: POST /api/compare execution_ids

    API->>API: compare_executions CompareRequest
    alt Fewer than 2 distinct ids
        API-->>UI: HTTP 400 detail message
    else Valid request
        API->>Sess: Session db_engine
        API->>CP: build_comparison_payload session ids

        CP->>CP: unique_ids sorted
        Sess->>DB: query Backtest join PerformanceMetrics filter ids
        alt Not all executions found
            CP-->>API: ValueError
            API-->>UI: HTTP 404
        else At least two rows
            CP->>CP: base_pm equals first row by ascending id
            loop Each selected execution
                CP->>CP: deltas and deltas_pct vs base
                Note right of CP: _delta_pct relative FR-5.2
                opt equity_curve_path exists
                    CP->>FS: _load_exec_series parquet or csv
                    CP->>CP: append curves list
                end
            end
            CP-->>API: executions and curves dict
            API->>API: _sanitize_for_json
            API-->>UI: JSONResponse 200
            UI->>UI: setComparisonData
        end
    end
```

### 4.2 Presentation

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

### 4.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Trigger compare | `frontend/src/App.jsx` | `runComparison` |
| Request body | `api/main.py` | `CompareRequest.execution_ids` |
| HTTP compare | `api/main.py` | `POST /api/compare` → `compare_executions` |
| Payload builder | `core/comparison_payload.py` | `build_comparison_payload` |
| Absolute deltas | `core/comparison_payload.py` | `deltas` dict per metric |
| Relative deltas | `core/comparison_payload.py` | `_delta_pct` → `deltas_pct` |
| Base execution | `core/comparison_payload.py` | `executions[0]` after `order_by(Backtest.id.asc())` |
| Load equity series | `core/comparison_payload.py` | `_load_exec_series(pm.equity_curve_path)` |
| JSON safety | `api/main.py` | `_sanitize_for_json` |
| Validation errors | `api/main.py` | `HTTPException` 400 or 404 |

---

## 5. Phase 3 — Render charts and export

### 5.1 Detailed

```mermaid
sequenceDiagram
    autonumber
    participant R as Researcher
    participant UI as App_jsx
    participant RC as Recharts
    participant API as FastAPI_main
    participant CP as comparison_payload

    Note right of UI: comparisonData from Phase 2

    UI->>UI: Render delta metrics table
    UI-->>R: Side by side table FR-5.3

    UI->>UI: compareBarData useMemo
    UI->>RC: BarChart total_return win_rate
    Note right of RC: discrete metrics bar chart FR-5.3

    UI->>RC: LineChart multiple Line equity
    Note right of RC: overlaid equity curves FR-5.3
    UI-->>R: Comparative dashboard

    opt Export CSV FR-5.4
        R->>UI: Export CSV
        UI->>API: POST /api/export-comparison execution_ids
        API->>API: export_comparison
        API->>CP: build_comparison_payload
        API->>API: csv.writer aligned rows
        API-->>UI: PlainTextResponse blob
        UI-->>R: download comparison_export.csv
    end

    opt Export Excel FR-5.4
        R->>UI: Export Excel
        UI->>API: POST /api/export-comparison-xlsx
        alt openpyxl missing
            API-->>UI: HTTP 501
        else openpyxl available
            API->>CP: build_comparison_payload
            API->>API: Workbook save BytesIO
            API-->>UI: xlsx blob
            UI-->>R: download comparison_export.xlsx
        end
    end
```

### 5.2 Presentation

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

### 5.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Delta table UI | `frontend/src/App.jsx` | comparison results table JSX |
| Bar chart | `frontend/src/App.jsx` | `compareBarData`, `BarChart` |
| Overlaid equity curves | `frontend/src/App.jsx` | `LineChart` + `Line` per `comparisonData.curves` |
| Export CSV trigger | `frontend/src/App.jsx` | `exportComparison` |
| Export CSV HTTP | `api/main.py` | `POST /api/export-comparison` → `export_comparison` |
| Export XLSX trigger | `frontend/src/App.jsx` | `exportComparisonXlsx` |
| Export XLSX HTTP | `api/main.py` | `POST /api/export-comparison-xlsx` → `export_comparison_xlsx` |
| Shared export data | `core/comparison_payload.py` | `build_comparison_payload` (re-invoked) |

---

## 6. End-to-end flow (reference)

```mermaid
graph LR
    subgraph phase1 [Phase 1 Select]
        A[Compare tab] --> B[GET api executions]
        B --> C[Checkbox 2 plus runs]
    end
    subgraph phase2 [Phase 2 Compare API]
        C --> D[POST api compare]
        D --> E[build_comparison_payload]
        E --> F[JSON deltas and curves]
    end
    subgraph phase3 [Phase 3 UI Export]
        F --> G[Table and Recharts]
        G --> H{Export?}
        H -->|CSV or xlsx| I[POST export endpoints]
        H -->|no| J[Done]
        I --> J
    end
```

---

## 7. SRS vs code

- **Reports and Comparison Module:** logical SRS component; code is **`core/comparison_payload.py`** + **`api/main.py`** compare or export routes + **`App.jsx`** Compare tab (no separate package).
- **Execution Logs Database:** SQLite ORM tables plus **`data/results/exec_{id}_curve.parquet`** (or csv) referenced by `PerformanceMetrics.equity_curve_path`.
- **Base run for deltas:** SRS implies comparing chosen experiments; code uses **lowest `Backtest.id`** among selected IDs as base (`deltas` null for that row).
- **Selection by execution ID only for compare:** filters support **strategy name and dates** on list; compare POST sends **`execution_ids`** only (no date filter on compare itself).
- **FR-5.5 consistency:** no guard preventing incompatible metric types; all deltas use the same `PerformanceMetrics` columns.
- **Statistical significance (§2.6 future):** p-values or A/B tests **not implemented**.
- **§3.3 under 5 seconds:** covered by **`test_compare_payload_build_under_five_seconds`** for DB-only payload (no parquet paths in test rows).
- **Trade log overlay:** high-level mentions logs; compare payload loads **equity curves only**, not trade logs.
- **Excel export:** requires **`openpyxl`**; otherwise HTTP **501** with install hint.

---

## 8. Preconditions and postconditions (TRL_UC5.pdf)

| SRS | Implementation |
|-----|----------------|
| Pre: at least two completed executions in DB | UI disables compare until `selectedRuns.length >= 2`; API returns 400 if fewer than two distinct IDs |
| Post: comparative view on screen | `setComparisonData` renders delta table and Recharts after successful `POST /api/compare` |
| FR-5.0: interface to compare multiple runs | Compare tab + `POST /api/compare` |
| FR-5.1: query filter select runs | `GET /api/executions` with optional `strategy_name`, `from_date`, `to_date`; checkboxes |
| FR-5.2: absolute and relative deltas | `deltas` and `deltas_pct` in `build_comparison_payload` for total_return, sharpe_ratio, max_drawdown, win_rate |
| FR-5.3: overlaid equity and bar charts | Client `LineChart` on `curves`; `BarChart` on `compareBarData` |
| FR-5.4: optional CSV or Excel export | `export_comparison`, `export_comparison_xlsx` |
| §3.3: up to 10 experiments under 5s | Informative SLA; unit test on fast path without file IO |
| §3.4: color-coded legends | `Line` stroke colors array in `App.jsx` compare chart |
| §3.5: comparable metrics only | Same schema assumed; no explicit incompatibility check |
