# Generador de estrategias con IA — Documentación técnica

Brief para agentes/desarrolladores que quieran entender o mejorar el generador de estrategias del **Trading Research Lab (TRL)**.

---

## Propósito

Generar **código Python** de una clase que hereda de `Strategy`, compatible con el editor del **Strategy Lab** y con el backtest/optimizador.

Flujo: usuario describe la idea → API llama a OpenAI → valida el código → frontend lo carga en el editor.

---

## Arquitectura (flujo end-to-end)

```mermaid
sequenceDiagram
  participant UI as App.jsx (modal)
  participant API as POST /api/generate_ai_strategy
  participant Prompt as core/ai_strategy_prompt.py
  participant OAI as OpenAI Chat Completions
  participant Val as _validate_ai_strategy_compat
  participant BT as POST /api/backtest

  UI->>API: JSON (brief, family, context...)
  API->>Prompt: build_chat_messages(req)
  Prompt-->>API: system + user messages
  API->>OAI: chat.completions.create (hasta 3 intentos)
  OAI-->>API: raw Python (a veces con fences)
  API->>Val: AST parse + contract check
  alt AST ok
    Val-->>API: class_name
  else AST fail
    API->>OAI: repair user + assistant messages
  end
  API-->>UI: { success, code, class_name, prompt_mode, attempts? }
  UI->>UI: setStrategyCode(code)
  UI->>BT: strategy_code en FormData (mismo pipeline que código manual)
```

---

## Archivos clave

| Rol | Ruta |
|-----|------|
| Endpoint HTTP | `api/main.py` — `generate_ai_strategy`, `_generate_ai_strategy_with_repair`, `_strip_markdown_code_fences`, `_validate_ai_strategy_compat` |
| Ensamblado de prompts | `core/ai_strategy_prompt.py` |
| System prompt | `prompts/strategy_system.txt` (override: env `TRL_AI_SYSTEM_PROMPT_PATH`) |
| User prompt (targeted) | `prompts/strategy_user.jinja2` |
| Contrato ABC | `strategies/base.py` |
| Few-shot / plantillas | `strategies/predefined_strategies.py` → `STRATEGY_TEMPLATE_CODE` |
| UI | `frontend/src/App.jsx` — modal, `buildAiStrategyPayload`, `submitAiStrategyGeneration` |
| Tests de prompts | `tests/test_ai_strategy_prompt.py` |

---

## API: `POST /api/generate_ai_strategy`

### Configuración

- Requiere `OPENAI_API_KEY` en el servidor; si falta → HTTP `503`.
- Modelo por defecto: `gpt-5.5` (override: campo `model` en el body o variable `OPENAI_MODEL`).
- No commitear claves en el código.

### Request (`GenerateAiStrategyRequest`)

Definido en `core/ai_strategy_prompt.py`:

| Campo | Tipo | Notas |
|-------|------|--------|
| `brief` | `str?` | Descripción en lenguaje natural |
| `user_prompt` | `str?` | Alias deprecado de `brief` |
| `strategy_family` | `str` | `auto`, `mean_reversion`, `trend`, `momentum`, `breakout` |
| `ticker` | `str?` | Normalizado a mayúsculas, máx. 20 chars |
| `timeframe` | `str?` | Patrón: `1m`, `5m`, `15m`, `1H`, `4H`, `1D`, etc. |
| `start_date` / `end_date` | `date?` | `end_date` ≥ `start_date` |
| `market_regime` | `str?` | Condiciones de mercado (texto libre) |
| `risk_notes` | `str?` | Notas de riesgo (no expuesto en UI actual) |
| `cache_file` | `str?` | Basename del parquet en `data/db/cache/` |
| `include_few_shot` | `bool` | Default `true` |
| `model` | `str?` | Solo: `gpt-5.5`, `o3`, `gpt-4o-mini` |

### Response

Éxito:

```json
{
  "success": true,
  "code": "...",
  "class_name": "MiEstrategiaStrategy",
  "prompt_mode": "targeted"
}
```

Error (validación o OpenAI):

