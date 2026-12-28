"""Who object detection saw that face recognition cannot account for, and the
settings that decide how much a recognized face may do."""

from __future__ import annotations

import io
import json
import logging
import random
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from blink_downloader.analyzer import AnalysisResult, ClipAnalyzer
from blink_downloader.analyzer.people_check import (
    people_in_one_frame,
    unaccounted_people,
)
from blink_downloader.detection_settings import DetectionSettings
from blink_downloader.face_outcomes import FaceTally
from blink_downloader.vision import (
    DetectedObject,
    FaceRecognitionResult,
    VisionHints,
)

_NOBODY: frozenset[str] = frozenset()
_AMY = frozenset({"Amy"})
_BEN = frozenset({"Ben"})


def _clip(
    people: list[int],
    seen: list[frozenset[str]] | None = None,
    *,
    positions: list[int] | None = None,
    confidence: float = 0.8,
    faces_kwargs: dict[str, Any] | None = None,
) -> tuple[VisionHints, FaceRecognitionResult]:
    """A clip with ``people[i]`` people standing apart in sampled frame *i* and
    the names matched in each face frame (*seen*)."""
    detections = [
        DetectedObject(
            "person", confidence, (100.0 * n, 0, 100.0 * n + 40, 120), n + 1, i
        )
        for i, count in enumerate(people)
        for n in range(count)
    ]
    frame_names = seen if seen is not None else [_NOBODY] * len(people)
    faces = FaceRecognitionResult(
        approved_names=sorted(set().union(*frame_names)),
        frame_names=frame_names,
        **(faces_kwargs or {}),
    )
    hints = VisionHints(
        face_recognition=faces,
        detections=detections,
        scan_positions=positions if positions is not None else list(range(len(people))),
    )
    return hints, faces


def _short(
    hints: VisionHints, faces: FaceRecognitionResult, *, strict: bool = True
) -> int | None:
    return unaccounted_people(hints, faces, faces.approved_names, strict=strict)


def test_a_stranger_alone_at_another_moment_is_unaccounted_for() -> None:
    """The reason for the strict check: Amy at the start no longer covers for
    somebody else who turns up later."""
    hints, faces = _clip([1, 0, 1], [_AMY, _NOBODY, _NOBODY])
    assert _short(hints, faces, strict=False) == 0
    assert _short(hints, faces) == 1


def test_one_visit_needs_one_face_somewhere_in_it() -> None:
    hints, faces = _clip([1, 1, 1], [_NOBODY, _AMY, _NOBODY])
    assert _short(hints, faces) == 0


def test_a_face_seen_between_sampled_frames_counts_for_the_stretch() -> None:
    """Faces are matched in more frames than detection samples."""
    hints, faces = _clip([1, 1], [_NOBODY, _AMY, _NOBODY, _NOBODY], positions=[0, 2])
    assert _short(hints, faces) == 0


def test_a_face_outside_the_stretch_does_not_count() -> None:
    # Amy is only seen before the empty frame that ends her stretch.
    hints, faces = _clip(
        [0, 0, 1], [_AMY, _NOBODY, _NOBODY, _NOBODY, _NOBODY], positions=[0, 2, 4]
    )
    assert _short(hints, faces) == 1


def test_a_recognized_face_keeps_the_stretch_going_without_a_person_box() -> None:
    """The detector missing somebody for a frame must not split their visit
    when their face was matched right there."""
    hints, faces = _clip([1, 0, 1], [_AMY, _AMY, _NOBODY])
    assert _short(hints, faces) == 0


def test_a_weak_person_box_keeps_the_stretch_going_but_counts_nobody() -> None:
    hints, faces = _clip([1, 0, 1], [_AMY, _NOBODY, _NOBODY])
    assert hints.detections is not None
    hints.detections.append(DetectedObject("person", 0.3, (0, 0, 40, 120), 9, 1))
    assert _short(hints, faces) == 0


def test_two_people_need_two_names_in_the_same_stretch() -> None:
    together, faces = _clip([2], [_AMY | _BEN])
    assert _short(together, faces) == 0
    apart, faces = _clip([2, 0, 2], [_AMY, _NOBODY, _BEN])
    assert _short(apart, faces) == 1


