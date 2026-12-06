"""Tests for the multi-provider AI strategy generator (Gemini + OpenAI) and 3-stage verifier."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import AuthenticationError, BadRequestError, RateLimitError

from api.main import app, _build_strategy_exec_globals, _validate_strategy_code
from core.ai_strategy_generator import (
    DEFAULT_AI_MODEL,
    DEFAULT_GEMINI_BASE_URL,
    MAX_AI_STRATEGY_RETRIES,
    ProviderNotConfiguredError,
    create_llm_client,
    extract_strategy_payload,
    generate_ai_strategy_with_repair,
    get_ai_models_status,
    resolve_ai_model,
    smoke_test_strategy_code,
    validate_ai_strategy_compat,
)

_VALID_WINDOWS_CODE = """
class AdaptiveCrossStrategy(Strategy):
    def __init__(self, short_window: int = 12, long_window: int = 26):
        self.short_window = short_window
        self.long_window = long_window

    def generate_signals(self, data):
        df = data.copy()
        fast = max(int(self.short_window), 2)
        slow = max(int(self.long_window), fast + 1)
        ema_fast = df["close"].ewm(span=fast, adjust=False).mean()
        ema_slow = df["close"].ewm(span=slow, adjust=False).mean()
        df["signal"] = 0
        df.loc[ema_fast > ema_slow, "signal"] = 1
        df.loc[ema_fast < ema_slow, "signal"] = 0
        return df

    def set_parameters(self, params):
        self.short_window = params.get("short_window", self.short_window)
        self.long_window = params.get("long_window", self.long_window)
"""

_VALID_RSI_CODE = """
class CleanRsiStrategy(Strategy):
    def __init__(self, rsi_period: int = 14):
        self.rsi_period = rsi_period

    def generate_signals(self, data):
        df = data.copy()
        p = max(int(self.rsi_period), 2)
        delta = df["close"].diff()
        gain = delta.clip(lower=0.0).ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
        loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
        rs = gain / loss.replace(0.0, np.nan)
        rsi = 100.0 - (100.0 / (1.0 + rs))
        rsi = rsi.where(loss != 0.0, np.where(gain > 0.0, 100.0, 50.0))
        df["signal"] = np.where(rsi < 35, 1, np.where(rsi > 75, -1, 0)).astype(int)
        return df

    def set_parameters(self, params):
        self.rsi_period = params.get("rsi_period", self.rsi_period)
"""

_VALID_EMA_CODE = """
class FastTrendEmaStrategy(Strategy):
    def __init__(self, fast_ema: int = 10, slow_ema: int = 30):
        self.fast_ema = fast_ema
        self.slow_ema = slow_ema

    def generate_signals(self, data):
        df = data.copy()
        f = max(int(self.fast_ema), 2)
        s = max(int(self.slow_ema), f + 1)
        df["signal"] = np.where(
            df["close"].ewm(span=f, adjust=False).mean()
            > df["close"].ewm(span=s, adjust=False).mean(),
            1,
            0,
        ).astype(int)
        return df

    def set_parameters(self, params):
        self.fast_ema = params.get("fast_ema", self.fast_ema)
        self.slow_ema = params.get("slow_ema", self.slow_ema)
"""

_VALID_BB_CODE = """
class BollingerRevertStrategy(Strategy):
    def __init__(self, bb_window: int = 20, bb_std: float = 2.0):
        self.bb_window = bb_window
        self.bb_std = bb_std

    def generate_signals(self, data):
        df = data.copy()
        win = max(int(self.bb_window), 2)
        sma = df["close"].rolling(win).mean()
        std = df["close"].rolling(win).std()
        lower = sma - float(self.bb_std) * std
        upper = sma + float(self.bb_std) * std
        df["signal"] = np.where(
            df["close"] < lower, 1, np.where(df["close"] > upper, -1, 0)
        ).astype(int)
        return df

    def set_parameters(self, params):
        self.bb_window = params.get("bb_window", self.bb_window)
        self.bb_std = params.get("bb_std", self.bb_std)
