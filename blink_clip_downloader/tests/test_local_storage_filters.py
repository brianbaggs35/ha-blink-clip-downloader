"""Sync Module local storage goes through the cloud list's filters, the
per-poll limit and the retry backoff (BCD-167)."""

from __future__ import annotations

import logging
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from blinkpy.auth import UnauthorizedError
from blinkpy.helpers.util import BlinkURLHandler
from blinkpy.sync_module import LocalStorageMediaItem

from blink_downloader.downloader import BlinkDownloader, probe_clip_duration
from blink_downloader.storage import StorageManager
from blink_downloader.tracker import FAILURE_RECORD_TTL, GIVE_UP_AFTER, ClipTracker

_PROBE = "blink_downloader.downloader._probe_seconds"


@pytest.fixture
def tracker(tmp_path):
    return ClipTracker(tmp_path / "tracker.json")


@pytest.fixture
def dl(base_config, tracker, tmp_path):
    storage = StorageManager(
        base_path=tmp_path / "clips",
        max_storage_gb=10,
        retention_days=30,
        organize_by_camera=True,
        organize_by_date=True,
        filename_format="{camera}_{timestamp}",
    )
    storage.ensure_directory()
    return BlinkDownloader(base_config, storage, tracker)


class _Item(LocalStorageMediaItem):
    """A real blinkpy manifest item whose two requests are stand-ins."""

    def __init__(
        self,
        item_id: int,
        camera: str = "Front Door",
        created: str = "2024-06-15T12:00:00+00:00",
        *,
        fails: bool = False,
    ) -> None:
        super().__init__(item_id, camera, created, 5, "m1", "/$manifest_id/$clip_id")
        self.fails = fails
        self.requests = 0

    async def prepare_download(self, blink: Any, max_retries: int = 4) -> Any:
        self.requests += 1
        return True

    async def download_video(
        self, blink: Any, file_name: str, max_retries: int = 4
    ) -> bool:
        if self.fails:
            return False
        Path(file_name).write_bytes(f"video {self.id}".encode())
        return True


def _serve(dl: BlinkDownloader, *items: LocalStorageMediaItem) -> None:
    sync = MagicMock()
    sync.local_storage = True
    sync.update_local_storage_manifest = AsyncMock()
    sync._local_storage = {"manifest": set(items)}
    blink = MagicMock()
    blink.sync = {"Home": sync}
    blink.urls = BlinkURLHandler("e001")
    dl._blink = blink


async def _poll(dl: BlinkDownloader, seconds: float = 30.0) -> list[str]:
    with patch(_PROBE, AsyncMock(return_value=seconds)):
        return [r["id"] for r in await dl.download_local_storage_clips()]


def _at(hour: int) -> str:
    return f"2024-06-15T{hour:02d}:00:00+00:00"


def _make_due(tracker: ClipTracker, clip_id: str) -> None:
    """Move a failure record far enough back that its backoff has passed."""
    record = tracker._failures[clip_id]
    record.last_failed -= timedelta(hours=2)


@pytest.mark.parametrize(
    ("option", "value", "wanted"),
    [
        ("camera_filter", ["front door"], ["local_1", "local_3"]),
        ("time_window_start", "10:00", ["local_2", "local_3"]),
        ("time_window_end", "10:00", ["local_1"]),
    ],
)
async def test_a_filter_decides_alike_for_cloud_and_local_clips(
    dl, sample_clip, option, value, wanted
):
    setattr(dl._config, option, value)
    clips = [(1, "Front Door", _at(8)), (2, "Backyard", _at(12))]
    clips.append((3, "Front Door", _at(14)))
    cloud = dl._apply_filters(
        [
            {**sample_clip, "id": f"local_{i}", "device_name": c, "created_at": t}
            for i, c, t in clips
        ]
    )
    items = [_Item(i, c, t) for i, c, t in clips]
    _serve(dl, *items)

    got = await _poll(dl)

    assert sorted(got) == [c["id"] for c in cloud] == wanted
    # An excluded clip is not even asked for, and stays available if the
    # option changes.
    for item in items:
        if f"local_{item.id}" not in wanted:
            assert item.requests == 0
            assert not dl._tracker.is_downloaded(f"local_{item.id}")


async def test_an_overnight_window_applies_to_local_clips(dl):
    dl._config.time_window_start = "22:00"
    dl._config.time_window_end = "06:00"
    _serve(dl, _Item(1, created=_at(23)), _Item(2, created=_at(12)))

    assert await _poll(dl) == ["local_1"]


async def test_motion_only_cannot_apply_to_a_manifest(dl):
    """The manifest does not say what triggered a clip."""
    dl._config.motion_only = True
    _serve(dl, _Item(1))

    assert await _poll(dl) == ["local_1"]


