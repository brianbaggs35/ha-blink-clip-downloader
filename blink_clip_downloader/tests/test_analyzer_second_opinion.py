"""The second model's answer when it is not the verdict asked for.

BCD-233: not JSON at all. BCD-236: JSON that says nothing either way.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from blink_downloader.analyzer import AnthropicAnalyzer, ClipAnalyzer
from blink_downloader.config import _DEFAULT_SUSPICIOUS_KEYWORDS

_CLEAR = '{"suspicious": false, "confidence": 0.9, "description": "Cat"}'
_ALARM = '{"suspicious": true, "confidence": 0.8, "description": "Man at the car"}'
_PROSE_ALARM = "Someone is attempting a break-in; this is theft of the parked car."
_PROSE_CALM = "A person walks past the car. No sign of theft or a break-in."
_CUT_OFF_ALARM = '{"suspicious": true, "confidence": 0.9, "description": "A man'
_CUT_OFF = '{"description": "Theft of the'


def _tiers(
    first: str, second: str, *, protected: bool
) -> tuple[ClipAnalyzer, AsyncMock]:
    """A first-tier analyzer answering *first*, with a second answering *second*."""
    analyzer = ClipAnalyzer(
        ollama_url="http://localhost:11434",
        model="llava",
        prompt="test",
        car_description="silver sedan" if protected else "",
        suspicious_keywords=list(_DEFAULT_SUSPICIOUS_KEYWORDS),
    )
    analyzer._call_model = AsyncMock(return_value=first)  # type: ignore[method-assign]
    tier2 = AnthropicAnalyzer(api_key="key", model="claude-opus-4-5", prompt="test")
    call = AsyncMock(return_value=second)
    tier2._call_model = call  # type: ignore[method-assign]
    analyzer.set_escalation_analyzer(tier2)
    return analyzer, call


async def _verdict(first: str, second: str, *, protected: bool) -> str:
    analyzer, _ = _tiers(first, second, protected=protected)
    return await analyzer._call_model_with_escalation([b"frame"], "prompt")


@pytest.mark.parametrize("first", [_CLEAR, _PROSE_CALM])
@pytest.mark.parametrize("second", [_PROSE_ALARM, _CUT_OFF_ALARM])
async def test_a_second_opinions_alarm_wins_on_a_protected_camera(
    first: str, second: str
) -> None:
    analyzer, _ = _tiers(first, second, protected=True)

    result = await analyzer._call_model_with_escalation([b"frame"], "prompt")

    assert result == second
    assert analyzer.parse_response(result)[0] is True
    assert analyzer._last_escalation_provider == "anthropic"


@pytest.mark.parametrize("first", [_ALARM, _PROSE_ALARM, _CUT_OFF_ALARM])
@pytest.mark.parametrize("second", [_PROSE_CALM, _CUT_OFF, '{"suspicious": false', ""])
@pytest.mark.parametrize("protected", [True, False])
async def test_an_answer_that_is_not_whole_json_never_clears_a_flag(
    first: str, second: str, protected: bool
) -> None:
    assert await _verdict(first, second, protected=protected) == first


_NO_VERDICT = [
    "{}",
    '{"error": "rate limited"}',
    '{"description": "A cat on the path"}',
    '{"suspicious": null}',
    '{"suspicious": "unsure", "description": "Hard to tell"}',
    '{"result": {"suspicious": false}}',
]


@pytest.mark.parametrize("second", _NO_VERDICT)
@pytest.mark.parametrize("protected", [True, False])
async def test_a_second_opinion_with_no_verdict_never_clears_a_flag(
    second: str, protected: bool, caplog: pytest.LogCaptureFixture
) -> None:
    analyzer, _ = _tiers(_ALARM, second, protected=protected)

    result = await analyzer._call_model_with_escalation([b"frame"], "prompt")

    assert result == _ALARM
    assert "no verdict" in caplog.text


@pytest.mark.parametrize(
    "second",
    [
        _CLEAR,
        '{"suspicious": false}',
        '{"suspicious": "False", "description": "Cat"}',
        '{"suspicious": "no", "description": "Cat"}',
        '{"suspicious": 0, "description": "Cat"}',
    ],
)
async def test_a_second_opinion_that_states_clear_still_clears_a_flag(
    second: str,
) -> None:
    analyzer, _ = _tiers(_ALARM, second, protected=False)

    result = await analyzer._call_model_with_escalation([b"frame"], "prompt")

    assert result == second
    assert analyzer.parse_response(result)[0] is False


@pytest.mark.parametrize("protected", [True, False])
async def test_a_second_opinion_of_yes_keeps_the_flag(protected: bool) -> None:
    second = '{"suspicious": "yes", "description": "Man forcing the door"}'
    analyzer, _ = _tiers(_ALARM, second, protected=protected)

    result = await analyzer._call_model_with_escalation([b"frame"], "prompt")

    assert analyzer.parse_response(result)[0] is True


@pytest.mark.parametrize("second", [_PROSE_CALM, _CUT_OFF])
async def test_a_second_opinion_with_no_alarm_leaves_a_clear_clip_alone(
    second: str,
) -> None:
    assert await _verdict(_CLEAR, second, protected=True) == _CLEAR


async def test_two_alarms_keep_the_first_answer() -> None:
    assert await _verdict(_PROSE_ALARM, _ALARM, protected=True) == _PROSE_ALARM


async def test_a_plain_text_alarm_is_sent_for_a_second_opinion() -> None:
    """On other cameras it is confirmed or refuted like any suspicious answer."""
    analyzer, second = _tiers(_PROSE_ALARM, _CLEAR, protected=False)

    result = await analyzer._call_model_with_escalation([b"frame"], "prompt")

    second.assert_awaited_once()
    assert result == _CLEAR


@pytest.mark.parametrize("first", [_PROSE_CALM, _CUT_OFF])
async def test_no_second_opinion_without_an_alarm_on_other_cameras(first: str) -> None:
    analyzer, second = _tiers(first, _ALARM, protected=False)

    assert await analyzer._call_model_with_escalation([b"frame"], "prompt") == first
    second.assert_not_awaited()
