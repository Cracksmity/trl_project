# UC4 — Execute Ingestion Pipeline — Low-Level Sequence Diagrams

**Use case:** UC4 — Execute Ingestion Pipeline  
**SRS:** [TRL_UC4.pdf](../TRL_UC4.pdf)  
**High-level reference:** Researcher initiates ingestion → extract raw market data → validate integrity → partition to warehouse → optional optimized cache → success notification.

---

## 1. Structure decision: **Option B — 3 phases**

| Phase | Business concern | Why separate |
|-------|------------------|--------------|
| **1. InitiateAndExtract** | FR-4.0 and FR-4.1: UI form, `POST /api/ingest`, upload temp file, strategy-based extract (`LOCAL_CSV` / `HTTP_URL`) | Distinct actors (browser vs extractors) and `alt` source selection before validation. |
| **2. ValidateIntegrity** | FR-4.2: `DataHandler` schema, timestamps, OHLCV, dedup; halt on critical failure | Matches high-level `alt` validation block; no persistence until clean. |
| **3. LoadPartitionsCacheRespond** | FR-4.3 partitions, FR-4.4 optional cache, API JSON and UI summary | Load uses atomic parquet writes; optional `use_cache` is a separate `opt` path. |

Not Option A: extract + validation branches + partition loop + cache + errors exceed ~20 arrows. Not Option C: validation failure and partition/cache concerns are clearer as dedicated phases.

**SRS vs code (called out in diagrams):**

- High-level **TRL Data Module** maps to `IngestionPipeline` in `core/ingestion.py` plus `run_ingestion` in `api/main.py`.
- **Data Warehouse** is `data/db/partitions/{TICKER}/{YEAR}.parquet`, not SQL tables.
- **In-Memory Cache (Redis)** is `[SRS only]`; code writes `data/db/cache/{TICKER}_latest.parquet` on disk.
- FR-4.1 **credentials** and **date ranges** are not ingestion form fields; only `ticker`, `source_type`, `source_uri`, and upload file.
- **Cloud bucket** source type is not implemented (only `LOCAL_CSV` and `HTTP_URL`).

---

## 2. Entry points

| Path | Entry |
|------|--------|
| **Primary (UI)** | `runIngestion` in `frontend/src/App.jsx` → `POST /api/ingest` |
| **API handler** | `run_ingestion` in `api/main.py` (`@app.post("/api/ingest")`) |
| **Orchestration** | `IngestionPipeline.run_pipeline` in `core/ingestion.py` |
| **Extract** | `IngestionPipeline.extract` → `LocalCSVExtractor.extract` / `HTTPExtractor.extract` |
| **Transform or validate** | `IngestionPipeline.validate_and_transform` → `DataHandler.load_dataframe` |
| **Load partitions** | `IngestionPipeline.generate_partitions` |
| **Optional cache** | `IngestionPipeline.generate_optimized_cache` |
| **Atomic writes** | `_write_parquet_atomic` in `core/ingestion.py` |
| **List caches (downstream)** | `GET /api/caches` → `list_cache_files` in `api/main.py` |
| **Script or test** | `run_test.py`, `test_api.py` calling `/api/ingest` |

---

## 3. Phase 1 — Initiate and extract

### 3.1 Detailed

```mermaid
sequenceDiagram
    autonumber
    participant R as Researcher
    participant UI as App_jsx
    participant API as FastAPI_main
    participant Pipe as IngestionPipeline
    participant CSV as LocalCSVExtractor
    participant HTTP as HTTPExtractor

    R->>UI: Open Data Ingestion tab
    R->>UI: Set source_type ticker use_cache options
    Note right of UI: FR-4.0 initiate job FR-4.4 use_cache flag
    R->>UI: Run Ingestion Pipeline
    UI->>UI: runIngestion validate ticker present
    UI->>UI: build FormData multipart
    UI->>API: POST /api/ingest

    API->>API: run_ingestion
    API->>Pipe: IngestionPipeline init
    Note right of Pipe: max_close_jump_pct fail_on_irregular_intervals

    alt LOCAL_CSV with uploaded file
        API->>API: save file to data/db/temp
        API->>API: _infer_ticker_from_filename if needed
        API->>Pipe: run_pipeline LOCAL_CSV temp_path
        Pipe->>Pipe: extract LOCAL_CSV
        Pipe->>CSV: extract source_uri
        CSV-->>Pipe: raw DataFrame
    else HTTP_URL
        API->>Pipe: run_pipeline HTTP_URL source_uri
        Pipe->>Pipe: extract HTTP_URL
        Pipe->>HTTP: extract source_uri
        loop Up to 3 retries FR-4.3
            HTTP->>HTTP: requests.get timeout 45
        end
        HTTP-->>Pipe: raw DataFrame
    end

    Pipe->>Pipe: initial_rows equals len raw_df
```