"""


def _mock_completion(content: str | None) -> MagicMock:
    choice = MagicMock()
    choice.message.content = content
    completion = MagicMock()
    completion.choices = [choice]
    return completion


def _mock_http_response(status_code: int) -> httpx.Response:
    req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
    return httpx.Response(status_code, request=req)


def _clear_ai_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "AI_DEFAULT_MODEL",
        "OPENAI_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)


# --- Model resolution & provider routing ---


def test_resolve_ai_model_prefers_hydrogen_by_default(monkeypatch):
    _clear_ai_env(monkeypatch)
    assert resolve_ai_model(None) == DEFAULT_AI_MODEL == "gemini-4-hydrogen"

    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")
    monkeypatch.setenv("OPENAI_API_KEY", "oai-key")
    assert resolve_ai_model(None) == "gemini-4-hydrogen"


def test_resolve_ai_model_falls_back_to_terra_when_only_openai_configured(monkeypatch):
    _clear_ai_env(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "oai-key")
    assert resolve_ai_model(None) == "gpt-6.1-terra"


def test_resolve_ai_model_respects_env_and_explicit_override(monkeypatch):
    _clear_ai_env(monkeypatch)
    monkeypatch.setenv("AI_DEFAULT_MODEL", "gpt-6.2-sol")
    assert resolve_ai_model(None) == "gpt-6.2-sol"
    assert resolve_ai_model("gemini-4-hydrogen") == "gemini-4-hydrogen"


def test_create_llm_client_routes_gemini_and_openai(monkeypatch):
    _clear_ai_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "oai-test-key")

    gem_client, gem_spec = create_llm_client("gemini-4-hydrogen")
    assert gem_spec["provider"] == "gemini"
    assert str(gem_client.base_url).rstrip("/") == DEFAULT_GEMINI_BASE_URL.rstrip("/")

    oai_client, oai_spec = create_llm_client("gpt-6.2-sol")
    assert oai_spec["provider"] == "openai"
    assert "api.openai.com" in str(oai_client.base_url)


def test_create_llm_client_raises_clear_error_when_key_missing(monkeypatch):
    _clear_ai_env(monkeypatch)
    with pytest.raises(ProviderNotConfiguredError) as exc_info:
        create_llm_client("gemini-4-hydrogen")
    assert "GEMINI_API_KEY" in str(exc_info.value)

    with pytest.raises(ProviderNotConfiguredError) as exc_info_oai:
        create_llm_client("gpt-6.1-terra")
    assert "OPENAI_API_KEY" in str(exc_info_oai.value)


# --- Stage 1: AST & optimizer family compatibility ---


@pytest.mark.parametrize(
    "code,expected_cls",
    [
        (_VALID_WINDOWS_CODE, "AdaptiveCrossStrategy"),
        (_VALID_RSI_CODE, "CleanRsiStrategy"),
        (_VALID_EMA_CODE, "FastTrendEmaStrategy"),
        (_VALID_BB_CODE, "BollingerRevertStrategy"),
    ],
)
def test_validate_compat_accepts_all_four_optimizer_families(code, expected_cls):
    cls_name, err = validate_ai_strategy_compat(code)
    assert err is None
    assert cls_name == expected_cls
    assert smoke_test_strategy_code(
        code, expected_cls, exec_globals_fn=_build_strategy_exec_globals
    ) is None


def test_validate_compat_rejects_missing_default_values():
    code = """
class NoDefaultsStrategy(Strategy):
    def __init__(self, short_window, long_window):
        self.short_window = short_window
        self.long_window = long_window

    def generate_signals(self, data):
        df = data.copy()
        df["signal"] = 0
        return df

    def set_parameters(self, params):
        self.short_window = params.get("short_window", self.short_window)
        self.long_window = params.get("long_window", self.long_window)
"""
    cls_name, err = validate_ai_strategy_compat(code)
    assert cls_name is None
    assert "default" in err.lower()


def test_validate_compat_rejects_mixed_families_and_iterrows():
    mixed_code = """
