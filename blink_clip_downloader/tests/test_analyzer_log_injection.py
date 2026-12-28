"""A clip id or camera name holding a line break never reaches the analyzer's
log calls with the break still in it."""

from __future__ import annotations

import json
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from blink_downloader.analyzer import ClipAnalyzer, SecurityLayerSettings
from blink_downloader.security.events import Severity
from blink_downloader.security.pipeline import SecurityOutcome
from blink_downloader.security.scoring import RiskAssessment
from blink_downloader.vision import FaceRecognitionResult, VisionHints

_CLIP_ID = "c1\r\nERROR forged entry"
_CAMERA = "Porch\nERROR forged camera"


def _analyzer(**security: Any) -> ClipAnalyzer:
    return ClipAnalyzer(
        ollama_url="http://localhost:11434",
        model="llava",
        prompt="p",
        frame_strategy="uniform",
        max_frames=1,
        security_settings=SecurityLayerSettings(**security),
    )


def _outside_args(caplog: pytest.LogCaptureFixture, start: str) -> tuple[str, str]:
    """The clip id and camera passed to the one log call beginning with *start*."""
    (record,) = [r for r in caplog.records if str(r.msg).startswith(start)]
    assert isinstance(record.args, tuple)
    return str(record.args[0]), str(record.args[1])


def _assert_one_line(caplog: pytest.LogCaptureFixture, start: str) -> None:
    assert _outside_args(caplog, start) == (
        "c1\\r\\nERROR forged entry",
        "Porch\\nERROR forged camera",
    )


async def _analyze(analyzer: ClipAnalyzer, *, suspicious: bool) -> None:
    proc = AsyncMock()
    proc.communicate = AsyncMock(return_value=(b"\xff\xd8frame\xff\xd9", b""))
    proc.returncode = 0
    analyzer._call_model = AsyncMock(  # type: ignore[method-assign]
        return_value=json.dumps(
            {"suspicious": suspicious, "confidence": 0.8, "description": "A person."}
        )
    )
    with patch("asyncio.create_subprocess_exec", return_value=proc):
        await analyzer.analyze_clip("/clips/test.mp4", _CLIP_ID, _CAMERA)


async def test_the_bypass_and_summary_lines_stay_on_one_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    analyzer = _analyzer()
    pipeline = MagicMock()
    pipeline.process_clip = AsyncMock(
        return_value=VisionHints(
            face_recognition=FaceRecognitionResult(approved_names=["Brian"])
        )
    )
    analyzer.attach_vision_pipeline(pipeline)

    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"):
        await _analyze(analyzer, suspicious=True)

    _assert_one_line(caplog, "Face-recognition bypass cleared")
    _assert_one_line(caplog, "Analyzed clip=")


async def test_the_risk_override_line_stays_on_one_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    outcome = SecurityOutcome()
    outcome.assessment = RiskAssessment(score=88.0, severity=Severity.CRITICAL)
    with (
        patch.object(ClipAnalyzer, "_assess_security", return_value=outcome),
        caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"),
    ):
        await _analyze(_analyzer(), suspicious=False)

    _assert_one_line(caplog, "Risk override flagged")


@pytest.mark.parametrize(
    ("confidence", "start"),
    [
        (None, "Routine door use not applied to clip=%r camera=%r: the model gave"),
        (0.99, "Routine door use not applied to clip=%r camera=%r: the model was"),
        (0.5, "Routine door use cleared"),
    ],
)
def test_the_routine_door_lines_stay_on_one_line(
    caplog: pytest.LogCaptureFixture, confidence: float | None, start: str
) -> None:
    analyzer = _analyzer(routine_door_use=True)

    with (
        patch("blink_downloader.analyzer.base.routine_door_visit"),
        caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"),
    ):
        analyzer._routine_visit_clears(MagicMock(), None, confidence, _CLIP_ID, _CAMERA)

    _assert_one_line(caplog, start)
