"""Archived clips are stored, and the archive age limit set on the Storage tab."""

from __future__ import annotations

import logging
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

from blink_downloader import archive_cache, archive_rules
from blink_downloader.app import BlinkClipDownloaderApp
from blink_downloader.archiver import (
    ClipArchiver,
    extract_archive_member,
    find_archive_member,
)
from blink_downloader.clip_protection import ClipProtection
from blink_downloader.media_server import MediaServer
from blink_downloader.media_server.access_control import TOKEN_ROUTES
from blink_downloader.storage import StorageManager
from blink_downloader.zip_journal import append_member

VIDEO = b"video" * 2000


def _ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def _protection(db, tmp_path: Path, **options) -> ClipProtection:
    uploads = options.pop("uploads", True)
    settings = {"keep_suspicious": False, "library": True, **options}
    return ClipProtection(
        db,
        StorageManager(tmp_path, 0, 30, True, True, "{camera}_{timestamp}"),
        delete_oldest=False,
        upload_waiting=lambda: uploads,
        held_paths=list,
        cameras=list,
        **settings,
    )


def _archiver(db, tmp_path: Path) -> ClipArchiver:
    return ClipArchiver(db, tmp_path / "archives", archive_after_days=21, enabled=True)


async def _expire(db, tmp_path: Path, days: int = 30, **options) -> int:
    return await _archiver(db, tmp_path).remove_expired_archives(
        days, _protection(db, tmp_path, **options).archived_clips
    )


async def _archived(
    db, tmp_path: Path, clip_id: str, timestamp: str, zip_name: str = ""
) -> Path:
    """Record *clip_id* as archived in its month's ZIP, thumbnail left behind."""
    video = tmp_path / "Front" / f"{clip_id}.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(VIDEO)
    video.with_suffix(".jpg").write_bytes(b"thumb")
    zip_path = (
        tmp_path / "archives" / (zip_name or f"blink_archive_{timestamp[:7]}.zip")
    )
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    append_member(zip_path, video, f"Front/{video.name}")
    await db.add_clip(
        {"id": clip_id, "camera": "Front", "path": str(video), "timestamp": timestamp}
    )
    await db.mark_archived(clip_id, str(zip_path))
    video.unlink()
    return zip_path


# ------------------------------------------------------------------
# Stored, not deflated
# ------------------------------------------------------------------


def test_clips_are_stored_without_compression(tmp_path: Path) -> None:
    src = tmp_path / "clip.mp4"
    src.write_bytes(VIDEO)
    zip_path = tmp_path / "blink_archive_2026-01.zip"

    append_member(zip_path, src, "Front/first.mp4")
    append_member(zip_path, src, "Front/second.mp4")

    with zipfile.ZipFile(zip_path) as zf:
        assert [i.compress_type for i in zf.infolist()] == [zipfile.ZIP_STORED] * 2


def test_an_older_deflated_archive_takes_new_clips_and_still_plays(
    tmp_path: Path,
) -> None:
    zip_path = tmp_path / "blink_archive_2026-01.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Front/old.mp4", VIDEO)
    src = tmp_path / "new.mp4"
    src.write_bytes(VIDEO)

    append_member(zip_path, src, "Front/new.mp4")

    for name in ("old.mp4", "new.mp4"):
        member = find_archive_member(zip_path, "Front", tmp_path / name)
        assert member is not None
        assert member == f"Front/{name}"
        extract_archive_member(zip_path, member, tmp_path / "out" / name)
        assert (tmp_path / "out" / name).read_bytes() == VIDEO
    with zipfile.ZipFile(zip_path) as zf:
        assert [i.compress_type for i in zf.infolist()] == [
            zipfile.ZIP_DEFLATED,
            zipfile.ZIP_STORED,
        ]


# ------------------------------------------------------------------
# The age limit
# ------------------------------------------------------------------


async def test_a_month_past_the_limit_goes_with_its_records_and_thumbnails(
    db, tmp_path: Path, caplog
) -> None:
    old = await _archived(db, tmp_path, "old1", _ago(200))
    numbered = await _archived(db, tmp_path, "old2", _ago(200), f"{old.stem}_2.zip")
    recent = await _archived(db, tmp_path, "recent", _ago(10))

    with caplog.at_level(logging.INFO):
        assert await _expire(db, tmp_path) == 2

    assert not old.exists()
    assert not numbered.exists()
    assert recent.exists()
    assert [c["id"] for c in await db.get_archived_cleanup_clips()] == ["recent"]
    assert not (tmp_path / "Front" / "old1.jpg").exists()
    assert (tmp_path / "Front" / "recent.jpg").exists()
    assert "older than the archive age limit" in caplog.text


