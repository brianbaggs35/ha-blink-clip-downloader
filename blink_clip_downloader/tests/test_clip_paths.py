"""Tests for blink_downloader.clip_paths."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from blink_downloader import clip_paths
from blink_downloader.clip_paths import (
    ClipDestinations,
    Recording,
    with_clip_id,
)
from blink_downloader.database import ClipDatabase
from blink_downloader.storage import StorageManager

NOON = datetime(2024, 6, 15, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _halifax_time() -> Iterator[None]:
    """A zone whose clocks go back, so local names and instants can differ."""
    original = os.environ.get("TZ")
    os.environ["TZ"] = "America/Halifax"
    time.tzset()
    try:
        yield
    finally:
        if original is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original
        time.tzset()


def _storage(
    tmp_path: Path,
    filename_format: str = "{camera}_{timestamp}",
    organize_by_camera: bool = True,
    organize_by_date: bool = True,
) -> StorageManager:
    return StorageManager(
        base_path=tmp_path / "clips",
        max_storage_gb=10,
        retention_days=30,
        organize_by_camera=organize_by_camera,
        organize_by_date=organize_by_date,
        filename_format=filename_format,
    )


def _recording(
    clip_id: str = "1",
    camera: str = "Front Door",
    timestamp: datetime = NOON,
    network_id: int = 0,
) -> Recording:
    return Recording(clip_id, camera, timestamp, network_id)


def _write(path: Path, content: bytes = b"video") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


async def _add(db: ClipDatabase, recording: Recording, path: Path) -> None:
    await db.add_clip(
        {
            "id": recording.clip_id,
            "camera": recording.camera,
            "path": str(path),
            "timestamp": recording.timestamp.isoformat(),
            "network_id": recording.network_id,
        }
    )


@pytest.mark.parametrize(
    ("other", "same"),
    [
        (_recording("local_9", "FRONT DOOR"), True),
        (_recording("2", timestamp=NOON + timedelta(milliseconds=400)), True),
        (_recording("2", timestamp=NOON.replace(tzinfo=None)), True),
        (_recording("1", "Back Yard", NOON + timedelta(hours=1)), True),
        (_recording("2", timestamp=NOON + timedelta(seconds=1)), False),
        (_recording("2", "Back Yard"), False),
    ],
)
def test_a_recording_is_one_camera_at_one_moment(other, same):
    assert _recording().same_as(other) is same


def test_two_networks_keep_same_named_cameras_apart():
    here = _recording(network_id=1)

    assert not here.same_as(_recording("2", network_id=2))
    assert here.same_as(_recording("2", network_id=1))
    assert here.same_as(_recording("local_2"))


def test_with_clip_id_keeps_folder_and_extension():
    assert with_clip_id(Path("/a/b/Front_Door.mp4"), "local_7") == Path(
        "/a/b/Front_Door_idlocal_7.mp4"
    )


async def test_a_free_name_is_used_as_it_is(tmp_path):
    destination = await ClipDestinations().claim(_storage(tmp_path), None, _recording())

    # Named by local time: Halifax is three hours behind UTC in June.
    assert destination.path.name == "Front_Door_20240615_090000.mp4"
    assert not destination.present
    assert destination.lookalike is None


@pytest.mark.parametrize(
    ("filename_format", "by_camera", "by_date", "identifies"),
    [
        ("{camera}_{timestamp}", True, True, True),
        ("{id}_{camera}_{date}", True, True, True),
        ("{camera}_{date}_{time}", False, False, True),
        ("{camera}_{time}", True, True, True),
        ("{camera}_{time}", True, False, False),
        ("{camera}_{date}", True, True, False),
        ("{timestamp}", True, True, True),
        ("{timestamp}", False, False, False),
        ("clip", True, True, False),
    ],
)
async def test_an_unrecorded_file_is_only_trusted_when_its_name_says_which_clip(
    tmp_path, filename_format, by_camera, by_date, identifies
):
    storage = _storage(tmp_path, filename_format, by_camera, by_date)
    plain = _write(storage.resolve_path("Front Door", NOON.astimezone(), "1"))

    destination = await ClipDestinations().claim(storage, None, _recording())

    if identifies:
        assert destination.present
        assert destination.path == plain
    else:
        assert not destination.present
        assert destination.path == with_clip_id(plain, "1")
        assert destination.lookalike == plain


async def test_a_file_carrying_the_clip_id_is_that_clip(tmp_path):
    storage = _storage(tmp_path, "{camera}_{date}")
    plain = storage.resolve_path("Front Door", NOON.astimezone(), "1")
    mine = _write(with_clip_id(plain, "1"))

    destination = await ClipDestinations().claim(storage, None, _recording())

    assert destination.present
    assert destination.path == mine


async def test_the_hour_the_clocks_repeat_keeps_both_clips(tmp_path, db):
    storage = _storage(tmp_path)
    # 01:30 local, first before the clocks go back and then after.
    first = _recording("1", timestamp=datetime(2024, 11, 3, 4, 30, tzinfo=UTC))
    second = _recording("2", timestamp=datetime(2024, 11, 3, 5, 30, tzinfo=UTC))
    destinations = ClipDestinations()
    one = await destinations.claim(storage, db, first)
    _write(one.path)
    await _add(db, first, one.path)

    two = await ClipDestinations().claim(storage, db, second)

    assert two.path == with_clip_id(one.path, "2")
    assert not two.present


async def test_a_name_still_in_flight_is_not_shared(tmp_path):
    storage = _storage(tmp_path, "{camera}_{date}")
    destinations = ClipDestinations()

    one, two = await asyncio.gather(
        destinations.claim(storage, None, _recording("1")),
        destinations.claim(storage, None, _recording("2")),
    )

    assert two.path == with_clip_id(one.path, "2")
    destinations.release(one)
    again = await destinations.claim(storage, None, _recording("1"))
    assert again.path == one.path


async def test_old_claims_are_forgotten(tmp_path):
    storage = _storage(tmp_path, "{camera}_{date}")
    destinations = ClipDestinations()
    with patch.object(clip_paths, "_MAX_CLAIMS", 1):
        first = await destinations.claim(storage, None, _recording("1"))
        await destinations.claim(
            storage, None, _recording("2", timestamp=NOON + timedelta(days=1))
        )
        third = await destinations.claim(storage, None, _recording("3"))

    assert third.path == first.path


async def test_an_archived_clips_name_is_not_reused(tmp_path, db):
    """The file has moved into a ZIP; its record still holds the name."""
    storage = _storage(tmp_path, "{camera}_{date}")
    plain = storage.resolve_path("Front Door", NOON.astimezone(), "1")
    await _add(db, _recording("1"), plain)

    destination = await ClipDestinations().claim(
        storage, db, _recording("2", timestamp=NOON + timedelta(minutes=1))
    )

    assert destination.path == with_clip_id(plain, "2")
    assert destination.lookalike is None


async def test_a_recorded_clip_whose_file_is_gone_is_fetched_to_its_name(tmp_path, db):
    storage = _storage(tmp_path, "{camera}_{date}")
    plain = storage.resolve_path("Front Door", NOON.astimezone(), "1")
    await _add(db, _recording("1"), plain)

    destination = await ClipDestinations().claim(storage, db, _recording("1"))

    assert destination.path == plain
    assert not destination.present


async def test_a_copy_saved_under_the_clip_id_is_found_from_another_source(
    tmp_path, db
):
    storage = _storage(tmp_path, "{camera}_{date}")
    plain = storage.resolve_path("Front Door", NOON.astimezone(), "1")
    saved = _write(with_clip_id(plain, "2"))
    await _add(db, _recording("2"), saved)

    destination = await ClipDestinations().claim(storage, db, _recording("local_5"))

    assert destination.present
    assert destination.path == saved


@pytest.mark.parametrize("timestamp", ["2024-06-15T12:00:00+00:00", "not a time"])
async def test_an_imported_record_says_nothing_but_a_real_one_holds_its_name(
    tmp_path, db, timestamp
):
    storage = _storage(tmp_path, "{camera}_{date}")
    plain = _write(storage.resolve_path("Front Door", NOON.astimezone(), "1"))
    await db.add_clip({"id": "import-abc", "camera": "Front Door", "path": str(plain)})
    imported = await ClipDestinations().claim(storage, db, _recording())
    assert imported.lookalike == plain

    await db.delete_clip("import-abc")
    await db.add_clip(
        {"id": "9", "camera": "Front Door", "path": str(plain), "timestamp": timestamp}
    )
    taken = await ClipDestinations().claim(
        storage, db, _recording(timestamp=NOON + timedelta(minutes=1))
    )
    assert taken.path == with_clip_id(plain, "1")
    assert taken.lookalike is None


@pytest.mark.parametrize(("content", "is_copy"), [(b"video", True), (b"other", False)])
async def test_a_download_identical_to_the_unrecorded_file_is_dropped(
    tmp_path, content, is_copy
):
    storage = _storage(tmp_path, "{camera}_{date}")
    plain = _write(storage.resolve_path("Front Door", NOON.astimezone(), "1"))
    destinations = ClipDestinations()
    destination = await destinations.claim(storage, None, _recording())
    _write(destination.path, content)

    kept = await destinations.drop_if_copy(destination)

    assert kept == (plain if is_copy else destination.path)
    assert destination.path.exists() is not is_copy


async def test_a_lookalike_that_has_gone_keeps_the_download(tmp_path):
    storage = _storage(tmp_path, "{camera}_{date}")
    plain = _write(storage.resolve_path("Front Door", NOON.astimezone(), "1"))
    destinations = ClipDestinations()
    destination = await destinations.claim(storage, None, _recording())
    _write(destination.path)
    plain.unlink()

    assert await destinations.drop_if_copy(destination) == destination.path
    assert destination.path.exists()


async def test_without_a_library_this_runs_downloads_are_remembered(tmp_path):
    storage = _storage(tmp_path)
    destinations = ClipDestinations()
    one = await destinations.claim(storage, None, _recording("1"))
    _write(one.path)

    copy = await destinations.claim(storage, None, _recording("local_5"))

    assert copy.present
    assert copy.path == one.path
