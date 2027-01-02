"""Tests for ClipArchiver."""

from __future__ import annotations

import asyncio
import logging
import os
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from blink_downloader import archive_cache, zip_journal
from blink_downloader.archiver import ClipArchiver, _name_taken, find_archive_member


def _make_archiver(
    tmp_path: Path,
    clips: list[dict],
    enabled: bool = True,
    archive_after_days: int = 30,
) -> tuple[ClipArchiver, MagicMock]:
    db = MagicMock()
    db.get_clips_to_archive = AsyncMock(return_value=clips)
    db.mark_archived = AsyncMock()
    db.delete_clip = AsyncMock(return_value=True)
    db.get_archived_clip_records = AsyncMock(return_value=[])
    db.get_archive_groups = AsyncMock(return_value=[])

    archiver = ClipArchiver(
        db=db,
        archive_dir=tmp_path / "archives",
        archive_after_days=archive_after_days,
        enabled=enabled,
    )
    return archiver, db


def _old_ts(days: int = 60) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def _write_real_zip(path: Path, members: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)


def test_archive_member_exists_falls_back_to_unique_filename_after_rename(
    tmp_path: Path,
) -> None:
    zip_path = tmp_path / "blink_archive_2024-06.zip"
    _write_real_zip(zip_path, {"Front Door/clip.mp4": b"video"})
    record = {
        "archive_path": str(zip_path),
        "camera": "Entryway",
        "file_path": str(tmp_path / "Front_Door/2024-06-01/clip.mp4"),
    }

    assert ClipArchiver._archive_member_exists(record, {}) is True


# ------------------------------------------------------------------
# Disabled
# ------------------------------------------------------------------


async def test_run_disabled_returns_zero(tmp_path: Path) -> None:
    archiver, db = _make_archiver(tmp_path, clips=[{"id": "c1"}], enabled=False)
    result = await archiver.run()
    assert result == []
    db.get_clips_to_archive.assert_not_awaited()


# ------------------------------------------------------------------
# Concurrency (poll loop vs. the Storage tab's "Run Archiving Now" button)
# ------------------------------------------------------------------


async def test_run_serializes_concurrent_calls(tmp_path: Path) -> None:
    """run() can now be invoked from two places (the poll loop and a manual
    trigger) as separate concurrent tasks — the lock must prevent their
    critical sections from ever overlapping."""
    archiver, db = _make_archiver(tmp_path, clips=[])
    active = 0
    max_active = 0

    async def slow_get_clips_to_archive(_days: int) -> list[dict]:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.02)
        active -= 1
        return []

    db.get_clips_to_archive = AsyncMock(side_effect=slow_get_clips_to_archive)

    await asyncio.gather(archiver.run(), archiver.run())

    assert max_active == 1
    assert db.get_clips_to_archive.await_count == 2


async def test_archive_month_yields_periodically_for_large_batch(
    tmp_path: Path,
) -> None:
    clips = []
    for i in range(45):
        src = tmp_path / f"c{i}.mp4"
        src.write_bytes(b"data")
        clips.append(
            {
                "id": f"c{i}",
                "camera": "Cam",
                "file_path": str(src),
                "timestamp": "2024-06-01T00:00:00+00:00",
            }
        )
    archiver, _ = _make_archiver(tmp_path, clips=clips)

    with patch(
        "blink_downloader.archiver.asyncio.sleep", new=AsyncMock()
    ) as mock_sleep:
        result = await archiver.run()

    assert len(result) == 45
    # 45 clips, yielding every 20th (i=20, i=40) → 2 yields.
    assert mock_sleep.await_count == 2


# ------------------------------------------------------------------
# No clips to archive
# ------------------------------------------------------------------


async def test_run_no_clips_returns_zero(tmp_path: Path) -> None:
    archiver, _ = _make_archiver(tmp_path, clips=[])
    result = await archiver.run()
    assert result == []


# ------------------------------------------------------------------
# Normal archiving
# ------------------------------------------------------------------


async def test_run_archives_clip_into_zip(tmp_path: Path) -> None:
    src = tmp_path / "Front_Door_2024-06-01.mp4"
    src.write_bytes(b"fake video data")

    clip = {
        "id": "c1",
        "camera": "Front Door",
        "file_path": str(src),
        "timestamp": "2024-06-01T08:00:00+00:00",
    }
    archiver, _db = _make_archiver(tmp_path, clips=[clip])
    result = await archiver.run()

    assert len(result) == 1
    assert result[0]["id"] == "c1"
    zip_path = tmp_path / "archives" / "blink_archive_2024-06.zip"
    assert zip_path.exists()
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
    assert any("Front_Door_2024-06-01.mp4" in n for n in names)

    # Original file should be deleted
    assert not src.exists()


async def test_run_marks_db_archived(tmp_path: Path) -> None:
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"data")

    clip = {
        "id": "c1",
        "camera": "Cam",
        "file_path": str(src),
        "timestamp": "2024-06-01T00:00:00+00:00",
    }
    archiver, db = _make_archiver(tmp_path, clips=[clip])
    await archiver.run()

    db.mark_archived.assert_awaited_once()
    call_args = db.mark_archived.call_args
    assert call_args[0][0] == "c1"
    assert "blink_archive_2024-06.zip" in call_args[0][1]


