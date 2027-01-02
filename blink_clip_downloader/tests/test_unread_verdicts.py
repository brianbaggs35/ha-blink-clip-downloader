"""Clips saved as "not suspicious" before 6.3.0 although no frame could be read
stop reading as checked after the upgrade (BCD-214)."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from blink_downloader.database import ClipDatabase
from blink_downloader.media_server import MediaServer

from .conftest import TEST_DB_DSN

_OLD = "2026-11-01T08:00:00+00:00"
_LATER = "2026-11-02T08:00:00+00:00"


async def _add_clip(db: ClipDatabase, clip_id: str, path: str = "") -> None:
    await db.add_clip(
        {
            "id": clip_id,
            "camera": "Front Door",
            "path": path or f"/share/blink-clips/{clip_id}.mp4",
            "timestamp": _OLD,
            "size_bytes": 10,
        }
    )


async def _add_verdict(
    db: ClipDatabase, clip_id: str, at: str = _OLD, **changes: Any
) -> None:
    """A verdict as the old code saved it for a clip it could not read, unless
    *changes* say otherwise."""
    await db.add_analysis_result(
        {
            "clip_id": clip_id,
            "camera": "Front Door",
            "model": "llava",
            "summary": "No frames could be extracted",
            "frame_count": 0,
            "analyzed_at": at,
            **changes,
        }
    )


def _real(**changes: Any) -> dict[str, Any]:
    return {
        "summary": "Someone at the door",
        "response_text": "{}",
        "frame_count": 3,
        "is_suspicious": True,
        **changes,
    }


async def _queue_row(db: ClipDatabase, clip_id: str) -> dict[str, Any] | None:
    assert db._pool is not None
    row = await db._pool.fetchrow(
        "SELECT * FROM analysis_queue WHERE clip_id=$1", clip_id
    )
    return dict(row) if row else None


async def _queue(db: ClipDatabase, clip_id: str, status: str) -> None:
    await db.enqueue_for_analysis(clip_id, "Front Door", "/somewhere/else.mp4")
    await db.update_queue_status(clip_id, status, error="")


@pytest.mark.parametrize("status", [None, "completed", "skipped"])
async def test_an_unread_clip_is_no_longer_checked_and_can_be_retried(
    db: ClipDatabase, status: str | None
) -> None:
    await _add_clip(db, "c1")
    await _add_verdict(db, "c1")
    if status:
        await _queue(db, "c1", status)

    assert await db.drop_unread_verdicts() == 1

    assert await db.get_analysis_for_clip("c1") is None
    assert (await db.get_analysis_stats())["total_analyzed"] == 0
    row = await _queue_row(db, "c1")
    assert row is not None
    assert (row["status"], row["retry_count"]) == ("failed", 0)
    assert "before 6.3.0" in row["error_message"]
    assert row["completed_at"]
    assert row["clip_path"] == "/share/blink-clips/c1.mp4"
    # Nothing is waiting to be analyzed until someone asks.
    assert await db.get_pending_analysis() == []
    assert await db.requeue_failed_analyses(["c1"]) == 1


@pytest.mark.parametrize("status", ["pending", "processing", "failed"])
async def test_a_clip_already_waiting_or_failed_keeps_its_queue_row(
    db: ClipDatabase, status: str
) -> None:
    await _add_clip(db, "c1")
    await _add_verdict(db, "c1")
    await _queue(db, "c1", status)
    before = await _queue_row(db, "c1")

    assert await db.drop_unread_verdicts() == 1

    assert await _queue_row(db, "c1") == before


async def test_an_earlier_real_verdict_takes_its_place_again(
    db: ClipDatabase,
) -> None:
    await _add_clip(db, "c1")
    await _add_verdict(db, "c1", **_real())
    await _add_verdict(db, "c1", at=_LATER)
    await _add_verdict(db, "c1", at=_LATER)  # tried twice
    await _queue(db, "c1", "completed")

    assert await db.drop_unread_verdicts() == 1

    latest = await db.get_analysis_for_clip("c1")
    assert latest is not None
    assert latest["summary"] == "Someone at the door"
    assert (await db.get_analysis_stats())["total_analyzed"] == 1
    [clip] = await db.get_cleanup_clips()
    assert clip["suspicious"] is True
    row = await _queue_row(db, "c1")
    assert row is not None
    assert row["status"] == "completed"


async def test_a_later_real_verdict_leaves_the_history_alone(
    db: ClipDatabase,
) -> None:
    await _add_clip(db, "c1")
    await _add_verdict(db, "c1")
    await _add_verdict(db, "c1", at=_LATER, **_real())

    assert await db.drop_unread_verdicts() == 0
    assert db._pool is not None
    assert await db._pool.fetchval("SELECT COUNT(*) FROM analysis_results") == 2


@pytest.mark.parametrize(
    "difference",
    [
        {"frame_count": 2},
        {"response_text": "{}"},
        {"summary": "No frames could be extracted from the porch camera"},
    ],
)
async def test_only_the_old_no_frames_row_matches(
    db: ClipDatabase, difference: dict[str, Any]
) -> None:
    await _add_clip(db, "c1")
    await _add_verdict(db, "c1", **difference)

    assert await db.drop_unread_verdicts() == 0
    assert await db.get_analysis_for_clip("c1") is not None


async def test_a_clip_a_person_answered_for_keeps_its_verdict(
    db: ClipDatabase,
) -> None:
    await _add_clip(db, "c1")
    await _add_verdict(db, "c1")
    verdict = await db.get_analysis_for_clip("c1")
    assert verdict is not None
    await db.add_feedback(
        "c1", "Front Door", verdict["id"], False, 0.0, False, "Someone was there"
    )

    assert await db.drop_unread_verdicts() == 0
    assert await db.get_analysis_for_clip("c1") is not None


@pytest.mark.parametrize("flag", ["archived", "media_missing"])
async def test_a_clip_with_no_video_to_retry_is_not_listed_as_failed(
    db: ClipDatabase, flag: str
) -> None:
    await _add_clip(db, "c1")
    await _add_verdict(db, "c1")
    assert db._pool is not None
    await db._pool.execute(f"UPDATE clips SET {flag} = TRUE WHERE id = 'c1'")

    assert await db.drop_unread_verdicts() == 1
    assert await db.get_analysis_for_clip("c1") is None
    assert await _queue_row(db, "c1") is None


async def test_the_upgrade_runs_at_start_up_and_is_safe_to_repeat(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    await _add_clip(db, "c1")
    await _add_verdict(db, "c1")

    upgraded = ClipDatabase(TEST_DB_DSN)
    with caplog.at_level("INFO"):
        await upgraded.init()
    try:
        assert await upgraded.get_analysis_for_clip("c1") is None
        assert "1 clip(s) saved as not suspicious" in caplog.text
        assert await upgraded.drop_unread_verdicts() == 0
    finally:
        await upgraded.close()


async def test_with_the_library_off_there_is_nothing_to_do() -> None:
    assert await ClipDatabase(TEST_DB_DSN).drop_unread_verdicts() == 0


@pytest.fixture
async def client(db: ClipDatabase, tmp_path: Path) -> AsyncGenerator[TestClient]:
    server = MediaServer(db=db, port=0, clip_storage_dir=tmp_path / "media")
    test_client = TestClient(TestServer(server._build_app()))
    await test_client.start_server()
    yield test_client
    await test_client.close()


async def _restore_own_backup(
    client: TestClient, db: ClipDatabase, before_restore: Callable[[], None]
) -> dict[str, Any]:
    """Back up what is here, empty the library, then restore the backup."""
    made = await client.post("/api/backup/create", json={"include_faces": False})
    assert made.status == 200
    data = await made.read()
    assert db._pool is not None
    await db._pool.execute("DELETE FROM clips")

    upload = await client.post("/api/backup/uploads", json={"size": len(data)})
    upload_id = (await upload.json())["upload_id"]
    await client.put(f"/api/backup/uploads/{upload_id}?offset=0", data=data)
    await client.post(f"/api/backup/uploads/{upload_id}/inspect")
    before_restore()
    done = await client.post(f"/api/backup/uploads/{upload_id}/restore")
    assert done.status == 200
    return await done.json()


async def test_restoring_an_older_backup_does_not_bring_the_all_clear_back(
    db: ClipDatabase, client: TestClient
) -> None:
    await _add_clip(db, "c1")
    await _add_verdict(db, "c1")

    report = await _restore_own_backup(client, db, lambda: None)

    assert next(t for t in report["tables"] if t["name"] == "clips")["added"] == 1
    assert (await db.backup_row_counts())["analysis_results"] == 0


async def test_a_restore_still_succeeds_when_tidying_fails(
    db: ClipDatabase,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _add_clip(db, "c1")

    def break_tidying() -> None:
        monkeypatch.setattr(
            ClipDatabase,
            "drop_unread_verdicts",
            AsyncMock(side_effect=OSError("database went away")),
        )

    report = await _restore_own_backup(client, db, break_tidying)

    assert report["verified"] is True
    assert "Could not tidy the restored verdicts" in caplog.text
