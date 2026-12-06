<p align="center">
  <img src="logo.png" alt="TRL Backtesting Lab" width="360">
</p>

# TRL Backtesting Lab

[![Live Demo](https://img.shields.io/badge/Live%20Demo-trl.cracksmity.dev-6366f1?style=flat)](https://trl.cracksmity.dev/)
[![CI](https://github.com/Cracksmity/trl_project/actions/workflows/ci.yml/badge.svg)](https://github.com/Cracksmity/trl_project/actions/workflows/ci.yml)
[![Deploy](https://github.com/Cracksmity/trl_project/actions/workflows/deploy.yml/badge.svg)](https://github.com/Cracksmity/trl_project/actions/workflows/deploy.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Plataforma de **backtesting**, **ingesta de datos**, **optimización de parámetros**, **analytics** y **comparación** de estrategias de trading. API en **FastAPI**, UI en **React + Vite**, persistencia en **SQLite (WAL)** y **Parquet**.

**Demo pública en vivo:** [https://trl.cracksmity.dev/](https://trl.cracksmity.dev/) *(precargada con 4 datasets de mercado — BTC, ETH, AAPL y SOL — y 4 backtests de muestra listos para explorar).*

> **Disclaimer:** Herramienta educativa y de investigación. No constituye asesoría financiera ni recomendación de inversión.

## Características

- Backtest simple y walk-forward con motor propio (`core/engine.py`)
- Optimización: Random Search, Grid Search y Algoritmo Genético para 4 familias de parámetros (`short_window`/`long_window`, `rsi_period`, `fast_ema`/`slow_ema`, `bb_window`/`bb_std`)
- Pipeline de ingesta (CSV local / Binance multi-archivo, URL HTTP) con particionado y caché Parquet
- Dashboard de analytics (Scatter riesgo/retorno, matriz de correlación, Monte Carlo, simulador de portafolio), historial de ejecuciones y exportación (HTML / CSV / Excel)
- **Strategy Lab con IA multi-proveedor**: generación opcional con **Google Gemini** (`gemini-4-hydrogen`, por defecto) y **OpenAI** (`gpt-6.1-terra`, `gpt-6.2-sol`), Structured Outputs y bucle de auto-reparación verificado en 3 etapas (AST + seguridad del sandbox + *smoke test* OHLCV)
- Despliegue listo con **Docker Compose**, modo demo público endurecido (`TRL_DEMO_MODE`) y CI/CD en GitHub Actions

## Inicio rápido con Docker

```bash
cp .env.example .env
# Opcional: agrega GEMINI_API_KEY y/o OPENAI_API_KEY en .env
docker compose up -d --build
```

Abre `http://127.0.0.1:8080`. Para desplegar en VPS con Nginx y CI/CD, ver [`docs/DEPLOY_VPS.md`](docs/DEPLOY_VPS.md).

## Inicio rápido local (sin claves de IA)

La mayoría de funciones **no requieren** claves de IA. Solo `/api/generate_ai_strategy` las necesita.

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

Tras clonar, usa un CSV de muestra en el UI (carga de archivo) o activa `TRL_AUTO_SEED=true` al arrancar para precargar los 4 caches y backtests de muestra:

- `data/test_datasets/bull_market_btc.csv`
- `data/test_datasets/bear_market_eth.csv`
- `data/test_datasets/sideways_market_aapl.csv`
- `data/test_datasets/volatile_crypto_sol.csv`

Las carpetas `data/db/partitions/`, `data/db/cache/` y `data/results/` se crean en runtime; no se versionan datos locales ni la base SQLite.

## Strategy Lab (IA multi-proveedor, opcional)

```bash
cp .env.example .env
# Define GEMINI_API_KEY (default: gemini-4-hydrogen) y/o OPENAI_API_KEY (gpt-6.1-terra, gpt-6.2-sol)
```

El backend carga `.env` automáticamente al iniciar (sin sobrescribir variables ya definidas en el entorno). Ver [`docs/AI_STRATEGY_GENERATOR.md`](docs/AI_STRATEGY_GENERATOR.md) para el detalle del verificador en 3 etapas.

## Pruebas

```bash
pytest -m "not slow"
```

Pruebas lentas (SLA informativas): `pytest -m slow --durations=5`

## Arquitectura y documentación

- Generador IA multi-proveedor: [`docs/AI_STRATEGY_GENERATOR.md`](docs/AI_STRATEGY_GENERATOR.md)
- Despliegue en VPS y CI/CD: [`docs/DEPLOY_VPS.md`](docs/DEPLOY_VPS.md)
- Diagramas por caso de uso: [`docs/sequences-presentation.md`](docs/sequences-presentation.md)
- Detalle UC1–UC5: `docs/uc*-sequences.md`

Los PDFs SRS (`TRL_UC*.pdf`) **no están incluidos** en este repositorio público; la documentación Markdown es la referencia abierta. Ver [`docs/PUBLIC_RELEASE.md`](docs/PUBLIC_RELEASE.md) para publicar en GitHub.

## Endpoints principales

| Método | Ruta |
|--------|------|
| GET | `/api/status` |
| GET | `/api/strategy-templates` |
| GET | `/api/ai-models` |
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
├─ core/          # Motor, ingesta, optimización, IA, modo demo, reportes
├─ strategies/    # Base y plantillas de estrategias
├─ db/            # Modelos SQLAlchemy (SQLite WAL)
├─ frontend/      # React + Vite
├─ deploy/        # Dockerfiles, Nginx, compose VPS y script de deploy
├─ tests/
├─ docs/
└─ data/test_datasets/   # CSV de demo (versionados)
```

## Requisitos

- Python 3.10+ (CI y Docker usan 3.11)
- Node.js 18+ y npm (CI y Docker usan 22)

## Licencia

[MIT](LICENSE) — Copyright (c) 2026 Gu3r0

## Seguridad

Ver [SECURITY.md](SECURITY.md). No subas `.env` ni claves al repositorio.
