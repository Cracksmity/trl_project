# UC2 — Visualize Results — Low-Level Sequence Diagrams

**Use case:** UC2 — Visualize Results  
**SRS:** [TRL_UC2.pdf](../TRL_UC2.pdf)  
**High-level reference:** Researcher selects completed backtest → load trade logs & equity curves → calculate metrics → render dashboard → optional export.

---

## 1. Structure decision: **Option B — 2 phases**

| Phase | Business concern | Why separate |
|-------|------------------|--------------|
| **1. LoadPersistedResults** | Select execution → read DB + `data/results/` files → recompute metrics → API JSON | Matches the high-level diagram’s DB retrieval + “calculate metrics”; ~12–18 server-side steps with `alt` error paths. |
| **2. RenderDashboardAndExport** | React dashboard charts + optional HTML export | SRS FR-2.2 charts and FR-2.3 export are **client-rendered** (Recharts) and **browser-triggered** (`window.open`); export uses a different endpoint and DB read path than the dashboard API. |

Not 3 phases: listing (`GET /api/executions`) is a thin precondition reused from Compare tab/sidebar and fits as notes inside Phase 1. Not Option A: combining server I/O, metric math, three chart types, and export exceeds ~20 meaningful arrows.

**SRS vs code (called out in diagrams):**

- FR-2.1 text says “load historical market data” — implementation loads **equity/trade series files** via `_load_exec_series` in `api/main.py`, not `DataHandler` market CSV. Marked `[SRS only]` in diagrams.
- FR-2.3 allows PDF or HTML — code ships **HTML only** via `export_report` / `_render_backtest_report_html`. `ReportGenerator.generate_html_report` exists but is **not** wired to the export endpoint.
- FR-2.2 static charts in export — export HTML has **metrics tables + last 20 trades**, not embedded chart images `[SRS only]`.

**Alternate entry (not Phase 1):** After `POST /api/backtest` (UC1), `App.jsx` sets `results` from the response and opens the dashboard **without** calling `GET /api/executions/{id}`. UC2 primary path for **saved** runs is Phase 1.

---

## 2. Entry points

| Path | Entry |
|------|--------|
| **Primary (saved execution)** | UI: `loadExecutionToDashboard` in `frontend/src/App.jsx` → API: `GET /api/executions/{execution_id}` → `get_execution_detail` → `_dashboard_response_from_saved` in `api/main.py` |
| **Selection / browse (precondition)** | `fetchHistoricalRuns` / `fetchSidebarRecents` → `GET /api/executions` → `get_executions` |
| **Optional export** | `exportReport` → `GET /api/export/{backtest_id}` → `export_report` |
| **Post-backtest shortcut** | `POST /api/backtest` response body → `setResults` + `setActiveTab('dashboard')` (skips Phase 1) |

---

## 3. Phase 1 — Load persisted results

### 3.1 Detailed

```mermaid
sequenceDiagram
    autonumber
    participant R as Researcher
    participant UI as App.jsx
    participant API as FastAPI_main
    participant Sess as SQLAlchemy_Session
    participant DB as SQLite_trl_database
    participant FS as data_results
    participant RG as ReportGenerator

    R->>UI: Select completed backtest
    UI->>API: GET /api/executions/id
    API->>Sess: Session(db_engine)
    API->>API: get_execution_detail
    API->>API: _dashboard_response_from_saved

    Sess->>DB: session.get Backtest
    Sess->>DB: query PerformanceMetrics

    alt Backtest or metrics missing
        API-->>UI: HTTP 404 Backtest not found
        UI-->>R: showApiError
    else Found
        API->>FS: _load_exec_series equity path
        API->>FS: _load_exec_series trade path
        Note right of FS: parquet or csv read

        API->>API: Build equity and trade records
        API->>RG: ReportGenerator init
        API->>RG: calculate_metrics
        Note right of RG: Sharpe MaxDD WinRate FR-2.1
        Note right of API: SRS only loads series not DataHandler

        API->>API: _downsample_equity_curve
        API->>API: _trim_trade_log_for_api
        opt run_config_json present
            API->>API: json.loads run_config
        end
        API->>API: _sanitize_for_json payload
        API-->>UI: JSONResponse 200
        UI->>UI: setResults and setActiveTab dashboard
        UI-->>R: Performance Dashboard
    end
```

### 3.2 Presentation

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

