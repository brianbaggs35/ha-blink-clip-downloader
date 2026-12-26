"""Videos under ``download_path`` that are not the add-on's stay as they are."""

from __future__ import annotations

import asyncio
import zipfile
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from blink_downloader.app import BlinkClipDownloaderApp
from blink_downloader.archiver import ClipArchiver
from blink_downloader.database import ClipDatabase
from blink_downloader.library_scanner import (
    import_existing_clips,
    unrecognised_imports,
)
from blink_downloader.storage import StorageManager

OWN = "Front_Door/2024-06-01/Front_Door_20240601_080000.mp4"
FLAT = "Back_Yard_20240601_090000.mp4"
WEDDING = "holiday/wedding.mp4"
PHONE = "IMG_20240101_120000.mp4"


@pytest.fixture(autouse=True)
def _no_ffprobe() -> Iterator[None]:
    with patch(
        "blink_downloader.library_scanner.probe_clip_duration",
        AsyncMock(return_value=5),
    ):
        yield


def _file(download_path: Path, name: str) -> Path:
    path = download_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(name.encode())
    return path


def _storage(download_path: Path) -> StorageManager:
    return StorageManager(
        download_path,
        max_storage_gb=0,
        retention_days=30,
        organize_by_camera=True,
        organize_by_date=True,
        filename_format="{camera}_{timestamp}",
    )


async def _add(
    db: ClipDatabase, clip_id: str, path: Path, camera: str = "Front Door"
) -> None:
    await db.add_clip(
        {
            "id": clip_id,
            "camera": camera,
            "path": str(path),
            "timestamp": "2024-06-01T08:00:00+00:00",
        }
    )


async def _paths(db: ClipDatabase) -> set[str]:
    return await db.get_all_file_paths()


@pytest.mark.parametrize(
    ("name", "cameras", "own"),
    [
        (OWN, [], True),
        (FLAT, [], False),
        (FLAT, ["Back Yard"], True),
        (WEDDING, ["Back Yard"], False),
        (PHONE, ["Back Yard"], False),
    ],
)
def test_storage_knows_its_own_layout(
    tmp_path: Path, name: str, cameras: list[str], own: bool
) -> None:
    assert _storage(tmp_path).wrote(tmp_path / name, cameras) is own


def test_a_file_outside_the_download_folder_is_not_recognised(tmp_path: Path) -> None:
    elsewhere = tmp_path / "other" / "Front_Door_20240601_080000.mp4"

    assert not _storage(tmp_path / "clips").wrote(elsewhere, ["Front Door"])