async def test_run_archives_multiple_months(tmp_path: Path) -> None:
    clips = []
    for month, clip_id in [("2024-05", "c1"), ("2024-06", "c2")]:
        src = tmp_path / f"{clip_id}.mp4"
        src.write_bytes(b"data")
        clips.append(
            {
                "id": clip_id,
                "camera": "Cam",
                "file_path": str(src),
                "timestamp": f"{month}-01T00:00:00+00:00",
            }
        )

    archiver, _ = _make_archiver(tmp_path, clips=clips)
    result = await archiver.run()

    assert len(result) == 2
    assert {c["id"] for c in result} == {"c1", "c2"}
    assert (tmp_path / "archives" / "blink_archive_2024-05.zip").exists()
    assert (tmp_path / "archives" / "blink_archive_2024-06.zip").exists()


async def test_run_missing_file_deletes_the_orphaned_row(tmp_path: Path) -> None:
    """A clip whose source file is already gone before archiving has
    nothing left to write into a ZIP — marking it archived anyway (the old
    behavior) produced a row pointing at a ZIP that might never actually be
    created, surfacing later as "Archive ... is missing" Google Drive
    upload failures. The fix: remove the row instead, and never claim it
    was archived (not included in run()'s returned list, so callers like
    app.py's gdrive enqueue loop don't try to back up something just
    deleted)."""
    clip = {
        "id": "c1",
        "camera": "Cam",
        "file_path": str(tmp_path / "missing.mp4"),  # does not exist
        "timestamp": "2024-06-01T00:00:00+00:00",
    }
    archiver, db = _make_archiver(tmp_path, clips=[clip])
    result = await archiver.run()

    assert result == []
    db.delete_clip.assert_awaited_once_with("c1")
    db.mark_archived.assert_not_awaited()
    # Nothing to write for a file that was never there -- no ZIP created.
    assert not (tmp_path / "archives" / "blink_archive_2024-06.zip").exists()


async def test_run_appends_to_existing_zip(tmp_path: Path) -> None:
    archive_dir = tmp_path / "archives"
    archive_dir.mkdir()
    zip_path = archive_dir / "blink_archive_2024-06.zip"

    # Pre-create a ZIP with one existing file
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("Cam/existing.mp4", "old data")

    src = tmp_path / "new_clip.mp4"
    src.write_bytes(b"new data")

    clip = {
        "id": "c1",
        "camera": "Cam",
        "file_path": str(src),
        "timestamp": "2024-06-15T00:00:00+00:00",
    }
    archiver, db = _make_archiver(tmp_path, clips=[clip])
    db.get_archive_groups.return_value = [{"archive_path": str(zip_path)}]
    await archiver.run()

    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
    assert any("existing.mp4" in n for n in names)
    assert any("new_clip.mp4" in n for n in names)


async def test_run_unknown_timestamp_uses_unknown_bucket(tmp_path: Path) -> None:
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"data")

    clip = {"id": "c1", "camera": "Cam", "file_path": str(src), "timestamp": ""}
    archiver, _ = _make_archiver(tmp_path, clips=[clip])
    result = await archiver.run()

    assert len(result) == 1
    assert (tmp_path / "archives" / "blink_archive_unknown.zip").exists()


# ------------------------------------------------------------------
# Coverage gap tests
# ------------------------------------------------------------------


