"""``ai_routine_door_use_enabled`` through a whole clip analysis.

The rule lowers a verdict without knowing who the person was, so these run
real tracks through the real detector, scorer, narrative and verdict path --
only the AI provider's answer is canned -- and pin both halves: that the
front door's ordinary visits stop alerting, and every way that must not
happen. Each ``test_*_stays_flagged`` is a way for something to be cleared
that should not be.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from blink_downloader.analyzer import AnalysisResult, ClipAnalyzer
from blink_downloader.analyzer.base import SecurityLayerSettings
from blink_downloader.database import ClipDatabase
from blink_downloader.face_outcomes import FaceTally
from blink_downloader.security import (
    ROUTINE_VISIT_MAX_CONFIDENCE,
    Box,
    SecurityEvent,
    SecurityEventType,
    SecurityOutcome,
    Severity,
    Zone,
    build_marked_asset,
    build_tracks,
)
from blink_downloader.vision import FaceRecognitionResult, VisionHints

FRAME = (640.0, 360.0)
INTERVAL = 2.0
DOOR_ZONE = Zone.from_config(
    {"x_min": 0.094, "y_min": 0.333, "x_max": 0.203, "y_max": 0.833}
)

#: A phrase only the routine-visit note carries: its presence and its absence
#: are both checked against the note itself, never against a phrase that could
#: vanish from the prompt for some other reason.
_NOTE = "the shape of ordinary use of a door"


def _person(x: float) -> Box:
    return (x, 150.0, x + 60.0, 300.0)


#: Walks up, is at the door for two sightings, and is not seen again.
_GOING_IN = [400.0, 300.0, 200.0, 110.0, 90.0]
#: Stands at the door for most of the clip.
_LINGERING = [400.0, 300.0] + [110.0] * 8


def _hints(
    xs: list[float],
    *,
    frame_count: int = 14,
    face: FaceRecognitionResult | None = None,
    extra: Sequence[tuple[str, float, Box, int | None, int]] = (),
) -> VisionHints:
    door = build_marked_asset("Porch", "door1", "Front door", "door", DOOR_ZONE, FRAME)
    assert door is not None
    detections = [("person", 0.9, _person(x), 1, i) for i, x in enumerate(xs)]
    hints = VisionHints(face_recognition=face)
    hints.tracks = build_tracks([*detections, *extra], INTERVAL, FRAME)
    hints.frame_size = FRAME
    hints.scan_frame_count = frame_count
    hints.scan_interval = INTERVAL
    hints.marked_assets = [door]
    return hints


def _flagged(confidence: float = 0.6) -> str:
    return json.dumps(
        {
            "suspicious": True,
            "confidence": confidence,
            "description": "A person is working at the door lock.",
        }
    )


def _analyzer(
    *, routine_door_use: bool = True, risk_alert_threshold: int = 75
) -> ClipAnalyzer:
    return ClipAnalyzer(
        ollama_url="http://localhost:11434",
        model="llava",
        prompt="p",
        security_settings=SecurityLayerSettings(
            risk_alert_threshold=risk_alert_threshold,
            routine_door_use=routine_door_use,
        ),
    )


def _jpeg() -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(100, 100, 100)).save(buf, format="JPEG")
    return buf.getvalue()


async def _analyze(
    hints: VisionHints,
    response: str,
    *,
    analyzer: ClipAnalyzer | None = None,
    anomaly_score: float = 0.0,
) -> tuple[AnalysisResult, AsyncMock]:
    a = analyzer or _analyzer()
    pipeline = MagicMock()
    pipeline.process_clip = AsyncMock(return_value=hints)
    a.attach_vision_pipeline(pipeline)
    proc = AsyncMock()
    proc.communicate = AsyncMock(return_value=(_jpeg() * 3, b""))
    proc.returncode = 0
    model = AsyncMock(return_value=response)
    a._call_model = model  # type: ignore[method-assign]
    with patch("asyncio.create_subprocess_exec", return_value=proc):
        result = await a.analyze_clip(
            "/clips/test.mp4", "c1", "Porch", anomaly_score=anomaly_score
        )
    return result, model


def _kinds(result: AnalysisResult) -> set[str]:
    return {str(e.event_type) for e in result.security_events}


# ----------------------------------------------------------------------
# The case this exists for
# ----------------------------------------------------------------------


async def test_an_ordinary_trip_through_the_front_door_is_not_an_alert(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The reported problem: unlocking the door with their back to the
    camera, a flag the model raised while unsure of itself."""
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"):
        result, model = await _analyze(_hints(_GOING_IN), _flagged(0.6))

    assert result.is_suspicious is False
    assert result.routine_visit_applied is True
    assert result.to_dict()["routine_visit_applied"] is True
    # Nothing but the verdict moved: what the model said, and how sure, stand.
    assert result.summary == "A person is working at the door lock."
    assert result.confidence == pytest.approx(0.6)
    assert result.face_bypass_applied is False
    assert result.risk_override_applied is False
    # ...and the visit that justified it is on record for whoever audits it.
    assert "door_used" in _kinds(result)
    assert "Routine door use cleared suspicious flag for clip='c1'" in caplog.text
    assert '"Front door"' in caplog.text
    # The model was told what it was looking at.
    assert _NOTE in model.call_args.args[1]


