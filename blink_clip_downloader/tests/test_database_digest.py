"""Tests for the daily digest's counts."""

from __future__ import annotations

from blink_downloader.database import ClipDatabase

SINCE = "2026-12-21T08:00:00+00:00"
UNTIL = "2026-12-22T08:00:00+00:00"
PREFIX = "import-"


async def _clip(
    db: ClipDatabase,
    clip_id: str,
    downloaded_at: str,
    camera: str = "Front Door",
    timestamp: str = "2026-12-01T00:00:00+00:00",
) -> None:
    await db.add_clip(
        {"id": clip_id, "camera": camera, "path": clip_id, "timestamp": timestamp}
    )
    assert db._pool is not None
    await db._pool.execute(
        "UPDATE clips SET downloaded_at=$1 WHERE id=$2", downloaded_at, clip_id
    )


async def _verdict(
    db: ClipDatabase, clip_id: str, analyzed_at: str, suspicious: bool
) -> None:
    await db.add_analysis_result(
        {
            "clip_id": clip_id,
            "camera": "Front Door",
            "model": "m",
            "is_suspicious": suspicious,
            "analyzed_at": analyzed_at,
        }
    )


async def test_new_clips_are_counted_by_when_they_were_downloaded(
    db: ClipDatabase,
) -> None:
    await _clip(db, "before", "2026-12-21T07:59:59+00:00")
    await _clip(db, "first", SINCE)
    await _clip(db, "evening", "2026-12-21T22:00:00+00:00", camera="front door")
    await _clip(db, "other", "2026-12-22T07:00:00+00:00", camera="Back Yard")
    await _clip(db, "next", UNTIL)

    counts = await db.get_digest_counts(SINCE, UNTIL, PREFIX)

    assert counts["new_by_camera"] == {"front door": 2, "back yard": 1}


async def test_imported_old_files_are_not_news(db: ClipDatabase) -> None:
    downloaded = "2026-12-21T12:00:00+00:00"
    await _clip(db, "import-old", downloaded)
    await _clip(db, "import-recent", downloaded, timestamp=downloaded)

    counts = await db.get_digest_counts(SINCE, UNTIL, PREFIX)

    assert counts["new_by_camera"] == {"front door": 1}


async def test_flagged_counts_each_clip_once_by_its_latest_verdict(
    db: ClipDatabase,
) -> None:
    for clip_id in ("flagged", "cleared", "earlier", "quiet"):
        await _clip(db, clip_id, SINCE)
    await _verdict(db, "flagged", "2026-12-21T09:00:00+00:00", True)
    await _verdict(db, "flagged", "2026-12-21T10:00:00+00:00", True)
    await _verdict(db, "cleared", "2026-12-21T09:00:00+00:00", True)
    await _verdict(db, "cleared", "2026-12-21T10:00:00+00:00", False)
    # Already in an earlier digest; analyzing it again doesn't report it twice.
    await _verdict(db, "earlier", "2026-12-20T09:00:00+00:00", True)
    await _verdict(db, "earlier", "2026-12-21T09:00:00+00:00", True)
    await _verdict(db, "quiet", "2026-12-21T09:00:00+00:00", False)

    counts = await db.get_digest_counts(SINCE, UNTIL, PREFIX)

    assert counts["flagged"] == 1


async def test_digest_counts_without_a_database() -> None:
    assert await ClipDatabase().get_digest_counts(SINCE, UNTIL, PREFIX) == {
        "new_by_camera": {},
        "flagged": 0,
    }
