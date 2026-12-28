"""The download folder's running total, through a whole poll and cleanup (BCD-175)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from blink_downloader import folder_index
from blink_downloader.app import BlinkClipDownloaderApp


@pytest.fixture
def app(base_config):
    base_config.max_clips_per_poll = 20
    base_config.max_storage_gb = 1.0
    base_config.retention_days = 30
    base_config.download_thumbnails = True
    base_config.enable_library_db = True
    a = BlinkClipDownloaderApp(base_config)
    for name in ("notify", "announce", "dismiss", "fire_event", "update_sensor"):
        setattr(a._notifier, name, AsyncMock(return_value=True))
    a._notifier.call_webhook = AsyncMock(return_value=True)
    a._tracker.save = MagicMock()
    downloader = a._downloader
    downloader._blink = MagicMock()
    downloader._persist_auth = MagicMock()
    downloader.refresh_camera_state = AsyncMock(return_value=False)
    downloader._get_session = MagicMock()

    async def stream(*args) -> int:
        dest = args[2]
        dest.write_bytes(dest.name.encode() * 10)
        return dest.stat().st_size

    downloader._stream_attempt = AsyncMock(side_effect=stream)
    return a


async def _ffmpeg(*args, **_kwargs):
    """Stand in for ffmpeg: write the thumbnail it was asked for."""
    Path(args[-1]).write_bytes(b"thumbnail")
    return MagicMock(wait=AsyncMock(return_value=0))


async def _poll(app, count: int = 20) -> None:
    now = datetime.now(UTC)
    clips = [
        {
            "id": n,
            "device_name": "Front",
            "created_at": (now - timedelta(seconds=n * 5)).isoformat(),
            "media": f"/clip/{n}.mp4",
            "network_id": 1,
            "duration": 10,
        }
        for n in range(1, count + 1)
    ]
    app._downloader._fetch_clip_list = AsyncMock(return_value=(clips, True))
    with patch("blink_downloader.downloader.asyncio.create_subprocess_exec", _ffmpeg):
        await app._poll_cycle()


async def _download_from_the_usb_drive(app) -> None:
    async def download_video(_blink, path, **_kwargs) -> bool:
        Path(path).write_bytes(b"usb clip" * 100)
        return True

    item = MagicMock(
        id=77,
        size=800,
        created_at=datetime.now(UTC) - timedelta(hours=1),
        prepare_download=AsyncMock(),
        download_video=download_video,
    )
    item.name = "Back"
    app._downloader._blink.sync = {"Home": MagicMock()}
    app._downloader._refresh_local_storage_manifest = AsyncMock(return_value={item})
    with (
        patch("blink_downloader.downloader.asyncio.create_subprocess_exec", _ffmpeg),
        patch("blink_downloader.downloader.probe_clip_duration", return_value=8),
    ):
        assert len(await app._downloader.download_local_storage_clips()) == 1


def _walked(app) -> int:
    """What a walk of the download folder finds now."""
    base = app._config.download_path
    return sum(p.stat().st_size for p in base.rglob("*") if p.is_file())


async def test_a_poll_with_twenty_new_clips_walks_the_folder_once(app):
    with patch.object(folder_index, "_walk", wraps=folder_index._walk) as walk:
        await _poll(app)
        assert app._session_downloads == 20
        assert walk.call_count == 1
        await _poll(app)

    assert walk.call_count == 1
    assert app._media_server.extra_status["disk"]["used_bytes"] == _walked(app)


async def test_the_total_stays_right_through_downloads_and_cleanup(app):
    db = app._db
    with patch.object(folder_index, "_walk", wraps=folder_index._walk) as walk:
        await _poll(app, 8)
        await _download_from_the_usb_drive(app)
        assert app._storage.used_bytes() == _walked(app)
        clips = sorted(app._config.download_path.rglob("*.mp4"))
        assert len(clips) == 9

        def record(path: Path, **extra) -> dict:
            return {
                "id": path.stem,
                "camera": "Front",
                "file_path": str(path),
                "timestamp": "2020-01-15T10:00:00+00:00",
                **extra,
            }

        # Deleted from the Library.
        db.delete_clip = AsyncMock(return_value=True)
        await app._media_server._remove_clip(record(clips[0]))
        assert app._storage.used_bytes() == _walked(app)

        # Archived into a monthly ZIP.
        app._archiver._enabled = True
        db.get_clips_to_archive = AsyncMock(
            return_value=[record(clips[1]), record(clips[2])]
        )
        db.get_archive_groups = AsyncMock(return_value=[])
        db.mark_archived = AsyncMock()
        app._not_own_files = AsyncMock(return_value=set())
        assert len(await app._archiver.run()) == 2
        (archive,) = app._archive_dir.glob("*.zip")
        assert app._storage.used_bytes() == _walked(app)

        # Expired by retention.
        db.get_recorded_clip_times = AsyncMock(return_value=[record(clips[3])])
        await app._remove_expired_clips()
        assert not clips[3].exists()
        assert app._storage.used_bytes() == _walked(app)

        # Deleted to stay under the storage limit.
        app._storage._max_bytes = app._storage.used_bytes()
        assert app._storage.delete_oldest_until_under_quota(
            {str(clips[4]): "2020-01-15T10:00:00+00:00"}
        ) == [clips[4]]
        assert app._storage.used_bytes() == _walked(app)

        # The monthly ZIP deleted from the Storage tab.
        archived = record(clips[1], archived=True, archive_path=str(archive))
        db.get_clips_by_archive_path = AsyncMock(return_value=[archived])
        db.delete_clips_by_archive_path = AsyncMock(return_value=1)
        request = MagicMock()
        request.rel_url.query = {"archive_path": str(archive)}
        app._media_server._gdrive_client = None
        await app._media_server._handle_delete_archive(request)
        assert not archive.exists()
        assert app._storage.used_bytes() == _walked(app)
        assert walk.call_count == 1

        # A restore or a copy puts files back without the add-on: the library
        # scan that looks for them counts again.
        (app._config.download_path / "Front" / "restored.mp4").write_bytes(b"x" * 99)
        await app._reimport_library()
        assert app._storage.used_bytes() == _walked(app)
        assert walk.call_count == 2