async def test_the_same_clip_stays_flagged_with_the_option_off() -> None:
    """Off is every install's behaviour today, and must stay so."""
    result, model = await _analyze(
        _hints(_GOING_IN), _flagged(0.6), analyzer=_analyzer(routine_door_use=False)
    )

    assert result.is_suspicious is True
    assert result.routine_visit_applied is False
    assert "door_used" not in _kinds(result)
    assert _NOTE not in model.call_args.args[1]


async def test_a_clip_the_model_found_unremarkable_is_left_alone(
    caplog: pytest.LogCaptureFixture,
) -> None:
    quiet = json.dumps({"suspicious": False, "confidence": 0.2, "description": "ok"})
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"):
        result, _ = await _analyze(_hints(_GOING_IN), quiet)

    assert result.is_suspicious is False
    assert result.routine_visit_applied is False
    assert "Routine door use" not in caplog.text


async def test_walking_out_of_the_door_and_away_is_cleared_too() -> None:
    out = [100.0, 105.0, 110.0, 200.0, 300.0, 400.0]
    result, _ = await _analyze(_hints(out, frame_count=6), _flagged(0.55))
    assert result.routine_visit_applied is True
    assert result.is_suspicious is False


# ----------------------------------------------------------------------
# What must never be cleared
# ----------------------------------------------------------------------


async def test_lingering_at_the_door_stays_flagged() -> None:
    result, _ = await _analyze(_hints(_LINGERING, frame_count=12), _flagged(0.6))
    assert result.is_suspicious is True
    assert result.routine_visit_applied is False
    assert "door_used" not in _kinds(result)


async def test_a_confident_finding_stays_flagged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"):
        result, _ = await _analyze(_hints(_GOING_IN), _flagged(0.85))

    assert result.is_suspicious is True
    assert result.routine_visit_applied is False
    assert "Routine door use not applied to clip='c1'" in caplog.text
    assert "too sure (confidence 0.85)" in caplog.text


async def test_a_second_person_stays_flagged() -> None:
    behind = [("person", 0.9, _person(500.0), 2, i) for i in range(5)]
    result, _ = await _analyze(_hints(_GOING_IN, extra=behind), _flagged(0.6))
    assert result.is_suspicious is True
    assert result.routine_visit_applied is False


async def test_a_second_person_nobody_tracked_stays_flagged() -> None:
    untracked = [("person", 0.9, _person(500.0), None, i) for i in range(5)]
    result, _ = await _analyze(_hints(_GOING_IN, extra=untracked), _flagged(0.6))
    assert result.is_suspicious is True
    assert result.routine_visit_applied is False


async def test_a_camera_that_never_sees_this_hour_stays_flagged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Decided before the model is asked, because a visit also reaches the
    prompt: telling it a trip through the door is ordinary at three in the
    morning on a camera that never sees anyone then would soften its own
    verdict on the clip that most needs it left alone."""
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"):
        result, model = await _analyze(
            _hints(_GOING_IN), _flagged(0.6), anomaly_score=0.5
        )

    assert result.is_suspicious is True
    assert result.routine_visit_applied is False
    assert "door_used" not in _kinds(result)
    assert _NOTE not in model.call_args.args[1]
    assert "Routine door use stands down for camera='Porch'" in caplog.text
    assert (
        "makes the clip unusual (anomaly 0.50, from its hour and length)" in caplog.text
    )


async def test_standing_down_is_only_logged_for_a_camera_with_a_door_marked(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Every clip with someone in it reaches this check; a camera that has no
    door marked has nothing for the rule to do and nothing to explain."""
    hints = _hints(_GOING_IN)
    hints.marked_assets = []
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"):
        result, _ = await _analyze(hints, _flagged(0.6), anomaly_score=0.5)

    assert result.is_suspicious is True
    assert "Routine door use" not in caplog.text


