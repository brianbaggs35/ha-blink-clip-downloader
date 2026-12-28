"""A camera's learned background follows a changed view (BCD-124).

Blink cameras get knocked, re-aimed, or put back slightly differently after a
battery change. The background a camera has learned must notice that the view
has *stayed* different and take the new one up at once, without letting a
visitor, who is in one clip only, teach it anything. ``scene_baseline`` holds
the rules as numbers; the second half runs them through the database on real
JPEGs of a drawn yard, the way ``analyze_clip`` feeds them.
"""

from __future__ import annotations

import io
import logging

import pytest
from PIL import Image, ImageChops, ImageDraw

from blink_downloader import frame_motion, scene_baseline
from blink_downloader.analyzer import ClipAnalyzer
from blink_downloader.database import ClipDatabase
from blink_downloader.scene_baseline import SceneChange, update_baseline

USUAL = [0.0] * 16
MOVED_TO = [0.5] * 16
NUDGED_TO = [0.05] * 16


def _update(
    thumbnail: list[float],
    *,
    stored: list[float] | None = None,
    count: int = 20,
    streak: int = 0,
    candidate: list[float] | None = None,
) -> scene_baseline.SceneUpdate:
    import json

    return update_baseline(
        json.dumps(USUAL if stored is None else stored),
        count,
        streak,
        json.dumps(candidate) if candidate else "",
        thumbnail,
    )


def _feed(thumbnails: list[list[float]]) -> scene_baseline.SceneUpdate:
    """Run clips through the rules the way the database does, one stored row."""
    import json

    stored, count, streak, candidate = json.dumps(USUAL), 20, 0, ""
    update = _update(USUAL)
    for thumbnail in thumbnails:
        update = update_baseline(stored, count, streak, candidate, thumbnail)
        stored = json.dumps(update.thumbnail)
        count = update.count + 1
        streak = update.streak
        candidate = json.dumps(update.candidate) if update.candidate else ""
    return update


# --- the rules as numbers ---------------------------------------------------


def test_the_same_view_is_averaged_in_slowly() -> None:
    update = _update([0.01] * 16)
    assert update.change == SceneChange.NONE
    assert update.streak == 0
    assert update.candidate is None
    assert update.thumbnail == pytest.approx([0.0005] * 16)  # alpha floor 0.05


def test_a_young_baseline_just_keeps_averaging() -> None:
    update = _update(MOVED_TO, count=5)
    assert update.change == SceneChange.NONE
    assert update.streak == 0
    assert update.candidate is None
    assert update.thumbnail == pytest.approx([0.5 / 6] * 16)  # alpha 1 / (5 + 1)


def test_a_different_clip_is_held_back_not_blended() -> None:
    update = _update(MOVED_TO)
    assert update.thumbnail == USUAL
    assert update.streak == 1
    assert update.candidate == MOVED_TO
    assert update.change == SceneChange.NONE


def test_a_visitor_in_one_clip_is_never_adopted() -> None:
    update = _feed([MOVED_TO, USUAL, MOVED_TO, USUAL, MOVED_TO, USUAL])
    assert update.thumbnail == pytest.approx(USUAL)
    assert update.change == SceneChange.NONE


def test_clips_that_differ_in_different_ways_do_not_add_up() -> None:
    """Five odd clips in a row that disagree with each other are five
    different visitors, not one changed view."""
    update = _feed([[v] * 16 for v in (0.5, 0.9, 0.3, 0.7, 0.45, 0.85)])
    assert update.change == SceneChange.NONE
    assert update.thumbnail == USUAL
    assert update.streak == 1  # restarted from the latest


def test_a_view_that_stays_different_replaces_the_background_whole() -> None:
    update = _feed([MOVED_TO] * 5)
    assert update.change == SceneChange.MOVED
    assert update.thumbnail == pytest.approx(MOVED_TO)
    assert update.streak == 0
    assert update.candidate is None


def test_a_small_lasting_difference_is_an_adjustment_not_a_move() -> None:
    update = _feed([NUDGED_TO] * 5)
    assert update.change == SceneChange.ADJUSTED
    assert update.thumbnail == pytest.approx(NUDGED_TO)


def test_the_candidate_is_the_average_of_the_clips_that_agree() -> None:
    update = _feed([[0.5] * 16, [0.52] * 16, [0.48] * 16])
    assert update.streak == 3
    assert update.candidate == pytest.approx([0.5] * 16)


