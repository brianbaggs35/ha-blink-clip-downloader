"""A JSON answer that describes the clip but states no verdict (BCD-255).

It was saved as clear whatever the description said.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from blink_downloader.analyzer import ClipAnalyzer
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
        '{"description": "A person forces the front door.", "confidence": 0.9}',
        '{"suspicious": "unsure", "description": "A person forces the front door."}',
        '{"suspicious": null, "description": "A cat on the path."}',
        '{"description": "A car parks. No suspicious activity."}',
    ],
)
def test_a_description_with_no_verdict_is_not_read_as_clear(response: str) -> None:
    analyzer = _analyzer()
    with pytest.raises(RuntimeError, match="gives no verdict"):
        analyzer.parse_response(response)


@pytest.mark.parametrize(
    "response",
    [
        '{"description": "A theft from the porch.", "confidence": 0.9}',
        '{"suspicious": "unsure", "description": "A theft from the porch."}',
        'Here is my answer: {"description": "A theft from the porch."}',
    ],
)
def test_a_description_naming_a_keyword_flags_and_is_the_summary(
    response: str,
) -> None:
    result = _analyzer().parse_response(response)
    assert result == (True, 0.3, "A theft from the porch.")


@pytest.mark.parametrize(
    ("word", "suspicious"), [("yes.", True), ("true.", True), ("no.", False)]
)
def test_a_verdict_followed_by_a_full_stop_is_still_read(
    word: str, suspicious: bool
) -> None:
    response = f'{{"suspicious": "{word}", "description": "A man at the door."}}'
    result = _analyzer().parse_response(response)
    assert result[0] is suspicious
    assert result[2] == "A man at the door."


def test_no_confidence_of_the_models_own_without_a_verdict() -> None:
    response = '{"description": "A theft.", "confidence": 0.9}'
    assert ClipAnalyzer._model_confidence(response) is None


async def test_one_such_frame_stops_the_others_clearing_the_clip() -> None:
    analyzer = _analyzer()
    clear = '{"suspicious": false, "confidence": 0.9, "description": "A cat."}'
    unsure = '{"description": "Somebody at the door."}'
    with patch.object(analyzer, "_call_model", AsyncMock(side_effect=[clear, unsure])):
        result = await analyzer._analyze_sequentially([_FAKE_JPEG] * 2, "prompt")
    assert result == ("", None)


async def test_a_clear_frame_does_not_hide_one_whose_description_alarms() -> None:
    analyzer = _analyzer()
    clear = '{"suspicious": false, "confidence": 0.9, "description": "A cat."}'
    alarm = '{"description": "A theft from the porch."}'
    with patch.object(analyzer, "_call_model", AsyncMock(side_effect=[clear, alarm])):
        response, _ = await analyzer._analyze_sequentially([_FAKE_JPEG] * 2, "p")
    assert response == alarm


async def test_analyze_clip_fails_instead_of_saving_a_clear_clip() -> None:
    analyzer = _analyzer()
    answer = '{"description": "A person forces the front door."}'
    with (
        patch.object(analyzer, "extract_frames", AsyncMock(return_value=[_FAKE_JPEG])),
        patch.object(analyzer, "_call_model", AsyncMock(return_value=answer)),
        pytest.raises(RuntimeError, match="gives no verdict"),
    ):
        await analyzer.analyze_clip("clip-1", "/tmp/clip.mp4", "Front")