async def test_a_clip_shorter_than_the_minimum_is_not_kept_or_fetched_again(
    dl, tracker, tmp_path, caplog
):
    dl._config.min_clip_duration = 10
    item = _Item(1)
    _serve(dl, item)

    with caplog.at_level(logging.INFO):
        assert await _poll(dl, seconds=4.0) == []

    assert "shorter than min_clip_duration=10s" in caplog.text
    assert not list((tmp_path / "clips").rglob("*.mp4*"))
    assert tracker.held_clips() == []
    assert tracker.stats["total_downloaded"] == 0
    assert await _poll(dl, seconds=4.0) == []
    assert item.requests == 1
    assert ClipTracker(tmp_path / "tracker.json").is_downloaded("local_1")


@pytest.mark.parametrize("seconds", [10.0, 9.6, 0.0])
async def test_a_clip_long_enough_or_of_unknown_length_is_kept(dl, tracker, seconds):
    """9.6 s rounds to 10, as the cloud list's clip_length_ms does, and a
    length ffprobe cannot tell never costs the user a clip."""
    dl._config.min_clip_duration = 10
    _serve(dl, _Item(1))

    assert await _poll(dl, seconds=seconds) == ["local_1"]
    assert tracker.held_clips()[0].clip["duration"] == int(seconds)


@pytest.fixture
def two_second_video(tmp_path):
    video = tmp_path / "two_seconds.mp4"
    source = "color=c=black:s=64x64:d=2"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, str(video)],
        check=True,
    )
    return video


async def test_a_real_short_video_is_measured_and_dropped(dl, two_second_video):
    class _Video(_Item):
        async def download_video(
            self, blink: Any, file_name: str, max_retries: int = 4
        ) -> bool:
            Path(file_name).write_bytes(two_second_video.read_bytes())
            return True

    dl._config.min_clip_duration = 5
    _serve(dl, _Video(1))

    assert await dl.download_local_storage_clips() == []
    assert dl._tracker.is_downloaded("local_1")
    assert await probe_clip_duration(two_second_video) == 2


@pytest.mark.parametrize("answer", [b"nan\n", b"inf\n"])
async def test_a_length_that_is_not_a_number_is_unknown(tmp_path, answer):
    process = MagicMock()
    process.communicate = AsyncMock(return_value=(answer, b""))
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)):
        assert await probe_clip_duration(tmp_path / "clip.mp4") == 0


async def test_the_limit_is_spread_over_polls_newest_first(dl, caplog):
    dl._config.max_clips_per_poll = 2
    _serve(dl, *[_Item(i, created=_at(i)) for i in range(1, 6)])

    with caplog.at_level(logging.INFO):
        assert await _poll(dl) == ["local_5", "local_4"]

    assert "3 local-storage clip(s) left for the next poll" in caplog.text
    assert await _poll(dl) == ["local_3", "local_2"]
    assert await _poll(dl) == ["local_1"]


async def test_cloud_and_local_clips_share_the_limit(dl, sample_clip):
    dl._config.max_clips_per_poll = 3
    _serve(dl, *[_Item(i, created=_at(i)) for i in range(1, 4)])
    cloud = [{**sample_clip, "id": i} for i in (101, 102)]

    async def _download(clip, _semaphore):
        dl._tracker.mark_downloaded(str(clip["id"]), 1)

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=(cloud, True))),
        patch.object(dl, "_download_clip", side_effect=_download),
        patch.object(dl, "_persist_auth"),
    ):
        await dl.download_new_clips()
        assert await _poll(dl) == ["local_3"]
        # Nothing new from the cloud: local storage has the whole limit.
        await dl.download_new_clips()
        assert await _poll(dl) == ["local_2", "local_1"]


async def test_a_clip_already_on_disk_does_not_use_up_the_limit(dl, tracker):
    dl._config.max_clips_per_poll = 1
    _serve(dl, _Item(1, created=_at(9)))
    assert await _poll(dl) == ["local_1"]
    tracker._downloaded.clear()
    present, fresh = _Item(1, created=_at(9)), _Item(2, created=_at(8))
    _serve(dl, present, fresh)

    assert await _poll(dl) == ["local_2"]
    assert tracker.is_downloaded("local_1")
    assert present.requests == 0


async def test_a_failing_clip_backs_off_and_does_not_block_the_others(dl, tracker):
    dl._config.max_clips_per_poll = 1
    bad = _Item(2, created=_at(12), fails=True)
    _serve(dl, bad, _Item(1, created=_at(8)))

    assert await _poll(dl) == []
    assert dl.download_retry_status()["retrying"] == 1
    # Within its backoff: the older clip gets the slot.
    assert await _poll(dl) == ["local_1"]
    assert bad.requests == 1
    assert dl.download_retry_status()["retrying"] == 1

    # Due again, but a clip never tried still goes first.
    _make_due(tracker, "local_2")
    other = _Item(3, created=_at(7))
    _serve(dl, bad, other)
    assert await _poll(dl) == ["local_3"]
    assert bad.requests == 1
    assert await _poll(dl) == []
    assert bad.requests == 2