```json
{
  "success": false,
  "error": "...",
  "code": "..."
}
```

El campo `code` se incluye en errores tras agotar reintentos (último código generado). El campo `attempts` indica cuántas llamadas a OpenAI se hicieron (éxito o fallo).

### Bucle de auto-reparación (backend)

Constante: `MAX_AI_STRATEGY_RETRIES = 3` en `api/main.py`.

1. Primera llamada con `build_chat_messages(req)` (system + user).
2. Por cada respuesta: quitar fences → validar AST.
3. Si AST falla y quedan intentos: añadir mensaje `assistant` con el código fallido y mensaje `user` con el error AST (`_ast_repair_user_message`).
4. Si AST pasa: devolver éxito con `attempts`.
5. Tras 3 fallos: error agregado con el último mensaje AST; incluir `code` si existe.
6. `RateLimitError`: fallo inmediato (sin más intentos). `APITimeoutError` / `APIConnectionError`: fallo inmediato con mensaje de conexión.

**Latencia/coste:** hasta 3 completions por clic. El frontend usa timeout de 120s; modelos lentos (`o3`, `gpt-5.5`) pueden necesitar más margen.

### Post-proceso en servidor

1. Quitar fences markdown (`_strip_markdown_code_fences`).
2. Validar con AST (`_validate_ai_strategy_compat`) — **no ejecuta** el código.
3. Reparar en el mismo request si la validación falla (ver bucle arriba).

---

## Sistema de prompts

### Modos (`resolve_mode`)

| Modo | Condición | User message |
|------|-----------|--------------|
| `generic` | Sin `brief` ni contexto estructurado | Texto fijo: *"Generate a novel systematic trading strategy suitable for OHLCV crypto/equity bars."* |
| `targeted` | Hay `brief` **o** ticker/timeframe/fechas/cache/family ≠ `auto` | Render de `prompts/strategy_user.jinja2` |

Si no hay `brief` pero sí contexto estructurado, se **sintetiza** un brief corto (`synthesize_brief`).

### Few-shot dinámico (`select_few_shot_snippet`)

| `strategy_family` | Plantilla de referencia |
|-------------------|-------------------------|
| `mean_reversion` | `MeanReversionStrategy` |
| `trend` | `EMACrossoverStrategy` |
| `momentum` | `MomentumV2Strategy` |
| `breakout` | `EMACrossoverStrategy` |
| `auto` | Infiere family por keywords en el brief; si no hay match → sin few-shot |

- Fuente: `STRATEGY_TEMPLATE_CODE` en `strategies/predefined_strategies.py`.
- Truncado a 1500 caracteres.
- Se inserta en el user prompt como sección *"Style reference (match structure, do not copy logic verbatim)"*.

### Stats de dataset

Si `cache_file` está definido:

- Lee `data/db/cache/<basename>` vía `core/dataset_preview.build_dataset_preview_payload`.
- Inyecta en el prompt: `row_count`, `min_date`, `max_date`, opcionalmente `median_bar_seconds`.

### System prompt

Archivo: `prompts/strategy_system.txt` (inglés, tono imperativo). Secciones principales:

- `OUTPUT FORMAT (NON-NEGOTIABLE)` — solo código Python plano, sin markdown.
- `CLASS STRUCTURE` — una clase `*Strategy` heredando de `Strategy`.
- `__init__ PARAMETER WHITELIST` — Option A (`short_window`, `long_window`) u Option B (`rsi_period`).
- `generate_signals` — OHLCV preservado, columna `signal`, vectorización obligatoria (sin `iterrows` / bucles por fila).
- `IMPORTS AND RUNTIME` — sandbox con `Strategy`, `pd`, `np`.
- `SELF-CHECK BEFORE REPLY` — lista de comprobación antes de responder.

Override opcional: variable de entorno `TRL_AI_SYSTEM_PROMPT_PATH`.

---

## Contrato que la IA debe cumplir

Definido en `prompts/strategy_system.txt` y reforzado por `_validate_ai_strategy_compat` en `api/main.py`.