def test_only_allowed_names_account_for_people() -> None:
    hints, faces = _clip([1], [frozenset({"Nanny"})])
    assert unaccounted_people(hints, faces, ["Amy"], strict=True) == 1


def test_no_confident_person_means_nobody_is_short() -> None:
    hints, faces = _clip([1], confidence=0.4)
    hints.scan_positions = None
    assert _short(hints, faces) == 0
    hints.detections = None
    assert _short(hints, faces) == 0


def test_failed_detection_is_not_the_same_as_nobody_there() -> None:
    hints, faces = _clip([], [_AMY])
    hints.detections = None
    hints.detection_failed = True
    assert _short(hints, faces) is None
    # The older count has no way to tell, and says nobody.
    assert _short(hints, faces, strict=False) == 0


@pytest.mark.parametrize(
    "spoil",
    [
        lambda hints, _faces: setattr(hints, "scan_positions", None),
        lambda _hints, faces: setattr(faces, "frame_names", None),
        lambda hints, _faces: setattr(hints, "scan_positions", [0]),
    ],
    ids=["no-positions", "no-names", "too-few-positions"],
)
def test_what_cannot_be_put_to_a_moment_is_unknown(spoil: Any) -> None:
    hints, faces = _clip([0, 1], [_AMY, _AMY])
    spoil(hints, faces)
    assert _short(hints, faces) is None


def test_a_face_frame_that_was_not_extracted_again_is_no_face() -> None:
    """A wider face resolution can return fewer frames than were sampled."""
    hints, faces = _clip([1, 0, 1], [_AMY])
    assert _short(hints, faces) == 1


def test_the_strict_check_is_never_looser_than_the_older_one() -> None:
    rng = random.Random(224)
    stricter = 0
    for _ in range(1500):
        length = rng.randint(1, 6)
        step = rng.randint(1, 3)
        people = [rng.choice([0, 0, 1, 1, 2, 3]) for _ in range(length)]
        seen = [
            rng.choice([_NOBODY, _NOBODY, _AMY, _BEN, _AMY | _BEN])
            for _ in range(rng.randint(0, length * step))
        ]
        hints, faces = _clip(people, seen, positions=[i * step for i in range(length)])
        old = _short(hints, faces, strict=False)
        new = _short(hints, faces)
        assert old is not None
        assert new is not None
        assert new >= old
        stricter += new > old
    assert stricter > 100


def test_people_in_one_frame_is_the_busiest_frame() -> None:
    hints, _faces = _clip([1, 3, 2])
    assert people_in_one_frame(hints) == 3
    assert people_in_one_frame(VisionHints()) == 0


# ----------------------------------------------------------------------
# The settings, through a whole clip analysis
# ----------------------------------------------------------------------


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(100, 100, 100)).save(buf, format="JPEG")
    return buf.getvalue()


_FLAGGED = json.dumps(
    {"suspicious": True, "confidence": 0.9, "description": "A person at the door."}
)


def _analyzer(**changes: Any) -> ClipAnalyzer:
    analyzer = ClipAnalyzer(
        ollama_url="http://localhost:11434", model="llava", prompt="p"
    )
    analyzer.apply_detection_settings(DetectionSettings(**changes))
    return analyzer


async def _analyze(
    hints: VisionHints, analyzer: ClipAnalyzer
) -> tuple[AnalysisResult, AsyncMock]:
    pipeline = MagicMock()
    pipeline.process_clip = AsyncMock(return_value=hints)
    analyzer.attach_vision_pipeline(pipeline)
    proc = AsyncMock()
    proc.communicate = AsyncMock(return_value=(_jpeg() * 3, b""))
    proc.returncode = 0
    model = AsyncMock(return_value=_FLAGGED)
    analyzer._call_model = model  # type: ignore[method-assign]
    with patch("asyncio.create_subprocess_exec", return_value=proc):
        result = await analyzer.analyze_clip("/clips/test.mp4", "c1", "Porch")
    return result, model


def _household(people: list[int], seen: list[frozenset[str]]) -> VisionHints:
    hints, faces = _clip(people, seen)
    matched = sum(len(names) for names in seen)
    faces.tally = FaceTally(seen=matched, matched=matched)
    hints.recognized_resident_hint = "RESIDENT HINT"
    return hints


