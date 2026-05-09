# TRL Project

Plataforma de backtesting e ingesta de datos para estrategias de trading, con API en FastAPI y frontend en React + Vite.

## Arquitectura general

- Backend/API: `api/`
- Motor de backtesting y optimización: `core/`
- Estrategias: `strategies/`
- Persistencia (SQLAlchemy + SQLite): `db/`
- Frontend: `frontend/`
- Pruebas: `tests/`
- Datos y resultados: `data/`, `CSV/`

## Requisitos

- Python 3.10+ (recomendado)
- Node.js 18+ y npm

## Instalación

### 1) Backend

```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2) Frontend

```bash
cd frontend
npm install
```

## Ejecución en local

### Backend (FastAPI)

Desde la raíz del proyecto:

```bash
uvicorn api.main:app --reload --host 127.0.0.1 --port 8000
```

Notas:
- El frontend en desarrollo consume la API vía proxy `/api` hacia `http://127.0.0.1:8000` (ver `frontend/vite.config.js`).
- Para generación de estrategia con IA (`/api/generate_ai_strategy`), define `OPENAI_API_KEY` antes de iniciar la API.

Ejemplo en PowerShell:

```powershell
$env:OPENAI_API_KEY="sk-..."
uvicorn api.main:app --reload --host 127.0.0.1 --port 8000
```

### Frontend (Vite)

En una terminal aparte:

```bash
cd frontend
npm run dev
```

## Scripts útiles

En `frontend/package.json`:

- `npm run dev`: servidor de desarrollo Vite
- `npm run build`: build de producción del frontend
- `npm run preview`: previsualizar build
- `npm run lint`: lint con ESLint

## Pruebas

Desde la raíz:

```bash
pytest
```

Pruebas lentas (SLA informativas):

```bash
pytest -m slow --durations=5
```

Excluir pruebas lentas:

```bash
pytest -m "not slow"
```

`pytest.ini` define el marcador `slow`.

## Endpoints principales de la API

- `GET /api/status`
- `GET /api/strategy-templates`
- `POST /api/generate_ai_strategy`
- `POST /api/backtest`
- `GET /api/analytics`
- `POST /api/ingest`
- `GET /api/executions`
- `GET /api/executions/{execution_id}`
- `POST /api/compare`
- `GET /api/export/{backtest_id}`
- `POST /api/export-comparison`
- `POST /api/export-comparison-xlsx`

## Estructura del repositorio

```text
trl_project/
├─ api/
├─ core/
├─ strategies/
├─ db/
├─ frontend/
├─ tests/
├─ data/
├─ CSV/
└─ scripts/
```

## Dependencias opcionales y notas

- `pyarrow`: mejora persistencia/exportes en formato Parquet. Sin esta dependencia, el sistema hace fallback a CSV.
- `openpyxl`: necesaria para exportación Excel (`/api/export-comparison-xlsx`).

Estas dependencias ya están listadas en `requirements.txt`.