### 3.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Select saved run | `frontend/src/App.jsx` | `loadExecutionToDashboard(id)` |
| List recent runs (optional) | `frontend/src/App.jsx` | `fetchSidebarRecents` → `GET /api/executions` |
| HTTP entry | `api/main.py` | `GET /api/executions/{execution_id}` → `get_execution_detail` |
| Orchestration | `api/main.py` | `_dashboard_response_from_saved` |
| ORM read | `db/models.py` | `Backtest`, `PerformanceMetrics` |
| Load trade log & equity curve | `api/main.py` | `_load_exec_series(path)` |
| Calculate KPIs | `core/report_generator.py` | `ReportGenerator.calculate_metrics` |
| Limit payload size | `api/main.py` | `_downsample_equity_curve`, `_trim_trade_log_for_api` |
| JSON safety | `api/main.py` | `_sanitize_for_json` |
| Not found | `api/main.py` | `HTTPException(404)` |

---

## 4. Phase 2 — Render dashboard and export

### 4.1 Detailed

```mermaid
sequenceDiagram
    autonumber
    participant R as Researcher
    participant UI as App.jsx
    participant RC as Recharts
    participant API as FastAPI_main
    participant Sess as SQLAlchemy_Session
    participant DB as SQLite_trl_database

    Note right of UI: Phase 1 handoff results populated

    UI->>UI: Render dashboard tab
    UI->>UI: Render metrics-grid
    UI->>RC: LineChart equity_curve
    Note right of RC: FR-2.2 equity curve
    UI->>RC: BarChart monthly_returns
    UI->>RC: ComposedChart price and trade markers
    Note right of UI: markers from trade_log client-side
    UI-->>R: Present dashboard FR-2.0

    opt Export HTML Report FR-2.3
        R->>UI: exportReport
        UI->>API: GET /api/export/backtest_id
        API->>Sess: Session db_engine
        API->>API: export_report

        Sess->>DB: query Backtest
        alt Backtest not found
            API-->>R: HTTP 404 JSON
        else Metrics missing
            API-->>R: HTTP 404 Metrics not found
        else Success
            Sess->>DB: query Trade rows
            API->>API: _render_backtest_report_html
            Note right of API: HTML only SRS PDF or HTML
            API-->>R: HTMLResponse 200
        end
        Note right of API: on exception returns HTML 500 error page
    end
```

### 4.2 Presentation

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

### 4.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Show KPI cards | `frontend/src/App.jsx` | Dashboard JSX (`results.metrics`) |
| Equity curve chart | `frontend/src/App.jsx` | `LineChart` / `ResponsiveContainer` |
| Monthly returns chart | `frontend/src/App.jsx` | `BarChart` + `Cell` coloring |
| Price + trade markers | `frontend/src/App.jsx` | `ComposedChart` + `Scatter` |
| Export trigger | `frontend/src/App.jsx` | `exportReport` → `window.open` |
| Export HTTP | `api/main.py` | `GET /api/export/{backtest_id}` → `export_report` |
| HTML assembly | `api/main.py` | `_render_backtest_report_html`, `_display_ticker_for_export` |
| Trade rows in report | `db/models.py` | `Trade` ORM rows |
| Unused report helper | `core/report_generator.py` | `generate_html_report` (not used by API export) |

---

## 5. End-to-end flow (reference)

```mermaid
graph LR
    subgraph phase1 [Phase 1 Server]
        A[Select backtest] --> B[GET executions id]
        B --> C[DB and parquet csv]
        C --> D[ReportGenerator metrics]
        D --> E[JSON to UI]
    end
    subgraph phase2 [Phase 2 Client Export]
        E --> F[Recharts dashboard]
        F --> G{Export?}
        G -->|yes| H[GET api export]
        G -->|no| I[Done]
        H --> I
    end
```

---

## 6. Preconditions and postconditions (TRL_UC2.pdf)

| SRS | Implementation |
|-----|----------------|
| Pre: completed backtest exists | `Backtest` + `PerformanceMetrics` rows; series under `data/results/exec_{id}_*` |
| Post: dashboard with metrics + charts | Phase 1 JSON + Phase 2 Recharts |
| FR-2.3: PDF or HTML | HTML via `_render_backtest_report_html` only |
| §3.3: metrics + charts within 3s | Informative only; no dedicated UC2 SLA test (see `tests/test_perf_sla.py` for UC1/UC5) |