def _damaged_zip(path: Path) -> bytes:
    """A ZIP cut short, as an interrupted write of an earlier release left it."""
    _write_real_zip(path, {"Cam/already-archived.mp4": os.urandom(10_000)})
    data = path.read_bytes()[: path.stat().st_size // 2]
    path.write_bytes(data)
    return data


def _june_clips(tmp_path: Path, count: int) -> list[dict]:
    clips = []
    for i in range(count):
        src = tmp_path / f"clip{i}.mp4"
        src.write_bytes(f"data{i}".encode())
        clips.append(
            {
                "id": f"c{i}",
                "camera": "Cam",
                "file_path": str(src),
                "timestamp": "2024-06-01T00:00:00+00:00",
            }
        )
    return clips


async def test_run_keeps_a_damaged_zip_and_writes_beside_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The damaged file may be repairable, and records point at it: it is
    neither moved nor written to, and it is reported once."""
    zip_path = tmp_path / "archives" / "blink_archive_2024-06.zip"
    damaged = _damaged_zip(zip_path)
    archiver, db = _make_archiver(tmp_path, clips=_june_clips(tmp_path, 3))
    archiver._on_damaged = AsyncMock(return_value=True)

    result = await archiver.run()

    assert len(result) == 3
    assert zip_path.read_bytes() == damaged
    beside = tmp_path / "archives" / "blink_archive_2024-06_2.zip"
    with zipfile.ZipFile(beside) as zf:
        assert sorted(zf.namelist()) == [f"Cam/clip{i}.mp4" for i in range(3)]
    assert {c.args[1] for c in db.mark_archived.await_args_list} == {str(beside)}
    archiver._on_damaged.assert_awaited_once_with(zip_path)

    db.get_clips_to_archive.return_value = _june_clips(tmp_path, 1)
    await archiver.run()
    archiver._on_damaged.assert_awaited_once()
    assert caplog.text.count("is damaged") == 1


async def test_run_passes_over_every_damaged_zip_of_a_month(tmp_path: Path) -> None:
    archives = tmp_path / "archives"
    _damaged_zip(archives / "blink_archive_2024-06.zip")
    _damaged_zip(archives / "blink_archive_2024-06_2.zip")
    archiver, _ = _make_archiver(tmp_path, clips=_june_clips(tmp_path, 1))

    assert len(await archiver.run()) == 1

    with zipfile.ZipFile(archives / "blink_archive_2024-06_3.zip") as zf:
        assert zf.namelist() == ["Cam/clip0.mp4"]


@pytest.mark.parametrize("outcome", [False, RuntimeError("HA is restarting")])
async def test_report_of_a_damaged_zip_is_retried_until_it_is_sent(
    tmp_path: Path, outcome: object, caplog: pytest.LogCaptureFixture
) -> None:
    archiver, _ = _make_archiver(tmp_path, clips=[])
    archiver._on_damaged = AsyncMock(side_effect=[outcome, True])
    zip_path = tmp_path / "blink_archive_2024-06.zip"

    for _attempt in range(3):
        await archiver._report_damaged(zip_path)

    assert archiver._on_damaged.await_count == 2
    assert caplog.text.count("is damaged") == 1


@pytest.mark.parametrize("enabled", [True, False])
async def test_an_interrupted_write_is_undone(tmp_path: Path, enabled: bool) -> None:
    """By the next run, or by start-up's cleanup when archiving is now off."""
    zip_path = tmp_path / "archives" / "blink_archive_2024-06.zip"
    _write_real_zip(zip_path, {"Cam/old.mp4": b"old"})
    zip_journal._save_index(zip_path)
    with zipfile.ZipFile(zip_path, "a") as zf:
        start = zf.start_dir
    zip_path.write_bytes(zip_path.read_bytes()[:start] + b"half a clip")
    part = zip_path.with_name("blink_archive_2024-07.zip.part")
    part.write_bytes(b"half a new zip")
    archiver, db = _make_archiver(tmp_path, clips=[], enabled=enabled)
    db.get_archived_clip_records.return_value = [
        {
            "id": "old",
            "camera": "Cam",
            "file_path": "/x/old.mp4",
            "archive_path": str(zip_path),
        }
    ]

    if enabled:
        await archiver.run()
    else:
        assert await archiver.prune_orphaned_archives() == 0

    with zipfile.ZipFile(zip_path) as zf:
        assert zf.read("Cam/old.mp4") == b"old"
    assert [p.name for p in zip_path.parent.iterdir()] == [zip_path.name]


async def test_a_write_that_cannot_be_undone_is_not_written_over(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Its journal is the only way back to the old members, so the next clips
    go elsewhere until the roll back works."""
    archives = tmp_path / "archives"
    zip_path = archives / "blink_archive_2024-06.zip"
    _write_real_zip(zip_path, {"Cam/old.mp4": b"old"})
    zip_journal._save_index(zip_path)
    (archives / "blink_archive_2024-07.zip.part").mkdir()
    archiver, _ = _make_archiver(tmp_path, clips=_june_clips(tmp_path, 1))

    with patch(
        "blink_downloader.archiver.roll_back_unfinished",
        side_effect=OSError("read-only"),
    ):
        assert len(await archiver.run()) == 1

    assert zip_journal.journal_path(zip_path).exists()
    with zipfile.ZipFile(archives / "blink_archive_2024-06_2.zip") as zf:
        assert zf.namelist() == ["Cam/clip0.mp4"]
    assert "Could not undo" in caplog.text
    assert "Could not remove" in caplog.text


async def test_archive_month_bad_zip_file_is_logged(tmp_path: Path) -> None:
    """OSError opening the ZIP is caught and error is logged (lines 88-89)."""
    from unittest.mock import patch

    src = tmp_path / "clip.mp4"
    src.write_bytes(b"data")
    clip = {
        "id": "c1",
        "camera": "Cam",
        "file_path": str(src),
        "timestamp": "2024-06-01T00:00:00+00:00",
    }
    archiver, _db = _make_archiver(tmp_path, clips=[clip])

    # Make ZipFile constructor raise OSError to trigger the outer handler
    with patch(
        "blink_downloader.archiver.zipfile.ZipFile", side_effect=OSError("disk full")
    ):
        result = await archiver.run()

    assert result == []  # nothing archived because zip open failed


async def test_archive_month_write_oserror_is_logged(tmp_path: Path) -> None:
    """OSError from ZipFile.write is caught and logged (lines 86-87)."""
    from unittest.mock import patch

    src = tmp_path / "clip.mp4"
    src.write_bytes(b"data")
    clip = {
        "id": "c1",
        "camera": "Cam",
        "file_path": str(src),
        "timestamp": "2024-06-01T00:00:00+00:00",
    }
    archiver, db = _make_archiver(tmp_path, clips=[clip])

    with patch("zipfile.ZipFile.write", side_effect=OSError("write failed")):
        result = await archiver.run()

    assert result == []  # write failed, not marked as archived
    db.mark_archived.assert_not_awaited()


async def test_archive_month_unlink_failure_is_logged(tmp_path: Path) -> None:
    """An OSError deleting the source file after a successful archive write
    and DB mark must be caught and logged, not propagate and abort the
    batch — the clip is left un-counted as archived (its source file is
    still on disk) rather than crashing the rest of the run."""
    from unittest.mock import patch

    src = tmp_path / "clip.mp4"
    src.write_bytes(b"data")
    clip = {
        "id": "c1",
        "camera": "Cam",
        "file_path": str(src),
        "timestamp": "2024-06-01T00:00:00+00:00",
    }
    archiver, db = _make_archiver(tmp_path, clips=[clip])

    with patch("pathlib.Path.unlink", side_effect=OSError("permission denied")):
        result = await archiver.run()

    assert result == []
    db.mark_archived.assert_awaited_once()


async def test_archive_month_mark_archived_failure_does_not_abort_batch(
    tmp_path: Path,
) -> None:
    """Regression test: a DB failure marking one clip archived (e.g. a
    dropped connection) must not abort the rest of the batch — other clips
    in the same run must still archive successfully, and the failing clip's
    source file must be left in place (untouched, not marked archived) so
    it's retried on the next archive run instead of crashing the whole
    month's batch."""
    src1 = tmp_path / "clip1.mp4"
    src1.write_bytes(b"data1")
    src2 = tmp_path / "clip2.mp4"
    src2.write_bytes(b"data2")

    clips = [
        {
            "id": "c1",
            "camera": "Cam",
            "file_path": str(src1),
            "timestamp": "2024-06-01T00:00:00+00:00",
        },
        {
            "id": "c2",
            "camera": "Cam",
            "file_path": str(src2),
            "timestamp": "2024-06-02T00:00:00+00:00",
        },
    ]
    archiver, db = _make_archiver(tmp_path, clips=clips)
    db.mark_archived = AsyncMock(side_effect=[RuntimeError("connection dropped"), None])

    result = await archiver.run()

    assert len(result) == 1  # only c2 fully archived
    assert result[0]["id"] == "c2"
    assert src1.exists()  # c1 left in place so it's retried next run
    assert not src2.exists()  # c2 successfully archived and removed

    zip_path = tmp_path / "archives" / "blink_archive_2024-06.zip"
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
    assert any("clip1.mp4" in n for n in names)
    assert any("clip2.mp4" in n for n in names)


# ------------------------------------------------------------------
# Clips left unarchived, which retention must keep
# ------------------------------------------------------------------


async def test_a_clip_that_cannot_be_written_stays_unarchived_until_it_is(
    tmp_path: Path,
) -> None:
    clips = _june_clips(tmp_path, 2)
    archiver, db = _make_archiver(tmp_path, clips=clips)
    write = zipfile.ZipFile.write

    def _no_room_for_the_first(self, filename, arcname=None, *args, **kwargs):
        if Path(filename) == Path(clips[0]["file_path"]):
            raise OSError("No space left on device")
        return write(self, filename, arcname, *args, **kwargs)

    with patch("zipfile.ZipFile.write", _no_room_for_the_first):
        await archiver.run()

    assert archiver.unarchived_paths == {clips[0]["file_path"]}

    db.get_clips_to_archive.return_value = clips[:1]
    await archiver.run()

    assert archiver.unarchived_paths == set()


async def test_a_clip_not_recorded_as_archived_stays_unarchived(
    tmp_path: Path,
) -> None:
    clips = _june_clips(tmp_path, 2)
    archiver, db = _make_archiver(tmp_path, clips=clips)
    db.mark_archived.side_effect = [RuntimeError("connection dropped"), None]

    await archiver.run()

    assert archiver.unarchived_paths == {clips[0]["file_path"]}


async def test_a_run_that_fails_part_way_leaves_the_rest_unarchived(
    tmp_path: Path,
) -> None:
    clips = _june_clips(tmp_path, 1)
    july = tmp_path / "july.mp4"
    july.write_bytes(b"data")
    clips.append(
        {
            "id": "july",
            "camera": "Cam",
            "file_path": str(july),
            "timestamp": "2024-07-01T00:00:00+00:00",
        }
    )
    archiver, _db = _make_archiver(tmp_path, clips=clips)

    with (
        patch.object(
            archiver,
            "_writable_zip",
            AsyncMock(
                side_effect=[tmp_path / "archives" / "june.zip", OSError("gone")]
            ),
        ),
        pytest.raises(OSError, match="gone"),
    ):
        await archiver.run()

    assert archiver.unarchived_paths == {str(july)}


async def test_nothing_is_left_unarchived_once_no_clip_is_due(tmp_path: Path) -> None:
    clips = _june_clips(tmp_path, 1)
    archiver, db = _make_archiver(tmp_path, clips=clips)
    with patch("zipfile.ZipFile.write", side_effect=OSError("write failed")):
        await archiver.run()
    assert archiver.unarchived_paths

    # Deleted or starred and archived by hand since: no longer due.
    db.get_clips_to_archive.return_value = []
    await archiver.run()

    assert archiver.unarchived_paths == set()


async def test_archive_month_missing_file_delete_failure_is_logged(
    tmp_path: Path,
) -> None:
    """A DB failure deleting an already-missing-file clip's orphaned row
    must be caught and logged rather than propagating out of the archive
    run."""
    clip = {
        "id": "c1",
        "camera": "Cam",
        "file_path": str(tmp_path / "missing.mp4"),  # does not exist
        "timestamp": "2024-06-01T00:00:00+00:00",
    }
    archiver, db = _make_archiver(tmp_path, clips=[clip])
    db.delete_clip = AsyncMock(side_effect=RuntimeError("connection dropped"))

    result = await archiver.run()

    assert result == []


# ------------------------------------------------------------------
# prune_orphaned_archives — one-time cleanup of rows the now-fixed bug
# above already produced (or any other cause of a since-deleted ZIP).
# ------------------------------------------------------------------


async def test_prune_orphaned_archives_no_records(tmp_path: Path) -> None:
    archiver, db = _make_archiver(tmp_path, clips=[])
    db.get_archived_clip_records = AsyncMock(return_value=[])

    removed = await archiver.prune_orphaned_archives()

    assert removed == 0
    db.delete_clip.assert_not_awaited()


async def test_prune_orphaned_archives_removes_a_lost_clips_played_copy(
    tmp_path: Path,
) -> None:
    archive_cache.ARCHIVE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    copy = archive_cache.ARCHIVE_CACHE_DIR / "c1.mp4"
    copy.write_bytes(b"footage")
    archiver, db = _make_archiver(tmp_path, clips=[])
    db.get_archived_clip_records = AsyncMock(
        return_value=[
            {
                "id": "c1",
                "archive_path": str(tmp_path / "gone.zip"),
                "camera": "Front Door",
                "file_path": "/share/blink-clips/c1.mp4",
            }
        ]
    )

    assert await archiver.prune_orphaned_archives() == 1
    assert not copy.exists()


async def test_prune_orphaned_archives_leaves_valid_archives_alone(
    tmp_path: Path,
) -> None:
    zip_path = tmp_path / "archives" / "blink_archive_2026-05.zip"
    _write_real_zip(zip_path, {"Front Door/clip1.mp4": b"real clip data"})

    archiver, db = _make_archiver(tmp_path, clips=[])
    db.get_archived_clip_records = AsyncMock(
        return_value=[
            {
                "id": "c1",
                "archive_path": str(zip_path),
                "camera": "Front Door",
                "file_path": "/share/blink-clips/clip1.mp4",
            }
        ]
    )

    removed = await archiver.prune_orphaned_archives()

    assert removed == 0
    db.delete_clip.assert_not_awaited()


async def test_prune_orphaned_archives_removes_rows_whose_member_is_missing(
    tmp_path: Path,
) -> None:
    """The ZIP exists and opens fine, but no longer actually contains this
    clip — the corrupted-then-silently-overwritten scenario
    _quarantine_if_corrupted's docstring describes. A plain
    does-the-file-exist check would miss this entirely."""
    zip_path = tmp_path / "archives" / "blink_archive_2026-05.zip"
    _write_real_zip(zip_path, {"Front Door/someone-elses-clip.mp4": b"data"})

    archiver, db = _make_archiver(tmp_path, clips=[])
    db.get_archived_clip_records = AsyncMock(
        return_value=[
            {
                "id": "c1",
                "archive_path": str(zip_path),
                "camera": "Front Door",
                "file_path": "/share/blink-clips/clip1.mp4",
            }
        ]
    )

    removed = await archiver.prune_orphaned_archives()

    assert removed == 1
    db.delete_clip.assert_awaited_once_with("c1")


async def test_prune_orphaned_archives_keeps_rows_in_unreadable_zip(
    tmp_path: Path,
) -> None:
    zip_path = tmp_path / "archives" / "blink_archive_2026-05.zip"
    zip_path.parent.mkdir(parents=True)
    zip_path.write_bytes(b"not actually a zip file")

    archiver, db = _make_archiver(tmp_path, clips=[])
    db.get_archived_clip_records = AsyncMock(
        return_value=[
            {
                "id": "c1",
                "archive_path": str(zip_path),
                "camera": "Front Door",
                "file_path": "/share/blink-clips/clip1.mp4",
            }
        ]
    )

    archiver._on_damaged = AsyncMock(return_value=True)

    removed = await archiver.prune_orphaned_archives()

    assert removed == 0
    db.delete_clip.assert_not_awaited()
    archiver._on_damaged.assert_awaited_once_with(zip_path)
    assert zip_path.exists()


async def test_prune_orphaned_archives_removes_missing_zip_rows(
    tmp_path: Path,
) -> None:
    archiver, db = _make_archiver(tmp_path, clips=[])
    missing_zip = tmp_path / "archives" / "blink_archive_2026-05.zip"
    db.get_archived_clip_records = AsyncMock(
        return_value=[{"id": "c1", "archive_path": str(missing_zip)}]
    )

    removed = await archiver.prune_orphaned_archives()

    assert removed == 1
    db.delete_clip.assert_awaited_once_with("c1")


async def test_prune_orphaned_archives_removes_empty_archive_path_rows(
    tmp_path: Path,
) -> None:
    """A clip somehow marked archived with no archive_path at all (the
    emptiest possible orphan) must be treated as unrecoverable too, not
    skipped for lack of a path to check."""
    archiver, db = _make_archiver(tmp_path, clips=[])
    db.get_archived_clip_records = AsyncMock(
        return_value=[{"id": "c1", "archive_path": ""}]
    )

    removed = await archiver.prune_orphaned_archives()

    assert removed == 1
    db.delete_clip.assert_awaited_once_with("c1")


async def test_prune_orphaned_archives_counts_only_actually_deleted_rows(
    tmp_path: Path,
) -> None:
    """delete_clip returning False (e.g. a row already gone by the time this
    runs — ON DELETE CASCADE beat it there, or a concurrent delete) must not
    be counted as removed by this run."""
    archiver, db = _make_archiver(tmp_path, clips=[])
    missing_zip = tmp_path / "archives" / "blink_archive_2026-05.zip"
    db.get_archived_clip_records = AsyncMock(
        return_value=[{"id": "c1", "archive_path": str(missing_zip)}]
    )
    db.delete_clip = AsyncMock(return_value=False)

    removed = await archiver.prune_orphaned_archives()

    assert removed == 0


async def test_prune_orphaned_archives_mixed_valid_and_orphaned(
    tmp_path: Path,
) -> None:
    valid_zip = tmp_path / "archives" / "blink_archive_2026-04.zip"
    _write_real_zip(
        valid_zip,
        {
            "Front Door/clip1.mp4": b"real clip data",
            "Front Door/clip2.mp4": b"more real clip data",
        },
    )
    missing_zip = tmp_path / "archives" / "blink_archive_2026-05.zip"

    archiver, db = _make_archiver(tmp_path, clips=[])
    db.get_archived_clip_records = AsyncMock(
        return_value=[
            {
                "id": "valid-1",
                "archive_path": str(valid_zip),
                "camera": "Front Door",
                "file_path": "/share/blink-clips/clip1.mp4",
            },
            # Same ZIP as valid-1 — also exercises the per-pass member cache
            # being reused instead of re-opening the archive for every row.
            {
                "id": "valid-2",
                "archive_path": str(valid_zip),
                "camera": "Front Door",
                "file_path": "/share/blink-clips/clip2.mp4",
            },
            {"id": "orphan-1", "archive_path": str(missing_zip)},
            {"id": "orphan-2", "archive_path": str(missing_zip)},
        ]
    )

    removed = await archiver.prune_orphaned_archives()

    assert removed == 2
    assert db.delete_clip.await_args_list == [call("orphan-1"), call("orphan-2")]


async def test_prune_orphaned_archives_delete_failure_is_logged(
    tmp_path: Path,
) -> None:
    """A DB failure removing one orphaned row must be caught and logged,
    not propagate and abort the rest of the cleanup pass."""
    archiver, db = _make_archiver(tmp_path, clips=[])
    missing_zip = tmp_path / "archives" / "blink_archive_2026-05.zip"
    db.get_archived_clip_records = AsyncMock(
        return_value=[
            {"id": "c1", "archive_path": str(missing_zip)},
            {"id": "c2", "archive_path": str(missing_zip)},
        ]
    )
    db.delete_clip = AsyncMock(side_effect=[RuntimeError("connection dropped"), True])

    removed = await archiver.prune_orphaned_archives()

    assert removed == 1


async def test_prune_orphaned_archives_runs_regardless_of_enabled(
    tmp_path: Path,
) -> None:
    """Repairs existing bad data even when archiving itself is currently
    disabled — this is cleanup, not a feature of ongoing archiving."""
    archiver, db = _make_archiver(tmp_path, clips=[], enabled=False)
    missing_zip = tmp_path / "archives" / "blink_archive_2026-05.zip"
    db.get_archived_clip_records = AsyncMock(
        return_value=[{"id": "c1", "archive_path": str(missing_zip)}]
    )

    removed = await archiver.prune_orphaned_archives()

    assert removed == 1


# ---------------------------------------------------------------------------
# find_archive_member / extract_archive_member (the Library plays archived clips)
# ---------------------------------------------------------------------------


def _zip_with(path, *names):
    with zipfile.ZipFile(path, "w") as zf:
        for name in names:
            zf.writestr(name, b"data:" + name.encode())
    return path


def test_find_archive_member_exact_name(tmp_path):
    from blink_downloader.archiver import find_archive_member

    zp = _zip_with(tmp_path / "a.zip", "Front Door/c1.mp4", "Garage/c1.mp4")
    assert find_archive_member(zp, "Garage", "/x/y/c1.mp4") == "Garage/c1.mp4"


def test_find_archive_member_after_a_camera_rename(tmp_path):
    """The row says the camera is now "Porch"; the ZIP still has it under the
    folder the file was written to."""
    from blink_downloader.archiver import find_archive_member

    zp = _zip_with(tmp_path / "a.zip", "Front Door/c1.mp4", "Garage/c2.mp4")
    assert (
        find_archive_member(zp, "Porch", "/share/Front Door/2026-10-01/c1.mp4")
        == "Front Door/c1.mp4"
    )
    # Folder name unknown, but the file name is unique in the ZIP.
    assert find_archive_member(zp, "Porch", "/somewhere/else/c2.mp4") == "Garage/c2.mp4"
    # A camera with no name at all is filed under "unknown".
    zp2 = _zip_with(tmp_path / "b.zip", "unknown/c3.mp4")
    assert find_archive_member(zp2, "", "/x/c3.mp4") == "unknown/c3.mp4"


def test_find_archive_member_refuses_to_guess_between_two(tmp_path):
    from blink_downloader.archiver import find_archive_member

    zp = _zip_with(tmp_path / "a.zip", "One/c1.mp4", "Two/c1.mp4")
    assert find_archive_member(zp, "Three", "/x/c1.mp4") is None
    assert find_archive_member(zp, "Three", "/x/absent.mp4") is None


def test_find_archive_member_unreadable_zip(tmp_path):
    from blink_downloader.archiver import find_archive_member

    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"nope")
    assert find_archive_member(bad, "Cam", "/x/c1.mp4") is None
    assert find_archive_member(tmp_path / "missing.zip", "Cam", "/x/c1.mp4") is None


def test_extract_archive_member_writes_the_file_and_leaves_no_partial(tmp_path):
    from blink_downloader.archiver import extract_archive_member

    zp = _zip_with(tmp_path / "a.zip", "Cam/c1.mp4")
    dest = tmp_path / "cache" / "c1.mp4"
    extract_archive_member(zp, "Cam/c1.mp4", dest)
    assert dest.read_bytes() == b"data:Cam/c1.mp4"
    assert not list(dest.parent.glob("*.part"))


def test_extract_archive_member_cleans_up_when_the_member_is_missing(tmp_path):
    import pytest

    from blink_downloader.archiver import extract_archive_member

    zp = _zip_with(tmp_path / "a.zip", "Cam/c1.mp4")
    dest = tmp_path / "cache" / "c2.mp4"
    with pytest.raises(KeyError):
        extract_archive_member(zp, "Cam/c2.mp4", dest)
    assert not dest.exists()
    assert not list(dest.parent.glob("*.part"))


# ------------------------------------------------------------------
# A ZIP without records: emptied by deleting clips, or left behind
# ------------------------------------------------------------------


def _june_zip(tmp_path: Path, name: str = "blink_archive_2024-06.zip") -> Path:
    zip_path = tmp_path / "archives" / name
    _write_real_zip(zip_path, {"Cam/old.mp4": b"old"})
    return zip_path


async def test_run_does_not_add_to_a_zip_without_records(tmp_path: Path) -> None:
    """What it holds is unknown, and a clip added now would let deleting that
    clip take the whole ZIP with it."""
    left_over = _june_zip(tmp_path)
    before = left_over.read_bytes()
    archiver, db = _make_archiver(tmp_path, clips=_june_clips(tmp_path, 1))

    await archiver.run()

    assert left_over.read_bytes() == before
    beside = tmp_path / "archives" / "blink_archive_2024-06_2.zip"
    assert db.mark_archived.await_args_list == [call("c0", str(beside))]


@pytest.mark.parametrize(
    "name", ["blink_archive_2024-06.zip", "blink_archive_unknown.zip"]
)
async def test_remove_if_emptied_deletes_a_zip_no_record_points_at(
    tmp_path: Path, name: str
) -> None:
    zip_path = _june_zip(tmp_path, name)
    archiver, _ = _make_archiver(tmp_path, clips=[])

    await archiver.remove_if_emptied(str(zip_path))

    assert not zip_path.exists()


async def test_remove_if_emptied_keeps_a_zip_that_still_has_records(
    tmp_path: Path,
) -> None:
    zip_path = _june_zip(tmp_path)
    archiver, db = _make_archiver(tmp_path, clips=[])
    # The same file, recorded under another spelling of the folder.
    db.get_archive_groups.return_value = [
        {"archive_path": f"/elsewhere/{zip_path.name}"}
    ]

    await archiver.remove_if_emptied(str(zip_path))

    assert zip_path.exists()


@pytest.mark.parametrize(
    "relative", ["archives/holiday.zip", "blink_archive_2024-06.zip", ""]
)
async def test_remove_if_emptied_only_touches_its_own_zips(
    tmp_path: Path, relative: str
) -> None:
    other = tmp_path / relative if relative else Path("")
    if relative:
        _write_real_zip(other, {"a.mp4": b"a"})
    archiver, _ = _make_archiver(tmp_path, clips=[])

    await archiver.remove_if_emptied(str(other) if relative else "")

    assert other.exists()


async def test_remove_if_emptied_only_warns_when_it_fails(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    zip_path = _june_zip(tmp_path)
    archiver, db = _make_archiver(tmp_path, clips=[])
    db.get_archive_groups.side_effect = RuntimeError("database away")

    await archiver.remove_if_emptied(str(zip_path))

    assert zip_path.exists()
    assert "Could not remove the emptied archive" in caplog.text


async def test_remove_if_emptied_waits_for_the_month_being_written(
    tmp_path: Path,
) -> None:
    """A clip is in the ZIP before it is recorded: judging the ZIP in between
    would delete the only copy."""
    zip_path = _june_zip(tmp_path)
    archiver, db = _make_archiver(tmp_path, clips=_june_clips(tmp_path, 1))
    recorded = [{"archive_path": str(zip_path)}]
    db.get_archive_groups.side_effect = lambda: list(recorded)
    deletions: list[asyncio.Task[None]] = []

    async def mark_archived(_clip_id: str, archive_path: str) -> None:
        # The last older clip is deleted just before this one is recorded.
        recorded.clear()
        deletions.append(asyncio.create_task(archiver.remove_if_emptied(archive_path)))
        for _ in range(5):
            await asyncio.sleep(0)
        recorded.append({"archive_path": archive_path})

    db.mark_archived.side_effect = mark_archived

    await archiver.run()
    await asyncio.gather(*deletions)

    with zipfile.ZipFile(zip_path) as zf:
        assert "Cam/clip0.mp4" in zf.namelist()


async def test_the_storage_tab_does_not_wait_for_a_whole_month(
    tmp_path: Path,
) -> None:
    """Listing left-over ZIPs gets its turn between two clips (BCD-275)."""
    archiver, db = _make_archiver(tmp_path, clips=_june_clips(tmp_path, 4))
    listing: list[asyncio.Task[list[dict]]] = []
    done_after: list[int] = []

    async def mark_archived(_clip_id: str, _archive_path: str) -> None:
        if not listing:
            listing.append(asyncio.create_task(archiver.unrecorded_archives()))
            listing[0].add_done_callback(
                lambda _task: done_after.append(db.mark_archived.await_count)
            )
            await asyncio.sleep(0)

    db.mark_archived.side_effect = mark_archived

    assert len(await archiver.run()) == 4
    assert done_after[0] < 4


async def test_a_retry_after_a_failed_record_uses_the_same_zip(
    tmp_path: Path,
) -> None:
    """Not a second ZIP beside the first for every run the database is away."""
    archiver, db = _make_archiver(tmp_path, clips=_june_clips(tmp_path, 1))
    db.mark_archived.side_effect = [RuntimeError("connection dropped"), None]

    await archiver.run()
    # A clip its ZIP already holds is simply added again.
    with pytest.warns(UserWarning, match="Duplicate name"):
        assert len(await archiver.run()) == 1

    zips = list((tmp_path / "archives").glob("*.zip"))
    assert [z.name for z in zips] == ["blink_archive_2024-06.zip"]


async def test_unrecorded_archives_lists_only_left_over_zips(tmp_path: Path) -> None:
    left_over = _june_zip(tmp_path)
    used = _june_zip(tmp_path, "blink_archive_2024-07.zip")
    _june_zip(tmp_path, "holiday.zip")
    # A name it would have given, but nothing that can be measured.
    (tmp_path / "archives" / "blink_archive_2024-05.zip").symlink_to(
        tmp_path / "gone.zip"
    )
    archiver, db = _make_archiver(tmp_path, clips=[])
    db.get_archive_groups.return_value = [{"archive_path": str(used)}]

    assert await archiver.unrecorded_archives() == [
        {"archive_path": str(left_over), "size": left_over.stat().st_size}
    ]


async def test_remove_unrecorded_archive_deletes_only_a_left_over(
    tmp_path: Path,
) -> None:
    left_over = _june_zip(tmp_path)
    used = _june_zip(tmp_path, "blink_archive_2024-07.zip")
    archiver, db = _make_archiver(tmp_path, clips=[])
    db.get_archive_groups.return_value = [{"archive_path": str(used)}]

    assert await archiver.remove_unrecorded_archive(str(used)) is False
    assert await archiver.remove_unrecorded_archive(str(left_over)) is True
    assert used.exists()
    assert not left_over.exists()


async def test_remove_if_emptied_says_nothing_about_a_zip_already_gone(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    archiver, _ = _make_archiver(tmp_path, clips=[])

    with caplog.at_level(logging.INFO):
        await archiver.remove_if_emptied(
            str(tmp_path / "archives" / "blink_archive_2024-06.zip")
        )

    assert [r for r in caplog.records if r.name.startswith("blink_downloader")] == []


async def test_no_zip_counts_as_left_over_while_the_library_is_off(
    tmp_path: Path,
) -> None:
    zip_path = _june_zip(tmp_path)
    archiver, db = _make_archiver(tmp_path, clips=[])
    db.is_open = False

    assert await archiver.unrecorded_archives() == []
    assert await archiver.remove_unrecorded_archive(str(zip_path)) is False
    assert zip_path.exists()


# ------------------------------------------------------------------
# Two clips with one file name (a filename_format with no date)
# ------------------------------------------------------------------


def _same_name_clips(tmp_path: Path, *days: str) -> list[dict]:
    """One ``Cam.mp4`` per June day, each in its own date folder."""
    clips = []
    for day in days:
        src = tmp_path / f"2024-06-{day}" / "Cam.mp4"
        src.parent.mkdir(exist_ok=True)
        src.write_bytes(f"video of June {day}".encode())
        clips.append(
            {
                "id": day,
                "camera": "Cam",
                "file_path": str(src),
                "timestamp": f"2024-06-{day}T00:00:00+00:00",
            }
        )
    return clips


def _played(db: MagicMock) -> dict[str, bytes]:
    """What each clip recorded as archived would play."""
    played = {}
    for args in db.mark_archived.await_args_list:
        clip_id, zip_path = args.args
        member = find_archive_member(zip_path, "Cam", f"/x/2024-06-{clip_id}/Cam.mp4")
        assert member is not None
        with zipfile.ZipFile(zip_path) as zf:
            played[clip_id] = zf.read(member)
    return played


async def test_two_clips_with_one_name_go_into_two_zips(tmp_path: Path) -> None:
    """A second entry of that name would hide the first clip's video."""
    clips = _same_name_clips(tmp_path, "01", "02", "03")
    archiver, db = _make_archiver(tmp_path, clips=clips)

    async def recorded_groups() -> list[dict]:
        return [
            {"archive_path": args.args[1]} for args in db.mark_archived.await_args_list
        ]

    db.get_archive_groups = AsyncMock(side_effect=recorded_groups)

    assert len(await archiver.run()) == 3

    assert [z.name for z in sorted((tmp_path / "archives").glob("*.zip"))] == [
        "blink_archive_2024-06.zip",
        "blink_archive_2024-06_2.zip",
        "blink_archive_2024-06_3.zip",
    ]
    assert _played(db) == {
        day: f"video of June {day}".encode() for day in ("01", "02", "03")
    }


async def test_a_later_run_does_not_hide_an_archived_clip(tmp_path: Path) -> None:
    first, second = _same_name_clips(tmp_path, "01", "02")
    archiver, db = _make_archiver(tmp_path, clips=[first])
    await archiver.run()
    main = tmp_path / "archives" / "blink_archive_2024-06.zip"
    before = main.read_bytes()
    db.get_clips_to_archive.return_value = [second]
    db.get_archive_groups.return_value = [{"archive_path": str(main)}]

    assert len(await archiver.run()) == 1

    assert main.read_bytes() == before
    assert _played(db) == {"01": b"video of June 01", "02": b"video of June 02"}


async def test_a_zip_that_cannot_be_read_is_left_to_the_write(tmp_path: Path) -> None:
    (clip,) = _same_name_clips(tmp_path, "01")
    zip_path = tmp_path / "blink.zip"

    assert not _name_taken(zip_path, "Cam/Cam.mp4", Path(clip["file_path"]))
    zip_path.write_bytes(b"not a zip")
    assert not _name_taken(zip_path, "Cam/Cam.mp4", Path(clip["file_path"]))
