# Generador de estrategias con IA — Documentación técnica

Referencia del generador multi-proveedor de estrategias del **Trading Research Lab (TRL)**.

---

## Propósito

Generar **código Python verificado** de una clase que hereda de `Strategy`, compatible con el editor del **Strategy Lab**, el motor de backtest y el optimizador de hiperparámetros.

Flujo: usuario describe la idea → API enruta al proveedor elegido (**Google Gemini** u **OpenAI**) usando Structured Outputs → validación automática en 3 etapas (AST + seguridad + *smoke test* real con datos OHLCV sintéticos) con auto-reparación hasta 3 intentos → frontend carga el código y muestra resumen verificado.

---

## Modelos y proveedores soportados

| Model ID | Proveedor | Variable de API Key | Rol |
| :--- | :--- | :--- | :--- |
| **`gemini-4-hydrogen`** *(default)* | Google Gemini (endpoint OpenAI-compatible) | `GEMINI_API_KEY` (o `GOOGLE_API_KEY`) | Modelo por defecto, rápido y apto para la capa gratuita de Google AI Studio. |
| **`gpt-6.1-terra`** | OpenAI | `OPENAI_API_KEY` | Modelo rápido y capaz de la familia GPT-6. |
| **`gpt-6.2-sol`** | OpenAI | `OPENAI_API_KEY` | Modelo principal de OpenAI para lógica cuantitativa y código complejo. |

Variables opcionales en `.env` (ver `.env.example`):

- `AI_DEFAULT_MODEL`: sobreescribe el modelo por defecto (por defecto `gemini-4-hydrogen`, o `gpt-6.1-terra` si solo está definida `OPENAI_API_KEY`).
- `GEMINI_BASE_URL`: por defecto `https://generativelanguage.googleapis.com/v1beta/openai/`.
- `OPENAI_BASE_URL`: opcional para proxies compatibles con OpenAI.
- `AI_REQUEST_TIMEOUT_SECONDS`: timeout por llamada (por defecto `60`).

---

## Archivos clave

| Rol | Ruta |
| :--- | :--- |
| Servicio multi-proveedor y verificador 3 etapas | `core/ai_strategy_generator.py` |
| Ensamblado de prompts y esquema de request | `core/ai_strategy_prompt.py` |
| Endpoints HTTP (`GET /api/ai-models`, `POST /api/generate_ai_strategy`) | `api/main.py` |
| System prompt | `prompts/strategy_system.txt` (override: `TRL_AI_SYSTEM_PROMPT_PATH`) |
| User prompt (modo targeted) | `prompts/strategy_user.jinja2` |
| Plantillas / few-shot | `strategies/predefined_strategies.py` → `STRATEGY_TEMPLATE_CODE` |
| UI (modal + resumen verificado) | `frontend/src/App.jsx` |
| Tests | `tests/test_ai_strategy_prompt.py`, `tests/test_ai_strategy_generator.py` |

---

## Endpoints

### `GET /api/ai-models`

Devuelve el catálogo de modelos, el `default_model` efectivo y qué proveedores tienen clave configurada (`configured: true | false`) sin exponer secretos.

### `POST /api/generate_ai_strategy`

#### Request (`GenerateAiStrategyRequest`)

| Campo | Tipo | Notas |
| :--- | :--- | :--- |
| `model` | `str?` | `gemini-4-hydrogen`, `gpt-6.1-terra`, `gpt-6.2-sol` |
| `brief` | `str?` | Descripción en lenguaje natural |
| `strategy_family` | `str` | `auto`, `mean_reversion`, `trend`, `momentum`, `breakout` |
| `ticker` | `str?` | Normalizado a mayúsculas, máx. 20 chars |
| `timeframe` | `str?` | Patrón: `1m`, `5m`, `15m`, `1H`, `4H`, `1D`, etc. |
| `start_date` / `end_date` | `date?` | `end_date` ≥ `start_date` |
| `market_regime` | `str?` | Condiciones de mercado |
| `risk_notes` | `str?` | Restricciones de riesgo (expuesto en el modal) |
| `cache_file` | `str?` | Basename del parquet en `data/db/cache/` |
| `include_few_shot` | `bool` | Default `true` |

#### Response (éxito)

```json
{
  "success": true,
  "code": "...",
  "class_name": "AdaptiveCrossStrategy",
  "summary": "EMA trend follower using short_window and long_window.",
  "provider": "gemini",
  "model": "gemini-4-hydrogen",
  "prompt_mode": "targeted",
  "attempts": 1,
  "verified": true
}
```

Si falta la API key del proveedor elegido, responde HTTP `503` con `provider`, `model` y `expected_envs`.

---

## Pipeline de verificación y auto-reparación (hasta 3 intentos)

1. **Structured Outputs (`response_format: json_schema`):** pide `{ class_name, summary, code }` estricto. Si el proveedor o proxy rechaza `json_schema` (HTTP 400), cae automáticamente a completion normal y limpia bloques markdown.
2. **Etapa 1 — Contrato AST (`validate_ai_strategy_compat`):**
   - Sintaxis válida, clase heredando de `Strategy` con sufijo `Strategy`.
   - Métodos obligatorios: `__init__`, `generate_signals`, `set_parameters`.
   - `__init__` debe usar **exactamente una** de las 4 familias soportadas por el optimizador y **todos los parámetros deben tener valores por defecto**:
     - `(short_window, long_window)`
     - `(rsi_period)`
     - `(fast_ema, slow_ema)`
     - `(bb_window, bb_std)`
   - Rechaza `.iterrows()` / `.itertuples()` en `generate_signals`.
3. **Etapa 2 — Seguridad del sandbox (`_validate_strategy_code`):** misma lista blanca de imports (`pandas`, `numpy`, `math`, `statistics`, `typing`, `strategies`) y bloqueo de builtins/dunders que `/api/backtest`.
4. **Etapa 3 — *Smoke test* de ejecución (`smoke_test_strategy_code`):**
   - Ejecuta la clase en el sandbox con 260 velas OHLCV sintéticas (tendencia alcista, racha pura sin pérdidas para RSI `loss == 0`, rango lateral y tendencia bajista).
   - Comprueba tipo `DataFrame`, mismo número de filas, preservación de columnas OHLCV, ausencia de `NaN`/`Inf` y valores de `signal` exclusivamente en `{-1, 0, 1}`.
   - Llama a `set_parameters()` con parámetros alternos de la misma familia y vuelve a validar `generate_signals()`.

Cualquier error en las etapas 1–3 se devuelve al modelo como mensaje de reparación en el siguiente intento. Errores fatales (`RateLimitError`, `AuthenticationError`, `PermissionDeniedError`, `NotFoundError`, timeout/conexión) detienen el bucle inmediatamente con el nombre del proveedor.
