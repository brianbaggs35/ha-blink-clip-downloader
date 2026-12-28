"""Every recent clip is analyzed; only old backlog is limited (BCD-192)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from blink_downloader.analysis_queue import AnalysisQueue
from blink_downloader.database import ClipDatabase
from tests.test_clip_handover import _build_app, _poll, _queued

HOUR = timedelta(hours=1)


@pytest.fixture
def app(base_config, db):
    return _build_app(base_config, db)


def _recorded(age: timedelta, *ids: int, camera: str = "Front Door", **extra) -> list:
    """Clips as Blink lists them, *age* old and a second apart, the higher id
    the newer."""
    newest = datetime.now(UTC) - age
    return [
        {
            "id": clip_id,
            "device_name": camera,
            "media": f"http://blink.test/{clip_id}.mp4",
            "created_at": (newest - timedelta(seconds=max(ids) - clip_id)).isoformat(),
            "duration": 5,
            **extra,
        }
        for clip_id in ids
    ]


def _ids(*ids: int) -> list[str]:
    return sorted(str(i) for i in ids)


async def test_every_clip_of_a_busy_few_minutes_is_analyzed(app, db):
    await _poll(app, _recorded(timedelta(minutes=1), *range(1, 9)))

    assert await _queued(db) == _ids(*range(1, 9))
    assert (await db.get_queue_counts())["skipped"] == 0


async def test_only_old_backlog_is_limited_and_it_is_counted(app, db, caplog):
    with caplog.at_level(logging.INFO, logger="blink_downloader.app"):
        await _poll(
            app,
            _recorded(timedelta(hours=20), *range(1, 13))
            + _recorded(timedelta(minutes=1), *range(13, 20)),
        )

    # The newest five of the old clips, and every recent one.
    assert await _queued(db) == _ids(*range(8, 20))
    assert (await db.get_queue_counts())["skipped"] == 7
    assert "The other 7 are in the library" in caplog.text


@pytest.mark.parametrize(
    ("past_the_window", "skipped"),
    [(timedelta(minutes=-2), 0), (timedelta(minutes=2), 1)],
)
async def test_the_window_is_an_hour_and_a_poll_interval(
    app, db, past_the_window, skipped
):
    """A clip recorded just after a poll is that much older at the next."""
    age = HOUR + timedelta(seconds=app._config.poll_interval) + past_the_window

    await _poll(app, _recorded(age, *range(1, 7)))

    assert (await db.get_queue_counts())["skipped"] == skipped


async def test_clips_never_analyzed_take_no_place_in_the_limit(app, db):
    app._set_auto_analysis_disabled_cameras({"Garden"})
    old = timedelta(hours=3)

    await _poll(
        app,
        _recorded(old, *range(1, 6))
        + _recorded(old - HOUR, 6, 7, camera="Garden")
        + _recorded(old - HOUR, 8, 9, source="liveview"),
    )

    assert await _queued(db) == _ids(*range(1, 6))
    assert (await db.get_queue_counts())["skipped"] == 0


async def test_a_clip_with_an_unreadable_time_is_analyzed(app, db):
    clips = [
        {"id": str(i), "camera": "C", "path": f"/p{i}", "timestamp": "unknown"}
        for i in range(7)
    ]
    for clip in clips:
        await db.add_clip({**clip, "timestamp": "2024-01-01T00:00:00+00:00"})

    await app._on_clips_downloaded(clips)

    assert len(await _queued(db)) == 7


async def test_a_skipped_clip_the_library_refused_is_still_counted(app, db):
    with patch.object(
        db, "add_clip", AsyncMock(side_effect=OSError("database restarting"))
    ):
        await _poll(app, _recorded(timedelta(hours=5), *range(1, 8)))

    await _poll(app)

    assert await _queued(db) == _ids(3, 4, 5, 6, 7)
    assert (await db.get_queue_counts())["skipped"] == 2


async def test_analyzing_a_skipped_clip_by_hand_takes_it_off_the_count(app, db):
    await _poll(app, _recorded(timedelta(hours=5), *range(1, 7)))

    await db.resolve_failed_analysis("1")

    counts = await db.get_queue_counts()
    assert (counts["skipped"], counts["completed"]) == (0, 1)


async def test_recording_a_skip_leaves_a_queued_clip_queued(app, db):
    await _poll(app, _recorded(timedelta(minutes=1), 1))

    await db.record_skipped_analysis("1", "Front Door", "/1.mp4")

    assert await _queued(db) == ["1"]


@pytest.mark.parametrize("clip", [{"path": "/p"}, {"id": "1"}])
async def test_a_clip_without_an_id_or_path_is_not_recorded(db, clip):
    queue = AnalysisQueue(analyzer=AsyncMock(), db=db, dispatcher=None)

    await queue.skip(clip)

    assert (await db.get_queue_counts())["skipped"] == 0


async def test_recording_a_skip_without_a_database_does_nothing():
    database = ClipDatabase()

    await database.record_skipped_analysis("1", "Front Door", "/1.mp4")

    assert (await database.get_queue_counts())["skipped"] == 0
