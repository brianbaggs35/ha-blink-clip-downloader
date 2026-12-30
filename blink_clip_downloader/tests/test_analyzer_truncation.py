"""An answer cut off at the token limit, SDK timeouts and a NaN confidence.

BCD-120. Half a JSON reply parsed as an answer falls through to keyword matching
and is stored with a guessed verdict; Hugging Face already refused to do that,
and these pin the same refusal for the other providers that can report it.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from blink_downloader.analyzer import (
    AnthropicAnalyzer,
    BaseAnalyzer,
    ClipAnalyzer,
    OpenAIAnalyzer,
)
from blink_downloader.analyzer.base import _SDK_TIMEOUT_SECONDS

_WHOLE = (
    '{"suspicious": true, "confidence": 0.9, "description": "A person at the door."}'
)
_CUT_OFF = '{"suspicious": true, "confidence": 0.9, "description": "A person at the'
_FAKE_JPEG = b"\xff\xd8\xff\xe0fake"


def _openai_response(text: str, finish_reason: str) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=text), finish_reason=finish_reason
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=300,
            completion_tokens=512,
            prompt_tokens_details=SimpleNamespace(cached_tokens=0),
        ),
    )


def _anthropic_response(text: str, stop_reason: str) -> SimpleNamespace:
    return SimpleNamespace(
        content=[SimpleNamespace(text=text)],
        stop_reason=stop_reason,
        usage=SimpleNamespace(
            input_tokens=300,
            output_tokens=512,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        ),
    )


# ---------------------------------------------------------------- OpenAI


def test_openai_cut_off_answer_is_not_taken_as_an_answer(
    caplog: pytest.LogCaptureFixture,
) -> None:
    a = OpenAIAnalyzer(api_key="key", model="gpt-4o", prompt="p")
    with caplog.at_level(logging.WARNING):
        text = a._extract_openai_response_text(_openai_response(_CUT_OFF, "length"))
    assert text == ""
    assert "cut off" in caplog.text
    # What was spent is still counted.
    assert a._last_completion_tokens == 512


def test_openai_answer_that_finished_exactly_at_the_limit_is_kept() -> None:
    a = OpenAIAnalyzer(api_key="key", model="gpt-4o", prompt="p")
    assert a._extract_openai_response_text(_openai_response(_WHOLE, "length")) == _WHOLE


def test_openai_normal_stop_keeps_the_text() -> None:
    a = OpenAIAnalyzer(api_key="key", model="gpt-4o", prompt="p")
    assert a._extract_openai_response_text(_openai_response(_CUT_OFF, "stop")) == (
        _CUT_OFF
    )


def test_openai_empty_content_is_still_empty() -> None:
    a = OpenAIAnalyzer(api_key="key", model="gpt-4o", prompt="p")
    resp = _openai_response("", "length")
    assert a._extract_openai_response_text(resp) == ""
    resp.choices = []
    assert a._extract_openai_response_text(resp) == ""


# ------------------------------------------------------------- Anthropic


def test_anthropic_cut_off_answer_is_not_taken_as_an_answer(
    caplog: pytest.LogCaptureFixture,
) -> None:
    a = AnthropicAnalyzer(api_key="key", model="claude-haiku-4-5", prompt="p")
    with caplog.at_level(logging.WARNING):
        text = a._extract_anthropic_response_text(
            _anthropic_response(_CUT_OFF, "max_tokens")
        )
    assert text == ""
    assert "cut off" in caplog.text
    assert a._last_completion_tokens == 512


def test_anthropic_complete_json_at_the_limit_is_kept() -> None:
    a = AnthropicAnalyzer(api_key="key", model="claude-haiku-4-5", prompt="p")
    assert (
        a._extract_anthropic_response_text(_anthropic_response(_WHOLE, "max_tokens"))
        == _WHOLE
    )


def test_anthropic_end_turn_keeps_the_text() -> None:
    a = AnthropicAnalyzer(api_key="key", model="claude-haiku-4-5", prompt="p")
    assert (
        a._extract_anthropic_response_text(_anthropic_response(_CUT_OFF, "end_turn"))
        == _CUT_OFF
    )


# ---------------------------------------------------------------- Ollama


def _ollama_reply(content: str, done_reason: str) -> AsyncMock:
    resp = AsyncMock()
    resp.status = 200
    resp.json = AsyncMock(
        return_value={
            "message": {"content": content},
            "done_reason": done_reason,
            "prompt_eval_count": 10,
            "eval_count": 20,
        }
    )
    resp.__aenter__ = AsyncMock(return_value=resp)
    resp.__aexit__ = AsyncMock(return_value=False)
    return resp


def _ollama(reply: AsyncMock) -> ClipAnalyzer:
    a = ClipAnalyzer(ollama_url="http://localhost:11434", model="llava:7b", prompt="p")
    session = MagicMock()
    session.closed = False
    session.post = MagicMock(return_value=reply)
    a._session = session
    return a


async def test_ollama_cut_off_answer_is_not_taken_as_an_answer(
    caplog: pytest.LogCaptureFixture,
) -> None:
    a = _ollama(_ollama_reply(_CUT_OFF, "length"))
    with caplog.at_level(logging.WARNING):
        assert await a.call_ollama([_FAKE_JPEG], "Analyze") == ""
    assert "cut off" in caplog.text
    assert a._last_completion_tokens == 20


async def test_ollama_whole_answer_at_the_limit_is_kept() -> None:
    a = _ollama(_ollama_reply(_WHOLE, "length"))
    assert await a.call_ollama([_FAKE_JPEG], "Analyze") == _WHOLE


async def test_ollama_normal_stop_keeps_the_text() -> None:
    a = _ollama(_ollama_reply(_CUT_OFF, "stop"))
    assert await a.call_ollama([_FAKE_JPEG], "Analyze") == _CUT_OFF


# ------------------------------------------------------------ SDK timeout


def test_openai_client_does_not_wait_the_sdk_default_ten_minutes() -> None:
    a = OpenAIAnalyzer(api_key="key", model="gpt-4o", prompt="p")
    assert a._get_client().timeout == _SDK_TIMEOUT_SECONDS == 120.0


def test_anthropic_client_does_not_wait_the_sdk_default_ten_minutes() -> None:
    a = AnthropicAnalyzer(api_key="key", model="claude-haiku-4-5", prompt="p")
    assert a._get_client().timeout == _SDK_TIMEOUT_SECONDS


# ------------------------------------------------------------ NaN confidence


@pytest.mark.parametrize("raw", ["NaN", '"nan"'])
def test_a_nan_confidence_is_not_read_as_full_confidence(raw: str) -> None:
    suspicious, confidence, description = BaseAnalyzer._try_parse_json(
        f'{{"suspicious": true, "confidence": {raw}, "description": "x"}}'
    )
    assert (suspicious, confidence, description) == (True, 0.0, "x")


def test_an_out_of_range_confidence_is_still_clamped() -> None:
    _, high, _ = BaseAnalyzer._try_parse_json(
        '{"suspicious": true, "confidence": 85, "description": "x"}'
    )
    _, low, _ = BaseAnalyzer._try_parse_json(
        '{"suspicious": true, "confidence": -2, "description": "x"}'
    )
    assert (high, low) == (1.0, 0.0)


# ------------------------------------------- room for a model that thinks


@pytest.mark.parametrize(
    "model",
    [
        "claude-opus-5",
        "claude-opus-5-5",
        "claude-opus-5-6",
        "claude-sonnet-5",
        "claude-sonnet-5-6",
        "claude-haiku-5-5",
        "claude-fable-5-2",
        "claude-mythos-5-2",
        # A model released after this list was written gets the room too.
        "claude-opus-6",
    ],
)
def test_anthropic_model_that_thinks_has_room_on_top_of_its_answer(
    model: str,
) -> None:
    """Thinking counts against max_tokens, so 512 alone cuts the answer off."""
    a = AnthropicAnalyzer(api_key="key", model=model, prompt="p")
    assert a._build_anthropic_create_kwargs([], "p")["max_tokens"] == 4608


@pytest.mark.parametrize(
    "model",
    [
        "claude-haiku-4-5",
        "claude-haiku-4-5-20251001",
        "claude-sonnet-4-5",
        "claude-sonnet-4-6",
        "claude-opus-4-8",
        "claude-opus-4-20250514",
        "claude-3-haiku-20240307",
        "claude-3-5-sonnet-20241022",
    ],
)
def test_anthropic_model_that_does_not_think_keeps_the_small_cap(model: str) -> None:
    a = AnthropicAnalyzer(api_key="key", model=model, prompt="p")
    assert a._build_anthropic_create_kwargs([], "p")["max_tokens"] == 512
