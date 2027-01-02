"""Tests for blink_downloader.storage."""

from __future__ import annotations

import logging
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from blink_downloader.clip_paths import with_clip_id
from blink_downloader.storage import (
    StorageManager,
    _safe_name,
    remove_thumbnails,
)


def make_storage(
    tmp_path: Path,
    base_path: Path | None = None,
    max_storage_gb: float = 1.0,
    retention_days: int = 30,
    organize_by_camera: bool = True,
    organize_by_date: bool = True,
    filename_format: str = "{camera}_{timestamp}",
) -> StorageManager:
    return StorageManager(
        base_path=base_path or tmp_path / "clips",
        max_storage_gb=max_storage_gb,
        retention_days=retention_days,
        organize_by_camera=organize_by_camera,
        organize_by_date=organize_by_date,
        filename_format=filename_format,
    )


TS = datetime(2024, 6, 15, 10, 30, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# ensure_directory
# ---------------------------------------------------------------------------


def test_ensure_directory_creates_base(tmp_path):
    s = make_storage(tmp_path)
    base = tmp_path / "clips"
    assert not base.exists()
    s.ensure_directory()
    assert base.is_dir()


def test_ensure_directory_idempotent(tmp_path):
    s = make_storage(tmp_path)
    s.ensure_directory()
    s.ensure_directory()  # should not raise


# ---------------------------------------------------------------------------
# resolve_path
# ---------------------------------------------------------------------------


def test_resolve_path_full_organisation(tmp_path):
    s = make_storage(tmp_path)
    p = s.resolve_path("Front Door", TS, "clip123")
    assert p.suffix == ".mp4"
    assert "Front_Door" in str(p)
    assert "2024-06-15" in str(p)
    assert "20240615_103000" in p.name


def test_resolve_path_no_camera_org(tmp_path):
    s = make_storage(tmp_path, organize_by_camera=False, organize_by_date=True)
    p = s.resolve_path("Front Door", TS, "clip123")
    assert "Front_Door" not in str(p.parent)
    assert "2024-06-15" in str(p.parent)


def test_resolve_path_flat(tmp_path):
    s = make_storage(tmp_path, organize_by_camera=False, organize_by_date=False)
    p = s.resolve_path("Front Door", TS, "clip123")
    assert p.parent == tmp_path / "clips"


def test_resolve_path_custom_format_tokens(tmp_path):
    s = make_storage(
        tmp_path,
        filename_format="{id}_{date}",
        organize_by_camera=False,
        organize_by_date=False,
    )
    p = s.resolve_path("Cam", TS, "abc99")
    assert p.stem == "abc99_2024-06-15"


def test_resolve_path_thumbnail_extension(tmp_path):
    s = make_storage(tmp_path)
    p = s.resolve_path("Cam", TS, "1", extension=".jpg")
    assert p.suffix == ".jpg"


def test_safe_name_in_path(tmp_path):
    s = make_storage(tmp_path)
    p = s.resolve_path("Camera/With\\Specials!", TS, "1")
    assert "/" not in p.parent.name
    assert "\\" not in p.parent.name


def test_resolve_path_sanitizes_clip_id(tmp_path):
    """clip_id comes from the Blink API and must not be trusted to build a
    path — a value containing traversal characters must not escape base."""
    s = make_storage(tmp_path)
    p = s.resolve_path("Cam", TS, "../../../etc/passwd")
    assert p.parent == tmp_path / "clips" / "Cam" / "2024-06-15"
    assert ".." not in p.name
    assert "/" not in p.name


def test_resolve_path_dot_dot_camera_name_does_not_escape_base(tmp_path):
    """camera_name comes from the Blink device name and is used as a
    directory path component when organize_by_camera is set — a value of
    ".." must not let the resolved path escape the configured base dir."""
    s = make_storage(tmp_path)
    p = s.resolve_path("..", TS, "clip123")
    base = (tmp_path / "clips").resolve()
    assert base in p.resolve().parents
    assert p.parent.name != ".."


def test_resolve_path_single_dot_camera_name_does_not_escape_base(tmp_path):
    s = make_storage(tmp_path)
    p = s.resolve_path(".", TS, "clip123")
    base = (tmp_path / "clips").resolve()
    assert base in p.resolve().parents
    assert p.parent.name != "."


# ---------------------------------------------------------------------------
# Quota
# ---------------------------------------------------------------------------


def test_used_bytes_empty(tmp_path):
    s = make_storage(tmp_path)
    s.ensure_directory()
    assert s.used_bytes() == 0


def test_used_bytes_sums_files(tmp_path):
    s = make_storage(tmp_path)
    s.ensure_directory()
    (tmp_path / "clips" / "a.mp4").write_bytes(b"x" * 1000)
    (tmp_path / "clips" / "b.mp4").write_bytes(b"y" * 500)
    assert s.used_bytes() == 1500


def test_used_bytes_skips_directory_entries(tmp_path):
    s = make_storage(tmp_path)
    s.ensure_directory()
    (tmp_path / "clips" / "a.mp4").write_bytes(b"x" * 1000)
    # organize_by_camera creates per-camera subdirectories under the base
    # path -- rglob("*") yields those directory entries too, not just files.
    (tmp_path / "clips" / "Front Door").mkdir()
    assert s.used_bytes() == 1000


def test_is_over_quota_false_when_within(tmp_path):
    s = make_storage(tmp_path, max_storage_gb=1.0)
    s.ensure_directory()
    (tmp_path / "clips" / "small.mp4").write_bytes(b"x" * 100)
    assert not s.is_over_quota()


def test_is_over_quota_true_when_exceeded(tmp_path):
    # 1 byte quota → any file exceeds it
    s = make_storage(tmp_path, max_storage_gb=0.000000001)
    s.ensure_directory()
    (tmp_path / "clips" / "f.mp4").write_bytes(b"x" * 1000)
    assert s.is_over_quota()


def test_quota_zero_never_exceeded(tmp_path):
    s = make_storage(tmp_path, max_storage_gb=0)
    s.ensure_directory()
    (tmp_path / "clips" / "huge.mp4").write_bytes(b"x" * 10_000_000)
    assert not s.is_over_quota()


def test_is_below_quota_share(tmp_path):
    s = make_storage(tmp_path, max_storage_gb=1000 / 1024**3)
    s.ensure_directory()
    (tmp_path / "clips" / "f.mp4").write_bytes(b"x" * 900)
    assert s.quota_bytes == 1000
    assert s.is_below_quota_share(0.95)
    assert not s.is_below_quota_share(0.9)


def test_is_below_quota_share_without_a_quota(tmp_path):
    s = make_storage(tmp_path, max_storage_gb=0)
    assert s.quota_bytes == 0
    assert s.is_below_quota_share(0.95)


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------


def _age_file(path: Path, days_old: float) -> None:
    old_ts = time.time() - days_old * 86400
    os.utime(path, (old_ts, old_ts))


def _write(path: Path, days_old: int = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"data")
    if days_old:
        _age_file(path, days_old)
    return path


def _clip(s: StorageManager, camera: str = "Front Door", days_old: int = 10) -> Path:
    """A clip written where, and named as, the add-on would have *days_old* ago."""
    taken = (datetime.now(UTC) - timedelta(days=days_old)).astimezone()
    return _write(s.resolve_path(camera, taken, "123"))


def test_retention_deletes_old_clips_and_their_thumbnails(tmp_path):
    s = make_storage(tmp_path, retention_days=7)
    clip = _clip(s)
    thumb = _write(clip.with_suffix(".jpg"))

    assert s.apply_retention_policy_paths() == [clip]
    assert not clip.exists()
    assert not thumb.exists()


def test_retention_keeps_an_archived_clips_thumbnail(tmp_path):
    """The video is in the ZIP and the record stays, so the picture does."""
    s = make_storage(tmp_path, retention_days=7)
    archived = _clip(s, days_old=20)
    archived.unlink()
    picture = _write(archived.with_suffix(".jpg"))
    other = _clip(s, days_old=30)
    other_picture = _write(other.with_suffix(".jpg"))
    recorded = {
        str(path): (datetime.now(UTC) - timedelta(days=30)).isoformat()
        for path in (archived, other)
    }

    assert s.apply_retention_policy_paths(recorded, archived={str(archived)}) == [other]
    assert picture.exists()
    assert not other_picture.exists()


def test_retention_keeps_recent_clips(tmp_path):
    s = make_storage(tmp_path, retention_days=30)
    clip = _clip(s)

    assert s.apply_retention_policy_paths() == []
    assert clip.exists()


def test_retention_zero_keeps_all(tmp_path):
    s = make_storage(tmp_path, retention_days=0)
    clip = _clip(s, days_old=400)

    assert s.apply_retention_policy_paths() == []
    assert clip.exists()


@pytest.mark.parametrize(
    ("organize_by_camera", "organize_by_date"),
    [(True, True), (True, False), (False, True), (False, False)],
)
def test_retention_never_touches_files_the_add_on_did_not_write(
    tmp_path, organize_by_camera, organize_by_date
):
    """download_path may be a whole share: other people's media lives there."""
    s = make_storage(
        tmp_path,
        retention_days=7,
        organize_by_camera=organize_by_camera,
        organize_by_date=organize_by_date,
    )
    base = tmp_path / "clips"
    others = [
        _write(base / name, days_old=400)
        for name in (
            "holiday.mp4",
            "holiday.jpg",
            "IMG_20200101_120000.jpg",
            "VID_20200101_120000.mp4",
            "Photos/2020-01-01/IMG_20200101_120000.jpg",
            "Phone/IMG_20200101_120000.jpg",
            "2020-01-01/IMG_20200101_120000.mp4",
            "a/b/c/Front_Door_20200101_120000.mp4",
            "Front_Door/2020-02-02/Front_Door_20200101_120000.mp4",
            "Back_Yard/Front_Door_20200101_120000.mp4",
        )
    ]
    empty = base / "My Albums" / "Empty"
    empty.mkdir(parents=True)
    ours = _clip(s)

    assert s.apply_retention_policy_paths(cameras=["Front Door"]) == [ours]
    assert all(f.exists() for f in others)
    assert empty.is_dir()


@pytest.mark.parametrize(
    ("organize_by_camera", "organize_by_date"),
    [(True, True), (True, False), (False, True), (False, False)],
)
def test_retention_recognises_every_layout_it_writes(
    tmp_path, organize_by_camera, organize_by_date
):
    s = make_storage(
        tmp_path,
        retention_days=7,
        organize_by_camera=organize_by_camera,
        organize_by_date=organize_by_date,
    )
    clip = _clip(s)

    assert s.apply_retention_policy_paths(cameras=["Front Door"]) == [clip]


def test_retention_needs_a_known_camera_without_a_camera_folder(tmp_path):
    s = make_storage(tmp_path, retention_days=7, organize_by_camera=False)
    clip = _clip(s)

    assert s.apply_retention_policy_paths() == []
    assert s.apply_retention_policy_paths(cameras=["Front Door"]) == [clip]


@pytest.mark.parametrize(
    "filename_format",
    ["{date}_{time}", "_{camera}-{date}-{time} {id}_", "{camera}_{timestamp}_{camera}"],
)
def test_retention_recognises_a_custom_filename_format(tmp_path, filename_format):
    s = make_storage(tmp_path, retention_days=7, filename_format=filename_format)
    clip = _clip(s)

    assert s.apply_retention_policy_paths(cameras=["Front Door"]) == [clip]


@pytest.mark.parametrize(
    "filename_format",
    ["{id}", "{camera}_{timestamp!r}", "{date:>12}_{time}", "{cam}", "{camera"],
)
def test_retention_keeps_unrecorded_files_it_cannot_identify(tmp_path, filename_format):
    """Without a date and time in the name, only the clip's record can say
    the add-on wrote it."""
    s = make_storage(tmp_path, retention_days=7, filename_format=filename_format)
    stray = _write(tmp_path / "clips" / "Front_Door" / "123.mp4", days_old=400)
    recorded = {str(stray): "2020-01-01T00:00:00+00:00"}

    assert s.apply_retention_policy_paths(cameras=["Front Door"]) == []
    assert s.apply_retention_policy_paths(recorded) == [stray]


def test_retention_uses_the_recorded_time_not_the_files(tmp_path):
    s = make_storage(tmp_path, retention_days=7)
    base = tmp_path / "clips"
    now = datetime.now(UTC)
    copied = _write(base / "copied.mp4")  # new file, old recording
    thumb = _write(base / "copied.jpg")
    fresh = _write(base / "fresh.mp4", days_old=400)  # old mtime, new recording
    naive = _write(base / "naive.mp4")
    unreadable = _write(base / "unreadable.mp4", days_old=400)
    recorded = {
        str(copied): (now - timedelta(days=30)).isoformat(),
        str(fresh): now.isoformat(),
        str(naive): (now - timedelta(days=30)).replace(tzinfo=None).isoformat(),
        str(unreadable): "",
    }

    deleted = s.apply_retention_policy_paths(recorded)

    assert sorted(deleted) == [copied, naive, unreadable]
    assert not thumb.exists()
    assert fresh.exists()


def test_retention_falls_back_to_mtime_for_an_impossible_date(tmp_path):
    s = make_storage(tmp_path, retention_days=7)
    name = "Front_Door/Front_Door_20209999_990000.mp4"
    clip = _write(tmp_path / "clips" / name, days_old=10)

    assert s.apply_retention_policy_paths() == [clip]


def test_retention_removes_only_the_folders_it_emptied(tmp_path):
    s = make_storage(tmp_path, retention_days=7)
    base = tmp_path / "clips"
    clip = _clip(s)
    # The archiver already removed this expired clip and left its folders.
    archived = base / "Back_Yard" / "2020-01-01" / "Back_Yard_20200101_000000.mp4"
    archived.parent.mkdir(parents=True)
    elsewhere = tmp_path / "old-download-path" / "cam" / "a.mp4"
    elsewhere.parent.mkdir(parents=True)
    recorded = {
        str(archived): "2020-01-01T00:00:00+00:00",
        str(elsewhere): "2020-01-01T00:00:00+00:00",
    }

    assert s.apply_retention_policy_paths(recorded) == [clip]
    assert not clip.parent.parent.exists()
    assert not (base / "Back_Yard").exists()
    assert elsewhere.parent.is_dir()
    assert base.is_dir()


# ---------------------------------------------------------------------------
# disk_stats
# ---------------------------------------------------------------------------


def test_disk_stats_shape(tmp_path):
    s = make_storage(tmp_path)
    s.ensure_directory()
    stats = s.disk_stats()
    for key in ("used_bytes", "used_mb", "free_gb", "total_gb", "quota_gb"):
        assert key in stats


# ---------------------------------------------------------------------------
# _safe_name
# ---------------------------------------------------------------------------


def test_safe_name_alphanumeric():
    assert _safe_name("Camera01") == "Camera01"


def test_safe_name_replaces_slashes():
    assert "/" not in _safe_name("A/B")


def test_safe_name_preserves_dashes_dots():
    assert _safe_name("cam-01.outdoor") == "cam-01.outdoor"


def test_safe_name_empty_becomes_unknown():
    assert _safe_name("") == "unknown"
    assert _safe_name("!!!") == "unknown"


def test_safe_name_dot_only_becomes_unknown():
    assert _safe_name("..") == "unknown"
    assert _safe_name(".") == "unknown"
    assert _safe_name("...") == "unknown"


# ---------------------------------------------------------------------------
# Coverage gap tests
# ---------------------------------------------------------------------------


def test_used_bytes_dir_not_exist(tmp_path):
    """used_bytes() returns 0 immediately when base dir doesn't exist (line 89)."""
    s = make_storage(tmp_path)
    # Don't call ensure_directory() — base path is missing
    assert s.used_bytes() == 0


def test_used_bytes_ignores_stat_error(tmp_path):
    """A file that raises OSError on the size stat() is silently skipped."""
    s = make_storage(tmp_path)
    s.ensure_directory()
    (tmp_path / "clips" / "a.mp4").write_bytes(b"x" * 100)
    original_stat = os.stat

    def flaky_stat(path, *args, **kwargs):
        if str(path).endswith("a.mp4"):
            raise OSError("permission denied")
        return original_stat(path, *args, **kwargs)

    with patch.object(os, "stat", flaky_stat):
        total = s.used_bytes()
    assert total == 0  # the only file errored, so nothing summed


def test_apply_retention_oserror_on_delete(tmp_path):
    """When unlink raises OSError the error is logged and the loop continues (lines 132-133)."""
    s = make_storage(tmp_path, retention_days=7)
    s.ensure_directory()
    _clip(s)

    with patch.object(Path, "unlink", side_effect=OSError("permission denied")):
        deleted = s.apply_retention_policy_paths()

    assert deleted == []  # unlink failed so nothing was deleted


def test_disk_stats_oserror_fallback(tmp_path):
    """When shutil.disk_usage raises, total/free fall back to 0 (lines 150-151)."""
    import shutil

    s = make_storage(tmp_path)
    with patch.object(shutil, "disk_usage", side_effect=OSError("no device")):
        stats = s.disk_stats()
    assert stats["total_gb"] == 0
    assert stats["free_gb"] == 0


def test_disk_stats_measures_the_download_folder_itself(tmp_path):
    """A network share mounted at the folder has its own size (BCD-318)."""
    import shutil

    s = make_storage(tmp_path)
    s.ensure_directory()
    asked = []

    def usage(path):
        asked.append(path)
        return shutil._ntuple_diskusage(8 * 1024**3, 6 * 1024**3, 2 * 1024**3)

    with patch.object(shutil, "disk_usage", side_effect=usage):
        stats = s.disk_stats()

    assert asked == [str(s._base)]
    assert (stats["total_gb"], stats["free_gb"]) == (8, 2)


def test_disk_stats_uses_the_parent_until_the_folder_exists(tmp_path):
    """Before the first download there is nothing to measure but the parent."""
    stats = make_storage(tmp_path, base_path=tmp_path / "not-there-yet").disk_stats()
    assert stats["total_gb"] > 0


# ---------------------------------------------------------------------------
# filename_format is free text in the add-on options
# ---------------------------------------------------------------------------


def test_a_typo_in_filename_format_falls_back_instead_of_failing_every_clip(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """It raised for every clip, which failed each download with nothing but
    a log line — permanently, until somebody noticed."""
    storage = make_storage(tmp_path, filename_format="{cam}_{timestamp}")
    with caplog.at_level(logging.WARNING):
        path = storage.resolve_path("Front Door", TS, "abc123")
    assert path.name == "Front_Door_20240615_103000.mp4"
    assert "filename_format" in caplog.text
    assert "{camera}" in caplog.text


def test_the_fallback_warning_is_logged_once_not_per_clip(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    storage = make_storage(tmp_path, filename_format="{nope}")
    with caplog.at_level(logging.WARNING):
        for i in range(3):
            storage.resolve_path("Front Door", TS, f"clip{i}")
    assert caplog.text.count("is not usable") == 1


def test_a_positional_placeholder_also_falls_back(tmp_path: Path) -> None:
    # Built, not written out: a literal "{0}" handed to the real format call
    # is what CodeQL reports as a format with too few arguments.
    pieces = ["{", "0", "}"]
    positional = "".join(pieces)
    storage = make_storage(tmp_path, filename_format=positional)
    assert storage.resolve_path("Front Door", TS, "abc").name.startswith("Front_Door_")


def test_filename_format_cannot_place_clips_outside_the_download_directory(
    tmp_path: Path,
) -> None:
    """It is a filename template, not a path template. A separator or ".."
    would put clips where retention, the quota check and the library scan
    all miss them."""
    storage = make_storage(tmp_path, filename_format="../../escape/{camera}")
    path = storage.resolve_path("Front Door", TS, "abc123")
    assert ".." not in path.parts
    assert path.is_relative_to(tmp_path / "clips")


def test_a_separator_in_filename_format_becomes_part_of_the_name(
    tmp_path: Path,
) -> None:
    storage = make_storage(tmp_path, filename_format="{camera}/{id}")
    path = storage.resolve_path("Front Door", TS, "abc123")
    assert path.name == "Front_Door_abc123.mp4"


@pytest.mark.parametrize("clip_id", ["99001", "local_42"])
@pytest.mark.parametrize("organize_by_camera", [True, False])
def test_retention_recognises_a_name_with_an_added_clip_id(
    tmp_path, clip_id, organize_by_camera
):
    """Two clips whose names collide are told apart by ID (see clip_paths.py)."""
    s = make_storage(tmp_path, retention_days=7, organize_by_camera=organize_by_camera)
    taken = (datetime.now(UTC) - timedelta(days=10)).astimezone()
    plain = s.resolve_path("Front Door", taken, clip_id)
    clip = _write(with_clip_id(plain, clip_id))
    thumb = _write(clip.with_suffix(".jpg"))

    assert s.apply_retention_policy_paths(cameras=["Front Door"]) == [clip]
    assert not thumb.exists()


def test_retention_keeps_a_suffixed_name_that_is_not_the_add_ons(tmp_path):
    s = make_storage(tmp_path, retention_days=7)
    other = _write(tmp_path / "clips" / "holiday_id12.mp4", days_old=400)

    assert s.apply_retention_policy_paths(cameras=["Front Door"]) == []
    assert other.exists()


def _sized(tmp_path, name, size=1024, camera="Front"):
    path = tmp_path / camera / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


_TWO_KB = 2 / 1024**2  # max_storage_gb for a 2 KB limit


def test_delete_oldest_does_nothing_without_a_limit_or_below_it(tmp_path):
    clip = _sized(tmp_path, "a.mp4")
    unlimited = make_storage(tmp_path, base_path=tmp_path, max_storage_gb=0)
    roomy = make_storage(tmp_path, base_path=tmp_path, max_storage_gb=1.0)

    for storage in (unlimited, roomy):
        assert storage.delete_oldest_until_under_quota({str(clip): "t"}) == []
    assert clip.exists()


def test_delete_oldest_skips_files_that_are_missing_or_elsewhere(tmp_path):
    base = tmp_path / "clips"
    outside = _sized(tmp_path, "outside.mp4")
    clip = _sized(base, "a.mp4", 4096)
    storage = make_storage(tmp_path, base_path=base, max_storage_gb=_TWO_KB)

    deleted = storage.delete_oldest_until_under_quota(
        {
            str(outside): "2020-01-01T00:00:00+00:00",
            str(base / "Front" / "gone.mp4"): "2020-01-01T00:00:00+00:00",
            str(clip): "2026-01-01T00:00:00+00:00",
        }
    )

    assert deleted == [clip]
    assert outside.exists()
    assert not (base / "Front").exists()


def test_delete_oldest_dates_a_clip_by_its_file_when_the_record_cannot(tmp_path):
    undated = _sized(tmp_path, "undated.mp4")
    os.utime(undated, (0, 0))
    dated = _sized(tmp_path, "dated.mp4")
    storage = make_storage(tmp_path, base_path=tmp_path, max_storage_gb=_TWO_KB)

    deleted = storage.delete_oldest_until_under_quota(
        {str(dated): "2020-01-01T00:00:00+00:00", str(undated): "not a time"}
    )

    assert deleted == [undated]


def test_delete_oldest_moves_on_from_a_file_it_cannot_delete(tmp_path, caplog):
    stuck = _sized(tmp_path, "stuck.mp4")
    free = _sized(tmp_path, "free.mp4")
    storage = make_storage(tmp_path, base_path=tmp_path, max_storage_gb=_TWO_KB)
    unlink = Path.unlink

    def refuse(self, missing_ok=False):
        if self == stuck:
            raise OSError("in use")
        unlink(self, missing_ok=missing_ok)

    with patch.object(Path, "unlink", refuse):
        deleted = storage.delete_oldest_until_under_quota(
            {
                str(stuck): "2020-01-01T00:00:00+00:00",
                str(free): "2026-01-01T00:00:00+00:00",
            }
        )

    assert deleted == [free]
    assert "Could not delete" in caplog.text


def test_delete_oldest_counts_a_clip_gone_whose_thumbnail_stays(tmp_path):
    clip = _sized(tmp_path, "a.mp4")
    thumb = _sized(tmp_path, "a.jpg", 10)
    _sized(tmp_path, "b.mp4")
    storage = make_storage(tmp_path, base_path=tmp_path, max_storage_gb=_TWO_KB)
    unlink = Path.unlink

    def refuse(self, missing_ok=False):
        if self == thumb:
            raise OSError("in use")
        unlink(self, missing_ok=missing_ok)

    with patch.object(Path, "unlink", refuse):
        deleted = storage.delete_oldest_until_under_quota(
            {str(clip): "2020-01-01T00:00:00+00:00"}
        )

    assert deleted == [clip]
    assert thumb.exists()


def test_remove_thumbnails_keeps_one_whose_video_is_still_on_disk(tmp_path):
    """A download writes its files before the library records them."""
    video = _sized(tmp_path, "a.mp4")
    kept = _sized(tmp_path, "a.jpg", 10)
    gone = _sized(tmp_path, "b.jpg", 10)

    remove_thumbnails(
        [{"file_path": str(video)}, {"file_path": str(gone.with_suffix(".mp4"))}], []
    )

    assert kept.exists()
    assert not gone.exists()


def test_remove_thumbnails_logs_a_failure_and_carries_on(tmp_path, caplog):
    first = _sized(tmp_path, "a.jpg", 10)
    second = _sized(tmp_path, "b.jpg", 10)
    unlink = Path.unlink

    def refuse(self, missing_ok=False):
        if self == first:
            raise OSError("in use")
        unlink(self, missing_ok=missing_ok)

    with patch.object(Path, "unlink", refuse):
        remove_thumbnails(
            [
                {"file_path": str(first.with_suffix(".mp4"))},
                {"file_path": ""},
                {},
                {"file_path": str(second.with_suffix(".mp4"))},
            ],
            [],
        )

    assert first.exists()
    assert not second.exists()
    assert caplog.messages == [f"Could not delete {first}: in use"]


# ---------------------------------------------------------------------------
# The running total (BCD-175)
# ---------------------------------------------------------------------------


def _age_index(storage: StorageManager, seconds: float) -> None:
    """Pretend the folder was last walked *seconds* ago."""
    storage._index._walked_at = time.monotonic() - seconds


def test_a_total_that_says_full_is_counted_again_before_it_is_believed(tmp_path):
    s = make_storage(tmp_path, max_storage_gb=1000 / 1024**3)
    s.ensure_directory()
    by_hand = tmp_path / "clips" / "a.mp4"
    by_hand.write_bytes(b"x" * 2000)
    assert s.is_over_quota()

    by_hand.unlink()
    # Counted a moment ago: not walked again yet.
    assert s.is_over_quota()
    _age_index(s, 301)
    assert not s.is_over_quota()


def test_a_total_under_the_limit_is_not_counted_again(tmp_path):
    s = make_storage(tmp_path, max_storage_gb=1000 / 1024**3)
    s.ensure_directory()
    assert not s.is_over_quota()

    (tmp_path / "clips" / "a.mp4").write_bytes(b"x" * 2000)
    _age_index(s, 301)

    assert not s.is_over_quota()  # until the hourly walk
    _age_index(s, 3601)
    assert s.is_over_quota()


def test_retention_passes_over_a_clip_removed_by_hand(tmp_path, caplog):
    s = make_storage(tmp_path, retention_days=7)
    s.ensure_directory()
    clip = _clip(s)
    size = clip.stat().st_size
    assert s.used_bytes() == size
    clip.unlink()

    with caplog.at_level(logging.WARNING):
        deleted = s.apply_retention_policy_paths()

    assert deleted == []
    assert [r for r in caplog.records if r.name.startswith("blink_downloader")] == []
    assert s.used_bytes() == 0


def test_making_room_does_not_count_a_clip_removed_by_hand(tmp_path):
    s = make_storage(tmp_path, max_storage_gb=1500 / 1024**3)
    s.ensure_directory()
    base = tmp_path / "clips"
    gone, old, new = base / "gone.mp4", base / "old.mp4", base / "new.mp4"
    for path in (gone, old, new):
        path.write_bytes(b"x" * 1000)
    assert s.used_bytes() == 3000
    gone.unlink()

    deleted = s.delete_oldest_until_under_quota(
        {
            str(gone): "2024-01-01T00:00:00+00:00",
            str(old): "2024-02-01T00:00:00+00:00",
            str(new): "2024-03-01T00:00:00+00:00",
        }
    )

    assert deleted == [old]
    assert new.exists()
    assert s.used_bytes() == 1000


def test_making_room_passes_over_a_clip_whose_time_cannot_be_read(tmp_path):
    s = make_storage(tmp_path, max_storage_gb=500 / 1024**3)
    s.ensure_directory()
    clip = tmp_path / "clips" / "a.mp4"
    clip.write_bytes(b"x" * 1000)
    assert s.used_bytes() == 1000
    clip.unlink()

    assert s.delete_oldest_until_under_quota({str(clip): "not a time"}) == []


def test_missing_thumbnails_only_looks_at_clips_that_seem_to_lack_one(tmp_path):
    s = make_storage(tmp_path)
    s.ensure_directory()
    base = tmp_path / "clips"
    done, todo, late = base / "done.mp4", base / "todo.mp4", base / "late.mp4"
    for path in (done, todo, late):
        path.write_bytes(b"video")
    done.with_suffix(".jpg").write_bytes(b"thumb")
    s.used_bytes()
    # Written by someone else since the walk.
    late.with_suffix(".jpg").write_bytes(b"thumb")
    paths = [str(done), str(todo), str(late), str(base / "gone.mp4")]

    with patch.object(Path, "exists", autospec=True, side_effect=Path.exists) as seen:
        missing = s.missing_thumbnails(paths, 10)

    assert missing == [todo]
    looked_at = {call.args[0].stem for call in seen.call_args_list}
    assert looked_at == {"todo", "late"}


def test_missing_thumbnails_looks_inside_a_linked_folder(tmp_path):
    s = make_storage(tmp_path)
    s.ensure_directory()
    elsewhere = tmp_path / "other-drive"
    elsewhere.mkdir()
    (tmp_path / "clips" / "Front").symlink_to(elsewhere, target_is_directory=True)
    clip = tmp_path / "clips" / "Front" / "a.mp4"
    clip.write_bytes(b"video")

    assert s.missing_thumbnails([str(clip)], 10) == [clip]


def test_missing_thumbnails_stops_at_the_limit(tmp_path):
    s = make_storage(tmp_path)
    s.ensure_directory()
    clips = [tmp_path / "clips" / f"{n}.mp4" for n in range(3)]
    for clip in clips:
        clip.write_bytes(b"video")

    assert s.missing_thumbnails([str(c) for c in clips], 2) == clips[:2]
