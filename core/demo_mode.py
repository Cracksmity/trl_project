"""
Public demo mode policy, resource limits, and trusted strategy registry for TRL.

All flags read from environment variables dynamically so tests can toggle them
cleanly with monkeypatch without reloading modules.
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import os
import threading
from typing import Any, Dict, Optional, Type

from strategies.base import Strategy
from strategies.predefined_strategies import (
    CryptoTrendStrategy,
    EMACrossoverStrategy,
    MeanReversionStrategy,
    MomentumV2Strategy,
    STRATEGY_TEMPLATE_CODE,
)

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}

_BUILTIN_CLASS_BY_NAME: Dict[str, Type[Strategy]] = {
    "CryptoTrendStrategy": CryptoTrendStrategy,
    "EMACrossoverStrategy": EMACrossoverStrategy,
    "MeanReversionStrategy": MeanReversionStrategy,
    "MomentumV2Strategy": MomentumV2Strategy,
}

_VERIFIED_AI_MAX_ENTRIES = 200
_verified_ai_lock = threading.Lock()
_verified_ai_hashes: "OrderedDict[str, None]" = OrderedDict()


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    val = raw.strip().lower()
    if val in _TRUTHY:
        return True
    if val in _FALSY:
        return False
    return default


def _parse_int_env(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        parsed = int(raw.strip())
    except ValueError:
        return default
    return max(minimum, min(parsed, maximum))


def is_demo_mode() -> bool:
    """True when TRL_DEMO_MODE is enabled (safe public portfolio deployment)."""
    return _parse_bool_env("TRL_DEMO_MODE", False)


def is_auto_seed_enabled() -> bool:
    """Auto-seed test datasets and showcase backtests on empty startup."""
    return _parse_bool_env("TRL_AUTO_SEED", is_demo_mode())


def allow_custom_strategy_code() -> bool:
    """Whether arbitrary user-edited Python strategy code may be exec()'d."""
    return _parse_bool_env("TRL_ALLOW_CUSTOM_CODE", not is_demo_mode())


def get_max_upload_bytes() -> int:
    default_mb = 10 if is_demo_mode() else 25
    mb = _parse_int_env("TRL_MAX_UPLOAD_MB", default_mb, minimum=1, maximum=100)
    return mb * 1024 * 1024


def get_max_opt_iterations() -> int:
    default_iters = 40 if is_demo_mode() else 500
    return _parse_int_env("TRL_MAX_OPT_ITERATIONS", default_iters, minimum=5, maximum=1000)


def get_max_ga_population() -> int:
    default_pop = 20 if is_demo_mode() else 100
    return _parse_int_env("TRL_MAX_GA_POPULATION", default_pop, minimum=4, maximum=200)


def get_max_grid_combinations() -> int:
    default_grid = 60 if is_demo_mode() else 500
    return _parse_int_env("TRL_MAX_GRID_COMBINATIONS", default_grid, minimum=5, maximum=2000)


def get_max_stored_demo_runs() -> int:
    return _parse_int_env("TRL_DEMO_MAX_RUNS", 60, minimum=10, maximum=500)


def normalize_strategy_source(code: str) -> str:
    """Normalize line endings and trailing whitespace for deterministic source matching."""
    lines = (code or "").replace("\r\n", "\n").replace("\r", "\n").splitlines()
    return "\n".join(line.rstrip() for line in lines).strip()


def _strategy_hash(code: str) -> str:
    return hashlib.sha256(normalize_strategy_source(code).encode("utf-8")).hexdigest()


_BUILTIN_HASH_TO_CLASS: Dict[str, Type[Strategy]] = {
    _strategy_hash(src): _BUILTIN_CLASS_BY_NAME[name]
    for name, src in STRATEGY_TEMPLATE_CODE.items()
    if name in _BUILTIN_CLASS_BY_NAME
}


def resolve_builtin_strategy_class(code: str) -> Optional[Type[Strategy]]:
    """
    If code matches one of the trusted predefined templates, return its native Python
    class directly so it can be instantiated without exec().
    """
    if not code or not code.strip():
        return None
    return _BUILTIN_HASH_TO_CLASS.get(_strategy_hash(code))


def register_verified_ai_strategy(code: str) -> str:
    """Record a 3-stage server-verified AI strategy so it can be backtested in demo mode."""
    digest = _strategy_hash(code)
    with _verified_ai_lock:
        _verified_ai_hashes[digest] = None
        _verified_ai_hashes.move_to_end(digest)
        while len(_verified_ai_hashes) > _VERIFIED_AI_MAX_ENTRIES:
            _verified_ai_hashes.popitem(last=False)
    return digest


def is_verified_ai_strategy(code: str) -> bool:
    """Return True if code was generated and verified by this server's AI endpoint."""
    if not code or not code.strip():
        return False
    digest = _strategy_hash(code)
    with _verified_ai_lock:
        return digest in _verified_ai_hashes


def clear_verified_ai_registry() -> None:
    """Clear in-memory verified AI hashes (for unit tests)."""
    with _verified_ai_lock:
        _verified_ai_hashes.clear()


def get_demo_status_payload() -> Dict[str, Any]:
    """Public capability metadata exposed by GET /api/status."""
    demo = is_demo_mode()
    return {
        "demo_mode": demo,
        "features": {
            "custom_strategy_code": allow_custom_strategy_code(),
            "destructive_actions": not demo,
            "persistent_ingestion": not demo,
            "max_upload_mb": round(get_max_upload_bytes() / (1024 * 1024), 1),
            "max_opt_iterations": get_max_opt_iterations(),
            "max_grid_combinations": get_max_grid_combinations(),
        },
    }