1. Clase que hereda de `Strategy`.
2. Métodos obligatorios: `__init__`, `generate_signals(self, data)`, `set_parameters(self, params)`.
3. `data`: `pandas.DataFrame` con columnas `open`, `high`, `low`, `close`, `volume`.
4. Salida: mismo DataFrame con columna `signal` (`1` = long, `-1` = short, `0` = neutral).
5. Lógica vectorizada con pandas.
6. NaNs: usar `.ffill().fillna(0)` donde aplique.
7. **Parámetros de `__init__` (whitelist para optimizador):**
   - **(a)** `short_window: int` + `long_window: int`, o
   - **(b)** `rsi_period: int`
   - Cualquier otro umbral → hardcoded dentro de `generate_signals`.
8. `set_parameters` solo actualiza los mismos atributos que `__init__`.
9. Nombre de clase: PascalCase terminando en `Strategy`.
10. Sin bloques markdown en la salida.
11. Sandbox de backtest inyecta `Strategy`, `pd`, `np`; sin imports bloqueados (`os`, `sys`, `socket`, etc.).

### Validación AST (`_validate_ai_strategy_compat`)

Comprueba:

- Sintaxis Python válida.
- Existe clase con base `Strategy`.
- Nombre de clase termina en `Strategy`.
- Métodos `__init__`, `generate_signals`, `set_parameters` presentes.
- Parámetros de `__init__` ⊆ `{short_window, long_window, rsi_period}`.
- Firma (a) o (b) según reglas anteriores.

**No comprueba:** ejecución de `generate_signals`, tipos de retorno, lógica de trading, `iterrows` / bucles (solo el system prompt).

### Tensión con plantillas built-in

Las estrategias predefinidas en `predefined_strategies.py` usan nombres como `fast_ema`, `bb_window`, `bb_std`. La IA está **forzada** a `short_window` / `long_window` / `rsi_period`. El few-shot es referencia de **estructura**, no de nombres de parámetros.

---

## Frontend (`frontend/src/App.jsx`)

### Estado relevante

- `aiGenerateModalOpen`, `aiStrategyBrief`, `aiStrategyFamily`, `aiStrategyTimeframe`, `aiStrategyTicker`, `aiStrategyRegime`
- `aiOpenAiModel` (default `gpt-5.5`)
- `aiUseBacktestContext` — checkbox para reutilizar cache/fechas del tab Backtest
- `isAiGeneratingStrategy`, `aiGeneratedStrategyName`

### Flujo UI

1. Botón **"Generate AI Strategy"** en Strategy Lab.
2. Modal: modelo, brief, family, timeframe, ticker, régimen, checkbox de contexto de backtest.
3. `buildAiStrategyPayload()` → `POST /api/generate_ai_strategy` (timeout 120s).
4. Éxito: `setStrategyCode(cleaned)`, `setAiGeneratedStrategyName(class_name)`.
5. Persistencia manual vía **Save strategy** → `localStorage` (`trl_lab_custom_strategies_v1`).

### Payload que envía el frontend

Incluye: `model`, `brief`, `strategy_family`, `timeframe`, `market_regime`, `ticker`, y si `aiUseBacktestContext`: `cache_file`, `start_date`, `end_date`, ticker inferido de `TICKER_latest.parquet`.

**No envía hoy:** `risk_notes`, `include_few_shot` (usa defaults del backend).

### Modelos en UI

- `gpt-5.5` (Most Capable)
- `o3` (Reasoning & Complex Logic)
- `gpt-4o-mini` (Fast & Efficient)

---

## Integración con backtest y optimización

Tras generar, el código usa el mismo pipeline que estrategias escritas a mano:

1. `POST /api/backtest` con `strategy_code` en `FormData`.
2. `_validate_strategy_code` — imports y funciones bloqueadas.
3. `exec(strategy_code, {'Strategy', 'pd', 'np'}, exec_locals)`.
4. Primera clase encontrada que hereda de `Strategy`.

### Espacio de búsqueda del optimizador

En `api/main.py` (modo OPTIMIZE):