async def test_a_marked_window_is_not_a_door() -> None:
    """Only a door is gone through."""
    hints = _hints(_GOING_IN)
    window = build_marked_asset("Porch", "w1", "Window", "window", DOOR_ZONE, FRAME)
    assert window is not None
    hints.marked_assets = [window]
    result, _ = await _analyze(hints, _flagged(0.6))
    assert result.is_suspicious is True
    assert "door_used" not in _kinds(result)


async def test_a_clip_with_no_security_evidence_stays_flagged() -> None:
    """Nothing tracked, nothing to rest a claim on."""
    result, _ = await _analyze(VisionHints(), _flagged(0.6))
    assert result.is_suspicious is True
    assert result.routine_visit_applied is False


async def test_a_clip_the_risk_score_forces_stays_flagged() -> None:
    """The deterministic score is the one thing that outranks this rule: a
    clip is never both cleared and force-flagged."""
    result, _ = await _analyze(
        _hints(_GOING_IN),
        _flagged(0.6),
        analyzer=_analyzer(risk_alert_threshold=1),
    )
    assert result.is_suspicious is True
    assert result.routine_visit_applied is False


# ----------------------------------------------------------------------
# What the face says
# ----------------------------------------------------------------------


def _stranger() -> FaceRecognitionResult:
    """A clear look at a face that matched nobody."""
    return FaceRecognitionResult(
        unrecognized_present=True, tally=FaceTally(seen=2, matched=0, unclear=0)
    )


async def test_a_clear_face_that_matches_nobody_stays_flagged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"):
        result, model = await _analyze(
            _hints(_GOING_IN, face=_stranger()), _flagged(0.5)
        )

    assert result.is_suspicious is True
    assert result.routine_visit_applied is False
    # With a stranger in the picture there is no visit to weigh at all: no
    # event on the timeline, and above all nothing in the prompt calling it
    # ordinary use of a door, which would soften the model's own verdict on
    # the clip that most needs it left alone.
    assert "door_used" not in _kinds(result)
    assert _NOTE not in model.call_args.args[1]
    assert "does not match an approved household member" in caplog.text


async def test_a_recognized_person_who_is_not_approved_stays_flagged() -> None:
    nanny = FaceRecognitionResult(
        other_names=["Nanny"], tally=FaceTally(seen=1, matched=1)
    )
    result, _ = await _analyze(_hints(_GOING_IN, face=nanny), _flagged(0.5))
    assert result.is_suspicious is True
    assert "door_used" not in _kinds(result)


async def test_a_frame_nobody_could_examine_stays_flagged() -> None:
    blind = FaceRecognitionResult(
        unrecognized_present=True, tally=FaceTally(unexamined=2)
    )
    result, _ = await _analyze(_hints(_GOING_IN, face=blind), _flagged(0.5))
    assert result.is_suspicious is True
    assert "door_used" not in _kinds(result)


async def test_a_face_too_hard_to_read_neither_helps_nor_hurts() -> None:
    """Someone at a lock with their back half turned: MTCNN finds a profile
    that matches nobody. It is not a stranger, so it does not veto, and it is
    not a match, so it does not widen what is accepted either."""
    profile = FaceRecognitionResult(
        unrecognized_present=True, tally=FaceTally(seen=2, matched=0, unclear=2)
    )
    cleared, _ = await _analyze(_hints(_GOING_IN, face=profile), _flagged(0.6))
    assert cleared.routine_visit_applied is True

    kept, _ = await _analyze(_hints(_GOING_IN, face=profile), _flagged(0.8))
    assert kept.is_suspicious is True


async def test_a_household_member_matched_widens_what_is_accepted() -> None:
    """The bypass is withheld here (a blurred frame of the same person
    matched nobody), so it is the door rule that clears: a model this sure is
    only accepted because a face the add-on trusts was in the clip."""
    matched = FaceRecognitionResult(
        approved_names=["Brian"],
        unrecognized_present=True,
        tally=FaceTally(seen=3, matched=1, unclear=2),
    )
    result, _ = await _analyze(_hints(_GOING_IN, face=matched), _flagged(0.8))

    assert result.face_bypass_applied is False
    assert result.is_suspicious is False
    assert result.routine_visit_applied is True
    # A model that sure, with nobody identified, would have stayed flagged.
    unknown, _ = await _analyze(_hints(_GOING_IN), _flagged(0.8))
    assert unknown.is_suspicious is True


