"""The times the library scan reads from clip file names (local time)."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from blink_downloader import library_scanner
from blink_downloader.database import ClipDatabase
from blink_downloader.library_scanner import (
    _timestamp_from_filename,
    correct_imported_times,
    import_existing_clips,
)


def _set_zone(zone: str) -> None:
    os.environ["TZ"] = zone
    time.tzset()


@pytest.fixture(autouse=True)
def _new_york() -> Iterator[None]:
    before = os.environ.get("TZ")
    _set_zone("America/New_York")
    yield
    if before is None:
        os.environ.pop("TZ")
    else:
        os.environ["TZ"] = before
    time.tzset()


@pytest.fixture(autouse=True)
def _no_ffprobe() -> Iterator[None]:
    with patch(
        "blink_downloader.library_scanner.probe_clip_duration",
        AsyncMock(return_value=5),
    ):
        yield


def _clip(folder: Path, stamp: str, written: datetime | None = None) -> Path:
    path = folder / f"Front_Door_{stamp}.mp4"
    path.write_bytes(b"x")
    if written is not None:
        os.utime(path, (written.timestamp(), written.timestamp()))
    return path


def _utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


async def _times(db: ClipDatabase) -> dict[str, str]:
    return {clip["id"]: clip["timestamp"] for clip in await db.get_clips()}


async def _add(db: ClipDatabase, clip_id: str, path: Path, stored: datetime) -> None:
    await db.add_clip(
        {
            "id": clip_id,
            "camera": "Front Door",
            "path": str(path),
            "timestamp": stored.isoformat(),
        }
    )


@pytest.mark.parametrize(
    ("stamp", "expected"),
    [
        ("20260901_213000", _utc(2026, 9, 2, 1, 30)),  # summer, and the next day
        ("20270115_213000", _utc(2027, 1, 16, 2, 30)),  # winter
    ],
)
async def test_an_imported_clip_keeps_its_real_instant(
    db: ClipDatabase, tmp_path: Path, stamp: str, expected: datetime
) -> None:
    _clip(tmp_path, stamp)

    await import_existing_clips(db, tmp_path)

    assert list((await _times(db)).values()) == [expected.isoformat()]


def test_a_utc_install_reads_the_name_as_it_is() -> None:
    _set_zone("UTC")

    assert _timestamp_from_filename("cam_20260901_213000") == _utc(2026, 9, 1, 21, 30)


def test_a_name_from_before_local_naming_is_utc() -> None:
    assert _timestamp_from_filename("cam_20260801_213000") == _utc(2026, 8, 1, 21, 30)


@pytest.mark.parametrize(
    ("written", "hour"),
    [
        (_utc(2026, 11, 1, 5, 32), 5),  # before the clocks went back
        (_utc(2026, 11, 1, 6, 32), 6),  # after
        (_utc(2026, 11, 1, 6, 28), 6),  # this clock a little behind Blink's
    ],
)
def test_the_repeated_hour_is_told_apart_by_when_the_file_was_written(
    tmp_path: Path, written: datetime, hour: int
) -> None:
    path = _clip(tmp_path, "20261101_013000", written)

    assert _timestamp_from_filename(path.stem, path) == _utc(2026, 11, 1, hour, 30)


def test_the_repeated_hour_without_a_file_takes_the_first(tmp_path: Path) -> None:
    gone = tmp_path / "Front_Door_20261101_013000.mp4"

    assert _timestamp_from_filename(gone.stem, gone) == _utc(2026, 11, 1, 5, 30)
    assert _timestamp_from_filename(gone.stem) == _utc(2026, 11, 1, 5, 30)


async def test_clips_an_earlier_scan_got_wrong_are_corrected(
    db: ClipDatabase, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = _clip(tmp_path, "20260901_213000")
    other = tmp_path / "clip.mp4"
    other.write_bytes(b"x")
    await _add(db, "import-wrong", path, _utc(2026, 9, 1, 21, 30))
    # Not the file name read as UTC: the mtime, or a time already right.
    await _add(db, "import-unnamed", other, _utc(2026, 9, 1, 21, 30))
    await _add(
        db,
        "import-right",
        tmp_path / "Back_20260902_100000.mp4",
        _utc(2026, 9, 2, 14, 0),
    )
    # Written in UTC by an old release, so right as it is.
    await _add(
        db,
        "import-old",
        tmp_path / "Back_20260701_100000.mp4",
        _utc(2026, 7, 1, 10, 0),
    )
    # A downloaded clip has Blink's own time, whatever its name says.
    await _add(db, "99001", path, _utc(2026, 9, 1, 21, 30))

    with caplog.at_level("INFO"):
        assert await correct_imported_times(db) == 1

    assert await _times(db) == {
        "import-wrong": _utc(2026, 9, 2, 1, 30).isoformat(),
        "import-unnamed": _utc(2026, 9, 1, 21, 30).isoformat(),
        "import-right": _utc(2026, 9, 2, 14, 0).isoformat(),
        "import-old": _utc(2026, 7, 1, 10, 0).isoformat(),
        "99001": _utc(2026, 9, 1, 21, 30).isoformat(),
    }
    assert "Corrected the time of 1 clip(s)" in caplog.text


async def test_the_correction_runs_only_once(db: ClipDatabase, tmp_path: Path) -> None:
    """Imported correctly on a UTC install, then moved to another time zone."""
    _set_zone("UTC")
    _clip(tmp_path, "20260901_213000")
    await import_existing_clips(db, tmp_path)
    _set_zone("America/New_York")

    await import_existing_clips(db, tmp_path)

    assert list((await _times(db)).values()) == [_utc(2026, 9, 1, 21, 30).isoformat()]


async def test_the_correction_happens_even_with_no_download_folder(
    db: ClipDatabase, tmp_path: Path
) -> None:
    gone = tmp_path / "gone" / "Front_Door_20260901_213000.mp4"
    await _add(db, "import-a", gone, _utc(2026, 9, 1, 21, 30))

    assert await import_existing_clips(db, gone.parent) == 0

    assert await _times(db) == {"import-a": _utc(2026, 9, 2, 1, 30).isoformat()}


async def test_a_marker_that_cannot_be_written_only_warns(
    db: ClipDatabase,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(library_scanner, "TIME_FIX_FILE", tmp_path / "no" / "such")

    assert await correct_imported_times(db) == 0

    assert "Could not record" in caplog.text


async def test_the_clip_queries_do_nothing_without_a_database() -> None:
    database = ClipDatabase()

    assert await database.get_clips_by_id_prefix("import-") == []
    await database.set_clip_timestamp("a", "b")
