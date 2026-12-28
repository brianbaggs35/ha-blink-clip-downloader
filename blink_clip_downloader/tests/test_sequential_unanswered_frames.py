"""Under the ``sequential`` strategy, a frame that got no answer was never looked
at, so the other frames must not clear the clip (BCD-188).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from blink_downloader.analysis_queue import AnalysisQueue
from blink_downloader.analyzer import (
    AnthropicAnalyzer,
    BaseAnalyzer,
    ClipAnalyzer,
    HuggingFaceAnalyzer,
    MoondreamCloudAnalyzer,
    MoondreamLocalAnalyzer,
    OllamaCloudAnalyzer,
    OpenAIAnalyzer,
    ReplicateAnalyzer,
)

_JPEG = b"\xff\xd8\xff\xe0one\xff\xd9"
_JPEG_2 = b"\xff\xd8\xff\xe0two\xff\xd9"
_SUSPICIOUS = '{"suspicious": true, "confidence": 0.9, "description": "Forcing door"}'
_CLEAR = '{"suspicious": false, "confidence": 0.9, "description": "Walking past"}'
_CUT_OFF = '{"confidence": 0.8, "description": "A person'


def _ollama() -> ClipAnalyzer:
    return ClipAnalyzer(
        ollama_url="http://localhost:11434",
        model="llava",
        prompt="p",
        frame_strategy="sequential",
    )


_PROVIDERS = {
    "ollama": _ollama,
    "ollama_cloud": lambda: OllamaCloudAnalyzer(
        api_key="key", model="llava", prompt="p", frame_strategy="sequential"
    ),
    "moondream_cloud": lambda: MoondreamCloudAnalyzer(
        api_key="key", prompt="p", frame_strategy="sequential"
    ),
    "moondream_local": lambda: MoondreamLocalAnalyzer(
        prompt="p", frame_strategy="sequential"
    ),
    "anthropic": lambda: AnthropicAnalyzer(
        api_key="key",
        model="claude-opus-4-5",
        prompt="p",
        frame_strategy="sequential",
    ),
    "openai": lambda: OpenAIAnalyzer(
        api_key="key", model="gpt-4o", prompt="p", frame_strategy="sequential"
    ),
    "huggingface": lambda: HuggingFaceAnalyzer(
        api_key="key", model="org/model", prompt="p", frame_strategy="sequential"
    ),
    "replicate": lambda: ReplicateAnalyzer(
        api_key="key", model="owner/name", prompt="p", frame_strategy="sequential"
    ),
}


def _answers(analyzer: BaseAnalyzer, *answers: str) -> AsyncMock:
    call = AsyncMock(side_effect=list(answers))
    analyzer._call_model = call  # type: ignore[method-assign]
    return call


def _ffmpeg_with_two_frames() -> Any:
    process = AsyncMock()
    process.communicate = AsyncMock(return_value=(_JPEG + _JPEG_2, b""))
    process.returncode = 0
    return patch("asyncio.create_subprocess_exec", return_value=process)


@pytest.mark.parametrize("provider", list(_PROVIDERS))
@pytest.mark.parametrize(
    "answers", [("", _CLEAR), (_CLEAR, ""), (_CUT_OFF, _CLEAR), (_CLEAR, _CUT_OFF)]
)
async def test_an_unanswered_frame_stops_the_clip_being_cleared(
    provider: str, answers: tuple[str, str]
) -> None:
    analyzer = _PROVIDERS[provider]()
    _answers(analyzer, *answers)

    assert await analyzer._generate_response([_JPEG, _JPEG_2], "p") == ""


@pytest.mark.parametrize("provider", list(_PROVIDERS))
@pytest.mark.parametrize("answers", [("", _SUSPICIOUS), (_SUSPICIOUS, _CUT_OFF)])
async def test_a_suspicious_frame_is_still_reported(
    provider: str, answers: tuple[str, str]
) -> None:
    analyzer = _PROVIDERS[provider]()
    _answers(analyzer, *answers)

    assert await analyzer._generate_response([_JPEG, _JPEG_2], "p") == _SUSPICIOUS


async def test_every_frame_answered_still_clears_the_clip() -> None:
    analyzer = _ollama()
    _answers(analyzer, _CLEAR, _CLEAR)

    assert await analyzer._generate_response([_JPEG, _JPEG_2], "p") == _CLEAR


async def test_one_clips_unanswered_frame_does_not_affect_the_next() -> None:
    analyzer = _ollama()
    _answers(analyzer, "", _CLEAR, _CLEAR, _CLEAR)

    assert await analyzer._generate_response([_JPEG, _JPEG_2], "p") == ""
    assert await analyzer._generate_response([_JPEG, _JPEG_2], "p") == _CLEAR


@pytest.mark.parametrize(
    ("answers", "reason"),
    [
        (("", _CLEAR), "returned an empty response"),
        ((_CUT_OFF, _CLEAR), "cut off or malformed and gave no verdict"),
        ((_CUT_OFF, _CUT_OFF), "cut off or malformed and gave no verdict"),
    ],
)
async def test_the_queue_records_why_and_saves_no_verdict(
    answers: tuple[str, str], reason: str
) -> None:
    analyzer = _ollama()
    _answers(analyzer, *answers)
    db = AsyncMock()
    db.get_clip.return_value = {"timestamp": "2026-12-22T10:00:00", "duration": 10}
    db.get_anomaly_score.return_value = 0.0
    db.get_prompt_corrections.return_value = []
    db.get_analysis_for_clip.return_value = None
    queue = AnalysisQueue(analyzer, db, dispatcher=None)

    with _ffmpeg_with_two_frames():
        await queue._process_one(
            {"clip_id": "c1", "camera": "Porch", "clip_path": "/clips/c1.mp4"}
        )

    db.save_analysis.assert_not_called()
    db.requeue_for_retry.assert_awaited_once()
    assert reason in db.requeue_for_retry.call_args.kwargs["error"]


def _second_tier(analyzer: BaseAnalyzer, answer: str) -> AsyncMock:
    second = AnthropicAnalyzer(api_key="key", model="claude-opus-4-5", prompt="p")
    call = _answers(second, answer)
    analyzer.set_escalation_analyzer(second)
    return call


async def test_tier_two_cannot_clear_a_clip_with_an_unanswered_frame() -> None:
    """It is only shown the one frame that was flagged."""
    analyzer = _ollama()
    _answers(analyzer, "", _SUSPICIOUS)
    second = _second_tier(analyzer, _CLEAR)

    assert await analyzer._generate_response([_JPEG, _JPEG_2], "p") == ""
    second.assert_awaited_once()


async def test_tier_two_confirming_is_reported_despite_an_unanswered_frame() -> None:
    analyzer = _ollama()
    _answers(analyzer, "", _SUSPICIOUS)
    _second_tier(analyzer, _SUSPICIOUS)

    assert await analyzer._generate_response([_JPEG, _JPEG_2], "p") == _SUSPICIOUS


async def test_tier_two_still_clears_when_every_frame_was_answered() -> None:
    analyzer = _ollama()
    _answers(analyzer, _CLEAR, _SUSPICIOUS)
    _second_tier(analyzer, _CLEAR)

    assert await analyzer._generate_response([_JPEG, _JPEG_2], "p") == _CLEAR