def test_a_clip_that_matches_the_background_again_ends_the_streak() -> None:
    update = _feed([MOVED_TO] * 3 + [USUAL])
    assert update.streak == 0
    assert update.candidate is None
    assert update.change == SceneChange.NONE


def test_a_stored_candidate_of_the_wrong_size_is_started_over() -> None:
    update = _update(MOVED_TO, streak=3, candidate=[0.5] * 4)
    assert update.streak == 1
    assert update.candidate == MOVED_TO


def test_a_streak_with_no_candidate_is_started_over() -> None:
    update = _update(MOVED_TO, streak=4)
    assert update.streak == 1
    assert update.candidate == MOVED_TO


def test_a_background_of_another_size_starts_from_the_new_thumbnail() -> None:
    update = _update([0.3] * 4)
    assert update.count == 0
    assert update.thumbnail == [0.3] * 4
    assert update.change == SceneChange.NONE


@pytest.mark.parametrize("stored", ["", "not json", None, "{}", "5"])
def test_a_damaged_stored_thumbnail_is_replaced(stored: object) -> None:
    update = update_baseline(stored, 30, 2, "", [0.4] * 4)
    assert update.thumbnail == [0.4] * 4
    assert update.count == 0


def test_the_prompts_alert_level_is_the_level_that_means_the_view_differs() -> None:
    from blink_downloader import prompt_segments

    assert prompt_segments.SCENE_DEVIATION_ALERT_THRESHOLD == (
        scene_baseline.DIFFERS_DEVIATION
    )


# --- through the database, on real pictures ---------------------------------

_W, _H = 640, 360