- Si la instancia tiene `rsi_period` → `{'rsi_period': range(5, 31)}`.
- Si no → `short_window` y `long_window` con rangos del formulario (`opt_short_*`, `opt_long_*`).

La validación AI no garantiza que la estrategia sea rentable ni que `generate_signals` devuelva un DataFrame con el mismo número de filas (eso falla en runtime del engine).

---

## Seguridad

| Fase | Validación |
|------|------------|
| Generación AI | Solo AST (`_validate_ai_strategy_compat`) |
| Backtest | `_validate_strategy_code` + `exec` en sandbox limitado |

Imports bloqueados (ej.): `os`, `sys`, `subprocess`, `socket`, `pathlib`, …

Funciones bloqueadas (ej.): `open`, `exec`, `eval`, `compile`, `__import__`, …

---

## Tests existentes

`tests/test_ai_strategy_prompt.py`:

- Modos `generic` / `targeted`
- Síntesis de brief
- Few-shot por family y keywords
- Validación Pydantic (timeframe, fechas, modelo)

**Además:** `tests/test_validate_ai_strategy_compat.py` — firmas válidas/inválidas y sufijo `Strategy`.

**Además:** `tests/test_generate_ai_strategy_repair.py` — bucle de reparación con cliente OpenAI mockeado (éxito en 1/2 intentos, agotar 3 intentos, rate limit, contenido vacío).

**No hay:** tests de integración con OpenAI real en el endpoint.

---

## Limitaciones actuales

1. **Contrato de parámetros rígido** vs plantillas reales del lab (desalineación few-shot ↔ optimizador).
2. **Validación superficial** — no ejecuta `generate_signals` (el bucle solo corrige errores AST).
3. **Optimizador** solo tunea `short_window`/`long_window` o `rsi_period`.
4. **Modelos** en whitelist fija; default `gpt-5.5` puede no existir en todas las cuentas OpenAI.
5. **Sin streaming** ni feedback parcial en UI durante los reintentos.
6. **Frontend incompleto** respecto al schema (`risk_notes`, toggle `include_few_shot`); no muestra `attempts`.
7. **Few-shot de breakout** apunta a `EMACrossoverStrategy`, no a lógica breakout dedicada.
8. **Sin persistencia automática** tras generar.
9. **Rate limit** de OpenAI detiene el bucle sin reintentos backoff.

---

## Ideas de mejora (para el siguiente agente)

- Alinear plantillas few-shot con el contrato (`short_window`/`long_window` en snippets).
- Validación runtime ligera: instanciar clase + `generate_signals` en slice sintético OHLCV.
- Exponer en UI: `risk_notes`, desactivar few-shot, mostrar `prompt_mode`.
- Detección automática del search space desde firma de `__init__` / `set_parameters`.
- Timeout frontend 180s o indicador de progreso si `attempts` > 1.

---

## Referencia de código

Endpoint principal (`api/main.py`):

```python
@app.post("/api/generate_ai_strategy")
def generate_ai_strategy(req: GenerateAiStrategyRequest):
    messages = build_chat_messages(req)
    outcome = _generate_ai_strategy_with_repair(client, model, messages)
    # outcome: success + code + class_name + attempts, or error (+ code if last attempt had output)
```

Ensamblado de mensajes (`core/ai_strategy_prompt.py`):

```python
def build_chat_messages(req: GenerateAiStrategyRequest) -> List[Dict[str, str]]:
    system = load_system_prompt()
    mode = resolve_mode(req)
    if mode == "generic":
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": DEFAULT_GENERIC_USER_PROMPT},
        ]
    # targeted: Jinja2 strategy_user.jinja2 + optional dataset_stats + few_shot
```

Contrato ABC (`strategies/base.py`):

```python
class Strategy(ABC):
    @abstractmethod
    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame: ...
    @abstractmethod
    def set_parameters(self, params: dict): ...
```

---

*Última revisión: alineada con el estado del repo en la rama de trabajo actual (generador targeted/generic, validación AST, modal en App.jsx).*