### 3.2 Presentation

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

### 3.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Initiate pipeline (FR-4.0) | `frontend/src/App.jsx` | `runIngestion`, ingestion tab |
| Load source config (FR-4.1) | `frontend/src/App.jsx` | `ingestSourceType`, `ingestUri`, `ingestFile`, `ingestTicker` |
| Optional cache flag (FR-4.4 trigger) | `frontend/src/App.jsx` | `ingestUseCache` → `use_cache` |
| Sanitizer threshold | `frontend/src/App.jsx` | `ingestMaxCloseJumpPct` → `max_close_jump_pct` |
| HTTP entry | `api/main.py` | `POST /api/ingest` → `run_ingestion` |
| Pipeline construct | `core/ingestion.py` | `IngestionPipeline.__init__` |
| Save upload | `api/main.py` | write `data/db/temp/{filename}` |
| Ticker inference | `api/main.py` | `_infer_ticker_from_filename` |
| Route extract | `core/ingestion.py` | `IngestionPipeline.extract` |
| Local file read | `core/ingestion.py` | `LocalCSVExtractor.extract` |
| HTTP download | `core/ingestion.py` | `HTTPExtractor.extract` (retries) |
| Orchestration start | `core/ingestion.py` | `run_pipeline` step 1 Extract |

---

## 4. Phase 2 — Validate integrity

### 4.1 Detailed

```mermaid
sequenceDiagram
    autonumber
    participant Pipe as IngestionPipeline
    participant DH as DataHandler
    participant API as FastAPI_main
    participant UI as App_jsx
    participant R as Researcher

    Pipe->>Pipe: validate_and_transform raw_df ticker
    Pipe->>DH: DataHandler init pipeline thresholds
    Pipe->>DH: load_dataframe source ingestion.csv

    DH->>DH: _normalize_market_schema
    DH->>DH: _validate_timestamps
    Note right of DH: monotonic spacing optional strict halt
    DH->>DH: _clean_data OHLCV and close jump filter

    alt Validation fails ValueError
        DH-->>Pipe: raise Data loading error
        Pipe-->>API: exception from run_pipeline
        API->>API: logger.exception
        API-->>UI: JSON status ERROR message
        UI-->>R: showApiError halt pipeline FR-4.2
    else Validation succeeds
        Pipe->>Pipe: drop_duplicates subset timestamp
        alt No rows after dedup
            Pipe-->>API: Integrity Error no rows left
            API-->>UI: JSON status ERROR
        else Clean frame ready
            Pipe->>Pipe: build sanitization report dict
            Pipe-->>Pipe: clean_df clean_rows
        end
    end
```

### 4.2 Presentation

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

### 4.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Transform step (FR-4.2) | `core/ingestion.py` | `validate_and_transform` |
| Schema normalization | `core/data_handler.py` | `_normalize_market_schema` |
| Timestamp integrity | `core/data_handler.py` | `_validate_timestamps`, `_parse_timestamp_series` |
| Strict bar spacing | `core/data_handler.py` | `fail_on_irregular_intervals` raises `ValueError` |
| OHLCV and outlier drop | `core/data_handler.py` | `_clean_data`, `_drop_implausible_close_jumps` |
| Duplicate timestamps | `core/ingestion.py` | `drop_duplicates(subset=["timestamp"])` |
| Empty after clean halt | `core/ingestion.py` | `ValueError("Integrity Error: No rows left...")` |
| Sanitization report | `core/ingestion.py` | `sanitization` dict in return payload |
| API error response | `api/main.py` | `JSONResponse` `status: ERROR`, `message` |
| UI error display | `frontend/src/App.jsx` | `showApiError` |

---

## 5. Phase 3 — Load partitions, cache, and respond

### 5.1 Detailed

```mermaid
sequenceDiagram
    autonumber
    participant Pipe as IngestionPipeline
    participant FS_P as data_db_partitions
    participant FS_C as data_db_cache
    participant API as FastAPI_main
    participant UI as App_jsx
    participant R as Researcher

    Pipe->>Pipe: generate_partitions clean_df
    loop Each ticker and year group FR-4.3
        Pipe->>FS_P: _write_parquet_atomic YEAR.parquet
        Note right of FS_P: data/db/partitions/TICKER/YEAR.parquet
    end

    opt use_cache true FR-4.4
        Pipe->>Pipe: generate_optimized_cache clean_df ticker
        Pipe->>FS_C: _write_parquet_atomic TICKER_latest.parquet
        Note right of FS_C: SRS only Redis is disk parquet cache
    end

    Pipe-->>API: dict status SUCCESS metrics sanitization
    API-->>UI: HTTP 200 JSON body
    UI->>UI: setIngestResult response.data
    UI-->>R: Pipeline Successful summary FR-4.0 post

    Note right of R: Backtest tab may use GET /api/caches
```