def _yard() -> Image.Image:
    img = Image.new("RGB", (_W, _H), (120, 150, 190))
    d = ImageDraw.Draw(img)
    for y in range(_H // 2, _H):
        d.line([(0, y), (_W, y)], fill=(70 + (y - _H // 2) // 4, 90, 60))
    d.rectangle([100, 80, 400, 260], fill=(180, 160, 140))
    d.rectangle([220, 160, 280, 260], fill=(90, 50, 30))
    d.rectangle([130, 110, 190, 170], fill=(60, 80, 110))
    d.rectangle([320, 110, 380, 170], fill=(60, 80, 110))
    for x in range(0, _W, 40):
        d.rectangle([x, 230, x + 8, 300], fill=(200, 200, 200))
    d.ellipse([450, 60, 600, 200], fill=(30, 100, 40))
    d.rectangle([60, 270, 300, 340], fill=(150, 30, 30))
    return img


def _thumb(img: Image.Image) -> list[float]:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    thumbnail = frame_motion.scene_thumbnail(buf.getvalue())
    assert thumbnail is not None
    return thumbnail


async def _learn_yard(db: ClipDatabase) -> Image.Image:
    yard = _yard()
    for _ in range(25):
        await db.record_scene_baseline("Yard", _thumb(yard))
    return yard


async def test_a_camera_put_back_slightly_off_takes_the_new_view_up(
    db: ClipDatabase,
) -> None:
    """Batteries changed: the camera is back a few percent to the side."""
    yard = await _learn_yard(db)
    nudged = _thumb(ImageChops.offset(yard, 24, 0))  # 3.8% of the frame
    changes = [await db.record_scene_baseline("Yard", nudged) for _ in range(5)]
    assert changes == [SceneChange.NONE] * 4 + [SceneChange.ADJUSTED]
    assert await db.get_scene_deviation("Yard", nudged) == pytest.approx(0.0)
    # Never anywhere near "differs from its usual background" in the prompt.
    assert (await db.get_scene_deviation("Yard", _thumb(yard))) is not None
    assert await db.get_scene_deviation("Yard", _thumb(yard)) < 0.12  # type: ignore[operator]


async def test_a_camera_that_was_moved_takes_the_new_view_up_in_five_clips(
    db: ClipDatabase,
) -> None:
    yard = await _learn_yard(db)
    moved = _thumb(ImageChops.offset(yard, 190, 60).rotate(4, fillcolor=(0, 0, 0)))
    before = await db.get_scene_deviation("Yard", moved)
    assert before is not None
    assert before >= scene_baseline.DIFFERS_DEVIATION
    changes = [await db.record_scene_baseline("Yard", moved) for _ in range(5)]
    assert changes[-1] == SceneChange.MOVED
    assert changes[:-1] == [SceneChange.NONE] * 4
    assert await db.get_scene_deviation("Yard", moved) == pytest.approx(0.0)


async def test_a_visitor_in_the_opening_frame_does_not_change_the_background(
    db: ClipDatabase,
) -> None:
    yard = await _learn_yard(db)
    visitor = yard.copy()
    ImageDraw.Draw(visitor).rectangle([300, 60, 560, 340], fill=(20, 20, 60))
    usual = _thumb(yard)
    gap = await db.get_scene_deviation("Yard", _thumb(visitor))
    assert gap is not None
    assert gap > scene_baseline.SETTLED_DEVIATION
    for _ in range(3):
        assert await db.record_scene_baseline("Yard", _thumb(visitor)) == (
            SceneChange.NONE
        )
        assert await db.record_scene_baseline("Yard", usual) == SceneChange.NONE
    assert await db.get_scene_deviation("Yard", usual) == pytest.approx(0.0)


async def test_the_night_view_follows_a_move_on_its_own(db: ClipDatabase) -> None:
    day, night = [0.8] * 256, [0.2] * 256
    for _ in range(20):
        await db.record_scene_baseline("Porch", day)
        await db.record_scene_baseline("Porch", night, night=True)
    moved_night = [0.35] * 256
    changes = [
        await db.record_scene_baseline("Porch", moved_night, night=True)
        for _ in range(5)
    ]
    assert changes[-1] == SceneChange.MOVED
    assert await db.get_scene_deviation("Porch", day) == pytest.approx(0.0)
    assert await db.get_scene_deviation(
        "Porch", moved_night, night=True
    ) == pytest.approx(0.0)


async def test_a_rename_carries_what_the_camera_is_working_out(
    db: ClipDatabase,
) -> None:
    """Part way through noticing a move, a rename must not start it over."""
    for _ in range(20):
        await db.record_scene_baseline("Porch", [0.0] * 4)
        await db.record_scene_baseline("Porch", [0.0] * 4, night=True)
    for _ in range(3):
        await db.record_scene_baseline("Porch", [0.5] * 4)
        await db.record_scene_baseline("Porch", [0.6] * 4, night=True)

    assert await db.rename_camera("Porch", "Front Porch") is True

    assert db._pool is not None
    row = await db._pool.fetchrow(
        "SELECT consecutive_deviation_count, candidate_thumbnail, "
        "night_consecutive_deviation_count, night_candidate_thumbnail "
        "FROM camera_scene_baselines WHERE camera = $1",
        "Front Porch",
    )
    assert row is not None
    assert row["consecutive_deviation_count"] == 3
    assert row["night_consecutive_deviation_count"] == 3
    assert row["candidate_thumbnail"] != ""
    assert row["night_candidate_thumbnail"] != ""
    changes = [
        await db.record_scene_baseline("Front Porch", [0.5] * 4) for _ in range(2)
    ]
    assert changes == [SceneChange.NONE, SceneChange.MOVED]


async def test_a_database_that_is_not_open_changes_nothing() -> None:
    assert await ClipDatabase().record_scene_baseline("Porch", [0.5] * 4) == (
        SceneChange.NONE
    )


# --- saying so ---------------------------------------------------------------


def test_a_moved_camera_is_said_to_have_moved(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer.base"):
        ClipAnalyzer._log_scene_change("Yard\nforged", SceneChange.MOVED, night=True)
    (record,) = caplog.records
    assert record.levelno == logging.WARNING
    assert "night background was replaced" in record.getMessage()
    assert "car zone and marked assets" in record.getMessage()
    assert "\n" not in record.getMessage()


def test_a_nudged_camera_is_noted(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="blink_downloader.analyzer.base"):
        ClipAnalyzer._log_scene_change("Yard", SceneChange.ADJUSTED, night=False)
    (record,) = caplog.records
    assert record.levelno == logging.INFO
    assert "daytime background was updated" in record.getMessage()


def test_an_unchanged_background_is_not_mentioned(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG, logger="blink_downloader.analyzer.base"):
        ClipAnalyzer._log_scene_change("Yard", SceneChange.NONE, night=False)
    assert [r for r in caplog.records if r.name.startswith("blink_downloader")] == []
