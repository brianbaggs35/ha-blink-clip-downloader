"""What the owner's verdicts on past door-visit clips add up to (BCD-96).

``get_door_visit_feedback`` is the evidence ``security.routine.visits_learned``
weighs, so every way it can over-count is a way for a camera to be trusted
with more than the owner has said: only a clip that was nothing but a visit
counts as a "not a threat" door visit, and a clip of *any* shape the owner said
was really suspicious counts against.
"""

from __future__ import annotations

import pytest

from blink_downloader.database import ClipDatabase
from blink_downloader.security import SecurityEvent, SecurityEventType, Severity

CAMERA = "Front door"


def _clip(clip_id: str, camera: str = CAMERA) -> dict:
    return {
        "id": clip_id,
        "camera": camera,
        "path": f"/share/blink-clips/{clip_id}.mp4",
        "timestamp": "2026-12-01T08:00:00+00:00",
        "size_bytes": 1024,
        "duration": 5,
        "source": "pir",
        "network_id": 10,
    }


def _event(event_type: str) -> SecurityEvent:
    return SecurityEvent(
        event_type=SecurityEventType(event_type),
        severity=Severity.ROUTINE,
        confidence=0.8,
        detail=event_type,
        subject_label="person",
        track_id=1,
        asset_name="Front door",
    )


async def _clip_with(
    db: ClipDatabase,
    clip_id: str,
    event_types: list[str],
    *,
    flagged: bool,
    correct: bool,
    camera: str = CAMERA,
) -> None:
    await db.add_clip(_clip(clip_id, camera))
    await db.save_security_events(clip_id, camera, [_event(t) for t in event_types])
    await db.add_feedback(
        clip_id=clip_id,
        camera=camera,
        analysis_result_id=None,
        original_suspicious=flagged,
        original_confidence=0.6,
        correct=correct,
        corrected_suspicious=(not flagged) if not correct else flagged,
    )


_VISIT = ["subject_present", "zone_entered", "door_used"]


async def test_a_visit_the_owner_called_not_a_threat_counts(db: ClipDatabase) -> None:
    await _clip_with(db, "c1", _VISIT, flagged=True, correct=False)
    assert await db.get_door_visit_feedback(CAMERA) == (1, 0)


async def test_each_clip_counts_once_however_many_events_it_has(
    db: ClipDatabase,
) -> None:
    await _clip_with(db, "c1", _VISIT, flagged=True, correct=False)
    await _clip_with(db, "c2", _VISIT, flagged=True, correct=False)
    assert await db.get_door_visit_feedback(CAMERA) == (2, 0)


async def test_a_clip_that_was_more_than_a_visit_teaches_nothing(
    db: ClipDatabase,
) -> None:
    """Not a threat on a clip that also had someone loitering is a verdict on
    that clip, not on door visits."""
    await _clip_with(db, "c1", [*_VISIT, "loitering"], flagged=True, correct=False)
    assert await db.get_door_visit_feedback(CAMERA) == (0, 0)


async def test_a_clip_with_no_visit_in_it_teaches_nothing(db: ClipDatabase) -> None:
    await _clip_with(
        db, "c1", ["subject_present", "zone_entered"], flagged=True, correct=False
    )
    assert await db.get_door_visit_feedback(CAMERA) == (0, 0)


async def test_a_flag_the_owner_confirmed_counts_against(db: ClipDatabase) -> None:
    await _clip_with(db, "c1", _VISIT, flagged=True, correct=True)
    assert await db.get_door_visit_feedback(CAMERA) == (0, 1)


async def test_a_visit_clip_the_owner_says_should_have_been_flagged_counts_against(
    db: ClipDatabase,
) -> None:
    await _clip_with(db, "c1", _VISIT, flagged=False, correct=False)
    assert await db.get_door_visit_feedback(CAMERA) == (0, 1)


async def test_a_confirmed_against_clip_counts_whatever_else_it_held(
    db: ClipDatabase,
) -> None:
    """Any door-visit clip the owner called suspicious counts against, whether
    or not it was only a visit: a camera must not be trusted on the strength of
    visit-shaped clips when a visit-shaped clip was the real thing."""
    await _clip_with(db, "c1", [*_VISIT, "loitering"], flagged=True, correct=True)
    assert await db.get_door_visit_feedback(CAMERA) == (0, 1)


async def test_agreeing_that_a_cleared_visit_was_fine_changes_nothing(
    db: ClipDatabase,
) -> None:
    await _clip_with(db, "c1", _VISIT, flagged=False, correct=True)
    assert await db.get_door_visit_feedback(CAMERA) == (0, 0)


async def test_another_cameras_verdicts_are_not_this_cameras(db: ClipDatabase) -> None:
    await _clip_with(db, "c1", _VISIT, flagged=True, correct=False, camera="Garage")
    await _clip_with(db, "c2", _VISIT, flagged=True, correct=True, camera="Garage")
    assert await db.get_door_visit_feedback(CAMERA) == (0, 0)
    assert await db.get_door_visit_feedback("Garage") == (1, 1)


async def test_a_clip_with_no_feedback_teaches_nothing(db: ClipDatabase) -> None:
    await db.add_clip(_clip("c1"))
    await db.save_security_events("c1", CAMERA, [_event(t) for t in _VISIT])
    assert await db.get_door_visit_feedback(CAMERA) == (0, 0)


async def test_withdrawing_the_feedback_withdraws_what_it_taught(
    db: ClipDatabase,
) -> None:
    await _clip_with(db, "c1", _VISIT, flagged=True, correct=True)
    assert await db.delete_feedback("c1") is True
    assert await db.get_door_visit_feedback(CAMERA) == (0, 0)


async def test_a_camera_is_found_under_its_current_name(db: ClipDatabase) -> None:
    await _clip_with(db, "c1", _VISIT, flagged=True, correct=False)
    db.current_camera_name = lambda name: CAMERA  # type: ignore[method-assign]
    assert await db.get_door_visit_feedback("an old name") == (1, 0)


@pytest.mark.parametrize("camera", [CAMERA, "anything"])
async def test_without_a_database_nothing_has_been_learned(camera: str) -> None:
    assert await ClipDatabase().get_door_visit_feedback(camera) == (0, 0)
