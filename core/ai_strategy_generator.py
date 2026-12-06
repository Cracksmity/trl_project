"""
Multi-provider AI strategy generation service for Trading Research Lab (TRL).

Supports:
- Google Gemini via OpenAI-compatible endpoint (default: gemini-4-hydrogen)
- OpenAI API (gpt-6.1-terra, gpt-6.2-sol)

Pipeline per attempt (up to MAX_AI_STRATEGY_RETRIES):
1. Structured Outputs (JSON Schema) completion with graceful fallback to raw Python.
2. Stage 1: AST contract check (Strategy subclass, required methods, optimizer-compatible
   __init__ family with default values, no row-by-row iterrows/itertuples).
3. Stage 2: Sandbox security validation (allowed imports, blocked builtins/dunders).
4. Stage 3: Runtime smoke test on synthetic OHLCV bars (uptrend, pure zero-loss uptrend,
   ranging, downtrend) verifying output shape, OHLCV preservation, NaN-free integer
   signals in {-1, 0, 1}, and set_parameters() re-execution.
"""

from __future__ import annotations

import ast
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    NotFoundError,
    OpenAI,
    PermissionDeniedError,
    RateLimitError,
)

from strategies.base import Strategy

logger = logging.getLogger("trl")

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_AI_MODEL = "gemini-4-hydrogen"
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
MAX_AI_STRATEGY_RETRIES = 3

AI_MODEL_CATALOG: Tuple[Dict[str, Any], ...] = (
    {
        "id": "gemini-4-hydrogen",
        "provider": "gemini",
        "provider_label": "Google Gemini",
        "label": "Gemini 4 Hydrogen (Default · Fast & Free-Tier)",
        "tier": "default",
        "api_key_envs": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        "base_url_env": "GEMINI_BASE_URL",
        "default_base_url": DEFAULT_GEMINI_BASE_URL,
        "supports_structured_outputs": True,
    },
    {
        "id": "gpt-6.1-terra",
        "provider": "openai",
        "provider_label": "OpenAI",
        "label": "GPT-6.1 Terra (OpenAI · Fast & Capable)",
        "tier": "standard",
        "api_key_envs": ("OPENAI_API_KEY",),
        "base_url_env": "OPENAI_BASE_URL",
        "default_base_url": None,
        "supports_structured_outputs": True,
    },
    {
        "id": "gpt-6.2-sol",
        "provider": "openai",
        "provider_label": "OpenAI",
        "label": "GPT-6.2 Sol (OpenAI · Flagship Coding)",
        "tier": "flagship",
        "api_key_envs": ("OPENAI_API_KEY",),
        "base_url_env": "OPENAI_BASE_URL",
        "default_base_url": None,
        "supports_structured_outputs": True,
    },
)

AI_MODEL_BY_ID: Dict[str, Dict[str, Any]] = {m["id"]: m for m in AI_MODEL_CATALOG}
AI_MODEL_VALUES: Tuple[str, ...] = tuple(m["id"] for m in AI_MODEL_CATALOG)

# Optimizer-compatible parameter families (must stay aligned with api/main.py OPTIMIZE
# branch and frontend/src/App.jsx getStrategyOptimizationKind).
ALLOWED_AI_PARAM_FAMILIES: Tuple[Tuple[str, ...], ...] = (
    ("short_window", "long_window"),
    ("rsi_period",),
    ("fast_ema", "slow_ema"),
    ("bb_window", "bb_std"),
)
ALLOWED_AI_INIT_PARAMS = frozenset(p for fam in ALLOWED_AI_PARAM_FAMILIES for p in fam)

_SMOKE_TEST_ALT_PARAMS: Dict[frozenset, Dict[str, Any]] = {
    frozenset(("short_window", "long_window")): {"short_window": 8, "long_window": 21},
    frozenset(("rsi_period",)): {"rsi_period": 10},
    frozenset(("fast_ema", "slow_ema")): {"fast_ema": 9, "slow_ema": 24},
    frozenset(("bb_window", "bb_std")): {"bb_window": 15, "bb_std": 2.5},
}