class MixedStrategy(Strategy):
    def __init__(self, short_window: int = 10, rsi_period: int = 14):
        self.short_window = short_window
        self.rsi_period = rsi_period

    def generate_signals(self, data):
        df = data.copy()
        df["signal"] = 0
        return df

    def set_parameters(self, params):
        pass
"""
    cls_name, err = validate_ai_strategy_compat(mixed_code)
    assert cls_name is None
    assert "family" in err.lower()

    iterrows_code = """
class SlowLoopStrategy(Strategy):
    def __init__(self, rsi_period: int = 14):
        self.rsi_period = rsi_period

    def generate_signals(self, data):
        df = data.copy()
        for idx, row in df.iterrows():
            pass
        df["signal"] = 0
        return df

    def set_parameters(self, params):
        self.rsi_period = params.get("rsi_period", self.rsi_period)
"""
    cls_name2, err2 = validate_ai_strategy_compat(iterrows_code)
    assert cls_name2 is None
    assert "iterrows" in err2.lower()


# --- Payload extraction & Structured Outputs ---


def test_extract_strategy_payload_parses_structured_json_and_plain_code():
    structured = json.dumps(
        {
            "class_name": "AdaptiveCrossStrategy",
            "summary": "EMA trend follower using short_window and long_window.",
            "code": _VALID_WINDOWS_CODE.strip(),
        }
    )
    code, summary = extract_strategy_payload(structured)
    assert "class AdaptiveCrossStrategy" in code
    assert summary == "EMA trend follower using short_window and long_window."

    fenced = f"```python\n{_VALID_WINDOWS_CODE.strip()}\n```"
    code2, summary2 = extract_strategy_payload(fenced)
    assert "class AdaptiveCrossStrategy" in code2
    assert summary2 is None


# --- Full 3-stage repair loop ---


def test_repair_loop_catches_security_and_runtime_smoke_failures():
    forbidden_import_code = """
import os
class BadSecStrategy(Strategy):
    def __init__(self, rsi_period: int = 14):
        self.rsi_period = rsi_period
    def generate_signals(self, data):
        df = data.copy()
        df["signal"] = 0
        return df
    def set_parameters(self, params):
        self.rsi_period = params.get("rsi_period", self.rsi_period)
"""
    nan_signal_code = """
class NanSignalStrategy(Strategy):
    def __init__(self, rsi_period: int = 14):
        self.rsi_period = rsi_period
    def generate_signals(self, data):
        df = data.copy()
        df["signal"] = np.nan
        return df
    def set_parameters(self, params):
        self.rsi_period = params.get("rsi_period", self.rsi_period)
