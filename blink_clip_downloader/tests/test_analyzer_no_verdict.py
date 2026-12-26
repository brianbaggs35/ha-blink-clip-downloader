"""A complete JSON answer that states no verdict is a failed analysis (BCD-240).

``{}`` or an error object is well formed and says neither "suspicious" nor
"clear", and was saved as clear.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from blink_downloader.analyzer import ClipAnalyzer
from blink_downloader.analyzer.verdict_text import NO_DESCRIPTION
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
    "response",
    [
        "{}",
        "```json\n{}\n```",
        '{"error": "rate limited"}',
        '{"confidence": 0.9}',
        '{"suspicious": null}',
        '{"suspicious": "maybe", "confidence": 0.9}',
        'Here is the result: {"status": "ok"}',
    ],
)
def test_json_with_no_verdict_is_not_read_as_clear(response: str) -> None:
    analyzer = _analyzer()
    with pytest.raises(RuntimeError, match="gives no verdict"):
        analyzer.parse_response(response)


@pytest.mark.parametrize(
    "response",
    [
        '{"summary": "A theft is under way."}',
        '{"is_suspicious": true}',
        '{"error": "trespassing check failed"}',
    ],
)
def test_json_under_other_names_that_names_a_keyword_still_flags(
    response: str,
) -> None:
    assert _analyzer().parse_response(response)[0] is True


@pytest.mark.parametrize(
    ("response", "confidence", "summary"),
    [
        ('{"suspicious": false}', 0.0, NO_DESCRIPTION),
        ('{"suspicious": "False", "confidence": 0.9}', 0.9, NO_DESCRIPTION),
        (
            '{"suspicious": false, "confidence": 0.9, "description": "A cat."}',
            0.9,
            "A cat.",
        ),
    ],
)
def test_a_real_clear_verdict_is_still_saved(
    response: str, confidence: float, summary: str
) -> None:
    assert _analyzer().parse_response(response) == (False, confidence, summary)


def test_a_clear_verdict_nested_in_another_object_is_still_read() -> None:
    result = _analyzer().parse_response('{"result": {"suspicious": false}}')
    assert result[:2] == (False, 0.0)


async def test_one_frame_with_no_verdict_stops_the_others_clearing_the_clip() -> None:
    analyzer = _analyzer()
    clear = '{"suspicious": false, "confidence": 0.9, "description": "A cat."}'
    with patch.object(analyzer, "_call_model", AsyncMock(side_effect=[clear, "{}"])):
        result = await analyzer._analyze_sequentially([_FAKE_JPEG] * 2, "prompt")
    assert result == ("", None)


async def test_a_frame_with_no_verdict_does_not_hide_a_suspicious_one() -> None:
    analyzer = _analyzer()
    alarm = '{"suspicious": true, "confidence": 0.9, "description": "A man."}'
    with patch.object(
        analyzer, "_call_model", AsyncMock(side_effect=['{"error": "busy"}', alarm])
    ):
        response, _ = await analyzer._analyze_sequentially([_FAKE_JPEG] * 2, "p")
    assert response == alarm


async def test_analyze_clip_fails_instead_of_saving_an_empty_object() -> None:
    analyzer = _analyzer()
    with (
        patch.object(analyzer, "extract_frames", AsyncMock(return_value=[_FAKE_JPEG])),
        patch.object(analyzer, "_call_model", AsyncMock(return_value="{}")),
        pytest.raises(RuntimeError, match="gives no verdict"),
    ):
        await analyzer.analyze_clip("clip-1", "/tmp/clip.mp4", "Front")