AI_STRATEGY_RESPONSE_SCHEMA: Dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {
        "name": "trl_trading_strategy",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "class_name": {
                    "type": "string",
                    "description": "PascalCase Python class name ending with 'Strategy'.",
                },
                "summary": {
                    "type": "string",
                    "description": "Concise 1-2 sentence summary of the strategy logic and parameters.",
                },
                "code": {
                    "type": "string",
                    "description": "Complete raw Python source code for the Strategy subclass, with no markdown fences.",
                },
            },
            "required": ["class_name", "summary", "code"],
            "additionalProperties": False,
        },
    },
}


class ProviderNotConfiguredError(RuntimeError):
    """Raised when the API key required for the selected model's provider is missing."""

    def __init__(
        self,
        model_id: str,
        provider: str,
        provider_label: str,
        expected_envs: Tuple[str, ...],
    ) -> None:
        self.model_id = model_id
        self.provider = provider
        self.provider_label = provider_label
        self.expected_envs = expected_envs
        env_hint = " or ".join(expected_envs)
        super().__init__(
            f"{provider_label} is not configured on the server for model '{model_id}'. "
            f"Set {env_hint} in your environment (or .env) and restart the API."
        )


def _load_local_dotenv_once() -> None:
    """Populate unset env vars from project-root .env without external dependencies."""
    dotenv_path = PROJECT_ROOT / ".env"
    if not dotenv_path.is_file():
        return
    try:
        for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export ") :].strip()
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip()
            if not key:
                continue
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if val and not os.environ.get(key):
                os.environ[key] = val
    except OSError:
        logger.debug("Could not read local .env file at %s", dotenv_path)


_load_local_dotenv_once()


def _resolve_provider_api_key(model_spec: Dict[str, Any]) -> Optional[str]:
    for env_name in model_spec["api_key_envs"]:
        val = (os.getenv(env_name) or "").strip()
        if val:
            return val
    return None


def resolve_ai_model(requested_model: Optional[str]) -> str:
    """
    Resolve which model ID to run:
    1. Explicit request model (validated upstream by Pydantic)
    2. AI_DEFAULT_MODEL or legacy OPENAI_MODEL env var (if in catalog)
    3. gemini-4-hydrogen if Gemini is configured
    4. gpt-6.1-terra if only OpenAI is configured
    5. DEFAULT_AI_MODEL (gemini-4-hydrogen) fallback
    """
    if requested_model and requested_model.strip():
        return requested_model.strip()

    for env_key in ("AI_DEFAULT_MODEL", "OPENAI_MODEL"):
        env_model = (os.getenv(env_key) or "").strip()
        if env_model in AI_MODEL_BY_ID:
            return env_model

    if _resolve_provider_api_key(AI_MODEL_BY_ID[DEFAULT_AI_MODEL]):
        return DEFAULT_AI_MODEL
    if _resolve_provider_api_key(AI_MODEL_BY_ID["gpt-6.1-terra"]):
        return "gpt-6.1-terra"
    return DEFAULT_AI_MODEL


def get_ai_models_status() -> Dict[str, Any]:
    """Return available AI models, their provider configuration status, and active default."""
    models_out: List[Dict[str, Any]] = []
    providers: Dict[str, Dict[str, Any]] = {}

    for spec in AI_MODEL_CATALOG:
        configured = _resolve_provider_api_key(spec) is not None
        prov = spec["provider"]
        providers[prov] = {
            "label": spec["provider_label"],
            "configured": configured,
            "env_vars": list(spec["api_key_envs"]),
        }
        models_out.append(
            {
                "id": spec["id"],
                "provider": prov,
                "provider_label": spec["provider_label"],
                "label": spec["label"],
                "tier": spec["tier"],
                "configured": configured,
            }
        )

    return {
        "default_model": resolve_ai_model(None),
        "providers": providers,
        "models": models_out,
    }