async def test_the_copy_made_to_play_an_expired_clip_goes_too(
    db, tmp_path: Path
) -> None:
    await _archived(db, tmp_path, "old", _ago(200))
    await _archived(db, tmp_path, "recent", _ago(10))
    archive_cache.ARCHIVE_CACHE_DIR.mkdir(parents=True)
    old = archive_cache.copy_path("old", ".mp4")
    recent = archive_cache.copy_path("recent", ".mp4")
    old.write_bytes(VIDEO)
    recent.write_bytes(VIDEO)

    assert await _expire(db, tmp_path) == 1

    assert not old.exists()
    assert recent.exists()


async def test_without_a_limit_every_archive_is_kept(db, tmp_path: Path) -> None:
    old = await _archived(db, tmp_path, "old", _ago(3000))

    assert await _expire(db, tmp_path, days=0) == 0

    assert old.exists()


@pytest.mark.parametrize("why", ["starred", "upload", "suspicious", "media_missing"])
async def test_one_protected_clip_keeps_its_whole_month(
    db, tmp_path: Path, why: str
) -> None:
    when = _ago(200)
    zip_path = await _archived(db, tmp_path, "plain", when)
    await _archived(db, tmp_path, "special", when)
    if why == "starred":
        await db.star_clip("special", True)
    elif why == "upload":
        await db.enqueue_for_gdrive_upload("special", "Front", "/special.mp4")
    elif why == "suspicious":
        await db.add_analysis_result(
            {
                "clip_id": "special",
                "camera": "Front",
                "is_suspicious": True,
                "analyzed_at": when,
            }
        )
    else:
        assert db._pool is not None
        await db._pool.execute("UPDATE clips SET media_missing=TRUE WHERE id='special'")

    assert await _expire(db, tmp_path, keep_suspicious=True) == 0

    assert zip_path.exists()
    assert len(await db.get_archived_cleanup_clips()) == 2


async def test_what_is_not_being_kept_does_not_keep_a_month(db, tmp_path: Path) -> None:
    """A suspicious clip with keep_suspicious off, and an upload that can no
    longer happen."""
    when = _ago(200)
    zip_path = await _archived(db, tmp_path, "special", when)
    await db.enqueue_for_gdrive_upload("special", "Front", "/special.mp4")
    await db.add_analysis_result(
        {
            "clip_id": "special",
            "camera": "Front",
            "is_suspicious": True,
            "analyzed_at": when,
        }
    )

    assert await _expire(db, tmp_path, uploads=False) == 1

    assert not zip_path.exists()


async def test_a_month_that_is_not_wholly_past_the_limit_is_kept(
    db, tmp_path: Path
) -> None:
    # The first of the month that is 40 days back: older than the limit
    # itself, in a month that had not ended 40 days ago.
    first = (datetime.now(UTC) - timedelta(days=40)).replace(day=1)
    zip_path = await _archived(db, tmp_path, "early", first.isoformat())

    assert await _expire(db, tmp_path, days=40) == 0

    assert zip_path.exists()


@pytest.mark.parametrize("timestamp", [_ago(5), "not a time"])
async def test_a_record_not_known_to_be_old_keeps_its_zip(
    db, tmp_path: Path, timestamp: str
) -> None:
    zip_path = await _archived(
        db, tmp_path, "clip", timestamp, "blink_archive_2020-01.zip"
    )

    assert await _expire(db, tmp_path) == 0

    assert zip_path.exists()


@pytest.mark.parametrize(
    "name", ["holiday.zip", "blink_archive_unknown.zip", "elsewhere"]
)
async def test_only_the_add_ons_own_zips_are_deleted(
    db, tmp_path: Path, name: str
) -> None:
    if name == "elsewhere":
        name = "../kept/blink_archive_2020-01.zip"
    zip_path = await _archived(db, tmp_path, "clip", "2020-01-05T10:00:00+00:00", name)

    assert await _expire(db, tmp_path) == 0

    assert zip_path.exists()


async def test_a_zip_already_gone_still_loses_its_records(db, tmp_path: Path) -> None:
    zip_path = await _archived(db, tmp_path, "clip", _ago(200))
    zip_path.unlink()

    assert await _expire(db, tmp_path) == 1