async def test_a_household_member_matched_makes_an_unusual_hour_acceptable() -> None:
    """The face bypass has never cared when someone comes home."""
    matched = FaceRecognitionResult(
        approved_names=["Brian"],
        unrecognized_present=True,
        tally=FaceTally(seen=3, matched=1, unclear=2),
    )
    result, _ = await _analyze(
        _hints(_GOING_IN, face=matched), _flagged(0.6), anomaly_score=0.9
    )
    assert result.routine_visit_applied is True


async def test_even_with_a_match_a_very_confident_finding_stays_flagged() -> None:
    matched = FaceRecognitionResult(
        approved_names=["Brian"],
        unrecognized_present=True,
        tally=FaceTally(seen=3, matched=1, unclear=2),
    )
    result, _ = await _analyze(_hints(_GOING_IN, face=matched), _flagged(0.9))
    assert result.is_suspicious is True


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(
            json.dumps(
                {"suspicious": True, "description": "A person pries at the lock."}
            ),
            id="no confidence given",
        ),
        pytest.param(
            json.dumps(
                {
                    "suspicious": True,
                    "confidence": 0,
                    "description": "A person forces the door open.",
                }
            ),
            id="a confidence of zero",
        ),
        pytest.param(
            "An intruder forces the front door open and goes inside.",
            id="no JSON verdict at all",
        ),
    ],
)
async def test_a_flag_the_model_gave_no_confidence_for_stays_flagged(
    response: str, caplog: pytest.LogCaptureFixture
) -> None:
    """parse_response makes a confidence up for a model that reports none --
    0.5, or 0.3 for each keyword it finds -- and that figure says nothing about
    how sure the model was. Read as "unsure", it cleared a clip described as
    someone forcing the door on their way in."""
    analyzer = ClipAnalyzer(
        ollama_url="http://localhost:11434",
        model="llava",
        prompt="p",
        suspicious_keywords=["intruder"],
        security_settings=SecurityLayerSettings(routine_door_use=True),
    )
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"):
        result, _ = await _analyze(_hints(_GOING_IN), response, analyzer=analyzer)

    assert result.is_suspicious is True
    assert result.routine_visit_applied is False
    # The made-up figure is under the cap: only knowing it was made up stops it.
    assert result.confidence < ROUTINE_VISIT_MAX_CONFIDENCE
    assert "door_used" in _kinds(result)
    assert "gave no confidence of its own" in caplog.text


async def test_a_face_too_small_to_judge_neither_helps_nor_hurts() -> None:
    """At the default 640px most faces are narrower than recognition can judge.
    Matching nobody, such a face is no clear look at a stranger: like a blurred
    or turned-away one it counts for nothing either way -- and the clip says
    the face was too small, not that a stranger was seen."""
    tiny = FaceRecognitionResult(
        unrecognized_present=True, tally=FaceTally(seen=1, unclear=1, small=1)
    )
    result, model = await _analyze(_hints(_GOING_IN, face=tiny), _flagged(0.6))

    assert result.routine_visit_applied is True
    assert _NOTE in model.call_args.args[1]
    assert result.face_outcome == "too_small"


async def test_the_face_bypass_clears_first_and_is_recorded_as_itself() -> None:
    """Identity outranks behaviour: a clip a recognized household member
    cleared is not also credited to the door rule."""
    recognized = FaceRecognitionResult(
        approved_names=["Brian"], tally=FaceTally(seen=1, matched=1)
    )
    result, _ = await _analyze(_hints(_GOING_IN, face=recognized), _flagged(0.6))

    assert result.is_suspicious is False
    assert result.face_bypass_applied is True
    assert result.routine_visit_applied is False


# ----------------------------------------------------------------------
# The wiring
# ----------------------------------------------------------------------


def test_the_rule_is_off_unless_the_settings_turn_it_on() -> None:
    assert SecurityLayerSettings().routine_door_use is False
    assert (
        ClipAnalyzer(
            ollama_url="http://localhost:11434", model="m", prompt="p"
        )._routine_door_use
        is False
    )
    assert _analyzer()._routine_door_use is True


