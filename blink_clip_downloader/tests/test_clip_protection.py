"""Cleanup's rules, against a real database and real files."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

from blink_downloader.clip_protection import ClipProtection
from blink_downloader.database import ClipDatabase
from blink_downloader.storage import StorageManager

MB = 1024**2


def _storage(base: Path, limit_mb: float = 0, retention_days: int = 30):
    return StorageManager(
        base, limit_mb / 1024, retention_days, True, False, "{camera}_{timestamp}"
    )


def _protection(
    db: ClipDatabase,
    storage: StorageManager,
    *,
    delete_oldest: bool = True,
    keep_suspicious: bool = False,
    library: bool = True,
    uploads: bool = True,
    held: tuple[str, ...] = (),
) -> ClipProtection:
    return ClipProtection(
        db,
        storage,
        keep_suspicious=keep_suspicious,
        delete_oldest=delete_oldest,
        library=library,
        upload_waiting=lambda: uploads,
        held_paths=lambda: held,
        cameras=lambda: ["Front"],
    )


async def _clip(
    db: ClipDatabase,
    base: Path,
    clip_id: str,
    days_old: int,
    *,
    size: int = MB,
    starred: bool = False,
    name: str | None = None,
) -> Path:
    taken = datetime.now(UTC) - timedelta(days=days_old)
    path = base / "Front" / (name or f"{clip_id}.mp4")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    await db.add_clip(
        {
            "id": clip_id,
            "camera": "Front",
            "path": str(path),
            "timestamp": taken.isoformat(),
            "size_bytes": size,
        }
    )
    if starred:
        await db.star_clip(clip_id, True)
    return path


async def _ids(db: ClipDatabase) -> set[str]:
    return {c["id"] for c in await db.get_cleanup_clips()}


async def _flag(db: ClipDatabase, clip_id: str) -> None:
    await db.add_analysis_result(
        {"clip_id": clip_id, "camera": "Front", "is_suspicious": True}
    )


async def _expire(db: ClipDatabase, storage: StorageManager, protection) -> list[Path]:
    records = await db.get_recorded_clip_times("import-")
    return await asyncio.to_thread(
        storage.apply_retention_policy_paths,
        {r["file_path"]: r["timestamp"] for r in records},
        {"Front"},
        await protection.protected_paths(),
    )


async def test_retention_keeps_a_starred_clip_and_deletes_the_rest(db, tmp_path):
    starred = await _clip(db, tmp_path, "starred", 40, starred=True)
    starred.with_suffix(".jpg").write_bytes(b"j")
    plain = await _clip(db, tmp_path, "plain", 40)
    storage = _storage(tmp_path)

    deleted = await _expire(db, storage, _protection(db, storage))

    assert deleted == [plain]
    assert starred.exists()
    assert starred.with_suffix(".jpg").exists()
    assert not plain.exists()


async def test_retention_keeps_suspicious_clips_only_when_asked(db, tmp_path):
    flagged = await _clip(db, tmp_path, "flagged", 40)
    await _flag(db, "flagged")
    storage = _storage(tmp_path)

    assert (
        await _expire(db, storage, _protection(db, storage, keep_suspicious=True)) == []
    )
    assert flagged.exists()
    assert await _expire(db, storage, _protection(db, storage)) == [flagged]


async def test_retention_keeps_a_clip_until_it_is_on_drive(db, tmp_path):
    waiting = await _clip(db, tmp_path, "waiting", 40)
    await db.enqueue_for_gdrive_upload("waiting", "Front", str(waiting))
    storage = _storage(tmp_path)

    assert await _expire(db, storage, _protection(db, storage)) == []

    # A disconnected Drive will never take it, so it is not kept for that.
    gone = await _expire(db, storage, _protection(db, storage, uploads=False))
    assert gone == [waiting]


async def test_one_protected_record_keeps_a_shared_file(db, tmp_path):
    shared = await _clip(db, tmp_path, "cloud", 40)
    await _clip(db, tmp_path, "local_1", 40, name="cloud.mp4", starred=True)
    storage = _storage(tmp_path)

    assert await _expire(db, storage, _protection(db, storage)) == []
    assert shared.exists()


async def test_the_oldest_unprotected_clips_go_until_under_the_limit(db, tmp_path):
    starred = await _clip(db, tmp_path, "starred", 9, starred=True)
    oldest = await _clip(db, tmp_path, "oldest", 8)
    oldest.with_suffix(".jpg").write_bytes(b"j")
    middle = await _clip(db, tmp_path, "middle", 7)
    newest = await _clip(db, tmp_path, "newest", 6)
    # Room for a little under three of the four.
    protection = _protection(db, _storage(tmp_path, limit_mb=2.5))

    assert await protection.is_full() is False

    assert starred.exists()
    assert newest.exists()
    assert not oldest.exists()
    assert not middle.exists()
    assert not oldest.with_suffix(".jpg").exists()
    assert await _ids(db) == {"starred", "newest"}


async def test_nothing_is_deleted_when_protected_clips_fill_the_folder(db, tmp_path):
    starred = await _clip(db, tmp_path, "starred", 9, size=3 * MB, starred=True)
    plain = await _clip(db, tmp_path, "plain", 8)
    protection = _protection(db, _storage(tmp_path, limit_mb=2))

    assert await protection.is_full() is True

    assert starred.exists()
    assert plain.exists()
    assert await _ids(db) == {"starred", "plain"}


async def test_held_clips_are_not_deleted_to_make_room(db, tmp_path):
    held = await _clip(db, tmp_path, "held", 9)
    other = await _clip(db, tmp_path, "other", 1)
    protection = _protection(db, _storage(tmp_path, limit_mb=1.5), held=(str(held),))

    assert await protection.is_full() is False

    assert held.exists()
    assert not other.exists()


async def test_the_default_deletes_nothing_at_the_limit(db, tmp_path):
    plain = await _clip(db, tmp_path, "plain", 9)
    protection = _protection(db, _storage(tmp_path, limit_mb=0.5), delete_oldest=False)

    assert protection.deletes_oldest is False
    assert await protection.is_full() is True
    assert plain.exists()


async def test_without_the_library_nothing_is_deleted_to_make_room(db, tmp_path):
    plain = await _clip(db, tmp_path, "plain", 9)
    protection = _protection(db, _storage(tmp_path, limit_mb=0.5), library=False)

    assert protection.deletes_oldest is False
    assert await protection.is_full() is True
    assert await protection.protected_paths() == set()
    assert plain.exists()


async def test_only_files_the_add_on_wrote_are_deleted_for_an_import(db, tmp_path):
    theirs = await _clip(db, tmp_path, "import-theirs", 9, name="holiday.mp4")
    ours = await _clip(db, tmp_path, "import-ours", 8, name="Front_20200101_120000.mp4")
    await _clip(db, tmp_path, "newest", 1)
    protection = _protection(db, _storage(tmp_path, limit_mb=2.5))

    assert await protection.is_full() is False

    assert theirs.exists()
    assert not ours.exists()


async def test_a_clip_whose_video_is_missing_keeps_its_record(db, tmp_path):
    await _clip(db, tmp_path, "gone", 9)
    assert db._pool is not None
    await db._pool.execute("UPDATE clips SET media_missing=TRUE WHERE id='gone'")
    await _clip(db, tmp_path, "newest", 1)
    protection = _protection(db, _storage(tmp_path, limit_mb=1.5))

    await protection.is_full()

    assert await _ids(db) == {"gone"}


async def test_concurrent_downloads_do_not_delete_more_than_needed(db, tmp_path):
    for day in (5, 4, 3, 2):
        await _clip(db, tmp_path, f"d{day}", day)
    protection = _protection(db, _storage(tmp_path, limit_mb=3.5))

    assert (
        await asyncio.gather(*(protection.is_full() for _ in range(3))) == [False] * 3
    )

    assert await _ids(db) == {"d4", "d3", "d2"}


async def test_a_failure_to_make_room_leaves_the_folder_full(db, tmp_path, caplog):
    await _clip(db, tmp_path, "plain", 9)
    protection = _protection(db, _storage(tmp_path, limit_mb=0.5))
    db.get_cleanup_clips = AsyncMock(side_effect=OSError("database away"))

    with caplog.at_level(logging.ERROR, logger="blink_downloader.clip_protection"):
        assert await protection.is_full() is True

    assert "Could not delete old clips" in caplog.text


async def test_the_summary_counts_each_protected_clip_once(db, tmp_path):
    await _clip(db, tmp_path, "both", 9, starred=True)
    await _clip(db, tmp_path, "queued", 8, size=2 * MB)
    await _clip(db, tmp_path, "plain", 7)
    await _clip(db, tmp_path, "gone", 6, starred=True)
    await _flag(db, "both")
    await db.enqueue_for_gdrive_upload("queued", "Front", "/queued.mp4")
    assert db._pool is not None
    await db._pool.execute("UPDATE clips SET media_missing=TRUE WHERE id='gone'")
    storage = _storage(tmp_path, limit_mb=10)

    summary = await _protection(db, storage, keep_suspicious=True).summary()

    assert summary == {
        "available": True,
        "keep_suspicious": True,
        "full_action": "delete_oldest",
        "quota_bytes": 10 * MB,
        "used_bytes": 5 * MB,
        "protected": {"count": 2, "bytes": 3 * MB},
        "starred": {"count": 1, "bytes": MB},
        "suspicious": {"count": 1, "bytes": MB},
        "pending_upload": {"count": 1, "bytes": 2 * MB},
    }


async def test_the_summary_without_the_library(db, tmp_path):
    protection = _protection(db, _storage(tmp_path), library=False, delete_oldest=False)

    summary = await protection.summary()

    assert summary["available"] is False
    assert summary["full_action"] == "stop"
    assert summary["protected"] == {"count": 0, "bytes": 0}
