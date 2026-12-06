"""
Dynamic prompt assembly for AI strategy generation (targeted vs generic modes).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import BaseModel, Field, field_validator, model_validator

from core.ai_strategy_generator import AI_MODEL_VALUES
from strategies.predefined_strategies import STRATEGY_TEMPLATE_CODE

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROJECT_ROOT = PROMPTS_DIR.parent

DEFAULT_GENERIC_USER_PROMPT = (
    "Generate a novel systematic trading strategy suitable for OHLCV crypto/equity bars."
)

STRATEGY_FAMILY_VALUES = ("auto", "mean_reversion", "trend", "momentum", "breakout")
OPENAI_MODEL_VALUES = AI_MODEL_VALUES
TIMEFRAME_PATTERN = re.compile(
    r"^(?:\d+[mM]|\d+[hH]|\d+[dD]|1H|4H|1D|15M|5M|1M)$"
)
FEW_SHOT_MAX_CHARS = 1500

_FAMILY_TO_TEMPLATE = {
    "mean_reversion": "MeanReversionStrategy",
    "trend": "EMACrossoverStrategy",
    "momentum": "MomentumV2Strategy",
    "breakout": "EMACrossoverStrategy",
}

_BRIEF_KEYWORDS_TO_FAMILY = [
    (("mean reversion", "mean-reversion", "bollinger", "bb ", "fade"), "mean_reversion"),
    (("rsi", "momentum", "oscillator"), "momentum"),
    (("breakout", "break out", "donchian"), "breakout"),
    (("trend", "moving average", "ema", "sma cross", "crossover"), "trend"),
]


class GenerateAiStrategyRequest(BaseModel):
    brief: Optional[str] = Field(
        default=None,
        description="Natural-language strategy description (targeted mode when set).",
    )
    user_prompt: Optional[str] = Field(
        default=None,
        description="Deprecated alias for brief.",
    )
    strategy_family: str = Field(default="auto")
    ticker: Optional[str] = None
    timeframe: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    market_regime: Optional[str] = None
    risk_notes: Optional[str] = None
    cache_file: Optional[str] = None
    include_few_shot: bool = True
    model: Optional[str] = Field(
        default=None,
        description="AI model id (gemini-4-hydrogen, gpt-6.1-terra, gpt-6.2-sol)",
    )

    @field_validator("model")
    @classmethod
    def validate_model(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not str(v).strip():
            return None
        v = str(v).strip()
        if v not in OPENAI_MODEL_VALUES:
            raise ValueError(
                f"model must be one of {OPENAI_MODEL_VALUES}, got {v!r}"
            )
        return v

    @field_validator("strategy_family")
    @classmethod
    def validate_family(cls, v: str) -> str:
        v = (v or "auto").strip().lower()
        if v not in STRATEGY_FAMILY_VALUES:
            raise ValueError(
                f"strategy_family must be one of {STRATEGY_FAMILY_VALUES}, got {v!r}"
            )
        return v

    @field_validator("timeframe")
    @classmethod
    def normalize_timeframe(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not str(v).strip():
            return None
        raw = str(v).strip()
        if not TIMEFRAME_PATTERN.match(raw):
            raise ValueError(
                "timeframe must look like 1m, 5m, 15m, 1H, 4H, 1D (digits + m/h/d suffix)"
            )
        if raw[-1].isalpha():
            return raw[:-1] + raw[-1].upper()
        return raw

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not str(v).strip():
            return None
        return str(v).strip().upper()[:20]

    @model_validator(mode="after")
    def dates_ordered(self) -> "GenerateAiStrategyRequest":
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        return self


class StrategyGenerationContext(BaseModel):
    brief: str = ""
    strategy_family: str = "auto"
    ticker: Optional[str] = None
    timeframe: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    market_regime: Optional[str] = None
    risk_notes: Optional[str] = None
    dataset_stats: Optional[Dict[str, Any]] = None
    few_shot_code: Optional[str] = None
    include_few_shot: bool = True

    @classmethod
    def from_request(
        cls,
        req: GenerateAiStrategyRequest,
        *,
        dataset_stats: Optional[Dict[str, Any]] = None,
    ) -> "StrategyGenerationContext":
        brief = (req.brief or req.user_prompt or "").strip()
        family = req.strategy_family or "auto"
        if not brief and _has_structured_context(req):
            brief = synthesize_brief(req)
        few_shot: Optional[str] = None
        if req.include_few_shot:
            few_shot = select_few_shot_snippet(family, brief)
        return cls(
            brief=brief,
            strategy_family=family,
            ticker=req.ticker,
            timeframe=req.timeframe,
            start_date=req.start_date,
            end_date=req.end_date,
            market_regime=(req.market_regime or "").strip() or None,
            risk_notes=(req.risk_notes or "").strip() or None,
            dataset_stats=dataset_stats,
            few_shot_code=few_shot,
            include_few_shot=req.include_few_shot,
        )


def _merged_brief(req: GenerateAiStrategyRequest) -> str:
    return (req.brief or req.user_prompt or "").strip()


def _has_structured_context(req: GenerateAiStrategyRequest) -> bool:
    if req.ticker or req.timeframe or req.start_date or req.end_date:
        return True
    if (req.market_regime or "").strip():
        return True
    if (req.cache_file or "").strip():
        return True
    if req.strategy_family and req.strategy_family != "auto":
        return True
    return False


def resolve_mode(req: GenerateAiStrategyRequest) -> Literal["generic", "targeted"]:
    if _merged_brief(req):
        return "targeted"
    if _has_structured_context(req):
        return "targeted"
    return "generic"


def synthesize_brief(req: GenerateAiStrategyRequest) -> str:
    parts: List[str] = ["Systematic trading strategy"]
    if req.ticker:
        parts.append(f"for {req.ticker}")
    if req.timeframe:
        parts.append(f"on {req.timeframe} bars")
    if req.start_date or req.end_date:
        start = req.start_date.isoformat() if req.start_date else "dataset start"
        end = req.end_date.isoformat() if req.end_date else "dataset end"
        parts.append(f"from {start} to {end}")
    if req.strategy_family and req.strategy_family != "auto":
        parts.append(f"({req.strategy_family.replace('_', ' ')})")
    return " ".join(parts) + "."


def _infer_family_from_brief(brief: str) -> str:
    lower = brief.lower()
    for keywords, family in _BRIEF_KEYWORDS_TO_FAMILY:
        if any(k in lower for k in keywords):
            return family
    return "auto"


def select_few_shot_snippet(strategy_family: str, brief: str) -> Optional[str]:
    family = strategy_family if strategy_family != "auto" else _infer_family_from_brief(brief)
    if family == "auto":
        return None
    template_name = _FAMILY_TO_TEMPLATE.get(family)
    if not template_name:
        return None
    code = STRATEGY_TEMPLATE_CODE.get(template_name)
    if not code:
        return None
    if len(code) <= FEW_SHOT_MAX_CHARS:
        return code
    return code[: FEW_SHOT_MAX_CHARS - 20] + "\n# ... truncated ..."


@lru_cache(maxsize=1)
def load_system_prompt() -> str:
    override = os.getenv("TRL_AI_SYSTEM_PROMPT_PATH")
    path = Path(override) if override else PROMPTS_DIR / "strategy_system.txt"
    return path.read_text(encoding="utf-8")


def load_dataset_stats_for_cache(cache_file: str) -> Optional[Dict[str, Any]]:
    """Load parquet cache and return preview stats for prompt injection."""
    name = os.path.basename(cache_file.strip())
    if not name:
        return None
    cache_path = PROJECT_ROOT / "data" / "db" / "cache" / name
    if not cache_path.is_file():
        return None
    try:
        from core.dataset_preview import build_dataset_preview_payload

        payload = build_dataset_preview_payload(filepath=str(cache_path))
    except Exception:
        return None
    stats: Dict[str, Any] = {
        "row_count": payload.get("row_count"),
        "min_date": payload.get("min_date"),
        "max_date": payload.get("max_date"),
    }
    try:
        import pandas as pd

        df = pd.read_parquet(cache_path)
        if "timestamp" in df.columns and len(df) > 1:
            ts = pd.to_datetime(df["timestamp"], utc=True, errors="coerce").dropna().sort_values()
            if len(ts) > 1:
                deltas = ts.diff().dropna()
                median_sec = float(deltas.median().total_seconds())
                if median_sec > 0:
                    stats["median_bar_seconds"] = int(round(median_sec))
    except Exception:
        pass
    return stats


@dataclass
class PromptBuilder:
    prompts_dir: Path = field(default_factory=lambda: PROMPTS_DIR)
    user_template_name: str = "strategy_user.jinja2"

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "_jinja",
            Environment(
                loader=FileSystemLoader(str(self.prompts_dir)),
                autoescape=select_autoescape(default_for_string=False),
                trim_blocks=True,
                lstrip_blocks=True,
            ),
        )

    def user_prompt(self, ctx: StrategyGenerationContext) -> str:
        template = self._jinja.get_template(self.user_template_name)
        return template.render(**ctx.model_dump(mode="json"))


def build_chat_messages(req: GenerateAiStrategyRequest) -> List[Dict[str, str]]:
    system = load_system_prompt()
    mode = resolve_mode(req)
    if mode == "generic":
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": DEFAULT_GENERIC_USER_PROMPT},
        ]
    dataset_stats: Optional[Dict[str, Any]] = None
    if (req.cache_file or "").strip():
        dataset_stats = load_dataset_stats_for_cache(req.cache_file or "")
    ctx = StrategyGenerationContext.from_request(req, dataset_stats=dataset_stats)
    builder = PromptBuilder()
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": builder.user_prompt(ctx)},
    ]