### 5.2 Presentation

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

### 5.3 Traceability

| Step (business) | Module / class | Method or endpoint |
|-----------------|----------------|-------------------|
| Generate partitions (FR-4.3) | `core/ingestion.py` | `generate_partitions` |
| Partition path layout | `core/ingestion.py` | `data/db/partitions/{ticker}/{year}.parquet` |
| Atomic parquet write | `core/ingestion.py` | `_write_parquet_atomic` |
| Optimized cache (FR-4.4) | `core/ingestion.py` | `generate_optimized_cache` |
| Cache file naming | `core/ingestion.py` | `{ticker}_latest.parquet` under `data/db/cache` |
| Pipeline completion | `core/ingestion.py` | `run_pipeline` return dict |
| Success response | `api/main.py` | `run_ingestion` returns `result` dict |
| UI success panel | `frontend/src/App.jsx` | `ingestResult` display block |
| Browse caches later | `api/main.py` | `GET /api/caches` → `list_cache_files` |

---

## 6. End-to-end flow (reference)

```mermaid
graph LR
    subgraph phase1 [Phase 1 Extract]
        A[Researcher form] --> B[POST api ingest]
        B --> C[LocalCSV or HTTP extract]
    end
    subgraph phase2 [Phase 2 Validate]
        C --> D[DataHandler transform]
        D --> E{Integrity OK?}
        E -->|no| F[ERROR JSON halt]
        E -->|yes| G[clean_df]
    end
    subgraph phase3 [Phase 3 Load]
        G --> H[partitions parquet]
        H --> I{use_cache?}
        I -->|yes| J[latest parquet cache]
        I -->|no| K[Done]
        J --> K
    end
```

---

## 7. SRS vs code

- **Redis or in-memory cache (FR-4.4):** SRS cites Redis; implementation writes **`{ticker}_latest.parquet`** under `data/db/cache` (memory-mapped style fast load, not Redis).
- **SQL data warehouse (§3.1):** SRS mentions SQL or time-series DB; code uses **filesystem parquet partitions** only.
- **Cloud bucket source:** high-level diagram and SRS scope mention cloud; code supports **`LOCAL_CSV`** and **`HTTP_URL`** extractors only.
- **API keys and credentials (FR-4.1):** SRS lists API keys; `HTTPExtractor` performs **unauthenticated GET** to `source_uri` (no credential form fields).
- **Date range inputs (FR-4.1):** SRS lists date ranges; **`run_pipeline` does not filter by date** (full file or URL payload is ingested).
- **Auto cache on high-frequency access:** SRS allows system-triggered cache; code only honors **`use_cache`** from the researcher checkbox.
- **Detailed pipeline execution log (§3.6):** `print` in extractors and `logger.exception` on API failure; **no structured per-run audit log** table or file.
- **Transactional rollback (§3.5):** **`_write_parquet_atomic`** avoids corrupt single files; failed mid-run jobs may leave **prior** partition or cache files from earlier successful writes unchanged.
- **High-level credentials tickers dates:** UI collects **ticker** and source; **credentials and dates** are `[SRS only]` at ingestion entry.
- **Strategy pattern for providers (§3.4):** `BaseExtractor` with `LocalCSVExtractor` and `HTTPExtractor` registered in `IngestionPipeline.extractors`.

---

## 8. Preconditions and postconditions (TRL_UC4.pdf)

| SRS | Implementation |
|-----|----------------|
| Pre: source credentials and storage paths configured | Implicit paths `data/db/partitions` and `data/db/cache`; HTTP has no credential UI |
| Pre: external source accessible | User supplies CSV upload or reachable URL; `HTTPExtractor` retries up to 3 times |
| Post: data stored partitioned and ready | Parquet under `data/db/partitions`; optional `{ticker}_latest.parquet` cache |
| FR-4.0: start ingestion for assets and time ranges | Start via UI or API; **time range not applied** in pipeline |
| FR-4.1: load and download raw dataset | `extract` + `pd.read_csv` or `requests.get` |
| FR-4.2: validate schema duplicates timestamps | `DataHandler` + `drop_duplicates`; halt on `ValueError` or empty frame |
| FR-4.3: generate partitions by ticker and year | `generate_partitions` groups `ticker` and `year` |
| FR-4.4: optional optimized cache | `use_cache` form flag → `generate_optimized_cache` |
| §3.3: retry on network issues | `HTTPExtractor` loop with backoff |
| §3.5: fault tolerance atomic writes | `_write_parquet_atomic` temp file plus `os.replace` |
| §3.6: detailed execution logs | Partial via Python logging and prints only |