async def test_a_zip_that_cannot_be_deleted_keeps_its_records(
    db, tmp_path: Path, caplog
) -> None:
    zip_path = await _archived(db, tmp_path, "clip", _ago(200))

    with patch.object(Path, "unlink", side_effect=OSError("read only")):
        assert await _expire(db, tmp_path) == 0

    assert zip_path.exists()
    assert len(await db.get_archived_cleanup_clips()) == 1
    assert "read only" in caplog.text


async def test_records_that_could_not_be_removed_go_next_time(
    db, tmp_path: Path, caplog
) -> None:
    zip_path = await _archived(db, tmp_path, "clip", _ago(200))

    with patch.object(
        db, "delete_clips_by_archive_path", AsyncMock(side_effect=OSError("down"))
    ):
        assert await _expire(db, tmp_path) == 0
    assert not zip_path.exists()
    assert "will retry" in caplog.text

    assert await _expire(db, tmp_path) == 1


async def test_a_thumbnail_stays_with_a_video_that_is_still_there(
    db, tmp_path: Path, caplog
) -> None:
    await _archived(db, tmp_path, "left", _ago(200))
    await _archived(db, tmp_path, "stuck", _ago(200))
    video = tmp_path / "Front" / "left.mp4"
    video.write_bytes(VIDEO)
    # A thumbnail that cannot be removed.
    stuck = tmp_path / "Front" / "stuck.jpg"
    stuck.unlink()
    stuck.mkdir()

    assert await _expire(db, tmp_path) == 2

    assert video.with_suffix(".jpg").exists()
    assert "Could not delete the thumbnail" in caplog.text


async def test_without_the_library_there_is_nothing_to_expire(
    db, tmp_path: Path
) -> None:
    await _archived(db, tmp_path, "clip", _ago(200))

    assert await _protection(db, tmp_path, library=False).archived_clips() == []


# ------------------------------------------------------------------
# What the Storage tab is told before anything is deleted
# ------------------------------------------------------------------


async def test_the_preview_counts_what_would_go_and_changes_nothing(
    db, tmp_path: Path
) -> None:
    old = await _archived(db, tmp_path, "old1", _ago(200))
    await _archived(db, tmp_path, "old2", _ago(200))
    held = await _archived(db, tmp_path, "star", _ago(400))
    await db.star_clip("star", True)
    gone = await _archived(db, tmp_path, "gone", _ago(600))
    gone.unlink()
    await _archived(db, tmp_path, "recent", _ago(10))

    due = await _archiver(db, tmp_path).preview_expired_archives(
        30, _protection(db, tmp_path).archived_clips
    )

    assert due == {
        "archives": 2,
        "clips": 3,
        "bytes": old.stat().st_size,
        "kept_archives": 1,
    }
    assert held.exists()
    assert len(await db.get_archived_cleanup_clips()) == 5


async def test_the_preview_of_no_limit_is_empty(db, tmp_path: Path) -> None:
    await _archived(db, tmp_path, "old", _ago(3000))
    archived_clips = AsyncMock()

    due = await _archiver(db, tmp_path).preview_expired_archives(0, archived_clips)

    assert due == {"archives": 0, "clips": 0, "bytes": 0, "kept_archives": 0}
    archived_clips.assert_not_awaited()


# ------------------------------------------------------------------
# The saved limit
# ------------------------------------------------------------------


def test_there_is_no_limit_until_one_is_saved() -> None:
    assert archive_rules.load_retention_days() == 0

    archive_rules.save_retention_days(365)

    assert archive_rules.load_retention_days() == 365


def test_a_save_that_fails_keeps_the_old_limit() -> None:
    archive_rules.save_retention_days(365)

    with (
        patch("os.replace", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full"),
    ):
        archive_rules.save_retention_days(30)

    assert archive_rules.load_retention_days() == 365


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[30]",
        "{}",
        '{"retention_days": "30"}',
        '{"retention_days": true}',
        '{"retention_days": -1}',
        '{"retention_days": 1.5}',
        '{"retention_days": 3651}',
    ],
)
def test_a_file_that_is_not_clearly_a_limit_keeps_everything(
    content: str, caplog
) -> None:
    archive_rules.SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    archive_rules.SETTINGS_FILE.write_text(content)

    assert archive_rules.load_retention_days() == 0
    assert "no archive is deleted" in caplog.text