def create_llm_client(model_id: str) -> Tuple[OpenAI, Dict[str, Any]]:
    """Build an OpenAI-compatible SDK client routed to Gemini or OpenAI."""
    spec = AI_MODEL_BY_ID.get(model_id)
    if spec is None:
        raise ValueError(
            f"Unsupported AI model '{model_id}'. Allowed models: {AI_MODEL_VALUES}."
        )

    api_key = _resolve_provider_api_key(spec)
    if not api_key:
        raise ProviderNotConfiguredError(
            model_id=spec["id"],
            provider=spec["provider"],
            provider_label=spec["provider_label"],
            expected_envs=spec["api_key_envs"],
        )

    base_url = (os.getenv(spec["base_url_env"]) or "").strip() or spec["default_base_url"]
    try:
        timeout_sec = float(os.getenv("AI_REQUEST_TIMEOUT_SECONDS", "60"))
    except ValueError:
        timeout_sec = 60.0
    timeout_sec = max(10.0, min(timeout_sec, 300.0))

    kwargs: Dict[str, Any] = {
        "api_key": api_key,
        "timeout": timeout_sec,
        "max_retries": 1,
    }
    if base_url:
        kwargs["base_url"] = base_url

    return OpenAI(**kwargs), spec


def strip_markdown_code_fences(raw: str) -> str:
    """Remove accidental ``` / ```python / ```json wrappers from model output."""
    if not raw:
        return ""
    s = raw.strip()
    if not s.startswith("```"):
        return s
    newline = s.find("\n")
    if newline == -1:
        return s[3:].replace("`", "").strip()
    body = s[newline + 1 :]
    if body.rstrip().endswith("```"):
        body = body.rstrip()[:-3].rstrip()
    return body.strip()


def extract_strategy_payload(raw: str) -> Tuple[str, Optional[str]]:
    """
    Parse either a Structured Outputs JSON object ({class_name, summary, code})
    or plain Python code (with or without markdown fences).
    Returns (code, summary).
    """
    stripped = strip_markdown_code_fences(raw or "")
    if not stripped:
        return "", None

    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict) and isinstance(parsed.get("code"), str):
                code = strip_markdown_code_fences(parsed["code"])
                raw_summary = parsed.get("summary")
                summary = (
                    " ".join(str(raw_summary).split())[:400]
                    if isinstance(raw_summary, str) and raw_summary.strip()
                    else None
                )
                return code, summary
        except json.JSONDecodeError:
            pass

    return stripped, None


def _is_strategy_base(base: ast.expr) -> bool:
    if isinstance(base, ast.Name) and base.id == "Strategy":
        return True
    if isinstance(base, ast.Attribute) and base.attr == "Strategy":
        return True
    return False