def test_it_declines_without_a_security_outcome() -> None:
    analyzer = _analyzer()
    assert analyzer._routine_visit_clears(None, None, 0.5, "c1", "Porch") is False
    assert (
        analyzer._routine_visit_clears(SecurityOutcome(), None, 0.5, "c1", "Porch")
        is False
    )


def test_an_analysis_result_is_not_a_routine_visit_by_default() -> None:
    result = AnalysisResult(
        clip_id="c1",
        camera="Porch",
        model="m",
        response_text="",
        is_suspicious=True,
        confidence=0.8,
        summary="s",
        frame_count=3,
        analysis_duration=1.0,
        analyzed_at="2026-01-05T00:00:00+00:00",
    )
    assert result.routine_visit_applied is False
    assert result.to_dict()["routine_visit_applied"] is False


# ----------------------------------------------------------------------
# What the owner has taught the camera (BCD-96)
# ----------------------------------------------------------------------


async def _teach(
    db: ClipDatabase, *, not_a_threat: int = 3, real: int = 0, camera: str = "Porch"
) -> None:
    """Leave *db* holding the owner's verdicts on earlier door-visit clips."""

    async def clip(clip_id: str, *, flagged: bool, correct: bool) -> None:
        await db.add_clip(
            {
                "id": clip_id,
                "camera": camera,
                "path": f"/share/{clip_id}.mp4",
                "timestamp": "2026-12-01T08:00:00+00:00",
                "size_bytes": 1,
                "duration": 5,
                "source": "pir",
                "network_id": 1,
            }
        )
        await db.save_security_events(
            clip_id,
            camera,
            [
                SecurityEvent(
                    event_type=SecurityEventType.DOOR_USED,
                    severity=Severity.ROUTINE,
                    confidence=0.8,
                    detail="a visit",
                    subject_label="person",
                    track_id=1,
                    asset_name="Front door",
                )
            ],
        )
        await db.add_feedback(
            clip_id=clip_id,
            camera=camera,
            analysis_result_id=None,
            original_suspicious=flagged,
            original_confidence=0.6,
            correct=correct,
            corrected_suspicious=flagged if correct else not flagged,
        )

    for i in range(not_a_threat):
        await clip(f"n{i}", flagged=True, correct=False)
    for i in range(real):
        await clip(f"r{i}", flagged=True, correct=True)


async def _learning_analyzer(
    db: ClipDatabase, *, routine_door_use: bool = True
) -> ClipAnalyzer:
    analyzer = _analyzer(routine_door_use=routine_door_use)
    analyzer.attach_database(db)
    return analyzer