# ------------------------------------------------------------------
# Web API
# ------------------------------------------------------------------

_URL = "/api/storage/archive/retention"


def _server(db, tmp_path: Path, *, library: bool = True) -> MediaServer:
    return MediaServer(
        db=db,
        port=0,
        archiver=_archiver(db, tmp_path),
        clip_protection=_protection(
            db, tmp_path, library=library, keep_suspicious=True
        ),
    )


def _client(server: MediaServer) -> TestClient:
    return TestClient(TestServer(server._build_app()))


async def test_the_limit_is_previewed_saved_and_reported(db, tmp_path: Path) -> None:
    zip_path = await _archived(db, tmp_path, "old", _ago(200))
    nothing = {"archives": 0, "clips": 0, "bytes": 0, "kept_archives": 0}
    due = {
        "archives": 1,
        "clips": 1,
        "bytes": zip_path.stat().st_size,
        "kept_archives": 0,
    }

    async with _client(_server(db, tmp_path)) as client:
        before = await (await client.get(_URL)).json()
        preview = await (
            await client.post(f"{_URL}/preview", json={"retention_days": 30})
        ).json()
        assert archive_rules.load_retention_days() == 0
        saved = await client.put(_URL, json={"retention_days": 30})
        after = await (await client.get(_URL)).json()

    assert before == {
        "available": True,
        "retention_days": 0,
        "keep_suspicious": True,
        "due": nothing,
    }
    assert preview == due
    assert saved.status == 200
    assert after["retention_days"] == 30
    assert after["due"] == due
    # Saving deletes nothing; the poll cycle does.
    assert zip_path.exists()


@pytest.mark.parametrize("body", [{}, {"retention_days": "30"}, {"retention_days": -1}])
async def test_a_value_that_is_not_a_limit_is_refused(
    db, tmp_path: Path, body: dict
) -> None:
    async with _client(_server(db, tmp_path)) as client:
        saved = await client.put(_URL, json=body)
        previewed = await client.post(f"{_URL}/preview", json=body)

    assert (saved.status, previewed.status) == (400, 400)
    assert not archive_rules.SETTINGS_FILE.exists()


@pytest.mark.parametrize("missing", ["library", "services"])
async def test_without_the_library_there_is_no_age_limit(
    db, tmp_path: Path, missing: str
) -> None:
    server = (
        _server(db, tmp_path, library=False)
        if missing == "library"
        else MediaServer(db=db, port=0)
    )

    async with _client(server) as client:
        read = await (await client.get(_URL)).json()
        saved = await client.put(_URL, json={"retention_days": 30})
        previewed = await client.post(f"{_URL}/preview", json={"retention_days": 30})

    assert read == {"available": False}
    assert (saved.status, previewed.status) == (503, 503)


async def test_a_limit_that_cannot_be_written_is_reported(db, tmp_path: Path) -> None:
    async with _client(_server(db, tmp_path)) as client:
        with patch("os.replace", side_effect=OSError("read only")):
            saved = await client.put(_URL, json={"retention_days": 30})

    assert saved.status == 500
    assert archive_rules.load_retention_days() == 0


def test_the_access_token_does_not_open_the_limit() -> None:
    assert not any("retention" in str(route) for route in TOKEN_ROUTES)


# ------------------------------------------------------------------
# Wiring
# ------------------------------------------------------------------


async def test_the_poll_cycle_expires_archives_after_queuing_for_drive(
    base_config,
) -> None:
    app = BlinkClipDownloaderApp(base_config)
    archive_rules.save_retention_days(90)
    steps: list[str] = []
    app._downloader.refresh_camera_state = AsyncMock(return_value=False)
    app._downloader.download_new_clips = AsyncMock(return_value=[])
    app._battery_monitor.check_and_alert = AsyncMock()
    app._archiver.run = AsyncMock(return_value=[{"id": "c1"}])
    app._gdrive_queue.enqueue = AsyncMock(side_effect=lambda _: steps.append("queue"))
    app._archiver.remove_expired_archives = AsyncMock(
        side_effect=lambda *_: steps.append("expire")
    )

    with (
        patch.object(app, "_publish_storage_sensors", AsyncMock()),
        patch.object(app, "_check_usb_drives", AsyncMock()),
    ):
        await app._poll_cycle()

    assert steps == ["queue", "expire"]
    app._archiver.remove_expired_archives.assert_awaited_once_with(
        90, app._protection.archived_clips
    )
