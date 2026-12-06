"""Tests for dynamic AI strategy prompt assembly."""

from datetime import date

import pytest

from core.ai_strategy_prompt import (
    DEFAULT_GENERIC_USER_PROMPT,
    GenerateAiStrategyRequest,
    PromptBuilder,
    StrategyGenerationContext,
    build_chat_messages,
    resolve_mode,
    select_few_shot_snippet,
    synthesize_brief,
)


def test_resolve_mode_empty_is_generic():
    req = GenerateAiStrategyRequest()
    assert resolve_mode(req) == "generic"


def test_resolve_mode_brief_is_targeted():
    req = GenerateAiStrategyRequest(brief="Mean reversion on BTC 1H")
    assert resolve_mode(req) == "targeted"


def test_resolve_mode_structured_only_is_targeted():
    req = GenerateAiStrategyRequest(ticker="BTC", strategy_family="auto")
    assert resolve_mode(req) == "targeted"


def test_resolve_mode_user_prompt_alias():
    req = GenerateAiStrategyRequest(user_prompt="Trend following EMA cross")
    assert resolve_mode(req) == "targeted"


def test_resolve_mode_family_not_auto_is_targeted():
    req = GenerateAiStrategyRequest(strategy_family="momentum")
    assert resolve_mode(req) == "targeted"


def test_build_chat_messages_generic_uses_default_user_prompt():
    req = GenerateAiStrategyRequest()
    messages = build_chat_messages(req)
    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    assert messages[1]["content"] == DEFAULT_GENERIC_USER_PROMPT
    assert "Strategy" in messages[0]["content"]


def test_build_chat_messages_targeted_includes_brief():
    req = GenerateAiStrategyRequest(
        brief="Mean reversion for BTC",
        ticker="BTC",
        timeframe="1H",
        strategy_family="mean_reversion",
    )
    messages = build_chat_messages(req)
    user = messages[1]["content"]
    assert "Mean reversion for BTC" in user
    assert "BTC" in user
    assert "1H" in user
    assert "mean_reversion" in user


def test_synthesize_brief():
    req = GenerateAiStrategyRequest(
        ticker="ETH",
        timeframe="4H",
        start_date=date(2023, 1, 1),
        end_date=date(2024, 1, 1),
        strategy_family="trend",
    )
    brief = synthesize_brief(req)
    assert "ETH" in brief
    assert "4H" in brief
    assert "2023-01-01" in brief
    assert "trend" in brief.lower()


def test_context_from_request_synthesizes_brief_when_missing():
    req = GenerateAiStrategyRequest(ticker="BTC")
    ctx = StrategyGenerationContext.from_request(req)
    assert ctx.brief
    assert "BTC" in ctx.brief


def test_few_shot_mean_reversion_family():
    snippet = select_few_shot_snippet("mean_reversion", "")
    assert snippet is not None
    assert "MeanReversionStrategy" in snippet


def test_few_shot_auto_with_brief_keywords():
    snippet = select_few_shot_snippet("auto", "RSI momentum oscillator strategy")
    assert snippet is not None
    assert "MomentumV2Strategy" in snippet


def test_few_shot_auto_no_keywords_returns_none():
    assert select_few_shot_snippet("auto", "generic idea") is None


def test_timeframe_validation_rejects_invalid():
    with pytest.raises(ValueError, match="timeframe"):
        GenerateAiStrategyRequest(timeframe="weekly")


def test_date_order_validation():
    with pytest.raises(ValueError, match="end_date"):
        GenerateAiStrategyRequest(
            start_date=date(2024, 6, 1),
            end_date=date(2023, 1, 1),
        )


def test_prompt_builder_omits_empty_optional_sections():
    ctx = StrategyGenerationContext(brief="Test strategy idea for lab.")
    text = PromptBuilder().user_prompt(ctx)
    assert "Test strategy idea" in text
    assert "Instrument:" not in text
    assert "Dataset facts" not in text


def test_ticker_normalized_uppercase():
    req = GenerateAiStrategyRequest(ticker="btc")
    assert req.ticker == "BTC"


@pytest.mark.parametrize(
    "model_id",
    ["gemini-4-hydrogen", "gpt-6.1-terra", "gpt-6.2-sol"],
)
def test_model_accepts_allowed_values(model_id):
    req = GenerateAiStrategyRequest(model=model_id)
    assert req.model == model_id


@pytest.mark.parametrize("bad_model", ["gpt-4", "gpt-4o", "gpt-4o-mini", "o3", "gpt-5.5"])
def test_model_validation_rejects_invalid_and_deprecated(bad_model):
    with pytest.raises(ValueError, match="model"):
        GenerateAiStrategyRequest(model=bad_model)
