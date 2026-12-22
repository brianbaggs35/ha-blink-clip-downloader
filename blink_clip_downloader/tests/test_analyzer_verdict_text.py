"""Answers that are not the clean JSON verdict asked for (BCD-157): prose that
denies a keyword, and JSON that was cut off or has no description.

The dangerous mistake is reading a report of something happening as a denial of
it, so the "still counts" cases matter more than the "denied" ones.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from blink_downloader.analyzer import ClipAnalyzer
from blink_downloader.analyzer.anthropic_provider import AnthropicAnalyzer
from blink_downloader.analyzer.moondream_provider import MoondreamCloudAnalyzer
from blink_downloader.analyzer.verdict_text import (
    NO_DESCRIPTION,
    asserted_keywords,
    looks_like_json,
    recover_verdict,
)
from blink_downloader.config import _DEFAULT_SUSPICIOUS_KEYWORDS

_FAKE_JPEG = b"\xff\xd8\xff" + b"\x00" * 10 + b"\xff\xd9"


def _analyzer() -> ClipAnalyzer:
    return ClipAnalyzer(
        ollama_url="http://localhost:11434",
        model="llava",
        prompt="test",
        suspicious_keywords=list(_DEFAULT_SUSPICIOUS_KEYWORDS),
    )


@pytest.mark.parametrize(
    ("response", "confidence"),
    [
        ('{"suspicious": false, "summary": "A person', 0.0),
        ('{"suspicious": false, "confidence": 0.9}', 0.9),
        ("The clip is not suspicious.", 0.1),
        ("No signs of theft or suspicious behaviour.", 0.1),
    ],
)
def test_the_reported_answers_are_not_suspicious(
    response: str, confidence: float
) -> None:
    assert _analyzer().parse_response(response)[:2] == (False, confidence)


@pytest.mark.parametrize(
    "text",
    [
        "No suspicious activity was observed.",
        "There are no signs of a break-in or vandalism.",
        "The footage does not show any suspicious behaviour.",
        "I do not see anything suspicious.",
        "No indication of theft, trespassing or vandalism.",
        "No signs of theft, vandalism, or suspicious behaviour.",
        "Nothing here is suspicious.",
        "This does not appear to be suspicious.",
        "It isn't suspicious at all.",
        "It cannot be considered suspicious.",
        "Non-suspicious activity.",
        "An unsuspicious visit.",
        "Theft: no. Vandalism: none.",
        "Suspicious activity: none",
        "Suspicious behaviour was not detected.",
        "Vandalism is absent.",
        "Theft has not been observed.",
        "No theft, vandalism, intruder, or trespassing.",
        "Neither theft nor vandalism occurred.",
        "A driver drops a parcel; no suspicious activity.",
        "Nothing suspicious. No intruders or break-ins were seen.",
    ],
)
def test_a_denied_keyword_does_not_count(text: str) -> None:
    assert asserted_keywords(text, _DEFAULT_SUSPICIOUS_KEYWORDS) == []


@pytest.mark.parametrize(
    "text",
    [
        "A person is trying to break into the car. This is theft.",
        "This is not a resident but an intruder.",
        "Not a resident, this is an intruder.",
        "Without permission, the man is trespassing.",
        "Without a doubt this is theft.",
        "No, this is suspicious.",
        "No question, this is a break-in.",
        "Nothing is stopping this intruder.",
        "Not only suspicious, it is theft.",
        "He is not wearing a uniform and appears suspicious.",
        "No one is home and the intruder enters.",
        "It is not clear whether this is theft.",
        "You cannot rule out theft.",
        "No package delivery, suspicious behaviour.",
        "This is not normal; it looks like vandalism.",
        "A person who should not be there is trespassing.",
        "The man does not live here and is trespassing.",
        "This is nothing other than theft.",
        "This is none other than an intruder.",
        "He shows no hesitation in this act of vandalism.",
        "Suspicious: no doubt about it.",
        "A suspicious man was not identified.",
        "The intruder was not seen leaving.",
        "The intruder is not visible in the last frame.",
        "No theft yet. Then an intruder forces the door.",
    ],
)
def test_an_asserted_keyword_still_counts(text: str) -> None:
    assert asserted_keywords(text, _DEFAULT_SUSPICIOUS_KEYWORDS) != []


def test_one_assertion_is_enough_among_denials() -> None:
    text = "No theft was seen. The man's behaviour is suspicious."
    assert asserted_keywords(text, _DEFAULT_SUSPICIOUS_KEYWORDS) == ["suspicious"]


def test_custom_and_empty_keywords() -> None:
    assert asserted_keywords("No person in view.", ["person"]) == []
    assert asserted_keywords("A person is at the car.", ["person"]) == ["person"]
    assert asserted_keywords("Anything at all", []) == []
    assert asserted_keywords("Anything at all", [""]) == []
    assert asserted_keywords("No forced entry.", ["forced entry"]) == []


@pytest.mark.parametrize(
    ("response", "verdict"),
    [
        ('{"suspicious": true', (True, 0.0, "")),
        ("{suspicious: 'yes', confidence: .8", (True, 0.8, "")),
        ('{"suspicious": "False", "confidence": "7"', (False, 1.0, "")),
        (
            '{"suspicious": true, "confidence": 0.9, "description": "A \\"man\\" at',
            (True, 0.9, 'A "man" at'),
        ),
        (
            '{"suspicious": true, "description": "Cut in an escape \\u00',
            (True, 0.0, "Cut in an escape \\u00"),
        ),
        ("**Suspicious:** No\nNo theft.", (False, 0.0, "")),
        ('{"suspicious": false}\n{"suspicious": true}', (True, 0.0, "")),
    ],
)
def test_recover_verdict(response: str, verdict: tuple[bool, float, str]) -> None:
    assert recover_verdict(response) == verdict


@pytest.mark.parametrize(
    "response",
    [
        "A person walks past.",
        '{"suspicious": tr',
        "Anything touching the car means suspicious=true.",
        "suspicious: true if anyone touches the car",
    ],
)
def test_no_verdict_to_recover(response: str) -> None:
    assert recover_verdict(response) is None


@pytest.mark.parametrize(
    "response",
    ['{"descr', '```json\n{"suspicious": tr', 'Here it is: {"summary": "x'],
)
def test_answers_meant_as_json(response: str) -> None:
    assert looks_like_json(response)


@pytest.mark.parametrize(
    "response", ["A person {maybe two} walks past.", "The door is open."]
)
def test_answers_not_meant_as_json(response: str) -> None:
    assert not looks_like_json(response)


def test_cut_off_suspicious_true_is_still_suspicious() -> None:
    suspicious, confidence, summary = _analyzer().parse_response(
        '{"suspicious": true, "confidence": 0.9, "description": "A man forces the'
    )
    assert (suspicious, confidence, summary) == (True, 0.9, "A man forces the")


def test_cut_off_suspicious_true_without_a_confidence_gets_a_derived_one() -> None:
    suspicious, confidence, summary = _analyzer().parse_response('{"suspicious": true')
    assert suspicious is True
    assert confidence > 0.0
    assert summary == NO_DESCRIPTION


def test_a_prose_verdict_line_keeps_the_prose_as_its_summary() -> None:
    result = _analyzer().parse_response("Suspicious: no\nA cat crosses the lawn.")
    assert result == (False, 0.0, "Suspicious: no\nA cat crosses the lawn.")


def test_complete_json_without_a_description_keeps_the_models_confidence() -> None:
    response = '{"suspicious": true, "confidence": 0.6}'
    assert _analyzer().parse_response(response) == (True, 0.6, NO_DESCRIPTION)
    assert ClipAnalyzer._model_confidence(response) == 0.6


def test_a_recovered_confidence_does_not_count_as_the_models_own() -> None:
    """Routine door use lowers a verdict only on a confidence from a whole
    answer."""
    assert (
        ClipAnalyzer._model_confidence('{"suspicious": true, "confidence": 0.6') is None
    )


@pytest.mark.parametrize(
    "response", ['{"suspicious": tr', '{"description": "A man breaking in']
)
def test_json_with_no_readable_verdict_is_a_failed_parse(response: str) -> None:
    analyzer = _analyzer()
    with pytest.raises(RuntimeError, match="cut off or malformed"):
        analyzer.parse_response(response)


async def test_an_unreadable_answer_fails_the_clip() -> None:
    analyzer = _analyzer()
    proc = AsyncMock()
    proc.communicate = AsyncMock(return_value=(_FAKE_JPEG, b""))
    proc.returncode = 0
    analyzer._call_model = AsyncMock(return_value='{"suspicious": ')  # type: ignore[method-assign]

    with (
        patch("asyncio.create_subprocess_exec", return_value=proc),
        pytest.raises(RuntimeError, match="gave no verdict"),
    ):
        await analyzer.analyze_clip("/clips/test.mp4", "clip1", "Front Door")


async def test_sequential_frames_rank_a_cut_off_alarm_over_a_clear_one() -> None:
    analyzer = _analyzer()
    clear = '{"suspicious": false, "confidence": 0.9, "description": "Empty"}'
    cut_off = '{"suspicious": true, "confidence": 0.8, "description": "A man'
    analyzer._call_model = AsyncMock(side_effect=[clear, cut_off])  # type: ignore[method-assign]

    response, _ = await analyzer._analyze_sequentially([b"1", b"2"], "prompt")

    assert response == cut_off


async def test_a_cut_off_alarm_is_escalated() -> None:
    analyzer = _analyzer()
    analyzer._call_model = AsyncMock(return_value='{"suspicious": true')  # type: ignore[method-assign]
    second = AnthropicAnalyzer(api_key="key", model="claude-opus-4-5", prompt="test")
    answer = '{"suspicious": false, "confidence": 0.9, "description": "A cat"}'
    second._call_model = AsyncMock(return_value=answer)  # type: ignore[method-assign]
    analyzer.set_escalation_analyzer(second)

    result = await analyzer._call_model_with_escalation([_FAKE_JPEG], "prompt")

    second._call_model.assert_awaited_once()
    assert result == answer


async def test_moondream_keeps_a_prose_frame_until_a_verdict_arrives() -> None:
    analyzer = MoondreamCloudAnalyzer(api_key="key", prompt="test")
    verdict = '{"suspicious": false, "confidence": 0.9}'
    analyzer._analyze_one_moondream_frame = AsyncMock(  # type: ignore[method-assign]
        side_effect=[("result", "A person."), ("result", verdict)]
    )
    with patch("asyncio.sleep", new_callable=AsyncMock):
        assert await analyzer._call_model([b"1", b"2"], "prompt") == verdict