async def test_a_camera_taught_by_its_owner_clears_a_surer_flag(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    """Three visits marked "not a threat": a model at 0.8, which would have
    stayed flagged, is now accepted as unsure enough on a clip that is nothing
    but a visit."""
    await _teach(db)
    analyzer = await _learning_analyzer(db)
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer"):
        result, _ = await _analyze(_hints(_GOING_IN), _flagged(0.8), analyzer=analyzer)

    assert result.is_suspicious is False
    assert result.routine_visit_applied is True
    assert result.confidence == pytest.approx(0.8)
    assert "Routine door use cleared suspicious flag for clip='c1'" in caplog.text


async def test_the_same_clip_stays_flagged_on_a_camera_taught_nothing(
    db: ClipDatabase,
) -> None:
    analyzer = await _learning_analyzer(db)
    result, _ = await _analyze(_hints(_GOING_IN), _flagged(0.8), analyzer=analyzer)
    assert result.is_suspicious is True
    assert result.routine_visit_applied is False


async def test_two_taps_are_not_yet_a_pattern(db: ClipDatabase) -> None:
    await _teach(db, not_a_threat=2)
    analyzer = await _learning_analyzer(db)
    result, _ = await _analyze(_hints(_GOING_IN), _flagged(0.8), analyzer=analyzer)
    assert result.is_suspicious is True


async def test_one_real_alarm_switches_the_learning_off(db: ClipDatabase) -> None:
    await _teach(db, not_a_threat=10, real=1)
    analyzer = await _learning_analyzer(db)
    result, _ = await _analyze(_hints(_GOING_IN), _flagged(0.8), analyzer=analyzer)
    assert result.is_suspicious is True


async def test_another_cameras_taps_teach_this_one_nothing(db: ClipDatabase) -> None:
    await _teach(db, camera="Garage")
    analyzer = await _learning_analyzer(db)
    result, _ = await _analyze(_hints(_GOING_IN), _flagged(0.8), analyzer=analyzer)
    assert result.is_suspicious is True


async def test_a_taught_camera_still_keeps_a_very_confident_finding(
    db: ClipDatabase,
) -> None:
    await _teach(db)
    analyzer = await _learning_analyzer(db)
    result, _ = await _analyze(_hints(_GOING_IN), _flagged(0.9), analyzer=analyzer)
    assert result.is_suspicious is True
    assert result.routine_visit_applied is False


async def test_a_taught_camera_still_flags_lingering_at_the_door(
    db: ClipDatabase,
) -> None:
    await _teach(db)
    analyzer = await _learning_analyzer(db)
    result, _ = await _analyze(
        _hints(_LINGERING, frame_count=12), _flagged(0.6), analyzer=analyzer
    )
    assert result.is_suspicious is True


async def test_a_taught_camera_still_flags_a_second_person(db: ClipDatabase) -> None:
    await _teach(db)
    analyzer = await _learning_analyzer(db)
    behind = [("person", 0.9, _person(500.0), 2, i) for i in range(5)]
    result, _ = await _analyze(
        _hints(_GOING_IN, extra=behind), _flagged(0.8), analyzer=analyzer
    )
    assert result.is_suspicious is True


async def test_a_taught_camera_still_flags_an_hour_it_never_sees(
    db: ClipDatabase,
) -> None:
    await _teach(db)
    analyzer = await _learning_analyzer(db)
    result, _ = await _analyze(
        _hints(_GOING_IN), _flagged(0.6), analyzer=analyzer, anomaly_score=0.9
    )
    assert result.is_suspicious is True


async def test_a_taught_camera_still_flags_a_clear_stranger(db: ClipDatabase) -> None:
    await _teach(db)
    analyzer = await _learning_analyzer(db)
    stranger = FaceRecognitionResult(
        unrecognized_present=True, tally=FaceTally(seen=1, matched=0, unclear=0)
    )
    result, _ = await _analyze(
        _hints(_GOING_IN, face=stranger), _flagged(0.6), analyzer=analyzer
    )
    assert result.is_suspicious is True


async def test_a_taught_camera_cannot_clear_a_flag_the_risk_score_forces(
    db: ClipDatabase,
) -> None:
    await _teach(db)
    analyzer = _analyzer(risk_alert_threshold=1)
    analyzer.attach_database(db)
    result, _ = await _analyze(_hints(_GOING_IN), _flagged(0.8), analyzer=analyzer)
    assert result.is_suspicious is True
    assert result.routine_visit_applied is False


async def test_the_database_is_only_asked_when_the_answer_could_matter(
    db: ClipDatabase,
) -> None:
    """Option off, a clip the model did not flag, and a clip that was not just
    a visit never touch the feedback."""
    await _teach(db)
    asked = AsyncMock(return_value=(3, 0))
    with patch.object(db, "get_door_visit_feedback", asked):
        off = await _learning_analyzer(db, routine_door_use=False)
        await _analyze(_hints(_GOING_IN), _flagged(0.8), analyzer=off)
        on = await _learning_analyzer(db)
        await _analyze(
            _hints(_GOING_IN),
            json.dumps({"suspicious": False, "confidence": 0.9, "description": "ok"}),
            analyzer=on,
        )
        await _analyze(_hints(_LINGERING, frame_count=12), _flagged(0.8), analyzer=on)
    asked.assert_not_awaited()


async def test_a_failed_lookup_leaves_the_flag_and_does_not_stop_the_analysis(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    analyzer = await _learning_analyzer(db)
    broken = AsyncMock(side_effect=RuntimeError("database is down"))
    with (
        patch.object(db, "get_door_visit_feedback", broken),
        caplog.at_level(logging.WARNING, logger="blink_downloader.analyzer"),
    ):
        result, _ = await _analyze(_hints(_GOING_IN), _flagged(0.8), analyzer=analyzer)
    assert result.is_suspicious is True
    assert "Could not read the door-visit feedback for camera='Porch'" in caplog.text


async def test_without_a_database_nothing_is_learned() -> None:
    analyzer = _analyzer()
    assert (
        await analyzer._routine_visits_learned("Porch", True, SecurityOutcome())
        is False
    )