"""
    good_json = json.dumps(
        {
            "class_name": "CleanRsiStrategy",
            "summary": "Wilder RSI momentum strategy.",
            "code": _VALID_RSI_CODE.strip(),
        }
    )

    client = MagicMock()
    client.chat.completions.create.side_effect = [
        _mock_completion(forbidden_import_code),
        _mock_completion(nan_signal_code),
        _mock_completion(good_json),
    ]

    outcome = generate_ai_strategy_with_repair(
        client,
        "gemini-4-hydrogen",
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "rsi"}],
        provider_label="Google Gemini",
        validate_security_fn=_validate_strategy_code,
        exec_globals_fn=_build_strategy_exec_globals,
    )

    assert outcome["success"] is True
    assert outcome["class_name"] == "CleanRsiStrategy"
    assert outcome["summary"] == "Wilder RSI momentum strategy."
    assert outcome["attempts"] == 3
    assert outcome["verified"] is True

    second_msgs = client.chat.completions.create.call_args_list[1].kwargs["messages"]
    assert any("sandbox security" in m["content"].lower() for m in second_msgs)

    third_msgs = client.chat.completions.create.call_args_list[2].kwargs["messages"]
    assert any("runtime smoke test" in m["content"].lower() and "nan" in m["content"].lower() for m in third_msgs)


def test_repair_loop_falls_back_when_structured_outputs_rejected():
    client = MagicMock()
    client.chat.completions.create.side_effect = [
        BadRequestError("response_format json_schema not supported", response=_mock_http_response(400), body=None),
        _mock_completion(_VALID_EMA_CODE),
    ]

    outcome = generate_ai_strategy_with_repair(
        client,
        "gpt-6.1-terra",
        [{"role": "user", "content": "ema"}],
        provider_label="OpenAI",
        validate_security_fn=_validate_strategy_code,
        exec_globals_fn=_build_strategy_exec_globals,
    )

    assert outcome["success"] is True
    assert outcome["class_name"] == "FastTrendEmaStrategy"
    assert outcome["attempts"] == 1
    assert "response_format" in client.chat.completions.create.call_args_list[0].kwargs
    assert "response_format" not in client.chat.completions.create.call_args_list[1].kwargs


def test_repair_loop_aborts_immediately_on_rate_limit_or_auth():
    client_rl = MagicMock()
    client_rl.chat.completions.create.side_effect = RateLimitError(
        "quota exceeded", response=_mock_http_response(429), body=None
    )
    out_rl = generate_ai_strategy_with_repair(
        client_rl, "gemini-4-hydrogen", [{"role": "user", "content": "test"}], provider_label="Google Gemini"
    )
    assert out_rl["success"] is False
    assert "google gemini" in out_rl["error"].lower()
    assert out_rl["attempts"] == 1

    client_auth = MagicMock()
    client_auth.chat.completions.create.side_effect = AuthenticationError(
        "invalid key", response=_mock_http_response(401), body=None
    )
    out_auth = generate_ai_strategy_with_repair(
        client_auth, "gpt-6.2-sol", [{"role": "user", "content": "test"}], provider_label="OpenAI"
    )
    assert out_auth["success"] is False
    assert "authentication failed" in out_auth["error"].lower()
    assert out_auth["attempts"] == 1


# --- FastAPI endpoints (/api/ai-models & /api/generate_ai_strategy) ---


def test_api_ai_models_endpoint_reports_provider_status(monkeypatch):
    _clear_ai_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")

    client = TestClient(app)
    resp = client.get("/api/ai-models")
    assert resp.status_code == 200
    data = resp.json()
    assert data["default_model"] == "gemini-4-hydrogen"
    assert data["providers"]["gemini"]["configured"] is True
    assert data["providers"]["openai"]["configured"] is False
    ids = [m["id"] for m in data["models"]]
    assert ids == ["gemini-4-hydrogen", "gpt-6.1-terra", "gpt-6.2-sol"]


def test_api_generate_ai_strategy_503_when_selected_provider_unconfigured(monkeypatch):
    _clear_ai_env(monkeypatch)
    client = TestClient(app)
    resp = client.post("/api/generate_ai_strategy", json={"model": "gemini-4-hydrogen"})
    assert resp.status_code == 503
    body = resp.json()
    assert body["success"] is False
    assert body["provider"] == "gemini"
    assert "GEMINI_API_KEY" in body["expected_envs"]


def test_api_generate_ai_strategy_end_to_end_mocked_hydrogen(monkeypatch):
    _clear_ai_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-test-key")

    fake_client = MagicMock()
    fake_client.chat.completions.create.return_value = _mock_completion(
        json.dumps(
            {
                "class_name": "BollingerRevertStrategy",
                "summary": "Mean reversion on Bollinger Bands.",
                "code": _VALID_BB_CODE.strip(),
            }
        )
    )

    with patch("core.ai_strategy_generator.OpenAI", return_value=fake_client):
        client = TestClient(app)
        resp = client.post(
            "/api/generate_ai_strategy",
            json={
                "model": "gemini-4-hydrogen",
                "brief": "Bollinger mean reversion on BTC 4H",
                "strategy_family": "mean_reversion",
                "ticker": "BTC",
                "timeframe": "4H",
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["provider"] == "gemini"
    assert body["model"] == "gemini-4-hydrogen"
    assert body["class_name"] == "BollingerRevertStrategy"
    assert body["summary"] == "Mean reversion on Bollinger Bands."
    assert body["verified"] is True
    assert body["attempts"] == 1