async def test_a_clip_is_given_up_on_until_its_record_expires(dl, tracker, caplog):
    bad = _Item(1, fails=True)
    _serve(dl, bad)
    for _ in range(4):
        await _poll(dl)
        _make_due(tracker, "local_1")
    tracker._failures["local_1"].first_failed -= GIVE_UP_AFTER

    with caplog.at_level(logging.WARNING):
        await _poll(dl)

    assert "Giving up on local-storage clip local_1 for now" in caplog.text
    assert dl.download_retry_status() == {
        "retrying": 0,
        "given_up": 1,
        "quiet_hours": None,
    }
    _make_due(tracker, "local_1")
    await _poll(dl)
    assert bad.requests == 5

    # It is still on the drive, so it is wanted again once forgotten.
    tracker._failures["local_1"].first_failed -= FAILURE_RECORD_TTL
    tracker.save()
    bad.fails = False
    assert await _poll(dl) == ["local_1"]


@pytest.mark.parametrize("error", [OSError("connection lost"), ValueError("bad")])
async def test_an_error_from_blink_counts_as_a_failure(dl, tracker, tmp_path, error):
    bad = _Item(1)
    bad.prepare_download = AsyncMock(side_effect=error)  # type: ignore[method-assign]
    _serve(dl, bad)

    assert await _poll(dl) == []

    assert tracker.is_retrying("local_1")
    assert not list((tmp_path / "clips").rglob("*.mp4*"))


async def test_a_download_that_writes_nothing_counts_as_a_failure(dl, tracker):
    bad = _Item(1)
    bad.download_video = AsyncMock(return_value=True)  # type: ignore[method-assign]
    _serve(dl, bad)

    assert await _poll(dl) == []

    assert tracker.is_retrying("local_1")


async def test_one_clip_that_raises_does_not_stop_the_ones_behind_it(dl, tracker):
    _serve(dl, _Item(1, created=_at(8)), _Item(2, created=_at(12)))
    claim = dl._destinations.claim

    async def _claim(storage, db, recording):
        if recording.clip_id == "local_2":
            raise OSError("file name too long")
        return await claim(storage, db, recording)

    with patch.object(dl._destinations, "claim", _claim):
        assert await _poll(dl) == ["local_1"]

    assert tracker.is_retrying("local_2")


async def test_a_fault_every_clip_hits_is_tried_a_polls_worth(dl, tracker):
    dl._config.max_clips_per_poll = 2
    _serve(dl, *[_Item(i, created=_at(i)) for i in range(1, 6)])

    with patch.object(dl._destinations, "claim", side_effect=OSError("read-only")):
        assert await _poll(dl) == []

    assert dl.download_retry_status()["retrying"] == 2


async def test_an_error_after_the_download_is_not_a_failed_download(dl, tracker):
    _serve(dl, _Item(1))

    with patch.object(dl, "_record_download", AsyncMock(side_effect=OSError("full"))):
        assert await _poll(dl) == []

    assert tracker.is_downloaded("local_1")
    assert not tracker.is_retrying("local_1")


async def test_an_expired_sign_in_is_not_counted_against_the_clip(
    dl, tracker, tmp_path
):
    item = _Item(1)
    item.prepare_download = AsyncMock(  # type: ignore[method-assign]
        side_effect=UnauthorizedError
    )
    _serve(dl, item)

    with pytest.raises(UnauthorizedError):
        await _poll(dl)

    assert not tracker.is_retrying("local_1")
    assert not list((tmp_path / "clips").rglob("*.mp4*"))


async def test_a_sign_in_that_expires_outside_the_download_is_raised_too(dl):
    _serve(dl, _Item(1))

    with (
        patch.object(dl._destinations, "claim", side_effect=UnauthorizedError),
        pytest.raises(UnauthorizedError),
    ):
        await _poll(dl)


@pytest.mark.parametrize("created", ["not a time", None])
async def test_a_clip_without_a_readable_time_is_kept(dl, created):
    """As the cloud list's are: a time that cannot be read excludes nothing."""
    dl._config.time_window_start = "10:00"
    item = _Item(1)
    setattr(item, "_created_at", created)  # noqa: B010 -- blinkpy types it
    _serve(dl)
    dl._blink.sync["Home"]._local_storage["manifest"] = [item]

    assert await _poll(dl) == ["local_1"]


async def test_clip_times_written_as_text_are_read(dl):
    dl._config.max_clips_per_poll = 1
    older, newer = _Item(1), _Item(2)
    for item, day in ((older, 1), (newer, 2)):
        text = datetime(2024, 6, day, tzinfo=UTC).isoformat()
        setattr(item, "_created_at", text)  # noqa: B010 -- blinkpy types it
    _serve(dl)
    dl._blink.sync["Home"]._local_storage["manifest"] = [older, newer]

    assert await _poll(dl) == ["local_2"]
