"""What the database says about each clip before cleanup deletes anything."""

from __future__ import annotations

import pytest

from blink_downloader.database import ClipDatabase


async def _clip(db: ClipDatabase, clip_id: str, **extra) -> None:
    await db.add_clip(
        {
            "id": clip_id,
            "camera": "Front",
            "path": f"/share/blink-clips/{clip_id}.mp4",
            "timestamp": "2026-01-01T10:00:00+00:00",
            "size_bytes": 100,
            **extra,
        }
    )


async def _verdict(db: ClipDatabase, clip_id: str, suspicious: bool, at: str) -> int:
    await db.add_analysis_result(
        {
            "clip_id": clip_id,
            "camera": "Front",
            "is_suspicious": suspicious,
            "analyzed_at": at,
        }
    )
    assert db._pool is not None
    return await db._pool.fetchval(
        "SELECT MAX(id) FROM analysis_results WHERE clip_id=$1", clip_id
    )


async def _answer(
    db: ClipDatabase,
    clip_id: str,
    result_id: int | None,
    original: bool,
    correct: bool,
) -> None:
    await db.add_feedback(
        clip_id,
        "Front",
        result_id,
        original,
        0.9,
        correct,
        corrected_suspicious=None if correct else not original,
    )


async def _by_id(db: ClipDatabase) -> dict[str, dict]:
    return {c["id"]: c for c in await db.get_cleanup_clips()}


async def test_an_unmarked_clip_has_nothing_protecting_it(db):
    await _clip(db, "plain")

    clip = (await _by_id(db))["plain"]

    assert clip["starred"] is False
    assert clip["upload_pending"] is False
    assert clip["suspicious"] is False
    assert clip["media_missing"] is False
    assert clip["file_path"] == "/share/blink-clips/plain.mp4"
    assert clip["camera"] == "Front"
    assert clip["size_bytes"] == 100


async def test_stars_and_waiting_uploads_are_reported(db):
    for clip_id in ("starred", "queued", "failed", "done"):
        await _clip(db, clip_id)
    await db.star_clip("starred", True)
    for clip_id in ("queued", "failed", "done"):
        await db.enqueue_for_gdrive_upload(clip_id, "Front", f"/{clip_id}.mp4")
    await db.update_gdrive_queue_status("failed", "failed", error="no")
    await db.update_gdrive_queue_status("done", "completed")

    clips = await _by_id(db)

    assert clips["starred"]["starred"] is True
    assert clips["queued"]["upload_pending"] is True
    assert clips["failed"]["upload_pending"] is False
    assert clips["done"]["upload_pending"] is False


async def test_an_upload_being_sent_still_counts_as_waiting(db):
    await _clip(db, "sending")
    await db.enqueue_for_gdrive_upload("sending", "Front", "/sending.mp4")
    await db.update_gdrive_queue_status("sending", "processing")

    assert (await _by_id(db))["sending"]["upload_pending"] is True


async def test_archived_clips_are_left_out(db):
    await _clip(db, "archived")
    assert db._pool is not None
    await db._pool.execute("UPDATE clips SET archived=TRUE WHERE id='archived'")

    assert await db.get_cleanup_clips() == []


async def test_the_latest_verdict_decides_whether_a_clip_is_suspicious(db):
    for clip_id in ("flagged", "cleared-later", "flagged-later"):
        await _clip(db, clip_id)
    await _verdict(db, "flagged", True, "2026-01-01T10:00:00+00:00")
    await _verdict(db, "cleared-later", True, "2026-01-01T10:00:00+00:00")
    await _verdict(db, "cleared-later", False, "2026-01-02T10:00:00+00:00")
    await _verdict(db, "flagged-later", False, "2026-01-01T10:00:00+00:00")
    await _verdict(db, "flagged-later", True, "2026-01-02T10:00:00+00:00")

    assert await db.get_suspicious_clip_ids() == {"flagged", "flagged-later"}
    clips = await _by_id(db)
    assert clips["flagged"]["suspicious"] is True
    assert clips["cleared-later"]["suspicious"] is False


@pytest.mark.parametrize(
    ("verdict", "correct", "suspicious"),
    [
        # Agreed it is suspicious, and agreed it is not.
        (True, True, True),
        (False, True, False),
        # Marked "Not a threat", and reported as one the AI missed.
        (True, False, False),
        (False, False, True),
    ],
)
async def test_a_persons_answer_wins_over_the_verdict_it_was_about(
    db, verdict, correct, suspicious
):
    await _clip(db, "c")
    result_id = await _verdict(db, "c", verdict, "2026-01-01T10:00:00+00:00")
    await _answer(db, "c", result_id, verdict, correct)

    assert (await db.get_suspicious_clip_ids() == {"c"}) is suspicious


async def test_a_clip_a_person_called_suspicious_stays_so(db):
    await _clip(db, "c")
    first = await _verdict(db, "c", False, "2026-01-01T10:00:00+00:00")
    await _answer(db, "c", first, False, correct=False)
    await _verdict(db, "c", False, "2026-01-02T10:00:00+00:00")

    assert await db.get_suspicious_clip_ids() == {"c"}


@pytest.mark.parametrize("about_known_run", [True, False])
async def test_a_later_flag_counts_again_after_a_clip_was_cleared(db, about_known_run):
    await _clip(db, "c")
    first = await _verdict(db, "c", True, "2026-01-01T10:00:00+00:00")
    await _answer(db, "c", first if about_known_run else None, True, correct=False)
    await _verdict(db, "c", True, "2026-01-02T10:00:00+00:00")

    assert await db.get_suspicious_clip_ids() == {"c"}


async def test_nothing_is_reported_without_a_connection():
    db = ClipDatabase("postgresql://unused")

    assert await db.get_cleanup_clips() == []
    assert await db.get_suspicious_clip_ids() == set()
