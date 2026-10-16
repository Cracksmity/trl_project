<p align="center">
  <img src="logo.png" alt="TRL Backtesting Lab" width="360">
</p>

# TRL Backtesting Lab

[![CI](https://github.com/Cracksmity/trl_project/actions/workflows/ci.yml/badge.svg)](https://github.com/Cracksmity/trl_project/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Plataforma de **backtesting**, **ingesta de datos**, **optimización de parámetros**, **analytics** y **comparación** de estrategias de trading. API en **FastAPI**, UI en **React + Vite**, persistencia en **SQLite** y **Parquet**.

> **Disclaimer:** Herramienta educativa y de investigación. No constituye asesoría financiera ni recomendación de inversión.

## Características

- Backtest simple y walk-forward con motor propio (`core/engine.py`)
- Optimización: Random Search, Grid Search, Algoritmo Genético
- Pipeline de ingesta (CSV local, URL HTTP) con particionado Parquet
- Dashboard de analytics, historial de ejecuciones y exportación (CSV / Excel)
- Strategy Lab con plantillas y generación opcional vía OpenAI

### Hyper-optimization (alcance)

El optimizador del backend solo baraja **`short_window` / `long_window`** o **`rsi_period`** (ver `api/main.py`, rama OPTIMIZE). Las plantillas con otros parámetros (`bb_window`, `fast_ema`, etc.) deben ejecutarse en **Simple Backtest**.

La UI de Backtest Hub **no permite seleccionar** Hyper-optimization si el código en Strategy Lab no cumple el contrato (`__init__` + `set_parameters` para medias o RSI). Para demo: estrategia por defecto (CustomStrategy, medias) o plantilla **MomentumV2** (RSI).

Roadmap (espacios de búsqueda por tipo de estrategia): ver [`docs/prompt-approach-b-hyper-optimization.md`](docs/prompt-approach-b-hyper-optimization.md) — prompt en inglés para un agente de implementación futura.

## Inicio rápido (sin OpenAI)

La mayoría de funciones **no requieren** clave de OpenAI. Solo `/api/generate_ai_strategy` la necesita.

### 1) Backend

```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn api.main:app --reload --host 127.0.0.1 --port 8000
```

### 2) Frontend

```bash
cd frontend
npm install
npm run dev
```

Abre la URL que indique Vite (por defecto `http://localhost:5173`). El proxy de desarrollo envía `/api` a `http://127.0.0.1:8000`.

### 3) Datos de ejemplo

Tras clonar, usa un CSV de muestra en el UI (carga de archivo) o en ingesta:

- `data/test_datasets/bull_market_btc.csv`
- `data/test_datasets/bear_market_eth.csv`
- `data/test_datasets/sideways_market_aapl.csv`
- `data/test_datasets/volatile_crypto_sol.csv`

Las carpetas `data/db/partitions/`, `data/db/cache/` y `data/results/` se crean en runtime; no se versionan datos locales ni la base SQLite.

## Strategy Lab (OpenAI, opcional)

```bash
cp .env.example .env
# Edita .env y define OPENAI_API_KEY
```

PowerShell:

```powershell
$env:OPENAI_API_KEY = "your-key-here"
uvicorn api.main:app --reload --host 127.0.0.1 --port 8000
```

## Pruebas

```bash
pytest -m "not slow"
```

Pruebas lentas (SLA informativas): `pytest -m slow --durations=5`

## Arquitectura

- Diagramas por caso de uso: [`docs/sequences-presentation.md`](docs/sequences-presentation.md)
- Detalle UC1–UC5: `docs/uc*-sequences.md`

Los PDFs SRS (`TRL_UC*.pdf`) **no están incluidos** en este repositorio público; la documentación Markdown es la referencia abierta. Ver [`docs/PUBLIC_RELEASE.md`](docs/PUBLIC_RELEASE.md) para publicar en GitHub.

## Endpoints principales

| Método | Ruta |
|--------|------|
| GET | `/api/status` |
| GET | `/api/strategy-templates` |
| POST | `/api/generate_ai_strategy` |
| POST | `/api/backtest` |
| GET | `/api/analytics` |
| POST | `/api/ingest` |
| GET | `/api/executions` |
| GET | `/api/executions/{execution_id}` |
| POST | `/api/compare` |
| GET | `/api/export/{backtest_id}` |
| POST | `/api/export-comparison` |
| POST | `/api/export-comparison-xlsx` |

## Estructura del repositorio

```text
trl_project/
├─ api/           # FastAPI
├─ core/          # Motor, ingesta, optimización, reportes
├─ strategies/    # Base de estrategias
├─ db/            # Modelos SQLAlchemy
├─ frontend/      # React + Vite
├─ tests/
├─ docs/
└─ data/test_datasets/   # CSV de demo (versionados)
```

## Requisitos

- Python 3.10+ (CI usa 3.11)
- Node.js 18+ y npm

## Portfolio / CV (bullets sugeridos)

- Full-stack: FastAPI + React + SQLite/Parquet para plataforma de backtesting
- Motor: simulación, walk-forward, optimización (Grid / Random / GA)
- Calidad: suite `pytest`, diagramas de secuencia alineados a casos de uso

## Licencia

[MIT](LICENSE) — Copyright (c) 2026 Gu3r0

## Seguridad

Ver [SECURITY.md](SECURITY.md). No subas `.env` ni claves al repositorio.