async def test_the_scan_leaves_other_videos_out(
    db: ClipDatabase, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    own = _file(tmp_path, OWN)
    _file(tmp_path, WEDDING)
    _file(tmp_path, PHONE)

    with caplog.at_level("INFO"):
        added = await import_existing_clips(
            db, tmp_path, partial(_storage(tmp_path).wrote, cameras=[])
        )

    assert added == 1
    assert await _paths(db) == {str(own)}
    assert "Not importing 2 .mp4 file(s)" in caplog.text


async def test_only_unrecognised_imported_records_are_reported(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _add(db, "import-own", tmp_path / OWN)
    await _add(db, "import-wedding", tmp_path / WEDDING)
    # Downloaded by the add-on, whatever its name looks like.
    await _add(db, "99001", tmp_path / "renamed-by-hand.mp4")

    found = await unrecognised_imports(
        db, partial(_storage(tmp_path).wrote, cameras=[])
    )

    assert found == {str(tmp_path / WEDDING)}


async def test_archiving_moves_only_the_add_ons_own_files(
    db: ClipDatabase, tmp_path: Path
) -> None:
    own, wedding = _file(tmp_path, OWN), _file(tmp_path, WEDDING)
    await _add(db, "import-own", own)
    await _add(db, "import-wedding", wedding)
    await _add(db, "import-removed", tmp_path / "holiday" / "gone.mp4")
    archiver = ClipArchiver(
        db,
        tmp_path / "archives",
        archive_after_days=30,
        enabled=True,
        leave_alone=partial(
            unrecognised_imports, db, partial(_storage(tmp_path).wrote, cameras=[])
        ),
    )

    archived = await archiver.run()

    assert [clip["id"] for clip in archived] == ["import-own"]
    assert not own.exists()
    assert wedding.read_bytes() == WEDDING.encode()
    (zip_path,) = (tmp_path / "archives").glob("*.zip")
    with zipfile.ZipFile(zip_path) as zf:
        assert zf.namelist() == ["Front Door/Front_Door_20240601_080000.mp4"]
    # The record of a file that has since been removed is still cleared.
    moved, stayed = (
        await db.get_clip("import-own"),
        await db.get_clip("import-wedding"),
    )
    assert moved is not None
    assert moved["archived"]
    assert stayed is not None
    assert not stayed["archived"]
    assert await db.get_clip("import-removed") is None


async def test_archiving_writes_no_zip_for_other_videos_alone(
    db: ClipDatabase, tmp_path: Path
) -> None:
    wedding = _file(tmp_path, WEDDING)
    await _add(db, "import-wedding", wedding)
    archiver = ClipArchiver(
        db,
        tmp_path / "archives",
        archive_after_days=30,
        enabled=True,
        leave_alone=AsyncMock(return_value={str(wedding)}),
    )

    assert await archiver.run() == []
    assert not (tmp_path / "archives").exists()


async def test_no_thumbnail_is_written_beside_another_video(
    db: ClipDatabase, app: BlinkClipDownloaderApp, tmp_path: Path
) -> None:
    own, wedding = _file(tmp_path, OWN), _file(tmp_path, WEDDING)
    await _add(db, "import-own", own)
    await _add(db, "import-wedding", wedding)
    app._config.download_thumbnails = True
    app._downloader._db = db

    with patch.object(
        app._downloader, "_generate_thumbnail", AsyncMock(return_value=True)
    ) as generate:
        assert await app._downloader.backfill_thumbnails(10) == 1

    generate.assert_awaited_once_with(own, own.with_suffix(".jpg"))


@pytest.fixture
def app(db: ClipDatabase, base_config, tmp_path: Path) -> BlinkClipDownloaderApp:
    base_config.download_path = tmp_path
    base_config.enable_library_db = True
    application = BlinkClipDownloaderApp(base_config)
    application._db = db
    application._downloader.list_camera_names = MagicMock(return_value=[])
    return application


async def test_the_start_up_scan_imports_only_the_add_ons_own_files(
    db: ClipDatabase, app: BlinkClipDownloaderApp, tmp_path: Path
) -> None:
    own = _file(tmp_path, OWN)
    _file(tmp_path, FLAT)
    _file(tmp_path, WEDDING)

    await app._reimport_library()

    assert await _paths(db) == {str(own)}


async def test_the_scan_runs_again_once_the_cameras_are_known(
    db: ClipDatabase, app: BlinkClipDownloaderApp, tmp_path: Path
) -> None:
    """A flat layout after a reinstall: only the account knows the names."""
    flat = _file(tmp_path, FLAT)
    _file(tmp_path, PHONE)
    app._downloader.list_camera_names = MagicMock(return_value=["Back Yard"])
    app._notifier.update_sensor = AsyncMock(return_value=True)
    app._publish_storage_sensors = AsyncMock()
    app._arming_scheduler.run = AsyncMock()
    app._analysis_queue = None
    app._config.supervisor_token = ""
    app._tracker.increment_session_count = MagicMock()

    await app._finish_startup()
    await asyncio.gather(*app._bg_tasks)

    assert await _paths(db) == {str(flat)}


async def test_old_and_recorded_camera_names_count_as_the_add_ons(
    db: ClipDatabase, app: BlinkClipDownloaderApp, tmp_path: Path
) -> None:
    await _add(db, "99001", tmp_path / "x.mp4", camera="Side Gate")
    await _add(db, "import-img", tmp_path / PHONE, camera="IMG")
    app._camera_name_aliases = {"Old Porch": "Porch"}

    is_own = await app._own_file_check()

    assert is_own(tmp_path / "Side_Gate_20240601_080000.mp4")
    assert is_own(tmp_path / "Old_Porch_20240601_080000.mp4")
    # A camera name read off an imported file vouches for nothing.
    assert not is_own(tmp_path / PHONE)