async def test_a_recognized_resident_clears_the_flag_by_default() -> None:
    result, model = await _analyze(_household([1], [_AMY]), _analyzer())

    assert result.is_suspicious is False
    assert result.face_bypass_applied is True
    assert result.summary == "Amy at the door."
    assert "RESIDENT HINT" in model.call_args.args[1]


async def test_with_clearing_off_a_face_changes_nothing_but_the_name() -> None:
    analyzer = _analyzer(face_bypass_enabled=False)
    result, model = await _analyze(_household([1], [_AMY]), analyzer)

    assert result.is_suspicious is True
    assert result.face_bypass_applied is False
    assert result.summary == "Amy at the door."
    # The library still says who was recognized.
    assert result.approved_faces_seen is True
    # The model is not told a household member is there.
    assert "RESIDENT HINT" not in model.call_args.args[1]


async def test_a_stranger_at_another_moment_keeps_the_flag_unless_allowed() -> None:
    hints = _household([1, 0, 1], [_AMY, _NOBODY, _NOBODY])
    result, _ = await _analyze(hints, _analyzer())

    assert result.is_suspicious is True
    assert result.approved_faces_seen is False
    assert result.face_outcome == "extra_people"
    assert result.summary == "A person at the door."

    hints = _household([1, 0, 1], [_AMY, _NOBODY, _NOBODY])
    loose, _ = await _analyze(hints, _analyzer(strict_stranger_check=False))
    assert loose.is_suspicious is False
    assert loose.face_outcome == "recognized"


async def test_failed_detection_keeps_the_flag_and_says_why(
    caplog: pytest.LogCaptureFixture,
) -> None:
    hints = _household([], [_AMY])
    hints.detections = None
    hints.detection_failed = True
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"):
        result, _ = await _analyze(hints, _analyzer())

    assert result.is_suspicious is True
    assert result.face_outcome == "unexamined"
    assert "object detection could not check who else was in view" in caplog.text


@pytest.mark.parametrize(("needed", "cleared"), [(1, True), (2, True), (3, False)])
async def test_a_face_can_be_asked_for_in_more_than_one_frame(
    needed: int, cleared: bool, caplog: pytest.LogCaptureFixture
) -> None:
    hints = _household([1, 1, 1], [_AMY, _AMY, _NOBODY])
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"):
        result, _ = await _analyze(hints, _analyzer(min_face_sightings=needed))

    assert result.face_bypass_applied is cleared
    assert ("fewer than the 3 asked for" in caplog.text) is (needed == 3)


async def test_names_can_be_left_out_of_summaries() -> None:
    analyzer = _analyzer(name_people_in_summaries=False)
    result, _ = await _analyze(_household([1], [_AMY]), analyzer)

    assert result.summary == "A person at the door."
    assert result.face_bypass_applied is True
    assert result.face_bypass_names == "Amy"


def test_settings_reach_the_security_layer_and_the_vision_pipeline() -> None:
    analyzer = ClipAnalyzer(
        ollama_url="http://localhost:11434", model="llava", prompt="p"
    )
    pipeline = MagicMock()
    analyzer.attach_vision_pipeline(pipeline)
    analyzer.apply_detection_settings(
        DetectionSettings(
            routine_door_use=True,
            risk_alert_threshold=40,
            ignore_unclear_faces=True,
        )
    )

    assert analyzer._routine_door_use is True
    assert analyzer._risk_alert_threshold == 40
    pipeline.set_ignore_unclear_faces.assert_called_once_with(True)


@pytest.mark.parametrize("enabled", [True, False])
def test_a_face_speaks_for_a_door_visit_only_when_it_may_clear(enabled: bool) -> None:
    analyzer = _analyzer(face_bypass_enabled=enabled, routine_door_use=True)
    faces = FaceRecognitionResult(approved_names=["Amy"], tally=FaceTally(1, 1))
    hints = VisionHints(face_recognition=faces)
    # An anomaly score this high is only allowed beside a recognized face.
    assert analyzer._door_use_applies("Porch", hints, 0.9) is enabled