def validate_ai_strategy_compat(code: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Stage 1: Parse generated code and verify it conforms to the optimizer-compatible contract.
    Returns (class_name, error_message). class_name is set only when code is compatible.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return None, f"Generated code has a syntax error ({e.msg} at line {e.lineno})."

    strategy_class: Optional[ast.ClassDef] = None
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and any(
            _is_strategy_base(b) for b in node.bases
        ):
            strategy_class = node
            break
    if strategy_class is None:
        return None, "Generated code does not define a class inheriting from Strategy."

    if not strategy_class.name.endswith("Strategy"):
        return None, (
            f"Generated class name '{strategy_class.name}' must end with 'Strategy'. "
            "Rename the class with the 'Strategy' suffix."
        )

    methods = {n.name: n for n in strategy_class.body if isinstance(n, ast.FunctionDef)}
    missing = {"__init__", "generate_signals", "set_parameters"} - set(methods.keys())
    if missing:
        return None, f"Generated class is missing required methods: {sorted(missing)}."

    init_method = methods["__init__"]
    init_params = [a.arg for a in init_method.args.args if a.arg != "self"]
    if init_method.args.kwonlyargs:
        init_params.extend(a.arg for a in init_method.args.kwonlyargs)

    extras = [p for p in init_params if p not in ALLOWED_AI_INIT_PARAMS]
    if extras:
        return None, (
            f"Generated strategy uses unsupported __init__ parameters: {extras}. "
            "Use exactly one supported signature: (short_window, long_window), "
            "(rsi_period), (fast_ema, slow_ema), or (bb_window, bb_std)."
        )

    param_set = frozenset(init_params)
    valid_sets = {frozenset(fam) for fam in ALLOWED_AI_PARAM_FAMILIES}
    if param_set not in valid_sets:
        return None, (
            f"Generated strategy __init__ parameters {init_params} do not match a complete "
            "optimizer family. Choose exactly one of: (short_window, long_window), "
            "(rsi_period), (fast_ema, slow_ema), or (bb_window, bb_std)."
        )

    positional_no_self = [a.arg for a in init_method.args.args if a.arg != "self"]
    if len(init_method.args.defaults) < len(positional_no_self):
        return None, (
            "Every __init__ parameter must have a sensible numeric default value "
            "so the strategy can be instantiated with no arguments."
        )
    if init_method.args.kwonlyargs and any(d is None for d in init_method.args.kw_defaults):
        return None, (
            "Every keyword-only __init__ parameter must have a sensible default value."
        )

    gen_method = methods["generate_signals"]
    for node in ast.walk(gen_method):
        if isinstance(node, ast.Attribute) and node.attr in ("iterrows", "itertuples"):
            return None, (
                f"Avoid '{node.attr}()' in generate_signals; use vectorized pandas/numpy operations."
            )

    return strategy_class.name, None


def _build_synthetic_ohlcv(n_bars: int = 260) -> pd.DataFrame:
    """
    Deterministic OHLCV fixture covering:
    - bars 0..119: noisy uptrend (warms up 200-bar rolling windows)
    - bars 120..159: strictly monotonic uptrend (loss == 0 edge case for RSI)
    - bars 160..209: sideways oscillation (mean reversion / Bollinger)
    - bars 210..259: steady downtrend (flat/short regime)
    """
    rng = np.random.RandomState(7)
    closes = np.empty(n_bars, dtype=float)
    price = 100.0
    for i in range(n_bars):
        if i < 120:
            price = max(10.0, price * (1.0 + 0.002 + rng.normal(0.0, 0.008)))
        elif i < 160:
            price = price * 1.004  # pure zero-loss uptrend
        elif i < 210:
            price = 135.0 + 6.0 * np.sin((i - 160) * 0.45) + rng.normal(0.0, 0.6)
        else:
            price = max(10.0, price * (1.0 - 0.005 + rng.normal(0.0, 0.005)))
        closes[i] = price

    opens = np.concatenate(([closes[0]], closes[:-1]))
    spread = np.maximum(closes * 0.004, 0.05)
    highs = np.maximum(opens, closes) + spread
    lows = np.maximum(0.01, np.minimum(opens, closes) - spread)
    volumes = np.linspace(1000.0, 2500.0, n_bars) + np.abs(rng.normal(0.0, 150.0, n_bars))
    timestamps = pd.date_range("2025-01-01", periods=n_bars, freq="4h", tz="UTC")

    df = pd.DataFrame(
        {
            "timestamp": timestamps,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        }
    )
    return df.set_index("timestamp", drop=False)


def _validate_signal_frame(out: Any, expected_len: int, phase: str) -> Optional[str]:
    if not isinstance(out, pd.DataFrame):
        return f"{phase}: generate_signals() must return a pandas DataFrame, got {type(out).__name__}."
    if len(out) != expected_len:
        return (
            f"{phase}: generate_signals() changed row count from {expected_len} to {len(out)}."
        )
    required_cols = {"open", "high", "low", "close", "volume", "signal"}
    missing_cols = sorted(required_cols - set(out.columns))
    if missing_cols:
        return f"{phase}: returned DataFrame is missing required columns: {missing_cols}."

    sig = out["signal"]
    if sig.isna().any():
        return (
            f"{phase}: 'signal' column contains NaN values ({int(sig.isna().sum())} NaNs). "
            "Fill NaNs with 0 and return integer signals in {-1, 0, 1}."
        )
    try:
        numeric = pd.to_numeric(sig, errors="raise")
    except Exception as e:
        return f"{phase}: 'signal' column must be numeric integers in {{-1, 0, 1}} ({e})."

    arr = numeric.to_numpy(dtype=float)
    if not np.all(np.isfinite(arr)):
        return f"{phase}: 'signal' column contains infinite values."

    unique_vals = set(np.unique(arr).tolist())
    if not unique_vals.issubset({-1.0, 0.0, 1.0}):
        bad = sorted(unique_vals - {-1.0, 0.0, 1.0})[:5]
        return (
            f"{phase}: 'signal' column contains invalid values {bad}; "
            "only -1, 0, and 1 are permitted."
        )
    return None


def _default_exec_globals() -> Dict[str, Any]:
    return {
        "__builtins__": __builtins__,
        "__name__": "__trl_strategy_smoke__",
        "Strategy": Strategy,
        "pd": pd,
        "np": np,
    }


def _detect_param_family_from_ast(code: str) -> Optional[frozenset]:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and any(
            _is_strategy_base(b) for b in node.bases
        ):
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "__init__":
                    params = [a.arg for a in item.args.args if a.arg != "self"]
                    params.extend(a.arg for a in item.args.kwonlyargs)
                    return frozenset(params)
    return None


def smoke_test_strategy_code(
    code: str,
    expected_class_name: str,
    *,
    exec_globals_fn: Optional[Callable[[], Dict[str, Any]]] = None,
) -> Optional[str]:
    """
    Stage 3: Execute the generated strategy inside the restricted globals dict
    on a synthetic OHLCV dataset and verify both initial execution and
    post-set_parameters() execution.
    Returns None on success, or an error string describing the runtime failure.
    """
    exec_globals = (exec_globals_fn or _default_exec_globals)()
    exec_locals: Dict[str, Any] = {}

    try:
        exec(code, exec_globals, exec_locals)
    except Exception as e:
        return f"Runtime error while loading strategy class: {type(e).__name__}: {e}"

    strategy_cls = exec_locals.get(expected_class_name)
    if not (isinstance(strategy_cls, type) and issubclass(strategy_cls, Strategy)):
        for obj in exec_locals.values():
            if isinstance(obj, type) and issubclass(obj, Strategy) and obj is not Strategy:
                strategy_cls = obj
                break

    if strategy_cls is None:
        return f"Could not locate Strategy subclass '{expected_class_name}' after execution."

    try:
        instance = strategy_cls()
    except Exception as e:
        return f"Failed to instantiate {expected_class_name}() with default arguments: {type(e).__name__}: {e}"

    sample_df = _build_synthetic_ohlcv()

    try:
        out = instance.generate_signals(sample_df.copy())
    except Exception as e:
        return f"generate_signals() raised {type(e).__name__}: {e}"

    err = _validate_signal_frame(out, len(sample_df), "Smoke test (defaults)")
    if err:
        return err

    family = _detect_param_family_from_ast(code)
    alt_params = _SMOKE_TEST_ALT_PARAMS.get(family) if family else None
    if alt_params:
        try:
            instance.set_parameters(dict(alt_params))
            out_alt = instance.generate_signals(sample_df.copy())
        except Exception as e:
            return (
                f"Strategy failed after set_parameters({alt_params}): "
                f"{type(e).__name__}: {e}"
            )
        err_alt = _validate_signal_frame(out_alt, len(sample_df), "Smoke test (set_parameters)")
        if err_alt:
            return err_alt

    return None


def build_repair_user_message(stage: str, error_detail: str) -> str:
    return (
        f"Your previous generated strategy failed {stage} with this error: {error_detail}. "
        "Please rewrite the strategy to fix this specific issue, ensuring you strictly follow "
        "the parameter whitelist, sandbox security rules, and runtime signal contract "
        "(vectorized pandas/numpy, preserved OHLCV columns, NaN-free integer signal in {-1, 0, 1})."
    )


def _call_completion(
    client: OpenAI,
    model: str,
    messages: List[Dict[str, str]],
    use_structured_outputs: bool,
) -> Tuple[Any, bool]:
    """
    Call chat.completions.create with JSON Schema Structured Outputs when enabled,
    falling back gracefully without response_format if the provider/mock rejects it.
    Returns (completion, structured_outputs_still_enabled).
    """
    if use_structured_outputs:
        try:
            completion = client.chat.completions.create(
                model=model,
                messages=messages,
                response_format=AI_STRATEGY_RESPONSE_SCHEMA,
            )
            return completion, True
        except (BadRequestError, TypeError) as e:
            logger.info(
                "Structured outputs unsupported or rejected for model=%s (%s); falling back to plain completion.",
                model,
                e,
            )
    completion = client.chat.completions.create(
        model=model,
        messages=messages,
    )
    return completion, False


def generate_ai_strategy_with_repair(
    client: OpenAI,
    model: str,
    messages: List[Dict[str, str]],
    *,
    provider_label: str = "AI provider",
    use_structured_outputs: bool = True,
    validate_security_fn: Optional[Callable[[str], None]] = None,
    exec_globals_fn: Optional[Callable[[], Dict[str, Any]]] = None,
    max_retries: int = MAX_AI_STRATEGY_RETRIES,
) -> Dict[str, Any]:
    """
    Run up to max_retries completions with 3-stage validation (AST + Security + Runtime
    Smoke Test) and targeted self-repair messages.
    """
    convo = list(messages)
    last_code: Optional[str] = None
    last_error: Optional[str] = None
    structured_enabled = use_structured_outputs

    for attempt in range(1, max_retries + 1):
        try:
            completion, structured_enabled = _call_completion(
                client, model, convo, structured_enabled
            )
            raw = completion.choices[0].message.content if completion.choices else None
        except RateLimitError as e:
            return {
                "success": False,
                "error": f"{provider_label} rate limit reached: {e}",
                "attempts": attempt,
            }
        except AuthenticationError as e:
            return {
                "success": False,
                "error": f"{provider_label} authentication failed (check your API key): {e}",
                "attempts": attempt,
            }
        except PermissionDeniedError as e:
            return {
                "success": False,
                "error": f"{provider_label} permission denied for model '{model}': {e}",
                "attempts": attempt,
            }
        except NotFoundError as e:
            return {
                "success": False,
                "error": f"{provider_label} model '{model}' was not found or is unavailable on your account: {e}",
                "attempts": attempt,
            }
        except (APITimeoutError, APIConnectionError) as e:
            return {
                "success": False,
                "error": f"{provider_label} connection/timeout error: {e}",
                "attempts": attempt,
            }
        except Exception as e:
            logger.exception("generate_ai_strategy %s call failed: %s", provider_label, e)
            return {
                "success": False,
                "error": f"{provider_label} request failed: {e}",
                "attempts": attempt,
            }

        if raw is None or not str(raw).strip():
            last_error = f"{provider_label} returned empty content for model '{model}'."
            if attempt < max_retries:
                convo.append(
                    {
                        "role": "user",
                        "content": build_repair_user_message("AST validation", last_error),
                    }
                )
                continue
            break

        code, summary = extract_strategy_payload(str(raw))
        last_code = code

        # Stage 1: AST & Optimizer Contract
        class_name, compat_error = validate_ai_strategy_compat(code)
        if compat_error is not None:
            last_error = compat_error
            if attempt < max_retries:
                convo.append({"role": "assistant", "content": str(raw)})
                convo.append(
                    {
                        "role": "user",
                        "content": build_repair_user_message("AST validation", compat_error),
                    }
                )
            continue

        # Stage 2: Sandbox Security Check
        if validate_security_fn is not None:
            try:
                validate_security_fn(code)
            except ValueError as sec_err:
                last_error = str(sec_err)
                if attempt < max_retries:
                    convo.append({"role": "assistant", "content": str(raw)})
                    convo.append(
                        {
                            "role": "user",
                            "content": build_repair_user_message(
                                "sandbox security validation", last_error
                            ),
                        }
                    )
                continue

        # Stage 3: Runtime Smoke Test
        smoke_error = smoke_test_strategy_code(
            code,
            class_name or "Strategy",
            exec_globals_fn=exec_globals_fn,
        )
        if smoke_error is not None:
            last_error = smoke_error
            if attempt < max_retries:
                convo.append({"role": "assistant", "content": str(raw)})
                convo.append(
                    {
                        "role": "user",
                        "content": build_repair_user_message("runtime smoke test", smoke_error),
                    }
                )
            continue

        return {
            "success": True,
            "code": code,
            "class_name": class_name,
            "summary": summary,
            "attempts": attempt,
            "verified": True,
        }

    error_msg = (
        f"Could not generate a compatible strategy after {max_retries} "
        f"attempts. Last error: {last_error or 'unknown'}"
    )
    result: Dict[str, Any] = {
        "success": False,
        "error": error_msg,
        "attempts": max_retries,
    }
    if last_code is not None:
        result["code"] = last_code
    return result
