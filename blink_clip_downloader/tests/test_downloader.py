"""Tests for blink_downloader.downloader."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from blinkpy.auth import (
    BlinkTwoFARequiredError,
    LoginError,
    TokenRefreshFailed,
    UnauthorizedError,
)
from blinkpy.blinkpy import Blink
from blinkpy.camera import BlinkCamera, BlinkCameraMini, BlinkDoorbell
from blinkpy.sync_module import BlinkLotus, BlinkOwl, BlinkSyncModule
from requests.structures import CaseInsensitiveDict

from blink_downloader import clip_list
from blink_downloader.downloader import (
    _LIST_CURSOR_MARGIN,
    AuthenticationError,
    BlinkDownloader,
    TwoFARequired,
    _file_version,
    _parse_clip_time,
    _QuotaReachedError,
    probe_clip_duration,
)
from blink_downloader.media_server import MediaServer
from blink_downloader.storage import StorageManager
from blink_downloader.tracker import (
    GIVE_UP_AFTER,
    GIVE_UP_AFTER_ATTEMPTS,
    RETRY_BACKOFF_MAX,
    ClipTracker,
)
from blink_downloader.usb_storage import UsbUsage, _parse
from tests.snapshot_helpers import cut_short, whole_jpeg

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _force_utc_timezone():
    """time_window_start/end are documented as local HH:MM and _in_time_window
    converts the UTC clip timestamp to local time before comparing — pin the
    process timezone to UTC so those tests are deterministic regardless of
    the machine running them."""
    original_tz = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    try:
        yield
    finally:
        if original_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original_tz
        time.tzset()


@contextlib.contextmanager
def _local_timezone(tz_name: str):
    """Force the process's local timezone for the duration of the block —
    overrides the autouse UTC-pinning fixture above for tests that need to
    prove local-day (not UTC-day) behavior. Mirrors the identical helper in
    test_gdrive_queue.py/test_database.py."""
    original = os.environ.get("TZ")
    os.environ["TZ"] = tz_name
    time.tzset()
    try:
        yield
    finally:
        if original is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original
        time.tzset()


@pytest.fixture
def storage(tmp_path):
    s = StorageManager(
        base_path=tmp_path / "clips",
        max_storage_gb=10,
        retention_days=30,
        organize_by_camera=True,
        organize_by_date=True,
        filename_format="{camera}_{timestamp}",
    )
    s.ensure_directory()
    return s


@pytest.fixture
def tracker(tmp_path):
    return ClipTracker(tmp_path / "tracker.json")


@pytest.fixture
def dl(base_config, storage, tracker):
    return BlinkDownloader(base_config, storage, tracker)


# ---------------------------------------------------------------------------
# _apply_filters
# ---------------------------------------------------------------------------


def test_filter_by_camera_whitelist(dl, sample_clip):
    dl._config.camera_filter = ["Front Door"]
    clips = [
        {**sample_clip, "id": 1, "device_name": "Front Door"},
        {**sample_clip, "id": 2, "device_name": "Backyard"},
    ]
    result = dl._apply_filters(clips)
    assert len(result) == 1
    assert result[0]["device_name"] == "Front Door"


def test_filter_camera_case_insensitive(dl, sample_clip):
    dl._config.camera_filter = ["front door"]
    clips = [{**sample_clip, "device_name": "Front Door"}]
    result = dl._apply_filters(clips)
    assert len(result) == 1


def test_no_camera_filter_keeps_all(dl, sample_clip):
    dl._config.camera_filter = []
    clips = [
        {**sample_clip, "id": 1, "device_name": "A"},
        {**sample_clip, "id": 2, "device_name": "B"},
    ]
    assert len(dl._apply_filters(clips)) == 2


def test_motion_only_filter(dl, sample_clip):
    dl._config.motion_only = True
    clips = [
        {**sample_clip, "id": 1, "source": "pir"},
        {**sample_clip, "id": 2, "source": "liveview"},
        {**sample_clip, "id": 3, "source": ""},
    ]
    result = dl._apply_filters(clips)
    assert len(result) == 1
    assert result[0]["id"] == 1


def test_motion_only_false_keeps_all(dl, sample_clip):
    dl._config.motion_only = False
    clips = [
        {**sample_clip, "id": 1, "source": "pir"},
        {**sample_clip, "id": 2, "source": "liveview"},
    ]
    assert len(dl._apply_filters(clips)) == 2


def test_time_window_filter_in_window(dl, sample_clip):
    dl._config.time_window_start = "08:00"
    dl._config.time_window_end = "20:00"
    # sample_clip created_at = 08:30 UTC → inside window
    clips = [sample_clip]
    assert len(dl._apply_filters(clips)) == 1


def test_time_window_filter_outside_window(dl, sample_clip):
    dl._config.time_window_start = "22:00"
    dl._config.time_window_end = "06:00"
    # sample_clip at 08:30 → outside 22:00-06:00 window
    clips = [sample_clip]
    assert len(dl._apply_filters(clips)) == 0


def test_time_window_overnight_window_keeps_night_clips(dl, sample_clip):
    dl._config.time_window_start = "22:00"
    dl._config.time_window_end = "06:00"
    # Overnight window wraps past midnight: clips at 23:00 and 02:00 fall
    # inside the 22:00-06:00 nighttime range and must be kept.
    late_night = {**sample_clip, "id": 2, "created_at": "2024-06-15T23:00:00+00:00"}
    early_morning = {**sample_clip, "id": 3, "created_at": "2024-06-15T02:00:00+00:00"}
    clips = [late_night, early_morning]
    assert len(dl._apply_filters(clips)) == 2


def test_time_window_overnight_window_boundaries_inclusive(dl, sample_clip):
    dl._config.time_window_start = "22:00"
    dl._config.time_window_end = "06:00"
    start_edge = {**sample_clip, "id": 2, "created_at": "2024-06-15T22:00:00+00:00"}
    end_edge = {**sample_clip, "id": 3, "created_at": "2024-06-15T06:00:00+00:00"}
    clips = [start_edge, end_edge]
    assert len(dl._apply_filters(clips)) == 2


def test_time_window_invalid_timestamp_keeps_clip(dl):
    dl._config.time_window_start = "08:00"
    dl._config.time_window_end = "20:00"
    clip = {"id": 1, "device_name": "Cam", "created_at": "not-a-date"}
    result = dl._apply_filters([clip])
    assert len(result) == 1


def test_time_window_start_only_keeps_clips_after_start(dl, sample_clip):
    """With only time_window_start configured (no end), clips at or after
    that time of day are kept regardless of how late they run."""
    dl._config.time_window_start = "08:00"
    dl._config.time_window_end = ""
    before = {**sample_clip, "id": 1, "created_at": "2024-06-15T05:00:00+00:00"}
    after = {**sample_clip, "id": 2, "created_at": "2024-06-15T23:00:00+00:00"}
    result = dl._apply_filters([before, after])
    assert [c["id"] for c in result] == [2]


def test_time_window_end_only_keeps_clips_before_end(dl, sample_clip):
    """With only time_window_end configured (no start), clips at or before
    that time of day are kept."""
    dl._config.time_window_start = ""
    dl._config.time_window_end = "10:00"
    before = {**sample_clip, "id": 1, "created_at": "2024-06-15T05:00:00+00:00"}
    after = {**sample_clip, "id": 2, "created_at": "2024-06-15T23:00:00+00:00"}
    result = dl._apply_filters([before, after])
    assert [c["id"] for c in result] == [1]


def test_min_clip_duration_filter(dl, sample_clip):
    dl._config.min_clip_duration = 10
    clips = [
        {**sample_clip, "id": 1, "duration": 5},
        {**sample_clip, "id": 2, "duration": 15},
    ]
    result = dl._apply_filters(clips)
    assert [c["id"] for c in result] == [2]


def test_min_clip_duration_keeps_clips_with_no_reported_duration(dl, sample_clip):
    """0 from the clip list means "not reported", not "zero seconds long" —
    some accounts never populate it, which is why _download_clip probes the
    file afterwards. Dropping on it meant setting this option above zero
    downloaded nothing at all on those accounts, silently."""
    dl._config.min_clip_duration = 10
    clips = [
        {**sample_clip, "id": 1, "duration": 0},
        {**sample_clip, "id": 2, "duration": None},
        {**{k: v for k, v in sample_clip.items() if k != "duration"}, "id": 3},
        {**sample_clip, "id": 4, "duration": 5},
        {**sample_clip, "id": 5, "duration": 15},
    ]
    assert [c["id"] for c in dl._apply_filters(clips)] == [1, 2, 3, 5]


def test_unknown_duration_warning_is_logged_once_per_run(dl, sample_clip, caplog):
    dl._config.min_clip_duration = 10
    clips = [{**sample_clip, "id": 1, "duration": 0}, {**sample_clip, "id": 2}]
    with caplog.at_level(logging.WARNING):
        dl._apply_filters(clips)
        dl._apply_filters(clips)
    assert sum("reported no duration" in r.message for r in caplog.records) == 1


def test_in_time_window_returns_true_when_unconfigured(dl, sample_clip):
    """_in_time_window() itself (not just _apply_filters, which skips calling
    it when both bounds are empty) defaults to keeping the clip when neither
    bound is set."""
    dl._config.time_window_start = ""
    dl._config.time_window_end = ""
    assert dl._in_time_window(sample_clip) is True


# ---------------------------------------------------------------------------
# _resolve_url
# ---------------------------------------------------------------------------


def test_resolve_url_absolute_unchanged(dl):
    dl._blink = MagicMock()
    assert (
        dl._resolve_url("https://example.com/clip.mp4")
        == "https://example.com/clip.mp4"
    )


def test_resolve_url_relative_uses_base_url(dl):
    mock_blink = MagicMock()
    mock_blink.urls.base_url = "https://rest-prod.immedia-semi.com"
    dl._blink = mock_blink
    result = dl._resolve_url("/api/v1/clip.mp4")
    assert result == "https://rest-prod.immedia-semi.com/api/v1/clip.mp4"


def test_resolve_url_fallback_when_no_blink(dl):
    dl._blink = None
    result = dl._resolve_url("/clip.mp4")
    assert result == "https://rest-prod.immedia-semi.com/clip.mp4"


def test_resolve_url_fallback_when_blink_has_no_urls(dl):
    """blink._blink.urls itself is falsy (e.g. not populated yet, before a
    successful start()) -- falls back the same as if blink were None."""
    mock_blink = MagicMock()
    mock_blink.urls = None
    dl._blink = mock_blink
    result = dl._resolve_url("/clip.mp4")
    assert result == "https://rest-prod.immedia-semi.com/clip.mp4"


def test_resolve_url_fallback_when_base_url_missing(dl):
    """blink.urls exists but has no base_url set -- falls back the same way."""
    mock_blink = MagicMock()
    mock_blink.urls.base_url = None
    dl._blink = mock_blink
    result = dl._resolve_url("/clip.mp4")
    assert result == "https://rest-prod.immedia-semi.com/clip.mp4"


def test_resolve_url_falls_back_when_the_urls_value_cannot_be_tested(dl):
    """getattr(obj, name, default) already swallows an AttributeError raised
    while resolving `urls`/`base_url` themselves — the outer except only
    guards a stranger case where checking truthiness of the resolved value
    itself raises (e.g. a broken __bool__). Contrived, but confirms the
    fallback URL still wins rather than propagating the error."""

    class _WeirdUrls:
        def __bool__(self):
            raise TypeError("boom")

    class _WeirdBlink:
        urls = _WeirdUrls()

    dl._blink = _WeirdBlink()
    result = dl._resolve_url("/clip.mp4")
    assert result == "https://rest-prod.immedia-semi.com/clip.mp4"


# ---------------------------------------------------------------------------
# _stream_to_file
# ---------------------------------------------------------------------------


async def test_stream_to_file_writes_content(dl, tmp_path):
    dest = tmp_path / "clip.mp4"
    content = b"fake video" * 1000

    async def _iter_chunks(chunk_size):
        yield content

    mock_resp = AsyncMock()
    mock_resp.status = 200
    mock_resp.content.iter_chunked = _iter_chunks
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session

    mock_blink = MagicMock()
    mock_blink.auth.header = {"Authorization": "Bearer tok"}
    dl._blink = mock_blink

    size = await dl._stream_to_file("https://host/clip.mp4", dest)
    assert size == len(content)
    assert dest.read_bytes() == content


async def test_stream_to_file_dest_not_visible_until_write_completes(dl, tmp_path):
    """Regression test: dest must never be visible as a partial/truncated
    file mid-download — _download_clip's dest.exists() pre-check treats any
    file at dest as an already-completed download, so a process kill
    mid-stream (container restart, OOM-kill) must never leave a truncated
    file there. The stream writes to a .tmp file and only os.replace()s it
    over dest after every chunk has been written successfully."""
    dest = tmp_path / "clip.mp4"
    tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
    content = b"fake video" * 1000
    dest_existed_mid_stream = False

    async def _iter_chunks(chunk_size):
        nonlocal dest_existed_mid_stream
        yield content[: len(content) // 2]
        # Halfway through streaming: only the .tmp file should exist so far.
        dest_existed_mid_stream = dest.exists()
        yield content[len(content) // 2 :]

    mock_resp = AsyncMock()
    mock_resp.status = 200
    mock_resp.content.iter_chunked = _iter_chunks
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session
    dl._blink = MagicMock()
    dl._blink.auth.header = {}

    size = await dl._stream_to_file("https://host/clip.mp4", dest)

    assert size == len(content)
    assert dest.read_bytes() == content
    assert dest_existed_mid_stream is False
    assert not tmp_dest.exists()


async def test_stream_to_file_non_200_returns_none(dl, tmp_path):
    dest = tmp_path / "clip.mp4"

    mock_resp = AsyncMock()
    mock_resp.status = 403
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session
    dl._blink = MagicMock()
    dl._blink.auth.header = {}

    result = await dl._stream_to_file("https://host/clip.mp4", dest)
    assert result is None


async def test_stream_to_file_deletes_partial_on_failure(dl, tmp_path):
    import aiohttp as _aiohttp

    dest = tmp_path / "clip.mp4"
    tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
    dl._config.retry_attempts = 1
    dl._config.retry_delay = 0.0

    mock_session = MagicMock()
    mock_session.get = MagicMock(side_effect=_aiohttp.ClientError("boom"))
    mock_session.closed = False
    dl._session = mock_session
    dl._blink = MagicMock()
    dl._blink.auth.header = {}

    # Create partial file (at the .tmp write target, not the final dest — see
    # _stream_attempt's atomic-rename-on-success design) to simulate an
    # incomplete prior download attempt.
    tmp_dest.write_bytes(b"partial")
    result = await dl._stream_to_file("https://host/clip.mp4", dest)
    assert result is None
    assert not tmp_dest.exists()
    assert not dest.exists()


async def test_stream_to_file_timeout_error_retries_and_cleans_up(dl, tmp_path):
    """asyncio.TimeoutError from a ClientTimeout(total=...) expiry is not an
    aiohttp.ClientError subclass, so it must be caught explicitly or a
    slow/hung server would skip retries and leave a partial file behind."""
    dest = tmp_path / "clip.mp4"
    tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
    dl._config.retry_attempts = 2
    dl._config.retry_delay = 0.0

    mock_session = MagicMock()
    mock_session.get = MagicMock(side_effect=asyncio.TimeoutError)
    mock_session.closed = False
    dl._session = mock_session
    dl._blink = MagicMock()
    dl._blink.auth.header = {}

    tmp_dest.write_bytes(b"partial")
    result = await dl._stream_to_file("https://host/clip.mp4", dest)
    assert result is None
    assert not tmp_dest.exists()
    assert not dest.exists()
    assert mock_session.get.call_count == 2


async def test_stream_to_file_oserror_during_write_retries_and_cleans_up(dl, tmp_path):
    """An OSError (e.g. disk full) raised while writing chunks must be caught
    like a ClientError/TimeoutError — otherwise the partial file is left on
    disk and a later poll's `dest.exists()` pre-check in _download_clip
    would treat that truncated file as a completed download permanently."""
    dest = tmp_path / "clip.mp4"
    tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
    dl._config.retry_attempts = 2
    dl._config.retry_delay = 0.0

    async def _iter_chunks(chunk_size):
        yield b"fake video"

    mock_resp = AsyncMock()
    mock_resp.status = 200
    mock_resp.content.iter_chunked = _iter_chunks
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session
    dl._blink = MagicMock()
    dl._blink.auth.header = {}

    mock_file = AsyncMock()
    mock_file.write = AsyncMock(side_effect=OSError("No space left on device"))
    mock_file.__aenter__ = AsyncMock(return_value=mock_file)
    mock_file.__aexit__ = AsyncMock(return_value=False)

    tmp_dest.write_bytes(b"partial")
    with patch("blink_downloader.downloader.aiofiles.open", return_value=mock_file):
        result = await dl._stream_to_file("https://host/clip.mp4", dest)

    assert result is None
    assert not tmp_dest.exists()
    assert not dest.exists()
    assert mock_session.get.call_count == 2


async def test_stream_to_file_non_200_retries_then_gives_up(dl, tmp_path):
    """A non-200 response gets the same retry treatment as a ClientError
    instead of giving up on the first attempt."""
    dest = tmp_path / "clip.mp4"
    dl._config.retry_attempts = 3
    dl._config.retry_delay = 0.0

    mock_resp = AsyncMock()
    mock_resp.status = 503
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session
    dl._blink = MagicMock()
    dl._blink.auth.header = {}

    result = await dl._stream_to_file("https://host/clip.mp4", dest)
    assert result is None
    assert mock_session.get.call_count == 3


async def test_stream_to_file_non_200_exhausted_cleans_up_stale_tmp_file(dl, tmp_path):
    """A non-200 response never touches tmp_dest itself (unlike a raised
    ClientError, which is cleaned up per-attempt) — so if a stale .tmp file
    from an earlier crashed run was already sitting there, only the final
    loop-exit cleanup removes it once every retry is exhausted."""
    dest = tmp_path / "clip.mp4"
    tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
    dl._config.retry_attempts = 2
    dl._config.retry_delay = 0.0

    mock_resp = AsyncMock()
    mock_resp.status = 503
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session
    dl._blink = MagicMock()
    dl._blink.auth.header = {}

    tmp_dest.write_bytes(b"stale leftover from a crashed run")
    result = await dl._stream_to_file("https://host/clip.mp4", dest)

    assert result is None
    assert not tmp_dest.exists()


# ---------------------------------------------------------------------------
# _generate_thumbnail / backfill_thumbnails
# ---------------------------------------------------------------------------


async def test_generate_thumbnail_creates_jpg(dl, tmp_path):
    """ffmpeg exits 0 and writes the thumbnail file."""
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake video data")
    thumb = tmp_path / "clip.jpg"

    mock_proc = AsyncMock(returncode=0)
    mock_proc.wait = AsyncMock(side_effect=lambda: thumb.write_bytes(b"\xff\xd8\xff"))

    with patch(
        "blink_downloader.downloader.asyncio.create_subprocess_exec",
        AsyncMock(return_value=mock_proc),
    ) as mock_exec:
        created = await dl._generate_thumbnail(video, thumb)

    assert created is True
    assert thumb.exists()
    assert thumb.stat().st_size > 0

    args = mock_exec.call_args.args
    assert args[0] == "ffmpeg"
    assert str(video) in args
    assert str(thumb) in args


async def test_generate_thumbnail_skips_if_thumb_exists(dl, tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake video data")
    thumb = tmp_path / "clip.jpg"
    thumb.write_bytes(b"existing thumbnail")

    created = await dl._generate_thumbnail(video, thumb)

    assert created is False
    assert thumb.read_bytes() == b"existing thumbnail"


async def test_generate_thumbnail_skips_if_video_missing(dl, tmp_path):
    video = tmp_path / "missing.mp4"
    thumb = tmp_path / "missing.jpg"

    created = await dl._generate_thumbnail(video, thumb)

    assert created is False
    assert not thumb.exists()


async def test_generate_thumbnail_handles_missing_ffmpeg(dl, tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake video data")
    thumb = tmp_path / "clip.jpg"

    with patch(
        "blink_downloader.downloader.asyncio.create_subprocess_exec",
        AsyncMock(side_effect=FileNotFoundError("ffmpeg not found")),
    ):
        created = await dl._generate_thumbnail(video, thumb)

    assert created is False
    assert not thumb.exists()


async def test_generate_thumbnail_handles_ffmpeg_producing_no_output(dl, tmp_path):
    """ffmpeg can exit 0 without writing a file (e.g. a corrupt video)."""
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"not a real video")
    thumb = tmp_path / "clip.jpg"

    mock_proc = AsyncMock()
    mock_proc.wait = AsyncMock(return_value=0)

    with patch(
        "blink_downloader.downloader.asyncio.create_subprocess_exec",
        AsyncMock(return_value=mock_proc),
    ):
        created = await dl._generate_thumbnail(video, thumb)

    assert created is False
    assert not thumb.exists()


async def test_generate_thumbnail_kills_ffmpeg_process_on_timeout(dl, tmp_path):
    """A hung ffmpeg process must be killed/reaped, not awaited forever."""
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake video data")
    thumb = tmp_path / "clip.jpg"

    mock_proc = AsyncMock()
    # First call (inside wait_for) simulates the timeout expiring; the
    # second call is the kill-then-reap cleanup in the except branch.
    mock_proc.wait = AsyncMock(side_effect=[TimeoutError(), 0])
    mock_proc.kill = MagicMock()

    with patch(
        "blink_downloader.downloader.asyncio.create_subprocess_exec",
        AsyncMock(return_value=mock_proc),
    ):
        created = await dl._generate_thumbnail(video, thumb)

    assert created is False
    assert not thumb.exists()
    mock_proc.kill.assert_called_once()
    assert mock_proc.wait.await_count == 2


async def test_backfill_thumbnails_disabled_returns_zero(dl):
    dl._config.download_thumbnails = False
    dl._db = AsyncMock()

    assert await dl.backfill_thumbnails(10) == 0
    dl._db.get_all_file_paths.assert_not_called()


async def test_backfill_thumbnails_without_db_returns_zero(dl):
    dl._config.download_thumbnails = True
    dl._db = None

    assert await dl.backfill_thumbnails(10) == 0


async def test_backfill_thumbnails_generates_missing_only(dl, tmp_path):
    dl._config.download_thumbnails = True

    has_thumb = tmp_path / "has_thumb.mp4"
    has_thumb.write_bytes(b"video")
    has_thumb.with_suffix(".jpg").write_bytes(b"existing thumb")

    needs_thumb = tmp_path / "needs_thumb.mp4"
    needs_thumb.write_bytes(b"video")

    missing_video = tmp_path / "missing.mp4"

    dl._db = AsyncMock()
    dl._db.get_all_file_paths = AsyncMock(
        return_value={str(has_thumb), str(needs_thumb), str(missing_video)}
    )

    with patch.object(
        dl, "_generate_thumbnail", AsyncMock(return_value=True)
    ) as mock_gen:
        generated = await dl.backfill_thumbnails(10)

    assert generated == 1
    mock_gen.assert_awaited_once_with(needs_thumb, needs_thumb.with_suffix(".jpg"))


async def test_backfill_thumbnails_respects_limit(dl, tmp_path):
    dl._config.download_thumbnails = True

    videos = []
    for i in range(5):
        video = tmp_path / f"clip{i}.mp4"
        video.write_bytes(b"video")
        videos.append(video)

    dl._db = AsyncMock()
    dl._db.get_all_file_paths = AsyncMock(return_value={str(v) for v in videos})

    with patch.object(
        dl, "_generate_thumbnail", AsyncMock(return_value=True)
    ) as mock_gen:
        generated = await dl.backfill_thumbnails(2)

    assert generated == 2
    assert mock_gen.await_count == 2


async def test_backfill_thumbnails_continues_past_a_generation_failure(dl, tmp_path):
    """One video whose thumbnail generation fails (corrupt file, ffmpeg
    error, ...) must not stop the backfill from generating the rest."""
    dl._config.download_thumbnails = True

    bad_video = tmp_path / "bad.mp4"
    bad_video.write_bytes(b"video")
    good_video = tmp_path / "good.mp4"
    good_video.write_bytes(b"video")

    dl._db = AsyncMock()
    dl._db.get_all_file_paths = AsyncMock(
        return_value={str(bad_video), str(good_video)}
    )

    async def fake_generate(video_path: Path, thumb_path: Path) -> bool:
        return video_path != bad_video

    with patch.object(dl, "_generate_thumbnail", side_effect=fake_generate):
        generated = await dl.backfill_thumbnails(10)

    assert generated == 1


# ---------------------------------------------------------------------------
# download_new_clips
# ---------------------------------------------------------------------------


def _ok(clip: dict) -> dict:
    """What a successful _download_clip returns, reduced to what tests read."""
    return {"id": str(clip["id"]), "camera": "Cam", "path": "/x", "timestamp": "t"}


def _clip_at(sample_clip: dict, clip_id: int, created_at: datetime) -> dict:
    return {**sample_clip, "id": clip_id, "created_at": created_at.isoformat()}


def _backoff_elapsed(dl: BlinkDownloader, clip_id: str) -> None:
    """Make a failed clip due for another try, as if its backoff had passed."""
    dl._tracker._failures[clip_id].last_failed -= RETRY_BACKOFF_MAX


async def test_download_new_clips_skips_already_tracked(dl, tracker, sample_clip):
    tracker.mark_downloaded(str(sample_clip["id"]))
    dl._tracker = tracker

    dl._blink = MagicMock()
    with patch.object(
        dl, "_fetch_clip_list", AsyncMock(return_value=([sample_clip], True))
    ):
        results = await dl.download_new_clips()

    assert results == []


def _fresh(clip: dict) -> dict:
    """*clip* as listed a moment ago, so a poll's since= does not leave it out."""
    return {**clip, "created_at": datetime.now(UTC).isoformat()}


def _blink_lists(*pages):
    """A stand-in for blinkpy's ``request_clips`` answering page 0, 1, ... in turn.

    Each page links to the next by ``pagination_key``, as Blink's list does, and
    the last has none.
    """

    async def fake(_blink, time=None, pagination_key=None):
        index = int(pagination_key or 0)
        media = [_fresh(c) for c in pages[index]] if index < len(pages) else []
        more = index + 1 < len(pages)
        return {"media": media, "pagination_key": str(index + 1) if more else None}

    return patch("blink_downloader.clip_list.blink_api.request_clips", fake)


async def test_a_long_empty_clip_list_is_warned_about_once_per_window(dl, caplog):
    """Blink listing nothing for hours looks like a quiet house in the log
    unless the add-on says so (BCD-61): once past the window, then not again
    until another window has passed."""

    def quiet_warnings() -> list[str]:
        return [r.message for r in caplog.records if "no new clips" in r.message]

    dl._blink = MagicMock()
    with _blink_lists(), caplog.at_level(logging.WARNING):
        await dl.download_new_clips()  # starts the clock
        assert not quiet_warnings()

        dl._listing_quiet_since = datetime.now(UTC) - timedelta(hours=13)
        await dl.download_new_clips()
        await dl.download_new_clips()  # same window: not repeated
        assert len(quiet_warnings()) == 1
        assert "for 13 hours" in quiet_warnings()[0]
        assert dl.download_retry_status()["quiet_hours"] == 13
        assert "download_local_storage" in quiet_warnings()[0]

        dl._quiet_warned_at = datetime.now(UTC) - timedelta(hours=13)
        await dl.download_new_clips()
        assert len(quiet_warnings()) == 2


async def test_listed_or_failed_clip_lists_are_not_a_quiet_feed(
    dl, sample_clip, caplog
):
    dl._blink = MagicMock()
    dl._listing_quiet_since = datetime.now(UTC) - timedelta(hours=14)
    with caplog.at_level(logging.WARNING):
        # A list that failed says nothing: no warning and the clock keeps running.
        with patch(
            "blink_downloader.clip_list.blink_api.request_clips",
            AsyncMock(side_effect=RuntimeError("boom")),
        ):
            await dl.download_new_clips()
        assert not [r for r in caplog.records if "no new clips" in r.message]
        assert dl._listing_quiet_since < datetime.now(UTC) - timedelta(hours=13)

        # A clip that is listed (even one already downloaded) restarts it.
        dl._quiet_warned_at = datetime.now(UTC) - timedelta(hours=1)
        dl._tracker.mark_downloaded(str(sample_clip["id"]))
        with _blink_lists([sample_clip]):
            await dl.download_new_clips()
    assert dl._listing_quiet_since > datetime.now(UTC) - timedelta(minutes=1)
    assert dl._quiet_warned_at is None
    assert dl.download_retry_status()["quiet_hours"] is None


async def test_clips_the_filters_all_remove_are_warned_about(dl, sample_clip, caplog):
    """A feed that lists clips none of which survive the filters is not a quiet
    feed; the log says which settings to look at, once per window."""
    dl._blink = MagicMock()
    dl._config.camera_filter = ["Nowhere"]
    listing = [{**sample_clip, "id": 1}, {**sample_clip, "id": 2}]
    with _blink_lists(listing), caplog.at_level(logging.WARNING):
        await dl.download_new_clips()
        await dl.download_new_clips()
    warned = [r.message for r in caplog.records if "excluded every one" in r.message]
    assert len(warned) == 1
    assert "listed 2 clip(s)" in warned[0]
    dl._filtered_warned_at = datetime.now(UTC) - timedelta(hours=13)
    with _blink_lists(listing), caplog.at_level(logging.WARNING):
        await dl.download_new_clips()
    assert len([r for r in caplog.records if "excluded every one" in r.message]) == 2


async def test_clip_list_keeps_a_clip_returned_on_two_pages_once(dl, sample_clip):
    """A clip filed while the list is paged through can come back on two
    pages; it is listed (and counted) once."""
    dl._blink = MagicMock()
    page_a = [{**sample_clip, "id": i} for i in range(25)]
    page_b = [{**sample_clip, "id": i} for i in range(24, 30)]

    with _blink_lists(page_a, page_b):
        clips, complete = await dl._fetch_clip_list(
            datetime.now(UTC) - timedelta(hours=1)
        )

    assert complete is True
    assert [c["id"] for c in clips] == list(range(30))


# ---------------------------------------------------------------------------
# The clip list is blinkpy's own (request_clips), BCD-83
# ---------------------------------------------------------------------------


async def test_the_clip_list_is_read_through_blinkpys_request_clips(dl, sample_clip):
    dl._blink = MagicMock()
    since = datetime.now(UTC) - timedelta(hours=1)
    with _blink_lists([sample_clip]):
        clips, complete = await dl._fetch_clip_list(since)
    assert [c["id"] for c in clips] == [sample_clip["id"]]
    assert complete is True


async def test_a_clip_list_that_fails_holds_the_cursor_and_says_so(
    dl, sample_clip, caplog
):
    dl._blink = MagicMock()
    with (
        patch(
            "blink_downloader.clip_list.blink_api.request_clips",
            AsyncMock(return_value=None),
        ),
        caplog.at_level(logging.WARNING),
    ):
        clips, complete = await dl._fetch_clip_list(datetime.now(UTC))
    assert clips == []
    assert complete is False
    assert "did not answer with a list of clips" in caplog.text


async def test_an_expired_sign_in_in_the_clip_list_is_raised(dl):
    dl._blink = MagicMock()
    with (
        patch(
            "blink_downloader.clip_list.blink_api.request_clips",
            AsyncMock(side_effect=UnauthorizedError()),
        ),
        pytest.raises(UnauthorizedError),
    ):
        await dl._fetch_clip_list(datetime.now(UTC))


async def test_download_new_clips_respects_max_clips(dl, sample_clip):
    dl._config.max_clips_per_poll = 2
    dl._blink = MagicMock()
    # 5 new clips, but limit is 2
    clips = [{**sample_clip, "id": i} for i in range(1, 6)]

    downloaded = []

    async def _fake_download(clip, sem):
        downloaded.append(clip["id"])
        return _ok(clip)

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=(clips, True))),
        patch.object(dl, "_download_clip", side_effect=_fake_download),
    ):
        await dl.download_new_clips()

    assert len(downloaded) == 2


async def test_download_new_clips_uses_six_hour_lookback_on_fresh_tracker(
    dl, sample_clip
):
    """With no list cursor (fresh tracker — first run, or reconnect after a
    reinstall), the Blink API since= filter must be a short 6-hour
    lookback, not a wider window that could pull in — and then, before the
    burst-analysis cap, would have auto-queued for AI analysis — a much
    larger backlog than a fresh reconnect should reasonably cost tokens on.
    """
    assert dl._tracker.list_cursor is None
    dl._blink = MagicMock()

    with patch.object(
        dl, "_fetch_clip_list", AsyncMock(return_value=([], True))
    ) as mock_fetch:
        await dl.download_new_clips()

    since_arg = mock_fetch.call_args.args[0]
    expected = datetime.now(UTC) - timedelta(hours=6)
    # Generous tolerance for test execution time, not for the window itself.
    assert abs((since_arg - expected).total_seconds()) < 5
    assert since_arg > datetime.now(UTC) - timedelta(hours=7)


async def test_download_new_clips_holds_cursor_when_backlog_remains(dl, sample_clip):
    """When max_clips_per_poll truncates the backlog, the list cursor must
    not advance past the clips left undownloaded, or the Blink API's since=
    filter would permanently skip them on the next poll."""
    dl._config.max_clips_per_poll = 2
    dl._blink = MagicMock()
    original_since = datetime(2024, 1, 1, tzinfo=UTC)
    oldest = datetime(2024, 1, 10, tzinfo=UTC)
    # 5 new clips, limit 2: the last three (the oldest) are left over.
    clips = [
        _clip_at(sample_clip, i, oldest + timedelta(hours=5 - i)) for i in range(1, 6)
    ]
    dl._tracker.set_list_cursor(original_since)

    async def _fake_download(clip, sem):
        dl._tracker.mark_downloaded(str(clip["id"]), 100)
        return _ok(clip)

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=(clips, True))),
        patch.object(dl, "_download_clip", side_effect=_fake_download),
    ):
        await dl.download_new_clips()

    # Held just before the oldest clip left over, which is still ahead of
    # the pre-poll since= (so the next window is narrower, not frozen).
    assert dl._tracker.list_cursor == oldest - _LIST_CURSOR_MARGIN


async def test_download_new_clips_advances_cursor_to_just_before_the_list_request(
    dl, sample_clip
):
    """With every listed clip downloaded, the next list starts a margin
    before *this* list was requested, not when the downloads finished: a
    clip Blink starts listing mid-download must fall inside the next
    window, which is the third way the review found clips being lost."""
    dl._blink = MagicMock()
    dl._tracker.set_list_cursor(datetime(2024, 1, 1, tzinfo=UTC))
    clips = [{**sample_clip, "id": i} for i in range(1, 4)]
    requested_at: list[datetime] = []

    async def _fake_fetch(_since):
        requested_at.append(datetime.now(UTC))
        return clips, True

    async def _fake_download(clip, sem):
        dl._tracker.mark_downloaded(str(clip["id"]), 100)
        return _ok(clip)

    before = datetime.now(UTC)
    with (
        patch.object(dl, "_fetch_clip_list", side_effect=_fake_fetch),
        patch.object(dl, "_download_clip", side_effect=_fake_download),
    ):
        await dl.download_new_clips()

    cursor = dl._tracker.list_cursor
    assert cursor is not None
    assert (
        before - _LIST_CURSOR_MARGIN <= cursor <= requested_at[0] - _LIST_CURSOR_MARGIN
    )


async def test_download_new_clips_retries_a_failed_clip_even_when_another_succeeds(
    dl, sample_clip
):
    """The review's first case: one clip fails while another in the same
    poll succeeds. The cursor must stop just before the failed clip, and
    the next poll must ask for it and download it."""
    dl._blink = MagicMock()
    since = datetime(2024, 1, 1, tzinfo=UTC)
    dl._tracker.set_list_cursor(since)
    failed_at = datetime(2024, 1, 5, 12, 0, tzinfo=UTC)
    good = _clip_at(sample_clip, 1, datetime(2024, 1, 5, 13, 0, tzinfo=UTC))
    bad = _clip_at(sample_clip, 2, failed_at)
    fail_next = {"2"}

    async def _fake_download(clip, sem):
        if str(clip["id"]) in fail_next:
            return None
        dl._tracker.mark_downloaded(str(clip["id"]), 100)
        return _ok(clip)

    fetch = AsyncMock(return_value=([good, bad], True))
    with (
        patch.object(dl, "_fetch_clip_list", fetch),
        patch.object(dl, "_download_clip", side_effect=_fake_download),
    ):
        first = await dl.download_new_clips()
        assert [r["id"] for r in first] == ["1"]
        assert dl._tracker.list_cursor == failed_at - _LIST_CURSOR_MARGIN
        assert dl.download_retry_status() == {
            "retrying": 1,
            "given_up": 0,
            "quiet_hours": None,
        }

        fail_next.clear()
        _backoff_elapsed(dl, "2")
        second = await dl.download_new_clips()

    assert fetch.await_args_list[1].args[0] == failed_at - _LIST_CURSOR_MARGIN
    assert [r["id"] for r in second] == ["2"]
    assert dl.download_retry_status() == {
        "retrying": 0,
        "given_up": 0,
        "quiet_hours": None,
    }
    # Nothing is owed any more, so the cursor catches up.
    assert dl._tracker.list_cursor > failed_at


async def test_download_new_clips_local_storage_does_not_undo_the_hold(
    dl, sample_clip, tmp_path
):
    """The review's second case: download_local_storage_clips runs right
    after download_new_clips in the same cycle, and its mark_downloaded()
    calls used to move the cursor to "now", undoing the hold-back."""
    dl._config.max_clips_per_poll = 1
    dl._blink = MagicMock()
    dl._tracker.set_list_cursor(datetime(2024, 1, 1, tzinfo=UTC))
    oldest = datetime(2024, 1, 5, tzinfo=UTC)
    clips = [
        _clip_at(sample_clip, 1, oldest + timedelta(hours=1)),
        _clip_at(sample_clip, 2, oldest),
    ]

    async def _fake_download(clip, sem):
        dl._tracker.mark_downloaded(str(clip["id"]), 100)
        return _ok(clip)

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=(clips, True))),
        patch.object(dl, "_download_clip", side_effect=_fake_download),
    ):
        await dl.download_new_clips()
    held_cursor = dl._tracker.list_cursor
    assert held_cursor == oldest - _LIST_CURSOR_MARGIN

    # A local-storage clip that is already on disk goes through the same
    # mark_downloaded() a fresh one does.
    item = MagicMock()
    item.id = 4242
    item.name = "Garage"
    item.created_at = datetime(2024, 6, 1, 8, 0, tzinfo=UTC)
    existing = dl._storage.resolve_path(
        "Garage", item.created_at.astimezone(), "local_4242"
    )
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_bytes(b"clip")
    sync = MagicMock()
    sync.local_storage = True
    sync.update_local_storage_manifest = AsyncMock()
    sync._local_storage = {"manifest": {item}}
    dl._blink.sync = {"Network": sync}
    # The limit counts the cloud clip above too; leave room for this one.
    dl._config.max_clips_per_poll = 2

    await dl.download_local_storage_clips()

    assert dl._tracker.is_downloaded("local_4242")
    assert dl._tracker.list_cursor == held_cursor
    assert ClipTracker(tmp_path / "tracker.json").list_cursor == held_cursor


async def test_download_new_clips_gives_up_on_a_clip_that_never_downloads(
    dl, sample_clip, caplog
):
    """A clip that will never download (deleted from Blink, broken media)
    must not pin the cursor forever: once the tracker gives up on it, it is
    logged once, stops holding the cursor, and is no longer requested."""
    dl._blink = MagicMock()
    since = datetime(2024, 1, 1, tzinfo=UTC)
    dl._tracker.set_list_cursor(since)
    bad = _clip_at(sample_clip, 7, datetime(2024, 1, 5, tzinfo=UTC))
    record = dl._tracker.record_failed_attempt("7")
    record.attempts = GIVE_UP_AFTER_ATTEMPTS - 1
    record.first_failed -= GIVE_UP_AFTER
    record.last_failed -= GIVE_UP_AFTER

    download = AsyncMock(return_value=None)
    listing = AsyncMock(return_value=([bad], True))
    with (
        patch.object(dl, "_fetch_clip_list", listing),
        patch.object(dl, "_download_clip", download),
        caplog.at_level(logging.WARNING, logger="blink_downloader.downloader"),
    ):
        await dl.download_new_clips()
        assert "Giving up on clip 7 from 'Front Door'" in caplog.text
        assert dl._tracker.has_given_up("7")
        assert dl.download_retry_status() == {
            "retrying": 0,
            "given_up": 1,
            "quiet_hours": None,
        }
        # No longer owed, so nothing holds the cursor back.
        assert dl._tracker.list_cursor > datetime.now(UTC) - 2 * _LIST_CURSOR_MARGIN

        await dl.download_new_clips()

    assert download.await_count == 1


async def test_download_new_clips_waits_out_a_failed_clips_backoff(
    dl, sample_clip, caplog
):
    """A clip that just failed is not tried again on the very next poll
    (fast polling runs every 15 seconds, and every download in a poll
    delays the alerts for the fresh ones), but it stays owed: it holds the
    cursor back and counts as retrying until its backoff has passed."""
    dl._blink = MagicMock()
    dl._tracker.set_list_cursor(datetime(2024, 1, 1, tzinfo=UTC))
    created = datetime(2024, 1, 5, tzinfo=UTC)
    clip = _clip_at(sample_clip, 8, created)
    download = AsyncMock(return_value=None)

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=([clip], True))),
        patch.object(dl, "_download_clip", download),
        caplog.at_level(logging.INFO, logger="blink_downloader.downloader"),
    ):
        await dl.download_new_clips()
        assert "Clip 8 failed to download (attempt 1); trying again after" in (
            caplog.text
        )
        await dl.download_new_clips()
        assert download.await_count == 1
        assert dl._tracker.list_cursor == created - _LIST_CURSOR_MARGIN
        assert dl.download_retry_status() == {
            "retrying": 1,
            "given_up": 0,
            "quiet_hours": None,
        }

        _backoff_elapsed(dl, "8")
        await dl.download_new_clips()

    assert download.await_count == 2
    assert dl._tracker._failures["8"].attempts == 2


async def test_download_new_clips_tries_new_clips_before_retries(dl, sample_clip):
    """With room for one download, a clip never tried goes before one that
    has failed before, so a clip that keeps failing never takes the slot
    a fresh event needs."""
    dl._config.max_clips_per_poll = 1
    dl._blink = MagicMock()
    dl._tracker.set_list_cursor(datetime(2024, 1, 1, tzinfo=UTC))
    retry = _clip_at(sample_clip, 1, datetime(2024, 1, 5, tzinfo=UTC))
    fresh = _clip_at(sample_clip, 2, datetime(2024, 1, 5, 1, tzinfo=UTC))
    dl._tracker.record_failed_attempt("1")
    _backoff_elapsed(dl, "1")
    tried: list[str] = []

    async def _fake_download(clip, sem):
        tried.append(str(clip["id"]))
        dl._tracker.mark_downloaded(str(clip["id"]), 100)
        return _ok(clip)

    # Blink lists the retry first; it must still wait its turn.
    with (
        patch.object(
            dl, "_fetch_clip_list", AsyncMock(return_value=([retry, fresh], True))
        ),
        patch.object(dl, "_download_clip", side_effect=_fake_download),
    ):
        await dl.download_new_clips()
        assert tried == ["2"]
        await dl.download_new_clips()

    assert tried == ["2", "1"]


async def test_download_new_clips_downloads_a_clip_listed_twice_once(dl, sample_clip):
    """A clip filed mid-pagination can push one already returned onto the
    next page as well; both copies downloading at once would write the same
    temporary file."""
    dl._blink = MagicMock()
    download = AsyncMock(side_effect=lambda clip, sem: _ok(clip))

    with (
        patch.object(
            dl,
            "_fetch_clip_list",
            AsyncMock(return_value=([sample_clip, dict(sample_clip)], True)),
        ),
        patch.object(dl, "_download_clip", download),
    ):
        results = await dl.download_new_clips()

    assert download.await_count == 1
    assert len(results) == 1


async def test_download_new_clips_holds_cursor_for_a_clip_stopped_by_quota(
    dl, sample_clip
):
    """A clip the quota stopped was never tried: it holds the cursor like a
    failure but is not counted towards giving up on it."""
    dl._blink = MagicMock()
    dl._tracker.set_list_cursor(datetime(2024, 1, 1, tzinfo=UTC))
    created = datetime(2024, 1, 5, tzinfo=UTC)
    clip = _clip_at(sample_clip, 3, created)

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=([clip], True))),
        patch.object(
            dl, "_download_clip", AsyncMock(side_effect=_QuotaReachedError("3"))
        ),
    ):
        results = await dl.download_new_clips()

    assert results == []
    assert dl._tracker.list_cursor == created - _LIST_CURSOR_MARGIN
    assert "3" not in dl._tracker._failures
    assert dl.download_retry_status()["retrying"] == 0


async def test_download_new_clips_does_not_retry_a_clip_whose_file_landed(
    dl, sample_clip
):
    """A download that finished and was recorded, followed by an error
    (e.g. adding the library row), is not a failed download: nothing is
    owed, so it neither counts towards giving up nor holds the cursor."""
    dl._blink = MagicMock()
    dl._tracker.set_list_cursor(datetime(2024, 1, 1, tzinfo=UTC))
    clip = _clip_at(sample_clip, 4, datetime(2024, 1, 5, tzinfo=UTC))

    async def _fake_download(clip, sem):
        dl._tracker.mark_downloaded(str(clip["id"]), 100)
        raise RuntimeError("database unavailable")

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=([clip], True))),
        patch.object(dl, "_download_clip", side_effect=_fake_download),
    ):
        await dl.download_new_clips()

    assert "4" not in dl._tracker._failures
    assert dl._tracker.list_cursor > datetime(2024, 1, 5, tzinfo=UTC)


async def test_download_new_clips_holds_cursor_when_the_list_was_cut_short(
    dl, sample_clip
):
    """A list that stopped on an error says nothing about the clips it did
    not return, so the cursor stays where it was even though every clip it
    did return downloaded."""
    dl._blink = MagicMock()
    since = datetime(2024, 1, 1, tzinfo=UTC)
    dl._tracker.set_list_cursor(since)

    with (
        patch.object(
            dl, "_fetch_clip_list", AsyncMock(return_value=([sample_clip], False))
        ),
        patch.object(dl, "_download_clip", AsyncMock(return_value=_ok(sample_clip))),
    ):
        await dl.download_new_clips()

    assert dl._tracker.list_cursor == since


async def test_download_new_clips_holds_cursor_for_a_failed_clip_with_no_time(
    dl, sample_clip
):
    """A failed clip whose created_at cannot be read gives no safe place
    to stop short of, so the cursor stays at this poll's since=."""
    dl._blink = MagicMock()
    since = datetime(2024, 1, 1, tzinfo=UTC)
    dl._tracker.set_list_cursor(since)
    clip = {**sample_clip, "id": 5, "created_at": "not a time"}

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=([clip], True))),
        patch.object(dl, "_download_clip", AsyncMock(return_value=None)),
    ):
        await dl.download_new_clips()

    assert dl._tracker.list_cursor == since


async def test_download_new_clips_never_moves_the_cursor_backwards(dl, sample_clip):
    """A held clip filed before since= (Blink lists changed clips, so an old
    one can reappear) must not drag the cursor back: since= returned it
    this time and will again."""
    dl._blink = MagicMock()
    since = datetime(2024, 3, 1, tzinfo=UTC)
    dl._tracker.set_list_cursor(since)
    clip = _clip_at(sample_clip, 6, datetime(2024, 1, 1, tzinfo=UTC))

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=([clip], True))),
        patch.object(dl, "_download_clip", AsyncMock(return_value=None)),
    ):
        await dl.download_new_clips()

    assert dl._tracker.list_cursor == since


async def test_download_new_clips_moves_cursor_on_an_empty_complete_list(dl):
    """Nothing listed, and the list was complete: the cursor still moves up
    so the next poll's window stays short, but the tracker file is not
    rewritten for that alone -- it can hold up to 100,000 IDs and fast
    polling asks every 15 seconds. A lagging cursor on disk only costs a
    longer first list after a crash."""
    dl._blink = MagicMock()
    since = datetime(2024, 1, 1, tzinfo=UTC)
    dl._tracker.set_list_cursor(since)

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=([], True))),
        patch.object(dl._tracker, "save") as save,
        patch.object(dl, "_persist_auth") as persist_auth,
    ):
        results = await dl.download_new_clips()

    assert results == []
    assert dl._tracker.list_cursor > since
    save.assert_not_called()
    persist_auth.assert_not_called()


async def test_download_new_clips_saves_the_tracker_after_a_failed_download(
    dl, sample_clip
):
    """A failure record has to survive a restart, or a clip that fails
    once per run would never reach the point of being given up on."""
    dl._blink = MagicMock()

    with (
        patch.object(
            dl, "_fetch_clip_list", AsyncMock(return_value=([sample_clip], True))
        ),
        patch.object(dl, "_download_clip", AsyncMock(return_value=None)),
        patch.object(dl._tracker, "save") as save,
    ):
        await dl.download_new_clips()

    save.assert_called_once()


async def test_download_new_clips_leaves_tracker_file_alone_when_nothing_changed(dl):
    """A poll whose list failed, with nothing to download, leaves both the
    cursor and the tracker file as they were."""
    dl._blink = MagicMock()
    dl._tracker.set_list_cursor(datetime(2024, 1, 1, tzinfo=UTC))

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=([], False))),
        patch.object(dl._tracker, "save") as save,
    ):
        await dl.download_new_clips()

    assert dl._tracker.list_cursor == datetime(2024, 1, 1, tzinfo=UTC)
    save.assert_not_called()


async def test_download_new_clips_raises_without_connect(dl):
    """download_new_clips() before connect() must fail loudly, not silently
    return an empty list — callers rely on this to know setup was skipped."""
    dl._blink = None
    with pytest.raises(RuntimeError, match="connect"):
        await dl.download_new_clips()


async def test_download_new_clips_logs_and_skips_failed_clip(dl, sample_clip):
    """One clip's download raising must not abort the whole batch — the
    other clips in the same poll still get downloaded and returned."""
    dl._blink = MagicMock()
    clips = [{**sample_clip, "id": 1}, {**sample_clip, "id": 2}]

    async def _fake_download(clip, sem):
        if clip["id"] == 1:
            raise RuntimeError("network blip")
        return _ok(clip)

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=(clips, True))),
        patch.object(dl, "_download_clip", side_effect=_fake_download),
    ):
        results = await dl.download_new_clips()

    assert len(results) == 1
    assert results[0]["id"] == "2"
    assert dl._tracker._failures["1"].attempts == 1


async def test_download_new_clips_skips_clip_that_resolves_to_none(dl, sample_clip):
    """A clip _download_clip could not fetch (no media URL, or every retry
    failed -- see its own early `return None`s) is neither an Exception nor
    a dict; it must be left out of the batch's results, not raise or get
    appended as-is, and is counted as a failed attempt."""
    dl._blink = MagicMock()
    clips = [{**sample_clip, "id": 1}, {**sample_clip, "id": 2}]

    async def _fake_download(clip, sem):
        if clip["id"] == 1:
            return None
        return _ok(clip)

    with (
        patch.object(dl, "_fetch_clip_list", AsyncMock(return_value=(clips, True))),
        patch.object(dl, "_download_clip", side_effect=_fake_download),
    ):
        results = await dl.download_new_clips()

    assert len(results) == 1
    assert results[0]["id"] == "2"
    assert dl._tracker._failures["1"].attempts == 1


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2024-06-01T08:30:00+00:00", datetime(2024, 6, 1, 8, 30, tzinfo=UTC)),
        # No offset: Blink sends UTC, so it must compare as UTC.
        ("2024-06-01T08:30:00", datetime(2024, 6, 1, 8, 30, tzinfo=UTC)),
        ("", None),
        (None, None),
        ("yesterday", None),
    ],
)
def test_parse_clip_time(raw, expected):
    assert _parse_clip_time(raw) == expected


async def test_download_clip_null_api_fields(dl, tmp_path):
    """_download_clip must not raise TypeError when the Blink API returns null
    for duration, network_id, or source (present key, None value).

    Regression test for:
      int() argument must be a string, a bytes-like object or a real number,
      not 'NoneType'
    """
    clip = {
        "id": 99999,
        "device_name": "Front Door",
        "media": "/api/v1/accounts/1/clip/99999.mp4",
        "thumbnail": None,
        "created_at": "2024-06-01T08:30:00+00:00",
        "duration": None,  # null in Blink API for some clip types
        "network_id": None,  # null in Blink API for some clip types
        "source": None,  # null in Blink API for some clip types
        "deleted": False,
    }
    content = b"fake video data"

    async def _iter_chunks(chunk_size):
        yield content

    mock_resp = AsyncMock()
    mock_resp.status = 200
    mock_resp.content.iter_chunked = _iter_chunks
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session

    mock_blink = MagicMock()
    mock_blink.auth.header = {}
    mock_blink.urls.base_url = "https://rest-prod.immedia-semi.com"
    dl._blink = mock_blink

    dl._storage = MagicMock()
    dl._storage.is_over_quota.return_value = False
    dl._storage.resolve_path.return_value = tmp_path / "clip.mp4"
    dl._tracker = MagicMock()
    dl._db = None  # skip DB write

    sem = asyncio.Semaphore(1)
    with patch(
        "blink_downloader.downloader.asyncio.create_subprocess_exec",
        AsyncMock(side_effect=FileNotFoundError("ffprobe not found")),
    ):
        result = await dl._download_clip(clip, sem)

    assert result is not None
    # duration=None from the API falls back to probe_clip_duration, which
    # also comes back 0 here (ffprobe unavailable in this unit test) —
    # covers the same "must not crash" null-handling this test targets
    # without a real, slow, environment-dependent subprocess call.
    assert result["duration"] == 0
    assert result["network_id"] == 0
    assert result["source"] == ""


async def test_download_clip_falls_back_to_probed_duration(dl, tmp_path):
    """Confirmed against a real account: the Blink API's own duration field
    came back 0 for every single clip despite each one downloading and
    playing fine — _download_clip must probe the file it just downloaded
    in that case rather than storing the API's useless 0."""
    clip = {
        "id": 55555,
        "device_name": "Front Door",
        "media": "/api/v1/accounts/1/clip/55555.mp4",
        "thumbnail": None,
        "created_at": "2024-06-01T08:30:00+00:00",
        "duration": 0,
        "network_id": 3,
        "source": "pir",
        "deleted": False,
    }
    content = b"fake video data"

    async def _iter_chunks(chunk_size):
        yield content

    mock_resp = AsyncMock()
    mock_resp.status = 200
    mock_resp.content.iter_chunked = _iter_chunks
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session

    mock_blink = MagicMock()
    mock_blink.auth.header = {}
    mock_blink.urls.base_url = "https://rest-prod.immedia-semi.com"
    dl._blink = mock_blink

    dl._storage = MagicMock()
    dl._storage.is_over_quota.return_value = False
    dl._storage.resolve_path.return_value = tmp_path / "clip.mp4"
    dl._tracker = MagicMock()
    dl._db = None

    mock_proc = AsyncMock()
    mock_proc.communicate = AsyncMock(return_value=(b"23.4\n", b""))
    sem = asyncio.Semaphore(1)
    with patch(
        "blink_downloader.downloader.asyncio.create_subprocess_exec",
        AsyncMock(return_value=mock_proc),
    ):
        result = await dl._download_clip(clip, sem)

    assert result is not None
    assert result["duration"] == 23


async def _download_sample_clip(dl, tmp_path, *, download_thumbnails):
    """Run _download_clip for a basic clip and return (result, dest_path)."""
    clip = {
        "id": 1234,
        "device_name": "Front Door",
        "media": "/api/v1/accounts/1/clip/1234.mp4",
        "thumbnail": None,
        "created_at": "2024-06-01T08:30:00+00:00",
        "duration": 10,
        "network_id": 10,
        "source": "camera",
        "deleted": False,
    }
    content = b"fake video data"

    async def _iter_chunks(chunk_size):
        yield content

    mock_resp = AsyncMock()
    mock_resp.status = 200
    mock_resp.content.iter_chunked = _iter_chunks
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session

    mock_blink = MagicMock()
    mock_blink.auth.header = {}
    mock_blink.urls.base_url = "https://rest-prod.immedia-semi.com"
    dl._blink = mock_blink

    dest = tmp_path / "clip.mp4"
    dl._config.download_thumbnails = download_thumbnails
    dl._storage = MagicMock()
    dl._storage.is_over_quota.return_value = False
    dl._storage.resolve_path.return_value = dest
    dl._tracker = MagicMock()
    dl._db = None

    sem = asyncio.Semaphore(1)
    result = await dl._download_clip(clip, sem)
    return result, dest


async def test_download_clip_generates_thumbnail_when_enabled(dl, tmp_path):
    with patch.object(
        dl, "_generate_thumbnail", AsyncMock(return_value=True)
    ) as mock_gen:
        result, dest = await _download_sample_clip(
            dl, tmp_path, download_thumbnails=True
        )

    assert result is not None
    mock_gen.assert_awaited_once_with(dest, dest.with_suffix(".jpg"))


async def test_download_clip_skips_thumbnail_when_disabled(dl, tmp_path):
    with patch.object(
        dl, "_generate_thumbnail", AsyncMock(return_value=True)
    ) as mock_gen:
        result, _ = await _download_sample_clip(dl, tmp_path, download_thumbnails=False)

    assert result is not None
    mock_gen.assert_not_called()


async def test_download_clip_no_media_url_returns_none(dl):
    """A clip with no media URL is skipped rather than attempting a download."""
    clip = {"id": 1, "device_name": "Front Door", "media": "", "deleted": False}
    sem = asyncio.Semaphore(1)
    assert await dl._download_clip(clip, sem) is None


async def test_download_clip_over_quota_raises_quota_reached(dl, tmp_path):
    """A clip is skipped once storage is over quota, without attempting a
    network download, and says so distinctly from a failed download so the
    caller holds it for later without counting it as a failure."""
    clip = {
        "id": 2,
        "device_name": "Front Door",
        "media": "/api/v1/accounts/1/clip/2.mp4",
        "created_at": "2024-06-01T08:30:00+00:00",
        "deleted": False,
    }
    dl._storage.is_over_quota = MagicMock(return_value=True)  # type: ignore[method-assign]
    sem = asyncio.Semaphore(1)
    with pytest.raises(_QuotaReachedError):
        await dl._download_clip(clip, sem)


async def test_download_clip_invalid_created_at_falls_back_to_now(dl, tmp_path):
    """An unparseable created_at must not raise — the clip still downloads,
    filed under the current time instead of a parsed timestamp."""
    clip = {
        "id": 3,
        "device_name": "Front Door",
        "media": "/api/v1/accounts/1/clip/3.mp4",
        "created_at": "not-a-timestamp",
        "duration": 5,
        "network_id": 1,
        "source": "pir",
        "deleted": False,
    }
    content = b"fake video data"

    async def _iter_chunks(chunk_size):
        yield content

    mock_resp = AsyncMock()
    mock_resp.status = 200
    mock_resp.content.iter_chunked = _iter_chunks
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session

    mock_blink = MagicMock()
    mock_blink.auth.header = {}
    mock_blink.urls.base_url = "https://rest-prod.immedia-semi.com"
    dl._blink = mock_blink
    dl._db = None

    sem = asyncio.Semaphore(1)
    result = await dl._download_clip(clip, sem)

    assert result is not None
    assert result["timestamp"]  # a real ISO timestamp was generated


async def test_download_clip_uses_local_day_for_path_not_utc(dl, tmp_path):
    """The on-disk date folder/filename must reflect the *local* calendar
    day, not raw UTC — Blink's created_at is always UTC (see
    _in_time_window's identical conversion), so a clip a few hours before
    UTC midnight is already the *next* UTC day while still being the
    previous day locally. Matches gdrive_queue.py's _local_date_str, so a
    clip's local file path and its Google Drive backup folder agree on
    which day it belongs to instead of landing a day apart."""
    clip = {
        "id": 42,
        "device_name": "Front Door",
        "media": "/api/v1/accounts/1/clip/42.mp4",
        "created_at": "2024-06-15T02:30:00+00:00",  # 2:30am UTC
        "duration": 5,
        "network_id": 1,
        "source": "pir",
        "deleted": False,
    }
    content = b"fake video data"

    async def _iter_chunks(chunk_size):
        yield content

    mock_resp = AsyncMock()
    mock_resp.status = 200
    mock_resp.content.iter_chunked = _iter_chunks
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session

    mock_blink = MagicMock()
    mock_blink.auth.header = {}
    mock_blink.urls.base_url = "https://rest-prod.immedia-semi.com"
    dl._blink = mock_blink
    dl._db = None

    sem = asyncio.Semaphore(1)
    with _local_timezone("America/New_York"):  # UTC-4 in June (EDT)
        result = await dl._download_clip(clip, sem)

    assert result is not None
    # 2024-06-15T02:30 UTC is still 2024-06-14 22:30 in America/New_York —
    # the file must be filed under the *previous* day, not the UTC day.
    assert "2024-06-14" in result["path"]
    assert "2024-06-15" not in result["path"]
    # The stored/returned timestamp itself stays the original UTC instant,
    # unconverted — only the filesystem path changes.
    assert result["timestamp"].startswith("2024-06-15T02:30:00")


async def test_download_clip_already_on_disk_marks_downloaded(dl, tmp_path):
    """A clip file already present on disk (e.g. tracker was reset) is not
    re-downloaded — it's marked downloaded from the existing file's size and
    flagged 'skipped'."""
    clip = {
        "id": 4,
        "device_name": "Front Door",
        "media": "/api/v1/accounts/1/clip/4.mp4",
        "created_at": "2024-06-01T08:30:00+00:00",
        "deleted": False,
    }
    dest = dl._storage.resolve_path(
        "Front Door", datetime(2024, 6, 1, 8, 30, tzinfo=UTC), "4"
    )
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"already here")

    sem = asyncio.Semaphore(1)
    result = await dl._download_clip(clip, sem)

    assert result is not None
    assert result["skipped"] is True
    assert result["size_bytes"] == len(b"already here")
    assert dl._tracker.is_downloaded("4")


async def test_download_clip_stream_failure_returns_none(dl, tmp_path):
    """A failed/aborted stream (all retries exhausted) makes _download_clip
    return None rather than a partial result."""
    clip = {
        "id": 5,
        "device_name": "Front Door",
        "media": "/api/v1/accounts/1/clip/5.mp4",
        "created_at": "2024-06-01T08:30:00+00:00",
        "deleted": False,
    }
    with patch.object(dl, "_stream_to_file", AsyncMock(return_value=None)):
        sem = asyncio.Semaphore(1)
        result = await dl._download_clip(clip, sem)

    assert result is None


async def test_download_clip_writes_to_db_when_configured(dl, tmp_path):
    """When a ClipDatabase is attached, a successfully downloaded clip is
    persisted to it."""
    clip = {
        "id": 6,
        "device_name": "Front Door",
        "media": "/api/v1/accounts/1/clip/6.mp4",
        "created_at": "2024-06-01T08:30:00+00:00",
        "duration": 5,
        "network_id": 1,
        "source": "pir",
        "deleted": False,
    }
    content = b"fake video data"

    async def _iter_chunks(chunk_size):
        yield content

    mock_resp = AsyncMock()
    mock_resp.status = 200
    mock_resp.content.iter_chunked = _iter_chunks
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_resp)
    mock_session.closed = False
    dl._session = mock_session

    mock_blink = MagicMock()
    mock_blink.auth.header = {}
    mock_blink.urls.base_url = "https://rest-prod.immedia-semi.com"
    dl._blink = mock_blink
    dl._db = AsyncMock()

    sem = asyncio.Semaphore(1)
    result = await dl._download_clip(clip, sem)

    assert result is not None
    dl._db.add_clip.assert_awaited_once_with(result)


# ---------------------------------------------------------------------------
# 2FA waiting
# ---------------------------------------------------------------------------


async def test_handle_2fa_reads_code_from_file(dl, tmp_path):
    two_fa_path = tmp_path / "2fa.txt"
    two_fa_path.write_text("123456")
    dl._blink = AsyncMock()
    dl._blink.send_2fa_code = AsyncMock()
    dl._config.two_fa_timeout = 30.0

    with patch("blink_downloader.downloader.TWO_FA_FILE", two_fa_path):
        await dl._handle_2fa()

    dl._blink.send_2fa_code.assert_awaited_once_with("123456")
    assert not two_fa_path.exists()


async def test_handle_2fa_times_out(dl, tmp_path):
    missing_file = tmp_path / "no_2fa.txt"
    dl._blink = AsyncMock()
    dl._config.two_fa_timeout = 0.1  # extremely short timeout

    with (
        patch("blink_downloader.downloader.TWO_FA_FILE", missing_file),
        pytest.raises(TwoFARequired),
    ):
        await dl._handle_2fa()


async def test_handle_2fa_web_ui_code(dl, tmp_path):
    """Code submitted via submit_two_fa_code() is picked up by _handle_2fa."""
    missing_file = tmp_path / "no_2fa.txt"
    dl._blink = AsyncMock()
    dl._blink.send_2fa_code = AsyncMock()
    dl._config.two_fa_timeout = 30.0

    async def _submit_concurrently():
        # Spin until the event is created inside _handle_2fa, then submit.
        while dl._two_fa_event is None:
            await asyncio.sleep(0)
        dl.submit_two_fa_code("654321")

    with patch("blink_downloader.downloader.TWO_FA_FILE", missing_file):
        await asyncio.gather(dl._handle_2fa(), _submit_concurrently())

    dl._blink.send_2fa_code.assert_awaited_once_with("654321")


def test_submit_two_fa_code_sets_event_and_code(dl):
    """submit_two_fa_code stores the code and fires the event."""
    dl._two_fa_event = asyncio.Event()
    dl.submit_two_fa_code("  999888  ")  # whitespace should be stripped
    assert dl._two_fa_code == "999888"
    assert dl._two_fa_event.is_set()


def test_submit_two_fa_code_without_event_does_not_raise(dl):
    """submit_two_fa_code is safe to call before _handle_2fa initialises the event."""
    assert dl._two_fa_event is None
    dl.submit_two_fa_code("111222")  # must not raise
    assert dl._two_fa_code == "111222"


async def test_handle_2fa_sets_auth_state(dl, tmp_path):
    """_handle_2fa sets auth_state to 'needs_2fa' and resets it on success."""
    two_fa_path = tmp_path / "code.txt"
    two_fa_path.write_text("000000")
    dl._blink = AsyncMock()
    dl._blink.send_2fa_code = AsyncMock()
    dl._config.two_fa_timeout = 30.0

    with patch("blink_downloader.downloader.TWO_FA_FILE", two_fa_path):
        await dl._handle_2fa()

    # After a successful _handle_2fa the state is still 'needs_2fa'
    # (connect() is responsible for setting it to 'connected').
    assert dl.auth_state == "needs_2fa"


async def test_handle_2fa_leaves_the_prompt_on_screen_on_timeout(dl, tmp_path):
    missing_file = tmp_path / "no.txt"
    dl._blink = AsyncMock()
    dl._config.two_fa_timeout = 0.05

    with (
        patch("blink_downloader.downloader.TWO_FA_FILE", missing_file),
        pytest.raises(TwoFARequired),
    ):
        await dl._handle_2fa()

    # The add-on signs in again at once, for a new code.
    assert dl.auth_state == "needs_2fa"
    assert dl._new_code_wanted is True


# ---------------------------------------------------------------------------
# 2FA wrong-code handling (v2.6.6)
# ---------------------------------------------------------------------------


def test_submit_two_fa_code_returns_incrementing_seq(dl):
    """submit_two_fa_code returns a sequence number for result correlation."""
    dl._two_fa_event = asyncio.Event()
    assert dl.submit_two_fa_code("111111") == 1
    assert dl.submit_two_fa_code("222222") == 2


async def test_submit_2fa_code_returns_false_on_two_fa_required(dl):
    dl._blink = AsyncMock()
    dl._blink.send_2fa_code = AsyncMock(side_effect=BlinkTwoFARequiredError("nope"))
    assert await dl._submit_2fa_code("123456") is False


async def test_submit_2fa_code_returns_false_on_generic_exception(dl):
    dl._blink = AsyncMock()
    dl._blink.send_2fa_code = AsyncMock(side_effect=RuntimeError("boom"))
    assert await dl._submit_2fa_code("123456") is False


async def test_submit_2fa_code_returns_true_on_success(dl):
    dl._blink = AsyncMock()
    dl._blink.send_2fa_code = AsyncMock(return_value=True)
    assert await dl._submit_2fa_code("123456") is True


async def test_submit_2fa_code_returns_false_when_send_2fa_code_returns_false(dl):
    """blinkpy >= 0.25 returns False (no exception) for a wrong/expired code."""
    dl._blink = AsyncMock()
    dl._blink.send_2fa_code = AsyncMock(return_value=False)
    assert await dl._submit_2fa_code("123456") is False


async def test_handle_2fa_wrong_code_does_not_raise_and_keeps_waiting(dl, tmp_path):
    """A wrong code must not propagate BlinkTwoFARequiredError out of _handle_2fa.

    Regression test: previously the resulting BlinkTwoFARequiredError escaped
    _handle_2fa entirely, leaving auth_state stuck at "needs_2fa" with no
    way for the web UI to recover.
    """
    missing_file = tmp_path / "no_2fa.txt"
    dl._blink = AsyncMock()
    dl._blink.send_2fa_code = AsyncMock(side_effect=BlinkTwoFARequiredError("nope"))
    dl._config.two_fa_timeout = 0.15

    async def _submit_concurrently():
        while dl._two_fa_event is None:
            await asyncio.sleep(0)
        dl.submit_two_fa_code("000000")

    # SonarQube's S5778 wants only one call in this block that could raise
    # -- not achievable here without breaking the test: the two coroutines
    # below must run concurrently (one waits on the other's submission
    # event), so gathering them together is the point, not an accident.
    with (  # NOSONAR
        patch("blink_downloader.downloader.TWO_FA_FILE", missing_file),
        pytest.raises(TwoFARequired),
    ):
        await asyncio.gather(dl._handle_2fa(), _submit_concurrently())

    # The wrong-code attempt was recorded …
    assert dl.two_fa_result_ok is False
    assert dl.two_fa_result_seq == 1
    # … but the loop kept running until the (short) timeout expired.
    assert dl.auth_state == "needs_2fa"


async def test_handle_2fa_wrong_code_returns_false_does_not_raise(dl, tmp_path):
    """blinkpy >= 0.25 returns False (no exception) for a wrong 2FA code.

    _handle_2fa must record the rejection and keep waiting for a retry,
    exactly like the BlinkTwoFARequiredError case above.
    """
    missing_file = tmp_path / "no_2fa.txt"
    dl._blink = AsyncMock()
    dl._blink.send_2fa_code = AsyncMock(return_value=False)
    dl._config.two_fa_timeout = 0.15

    async def _submit_concurrently():
        while dl._two_fa_event is None:
            await asyncio.sleep(0)
        dl.submit_two_fa_code("000000")

    # Same SonarQube S5778 caveat as the test above -- the concurrent
    # gather is the point, not something to narrow down to one call.
    with (  # NOSONAR
        patch("blink_downloader.downloader.TWO_FA_FILE", missing_file),
        pytest.raises(TwoFARequired),
    ):
        await asyncio.gather(dl._handle_2fa(), _submit_concurrently())

    assert dl.two_fa_result_ok is False
    assert dl.two_fa_result_seq == 1
    assert dl.auth_state == "needs_2fa"


async def test_handle_2fa_wrong_code_then_correct_code_succeeds(dl, tmp_path):
    """A wrong code followed by a correct code completes successfully."""
    missing_file = tmp_path / "no_2fa.txt"
    dl._blink = AsyncMock()
    dl._blink.send_2fa_code = AsyncMock(
        side_effect=[BlinkTwoFARequiredError("nope"), True]
    )
    dl._config.two_fa_timeout = 30.0

    async def _submit_concurrently():
        while dl._two_fa_event is None:
            await asyncio.sleep(0)
        dl.submit_two_fa_code("111111")  # wrong code, seq=1

        while dl.two_fa_result_ok is not False:
            await asyncio.sleep(0)
        dl.submit_two_fa_code("222222")  # correct code, seq=2

    with patch("blink_downloader.downloader.TWO_FA_FILE", missing_file):
        await asyncio.gather(dl._handle_2fa(), _submit_concurrently())

    assert dl._blink.send_2fa_code.await_count == 2
    assert dl.two_fa_result_ok is True
    assert dl.two_fa_result_seq == 2
    # _handle_2fa itself doesn't flip auth_state to "connected" — connect() does.
    assert dl.auth_state == "needs_2fa"
    assert "Incorrect" not in dl.auth_message


async def test_connect_sets_auth_state_connected(dl, tmp_path):
    """connect() sets auth_state to 'connected' on success."""
    missing_auth = tmp_path / "no_auth.json"

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock()
    mock_blink.account_id = 7
    mock_blink.auth = MagicMock()
    mock_blink.auth.login_attributes = {}

    with (
        patch("blink_downloader.downloader.AUTH_FILE", missing_auth),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth"),
    ):
        await dl.connect()

    assert dl.auth_state == "connected"


async def test_connect_start_raises_two_fa_required_calls_handle_2fa(dl, tmp_path):
    """If blink.start() itself raises BlinkTwoFARequiredError (not just
    send_2fa_code), connect() must run the 2FA flow and still finish
    connecting rather than propagating the exception."""
    missing_auth = tmp_path / "no_auth.json"

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock(side_effect=BlinkTwoFARequiredError("2FA required"))
    mock_blink.account_id = 99
    mock_blink.auth = MagicMock()
    mock_blink.auth.login_attributes = {}

    dl._handle_2fa = AsyncMock()  # type: ignore[method-assign]

    with (
        patch("blink_downloader.downloader.AUTH_FILE", missing_auth),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth"),
    ):
        await dl.connect()

    dl._handle_2fa.assert_awaited_once()
    assert dl.auth_state == "connected"


async def test_connect_unexpected_exception_keeps_the_cache(dl, tmp_path):
    """An unexpected exception from blink.start() says nothing about the saved
    session, so it must set auth_state to 'error', keep the cached auth file
    and re-raise rather than being silently swallowed."""
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(json.dumps({"token": "cached_token", "host": "rest-us"}))

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock(side_effect=RuntimeError("boom"))

    with (
        patch("blink_downloader.downloader.AUTH_FILE", auth_file),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth"),
        pytest.raises(RuntimeError),
    ):
        await dl.connect()

    assert dl.auth_state == "error"
    assert auth_file.exists()


# ---------------------------------------------------------------------------
# connect() — happy path (cached credentials)
# ---------------------------------------------------------------------------


async def test_connect_uses_cached_credentials(dl, tmp_path):
    """connect() merges cached auth data into the login_data dict."""
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(json.dumps({"token": "cached_token", "host": "rest-us"}))

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock()
    mock_blink.account_id = 42
    mock_blink.auth = MagicMock()
    mock_blink.auth.login_attributes = {"token": "cached_token"}

    with (
        patch("blink_downloader.downloader.AUTH_FILE", auth_file),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth") as MockAuth,
    ):
        await dl.connect()

    # Auth was called with merged login_data including the cached token
    call_kwargs = MockAuth.call_args[1]
    assert call_kwargs["login_data"]["token"] == "cached_token"


async def test_connect_proceeds_without_cached_file(dl, tmp_path):
    """connect() works fine when no auth cache file exists."""
    missing_auth = tmp_path / "no_auth.json"

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock()
    mock_blink.account_id = 1
    mock_blink.auth = MagicMock()
    mock_blink.auth.login_attributes = {}

    with (
        patch("blink_downloader.downloader.AUTH_FILE", missing_auth),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth") as MockAuth,
    ):
        await dl.connect()

    call_kwargs = MockAuth.call_args[1]
    assert call_kwargs["login_data"]["username"] == "test@example.com"


async def test_connect_falls_back_when_auth_file_is_wrong_shape(dl, tmp_path):
    """A valid-JSON-but-wrong-shape auth cache (e.g. a bare list) must not
    raise out of connect() — it should be treated like any other corrupt file
    and fall back to a fresh login."""
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(json.dumps([1, 2, 3]))

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock()
    mock_blink.account_id = 1
    mock_blink.auth = MagicMock()
    mock_blink.auth.login_attributes = {}

    with (
        patch("blink_downloader.downloader.AUTH_FILE", auth_file),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth") as MockAuth,
    ):
        await dl.connect()

    call_kwargs = MockAuth.call_args[1]
    assert call_kwargs["login_data"]["username"] == "test@example.com"


async def test_connect_cached_credentials_do_not_override_config(dl, tmp_path):
    """Cached username/password must not override the current config.

    blinkpy's persisted login_attributes include the username/password that
    were active when the token was cached. If the user updates their Blink
    credentials in the add-on configuration (e.g. after a forced password
    reset that also invalidated the cached refresh token), the *new*
    credentials must be used — not the stale ones from the cache file.
    """
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(
        json.dumps(
            {
                "token": "cached_token",
                "host": "rest-us",
                "username": "stale@example.com",
                "password": "old-password",
            }
        )
    )

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock()
    mock_blink.account_id = 42
    mock_blink.auth = MagicMock()
    mock_blink.auth.login_attributes = {"token": "cached_token"}

    with (
        patch("blink_downloader.downloader.AUTH_FILE", auth_file),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth") as MockAuth,
    ):
        await dl.connect()

    call_kwargs = MockAuth.call_args[1]
    assert call_kwargs["login_data"]["username"] == "test@example.com"
    assert call_kwargs["login_data"]["password"] == "hunter2"
    # Token data from the cache is still merged in.
    assert call_kwargs["login_data"]["token"] == "cached_token"


async def test_connect_retries_with_fresh_credentials_when_cached_tokens_invalid(
    dl, tmp_path
):
    """A refused cached session triggers one retry with fresh credentials --
    and since _get_session() already ran once before this point without ever
    needing a real session close, self._session is still None here, so there's
    nothing to close before the retry."""
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(json.dumps({"token": "stale_token", "host": "rest-us"}))

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock(side_effect=[UnauthorizedError, True])
    mock_blink.account_id = 99

    assert dl._session is None
    with (
        patch("blink_downloader.downloader.AUTH_FILE", auth_file),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth"),
        patch.object(dl, "_get_session", return_value=MagicMock(closed=False)),
    ):
        await dl.connect()

    assert mock_blink.start.await_count == 2
    assert dl._session is None


# ---------------------------------------------------------------------------
# connect() — failed login on a fresh (non-cached) login
# ---------------------------------------------------------------------------


async def test_connect_unauthorized_without_cache_raises_authentication_error(
    dl, tmp_path
):
    """A 401 on a fresh login raises AuthenticationError with a useful message.

    blinkpy's UnauthorizedError carries no message of its own (str(e) == ""),
    which previously produced log lines like "Authentication failed with
    provided credentials: " with nothing useful after the colon.
    """
    missing_auth = tmp_path / "no_auth.json"

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock(side_effect=UnauthorizedError)

    with (
        patch("blink_downloader.downloader.AUTH_FILE", missing_auth),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth"),
        pytest.raises(AuthenticationError) as excinfo,
    ):
        await dl.connect()

    assert str(excinfo.value)  # non-empty, actionable message
    assert dl.auth_state == "error"


async def test_connect_refused_cache_retries_fresh(dl, tmp_path):
    """A refused cached token triggers one retry with fresh credentials, which
    then succeeds."""
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(json.dumps({"token": "stale_token", "host": "rest-us"}))

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock(side_effect=[UnauthorizedError, True])
    mock_blink.account_id = 42
    mock_blink.auth = MagicMock()
    mock_blink.auth.login_attributes = {"token": "fresh_token"}

    with (
        patch("blink_downloader.downloader.AUTH_FILE", auth_file),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth"),
        patch("blink_downloader.downloader.asyncio.sleep", AsyncMock()),
    ):
        await dl.connect()

    assert mock_blink.start.await_count == 2
    assert dl.auth_state == "connected"


# ---------------------------------------------------------------------------
# connect() — stable hardware_id across retries/restarts
# ---------------------------------------------------------------------------


async def test_connect_generates_and_persists_hardware_id(dl, tmp_path):
    """A fresh install gets a hardware_id, persisted for future attempts.

    blinkpy generates a random hardware_id for every Auth() instance that
    isn't given one. Without persistence, every retry after a failed login
    would present Blink with a brand new "device" using the same
    credentials -- a pattern that can trigger Blink's fraud detection.
    """
    missing_auth = tmp_path / "no_auth.json"
    hw_file = tmp_path / "hardware_id.txt"

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock()
    mock_blink.account_id = 1
    mock_blink.auth = MagicMock()
    mock_blink.auth.login_attributes = {}

    with (
        patch("blink_downloader.downloader.AUTH_FILE", missing_auth),
        patch("blink_downloader.downloader.HARDWARE_ID_FILE", hw_file),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth") as MockAuth,
    ):
        await dl.connect()

    call_kwargs = MockAuth.call_args[1]
    hardware_id = call_kwargs["login_data"]["hardware_id"]
    assert hardware_id
    assert hw_file.read_text(encoding="utf-8").strip() == hardware_id


async def test_connect_reuses_persisted_hardware_id(dl, tmp_path):
    """A retry after a failed login reuses the same persisted hardware_id."""
    missing_auth = tmp_path / "no_auth.json"
    hw_file = tmp_path / "hardware_id.txt"
    hw_file.write_text("EXISTING-HARDWARE-ID", encoding="utf-8")

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock()
    mock_blink.account_id = 1
    mock_blink.auth = MagicMock()
    mock_blink.auth.login_attributes = {}

    with (
        patch("blink_downloader.downloader.AUTH_FILE", missing_auth),
        patch("blink_downloader.downloader.HARDWARE_ID_FILE", hw_file),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth") as MockAuth,
    ):
        await dl.connect()

    call_kwargs = MockAuth.call_args[1]
    assert call_kwargs["login_data"]["hardware_id"] == "EXISTING-HARDWARE-ID"
    assert hw_file.read_text(encoding="utf-8").strip() == "EXISTING-HARDWARE-ID"


async def test_connect_adopts_hardware_id_from_auth_cache(dl, tmp_path):
    """A hardware_id cached from a prior successful login is reused and
    backfilled into HARDWARE_ID_FILE so it survives AUTH_FILE being deleted."""
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(
        json.dumps({"token": "cached_token", "hardware_id": "CACHED-ID"})
    )
    hw_file = tmp_path / "hardware_id.txt"  # does not exist yet

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock()
    mock_blink.account_id = 42
    mock_blink.auth = MagicMock()
    mock_blink.auth.login_attributes = {"token": "cached_token"}

    with (
        patch("blink_downloader.downloader.AUTH_FILE", auth_file),
        patch("blink_downloader.downloader.HARDWARE_ID_FILE", hw_file),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth") as MockAuth,
    ):
        await dl.connect()

    call_kwargs = MockAuth.call_args[1]
    assert call_kwargs["login_data"]["hardware_id"] == "CACHED-ID"
    assert hw_file.read_text(encoding="utf-8").strip() == "CACHED-ID"


# ---------------------------------------------------------------------------
# connect() — passwords containing symbols
# ---------------------------------------------------------------------------


async def test_connect_passes_through_password_with_symbols(dl, tmp_path):
    """A password containing special characters reaches login_data unchanged."""
    missing_auth = tmp_path / "no_auth.json"
    dl._config.password = "p@ss!w0rd#123$%^&*()"

    mock_blink = AsyncMock()
    mock_blink.start = AsyncMock()
    mock_blink.account_id = 1
    mock_blink.auth = MagicMock()
    mock_blink.auth.login_attributes = {}

    with (
        patch("blink_downloader.downloader.AUTH_FILE", missing_auth),
        patch("blink_downloader.downloader.HARDWARE_ID_FILE", tmp_path / "hw.txt"),
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth") as MockAuth,
    ):
        await dl.connect()

    call_kwargs = MockAuth.call_args[1]
    assert call_kwargs["login_data"]["password"] == "p@ss!w0rd#123$%^&*()"


def test_hardware_id_is_still_used_when_it_cannot_be_persisted(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An unwritable HARDWARE_ID_FILE costs persistence, not the login: the
    chosen id is still returned, and the failure is logged."""
    with (
        patch(
            "blink_downloader.downloader.HARDWARE_ID_FILE",
            tmp_path / "missing" / "hardware_id.txt",
        ),
        caplog.at_level("WARNING"),
    ):
        assert BlinkDownloader._get_or_create_hardware_id("CACHED-ID") == "CACHED-ID"
    assert "Could not persist Blink hardware ID" in caplog.text


# ---------------------------------------------------------------------------
# disconnect()
# ---------------------------------------------------------------------------


async def test_disconnect_does_not_revoke_token_server_side(dl):
    """disconnect() must not call Blink's logout endpoint.

    Doing so on every add-on restart would invalidate the persisted auth
    token this add-on relies on for a quiet reconnect (see connect()), and
    a resulting full username/password re-login can knock other clients on
    the same Blink account — e.g. Home Assistant's own Blink integration —
    into a temporarily unauthenticated state.
    """
    dl._blink = MagicMock()
    dl._session = AsyncMock()
    dl._session.closed = False

    with patch("blinkpy.api.request_logout") as mock_logout:
        await dl.disconnect()

    mock_logout.assert_not_called()
    dl._session.close.assert_awaited_once()


async def test_disconnect_closes_session_without_blink_instance(dl):
    """disconnect() tolerates never having connected (no self._blink)."""
    dl._blink = None
    dl._session = AsyncMock()
    dl._session.closed = False

    await dl.disconnect()

    dl._session.close.assert_awaited_once()


async def test_disconnect_skips_closed_session(dl):
    """disconnect() does not try to close an already-closed session."""
    dl._blink = MagicMock()
    dl._session = AsyncMock()
    dl._session.closed = True

    await dl.disconnect()

    dl._session.close.assert_not_awaited()


# ---------------------------------------------------------------------------
# _fetch_clip_list — pagination
# ---------------------------------------------------------------------------


async def test_fetch_clip_list_paginates(dl, sample_clip):
    """_fetch_clip_list asks for the next page while a page names one.

    blinkpy returns the parsed JSON dict directly, not an aiohttp response.
    """
    first = [_fresh({**sample_clip, "id": i}) for i in range(25)]

    dl._blink = MagicMock()
    dl._blink.account_id = 1

    with patch(
        "blink_downloader.clip_list.blink_api.request_clips",
        side_effect=[
            {"media": first, "pagination_key": "k1"},
            {"media": [], "pagination_key": None},
        ],
    ) as mock_request:
        result, complete = await dl._fetch_clip_list(
            datetime.now(UTC) - timedelta(hours=1)
        )

    assert len(result) == 25
    assert mock_request.await_count == 2
    assert mock_request.await_args_list[1].kwargs["pagination_key"] == "k1"
    assert complete


async def test_fetch_clip_list_stops_when_a_page_names_no_next_page(dl, sample_clip):
    """A page with no pagination_key is the last one — the list must not
    request another page unnecessarily."""
    page = [_fresh({**sample_clip, "id": i}) for i in range(10)]

    dl._blink = MagicMock()
    dl._blink.account_id = 1

    with patch(
        "blink_downloader.clip_list.blink_api.request_clips",
        side_effect=[{"media": page, "pagination_key": None}],
    ) as mock_request:
        result, complete = await dl._fetch_clip_list(
            datetime.now(UTC) - timedelta(hours=1)
        )

    assert len(result) == 10
    assert mock_request.await_count == 1
    assert complete


async def test_fetch_clip_list_stops_at_max_pages_safety_cap(dl, sample_clip, caplog):
    """Regression test: a pathological API response that never ends the list
    must not loop forever — paging stops at a defensive page cap
    (clip_list.MAX_PAGES) and logs a warning rather than growing memory and
    making requests indefinitely."""
    page = [_fresh({**sample_clip, "id": i}) for i in range(25)]

    dl._blink = MagicMock()
    dl._blink.account_id = 1
    calls = 0

    async def _never_ending(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return {"media": page, "pagination_key": f"k{calls}"}

    with (
        patch(
            "blink_downloader.clip_list.blink_api.request_clips",
            side_effect=_never_ending,
        ),
        caplog.at_level("WARNING"),
    ):
        result, complete = await dl._fetch_clip_list(
            datetime.now(UTC) - timedelta(hours=1)
        )

    assert calls == clip_list.MAX_PAGES
    # The same page every time: each clip is kept once.
    assert len(result) == 25
    assert "safety cap" in caplog.text
    # Holding the cursor would only fetch the same capped list forever.
    assert complete


async def test_fetch_clip_list_handles_unexpected_response_type(dl):
    """request_clips returning something other than a dict (e.g. blinkpy
    changing its return type in a future version) must stop pagination
    cleanly instead of crashing on `.get()`."""
    dl._blink = MagicMock()
    dl._blink.account_id = 1

    with patch(
        "blink_downloader.clip_list.blink_api.request_clips",
        return_value=None,
    ):
        result, complete = await dl._fetch_clip_list(datetime.now(UTC))

    assert result == []
    assert not complete


async def test_fetch_clip_list_handles_api_error(dl):
    """Returns an empty list when blinkpy raises an exception for a failed request.

    In blinkpy >= 0.22, non-200 responses raise exceptions (UnauthorizedError,
    ClientConnectionError, BlinkBadResponse) rather than returning an error
    response object with a .status attribute.
    """
    dl._blink = MagicMock()
    with patch(
        "blink_downloader.clip_list.blink_api.request_clips",
        side_effect=Exception("HTTP 500"),
    ):
        result, complete = await dl._fetch_clip_list(datetime.now(UTC))

    assert result == []
    assert not complete


# ---------------------------------------------------------------------------
# _fetch_clip_list — AUTH_FATAL_EXCEPTIONS propagation (v5.0.5)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exc",
    [
        TokenRefreshFailed("refresh failed"),
        LoginError("login failed"),
        UnauthorizedError("unauthorized"),
    ],
    ids=["TokenRefreshFailed", "LoginError", "UnauthorizedError"],
)
async def test_fetch_clip_list_reraises_auth_fatal_exceptions(dl, caplog, exc):
    """Unlike a generic/transient failure, an AUTH_FATAL_EXCEPTIONS error means
    the whole session is broken -- every call this cycle and every future
    cycle would fail the same way. It must propagate (not be swallowed) so
    app.py's poll loop can reconnect, instead of silently retrying the same
    broken token refresh forever (see CHANGELOG 5.0.5)."""
    dl._blink = MagicMock()
    # SonarQube's S5778 flags this block, but its body already awaits
    # exactly one call (_fetch_clip_list below) -- the other two context
    # managers (patch, caplog.at_level) don't invoke anything themselves,
    # they only configure the mock/log capture pytest.raises' one real
    # call runs against.
    with (  # NOSONAR
        patch(
            "blink_downloader.clip_list.blink_api.request_clips",
            side_effect=exc,
        ),
        caplog.at_level("WARNING"),
        pytest.raises(type(exc)),
    ):
        await dl._fetch_clip_list(datetime.now(UTC))


async def test_fetch_clip_list_still_swallows_non_auth_fatal_exceptions(dl):
    """Regression guard: only AUTH_FATAL_EXCEPTIONS should propagate --
    everything else (network blips, bad responses, etc.) must keep being
    swallowed so a single bad page doesn't kill the whole poll cycle."""
    dl._blink = MagicMock()
    with patch(
        "blink_downloader.clip_list.blink_api.request_clips",
        side_effect=ConnectionResetError("connection reset"),
    ):
        result, complete = await dl._fetch_clip_list(datetime.now(UTC))

    assert result == []
    assert not complete


# ---------------------------------------------------------------------------
# _persist_auth
# ---------------------------------------------------------------------------


def test_persist_auth_writes_file(dl, tmp_path):
    auth_path = tmp_path / "auth.json"
    mock_blink = MagicMock()
    mock_blink.auth.login_attributes = {"token": "tok123", "host": "prod"}
    dl._blink = mock_blink

    with patch("blink_downloader.downloader.AUTH_FILE", auth_path):
        dl._persist_auth()

    data = json.loads(auth_path.read_text())
    assert data["token"] == "tok123"


def test_persist_auth_does_not_leave_tmp_file_behind(dl, tmp_path):
    auth_path = tmp_path / "auth.json"
    mock_blink = MagicMock()
    mock_blink.auth.login_attributes = {"token": "tok123", "host": "prod"}
    dl._blink = mock_blink

    with patch("blink_downloader.downloader.AUTH_FILE", auth_path):
        dl._persist_auth()

    assert auth_path.exists()
    assert not (tmp_path / "auth.json.tmp").exists()


def test_persist_auth_no_op_when_not_connected(dl, tmp_path):
    """Before a successful connect(), self._blink is None -- _persist_auth()
    must be a safe no-op rather than assuming a blink/auth object exists."""
    auth_path = tmp_path / "auth.json"
    dl._blink = None

    with patch("blink_downloader.downloader.AUTH_FILE", auth_path):
        dl._persist_auth()  # no exception

    assert not auth_path.exists()


def test_persist_auth_handles_exception(dl):
    """_persist_auth should not raise even if writing fails."""
    dl._blink = MagicMock()
    dl._blink.auth.login_attributes = None  # will cause json.dumps to fail

    with patch(
        "blink_downloader.downloader.AUTH_FILE", Path("/nonexistent/deep/auth.json")
    ):
        dl._persist_auth()  # no exception


# ---------------------------------------------------------------------------
# _get_session
# ---------------------------------------------------------------------------


async def test_get_session_uses_unsafe_cookie_jar(dl):
    """The session used for blinkpy's OAuth flow must use an unsafe cookie jar.

    blinkpy's OAuth v2 / PKCE login chains several requests to
    api.oauth.blink.com, relying on cookies from earlier steps (authorize,
    signin page) being sent back on the signin POST. aiohttp's default
    ("safe") CookieJar can drop those cookies, making blinkpy log "Login
    failed" even with correct credentials (fronzbot/blinkpy#1229).
    """
    session = dl._get_session()
    try:
        assert session.cookie_jar._unsafe is True
    finally:
        await session.close()


# ---------------------------------------------------------------------------
# download_local_storage_clips (v2.5.5)
# ---------------------------------------------------------------------------


async def test_download_local_storage_no_blink_returns_empty(dl):
    """Returns empty list when blink is not connected yet."""
    dl._blink = None
    assert await dl.download_local_storage_clips() == []


async def test_download_local_storage_skips_no_usb(dl):
    """Sync modules without active local storage are silently skipped."""
    mock_sync = MagicMock()
    mock_sync.local_storage = False
    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    assert await dl.download_local_storage_clips() == []


async def test_download_local_storage_handles_manifest_error(dl):
    """Manifest refresh failures are caught and do not propagate."""
    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock(
        side_effect=RuntimeError("network timeout")
    )
    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    assert await dl.download_local_storage_clips() == []


@pytest.mark.parametrize(
    "exc",
    [
        TokenRefreshFailed("refresh failed"),
        LoginError("login failed"),
        UnauthorizedError("unauthorized"),
    ],
    ids=["TokenRefreshFailed", "LoginError", "UnauthorizedError"],
)
async def test_download_local_storage_reraises_auth_fatal_exceptions(dl, exc):
    """AUTH_FATAL_EXCEPTIONS from a sync module's manifest refresh must
    propagate (not be caught, unlike test_download_local_storage_handles_manifest_error
    above) so app.py's poll loop can reconnect -- see CHANGELOG 5.0.5."""
    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock(side_effect=exc)
    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}

    with pytest.raises(type(exc)):
        await dl.download_local_storage_clips()


async def test_download_local_storage_skips_already_tracked(dl):
    """Clips already in the tracker are not re-downloaded."""
    mock_item = MagicMock()
    mock_item.id = 7777
    mock_item.name = "Garage"
    mock_item.created_at = datetime(2024, 6, 1, tzinfo=UTC)
    mock_item.size = 1024

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m1"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._tracker.mark_downloaded("local_7777")

    results = await dl.download_local_storage_clips()
    assert results == []


async def test_download_local_storage_empty_manifest_skipped(dl):
    """A sync module with local storage active but an empty manifest is
    skipped cleanly, without raising."""
    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": set(), "last_manifest_id": "m1"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}

    results = await dl.download_local_storage_clips()
    assert results == []


async def test_download_local_storage_parses_string_created_at(dl, tmp_path):
    """blinkpy can report a manifest item's created_at as an ISO string
    rather than a datetime — it must be parsed rather than passed through
    raw to StorageManager.resolve_path()."""
    from pathlib import Path as _Path

    mock_item = MagicMock()
    mock_item.id = 4242
    mock_item.name = "Patio"
    mock_item.created_at = "2024-06-01T08:00:00+00:00"
    mock_item.size = 1024
    mock_item.prepare_download = AsyncMock(return_value=True)

    async def _fake_download(blink, file_name, max_retries=4):
        _Path(file_name).parent.mkdir(parents=True, exist_ok=True)
        _Path(file_name).write_bytes(b"V" * 50)
        return True

    mock_item.download_video = _fake_download

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m2"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._db = None

    results = await dl.download_local_storage_clips()

    assert len(results) == 1
    assert results[0]["timestamp"].startswith("2024-06-01T08:00:00")


async def test_download_local_storage_uses_local_day_for_path_not_utc(dl, tmp_path):
    """Same local-day requirement as test_download_clip_uses_local_day_for_
    path_not_utc, for the separate local-storage call site into
    resolve_path() — it must not regress to raw UTC independently."""
    mock_item = MagicMock()
    mock_item.id = 4244
    mock_item.name = "Patio"
    mock_item.created_at = "2024-06-15T02:30:00+00:00"  # 2:30am UTC
    mock_item.size = 1024
    mock_item.prepare_download = AsyncMock(return_value=True)

    async def _fake_download(blink, file_name, max_retries=4):
        Path(file_name).parent.mkdir(parents=True, exist_ok=True)
        Path(file_name).write_bytes(b"V" * 50)
        return True

    mock_item.download_video = _fake_download

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m4"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._db = None

    with _local_timezone("America/New_York"):  # UTC-4 in June (EDT)
        results = await dl.download_local_storage_clips()

    assert len(results) == 1
    assert "2024-06-14" in results[0]["path"]
    assert "2024-06-15" not in results[0]["path"]
    assert results[0]["timestamp"].startswith("2024-06-15T02:30:00")


async def test_download_local_storage_unparseable_created_at_falls_back_to_now(
    dl, tmp_path
):
    """An unparseable string created_at must not raise — it falls back to
    the current time instead."""
    from pathlib import Path as _Path

    mock_item = MagicMock()
    mock_item.id = 4243
    mock_item.name = "Patio"
    mock_item.created_at = "not-a-timestamp"
    mock_item.size = 1024
    mock_item.prepare_download = AsyncMock(return_value=True)

    async def _fake_download(blink, file_name, max_retries=4):
        _Path(file_name).parent.mkdir(parents=True, exist_ok=True)
        _Path(file_name).write_bytes(b"V" * 50)
        return True

    mock_item.download_video = _fake_download

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m3"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._db = None

    results = await dl.download_local_storage_clips()

    assert len(results) == 1
    assert results[0]["timestamp"]  # a real (fallback) ISO timestamp


async def test_download_local_storage_already_on_disk_marks_downloaded(dl, tmp_path):
    """A local-storage clip file already present on disk is not re-fetched —
    it's marked downloaded straight from the existing file's size."""
    mock_item = MagicMock()
    mock_item.id = 4244
    mock_item.name = "Patio"
    mock_item.created_at = datetime(2024, 6, 1, tzinfo=UTC)
    mock_item.size = 1024

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m4"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._db = None

    existing = dl._storage.resolve_path("Patio", mock_item.created_at, "local_4244")
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"already here")

    results = await dl.download_local_storage_clips()

    assert results == []  # already-on-disk clips aren't added to the result list
    assert dl._tracker.is_downloaded("local_4244")


async def test_download_local_storage_dest_not_visible_until_write_completes(
    dl, tmp_path
):
    """Regression test: a killed process mid-download must never leave a
    truncated file at dest — blinkpy's download_video() opens the path we
    give it in truncate mode, so it must be pointed at a .tmp path that's
    only atomically renamed over dest after the write fully succeeds,
    mirroring _stream_attempt()'s cloud-clip download."""
    from pathlib import Path as _Path

    mock_item = MagicMock()
    mock_item.id = 7321
    mock_item.name = "Side Yard"
    mock_item.created_at = datetime(2024, 6, 3, tzinfo=UTC)
    mock_item.size = 4096
    mock_item.prepare_download = AsyncMock(return_value=True)

    dest = dl._storage.resolve_path(
        mock_item.name, mock_item.created_at, f"local_{mock_item.id}"
    )
    tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
    dest_existed_during_write = False

    async def _fake_download(blink, file_name, max_retries=4):
        nonlocal dest_existed_during_write
        assert _Path(file_name) == tmp_dest
        _Path(file_name).parent.mkdir(parents=True, exist_ok=True)
        _Path(file_name).write_bytes(b"V" * 100)
        dest_existed_during_write = dest.exists()
        return True

    mock_item.download_video = _fake_download

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m7"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._db = None

    results = await dl.download_local_storage_clips()

    assert len(results) == 1
    assert dest_existed_during_write is False
    assert dest.read_bytes() == b"V" * 100
    assert not tmp_dest.exists()


async def test_download_local_storage_prepare_download_exception_cleans_up(
    dl, tmp_path
):
    """An exception from prepare_download()/download_video() is logged and
    skipped, cleaning up any partial file left on disk."""
    from pathlib import Path as _Path

    mock_item = MagicMock()
    mock_item.id = 4245
    mock_item.name = "Patio"
    mock_item.created_at = datetime(2024, 6, 1, tzinfo=UTC)
    mock_item.size = 1024

    async def _failing_prepare(blink):
        # Simulate a partial file being written before the failure — at the
        # .tmp write target, not the final dest (see _download_local_storage_item's
        # atomic-rename-on-success design, mirroring _stream_attempt).
        dest = dl._storage.resolve_path(
            mock_item.name, mock_item.created_at, f"local_{mock_item.id}"
        )
        tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
        _Path(tmp_dest).parent.mkdir(parents=True, exist_ok=True)
        _Path(tmp_dest).write_bytes(b"partial")
        raise RuntimeError("sync module offline")

    mock_item.prepare_download = _failing_prepare

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m5"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._db = None

    results = await dl.download_local_storage_clips()

    assert results == []
    assert not dl._tracker.is_downloaded("local_4245")


async def test_download_local_storage_prepare_download_exception_no_partial_file(
    dl, tmp_path
):
    """Same failure path as the test above, but the exception happens before
    any bytes were ever written (e.g. prepare_download() itself fails) — the
    .tmp cleanup must be skipped gracefully rather than erroring on a path
    that was never created."""
    mock_item = MagicMock()
    mock_item.id = 4246
    mock_item.name = "Patio"
    mock_item.created_at = datetime(2024, 6, 1, tzinfo=UTC)
    mock_item.size = 1024

    async def _failing_prepare(blink):
        raise RuntimeError("sync module offline")

    mock_item.prepare_download = _failing_prepare

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m5"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._db = None

    results = await dl.download_local_storage_clips()

    assert results == []
    assert not dl._tracker.is_downloaded("local_4246")


async def test_download_local_storage_success_but_no_file_written(dl, tmp_path):
    """blinkpy reports download_video() as succeeded (True), but the target
    .tmp file never actually appeared on disk — must be logged and skipped,
    not treated as a completed download (which os.replace() would then
    raise FileNotFoundError trying to finish)."""
    mock_item = MagicMock()
    mock_item.id = 9911
    mock_item.name = "Garage"
    mock_item.created_at = datetime(2024, 6, 4, tzinfo=UTC)
    mock_item.size = 2048
    mock_item.prepare_download = AsyncMock(return_value=True)
    mock_item.download_video = AsyncMock(return_value=True)

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m9"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._db = None

    results = await dl.download_local_storage_clips()

    assert results == []
    assert not dl._tracker.is_downloaded("local_9911")
    dest = dl._storage.resolve_path(
        mock_item.name, mock_item.created_at, f"local_{mock_item.id}"
    )
    assert not dest.exists()
    assert not dest.with_suffix(dest.suffix + ".tmp").exists()


async def test_download_local_storage_writes_to_db_when_configured(dl, tmp_path):
    """When a ClipDatabase is attached, a successfully downloaded
    local-storage clip is persisted to it."""
    from pathlib import Path as _Path

    mock_item = MagicMock()
    mock_item.id = 4246
    mock_item.name = "Patio"
    mock_item.created_at = datetime(2024, 6, 1, tzinfo=UTC)
    mock_item.size = 1024
    mock_item.prepare_download = AsyncMock(return_value=True)

    async def _fake_download(blink, file_name, max_retries=4):
        _Path(file_name).parent.mkdir(parents=True, exist_ok=True)
        _Path(file_name).write_bytes(b"V" * 50)
        return True

    mock_item.download_video = _fake_download

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m6"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._db = AsyncMock()

    results = await dl.download_local_storage_clips()

    assert len(results) == 1
    dl._db.add_clip.assert_awaited_once_with(results[0])


async def test_download_local_storage_downloads_new_clip(dl, tmp_path):
    """Successfully downloads a new clip from USB local storage."""
    from pathlib import Path as _Path

    mock_item = MagicMock()
    mock_item.id = 5555
    mock_item.name = "Front Door"
    mock_item.created_at = datetime(2024, 6, 1, 8, 0, tzinfo=UTC)
    mock_item.size = 2_000_000
    mock_item.prepare_download = AsyncMock(return_value=True)

    # Simulate download_video writing a file to dest and returning True.
    async def _fake_download(blink, file_name, max_retries=4):
        _Path(file_name).parent.mkdir(parents=True, exist_ok=True)
        _Path(file_name).write_bytes(b"V" * 100)
        return True

    mock_item.download_video = _fake_download

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m99"}

    mock_blink = MagicMock()
    mock_blink.sync = {"Network": mock_sync}
    dl._blink = mock_blink
    dl._db = None  # skip DB write

    results = await dl.download_local_storage_clips()

    assert len(results) == 1
    r = results[0]
    assert r["id"] == "local_5555"
    assert r["camera"] == "Front Door"
    assert r["source"] == "local_storage"
    assert dl._tracker.is_downloaded("local_5555")


async def test_download_local_storage_persists_tracker(dl, tmp_path):
    """A crash right after this call must not lose the downloaded-clip record —
    download_local_storage_clips() must flush the tracker to disk itself,
    the same way download_new_clips() does, rather than relying solely on a
    clean-shutdown save() that a container OOM-kill/SIGKILL would skip."""
    from pathlib import Path as _Path

    mock_item = MagicMock()
    mock_item.id = 8888
    mock_item.name = "Driveway"
    mock_item.created_at = datetime(2024, 6, 1, 8, 0, tzinfo=UTC)
    mock_item.size = 2_000_000
    mock_item.prepare_download = AsyncMock(return_value=True)

    async def _fake_download(blink, file_name, max_retries=4):
        _Path(file_name).parent.mkdir(parents=True, exist_ok=True)
        _Path(file_name).write_bytes(b"V" * 100)
        return True

    mock_item.download_video = _fake_download

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m1"}

    mock_blink = MagicMock()
    mock_blink.sync = {"Network": mock_sync}
    dl._blink = mock_blink
    dl._db = None

    await dl.download_local_storage_clips()

    reloaded = ClipTracker(tmp_path / "tracker.json")
    assert reloaded.is_downloaded("local_8888")


async def test_download_local_storage_over_quota_persists_tracker(dl, tmp_path):
    """Stopping early for a quota breach must still flush whatever was
    downloaded before the breach was detected, not just clips downloaded
    to completion — otherwise a later clip in the same manifest hitting
    quota loses the tracker record for an earlier clip in this run."""
    mock_item = MagicMock()
    mock_item.id = 9999
    mock_item.name = "Garage"
    mock_item.created_at = datetime(2024, 6, 1, 8, 0, tzinfo=UTC)
    mock_item.size = 1024

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "m1"}

    mock_blink = MagicMock()
    mock_blink.sync = {"Network": mock_sync}
    dl._blink = mock_blink
    dl._storage.is_over_quota = MagicMock(return_value=True)
    dl._tracker.mark_downloaded("local_1111")

    results = await dl.download_local_storage_clips()
    assert results == []

    reloaded = ClipTracker(tmp_path / "tracker.json")
    assert reloaded.is_downloaded("local_1111")


async def test_download_local_storage_download_failure_skipped(dl, tmp_path):
    """A failed download_video call is logged and skipped, not raised."""

    mock_item = MagicMock()
    mock_item.id = 6666
    mock_item.name = "Backyard"
    mock_item.created_at = datetime(2024, 6, 2, tzinfo=UTC)
    mock_item.size = 500_000
    mock_item.prepare_download = AsyncMock(return_value=True)
    mock_item.download_video = AsyncMock(return_value=False)  # download fails

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "mx"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._db = None

    results = await dl.download_local_storage_clips()
    assert results == []
    assert not dl._tracker.is_downloaded("local_6666")


async def test_download_local_storage_download_failure_cleans_up_partial_file(
    dl, tmp_path
):
    """A failed download_video call must remove any partial file it left
    behind on disk, not just skip marking the clip downloaded."""

    mock_item = MagicMock()
    mock_item.id = 6667
    mock_item.name = "Backyard"
    mock_item.created_at = datetime(2024, 6, 2, tzinfo=UTC)
    mock_item.size = 500_000

    dest = dl._storage.resolve_path(
        mock_item.name, mock_item.created_at, f"local_{mock_item.id}"
    )
    tmp_dest = dest.with_suffix(dest.suffix + ".tmp")

    async def _fake_prepare(blink):
        # Simulate a partial file at the .tmp write target (see
        # _download_local_storage_item's atomic-rename-on-success design).
        tmp_dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_dest.write_bytes(b"partial")

    mock_item.prepare_download = _fake_prepare
    mock_item.download_video = AsyncMock(return_value=False)  # download fails

    mock_sync = MagicMock()
    mock_sync.local_storage = True
    mock_sync.update_local_storage_manifest = AsyncMock()
    mock_sync._local_storage = {"manifest": {mock_item}, "last_manifest_id": "mx2"}

    dl._blink = MagicMock()
    dl._blink.sync = {"Network": mock_sync}
    dl._db = None

    results = await dl.download_local_storage_clips()
    assert results == []
    assert not dl._tracker.is_downloaded("local_6667")
    assert not dest.exists()
    assert not tmp_dest.exists()


# ---------------------------------------------------------------------------
# probe_clip_duration
# ---------------------------------------------------------------------------


async def test_probe_clip_duration_returns_zero_when_ffprobe_missing(
    tmp_path: Path,
) -> None:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake")

    with patch(
        "blink_downloader.downloader.asyncio.create_subprocess_exec",
        AsyncMock(side_effect=FileNotFoundError("ffprobe not found")),
    ):
        assert await probe_clip_duration(video) == 0


async def test_probe_clip_duration_returns_zero_on_timeout(tmp_path: Path) -> None:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake")

    mock_proc = AsyncMock()
    mock_proc.communicate = AsyncMock(side_effect=asyncio.TimeoutError)
    mock_proc.kill = lambda: None
    mock_proc.wait = AsyncMock()
    with patch(
        "blink_downloader.downloader.asyncio.create_subprocess_exec",
        AsyncMock(return_value=mock_proc),
    ):
        assert await probe_clip_duration(video) == 0


async def test_probe_clip_duration_returns_zero_on_unparseable_output(
    tmp_path: Path,
) -> None:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake")

    mock_proc = AsyncMock()
    mock_proc.communicate = AsyncMock(return_value=(b"N/A\n", b""))
    with patch(
        "blink_downloader.downloader.asyncio.create_subprocess_exec",
        AsyncMock(return_value=mock_proc),
    ):
        assert await probe_clip_duration(video) == 0


async def test_probe_clip_duration_parses_and_truncates(tmp_path: Path) -> None:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake")

    mock_proc = AsyncMock()
    mock_proc.communicate = AsyncMock(return_value=(b"12.7\n", b""))
    with patch(
        "blink_downloader.downloader.asyncio.create_subprocess_exec",
        AsyncMock(return_value=mock_proc),
    ):
        assert await probe_clip_duration(video) == 12


# ---------------------------------------------------------------------------
# get_camera / list_camera_names (Live View)
# ---------------------------------------------------------------------------


def test_get_camera_returns_none_before_connect(dl: BlinkDownloader) -> None:
    assert dl.get_camera("Front Door") is None


def test_list_camera_names_empty_before_connect(dl: BlinkDownloader) -> None:
    assert dl.list_camera_names() == []


def test_get_camera_returns_matching_camera(dl: BlinkDownloader) -> None:
    camera = MagicMock()
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    assert dl.get_camera("Front Door") is camera


def test_get_camera_is_case_insensitive(dl: BlinkDownloader) -> None:
    camera = MagicMock()
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    assert dl.get_camera("front door") is camera
    assert dl.get_camera("FRONT DOOR") is camera


def test_get_camera_returns_none_for_unknown_name(dl: BlinkDownloader) -> None:
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": MagicMock()})
    dl._blink = fake_blink

    assert dl.get_camera("Backyard") is None


def test_list_camera_names_returns_all_connected_cameras(dl: BlinkDownloader) -> None:
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict(
        {"Front Door": MagicMock(), "Backyard": MagicMock()}
    )
    dl._blink = fake_blink

    assert set(dl.list_camera_names()) == {"Front Door", "Backyard"}


def test_get_camera_falls_back_to_previous_topology_mid_refresh(
    dl: BlinkDownloader,
) -> None:
    """While a topology rebuild is in flight, blink.cameras briefly holds
    only whatever's been (re)discovered so far -- the last-known topology
    stays queryable as a fallback so a camera doesn't briefly vanish from
    callers (e.g. Live View) mid-refresh. See _refresh_device_topology_locked.
    """
    old_camera = MagicMock()
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict()
    dl._blink = fake_blink
    dl._topology_fallback_cameras = CaseInsensitiveDict({"Front Door": old_camera})

    assert dl.get_camera("Front Door") is old_camera


def test_list_camera_names_includes_fallback_only_cameras(
    dl: BlinkDownloader,
) -> None:
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Backyard": MagicMock()})
    dl._blink = fake_blink
    dl._topology_fallback_cameras = CaseInsensitiveDict({"Front Door": MagicMock()})

    assert set(dl.list_camera_names()) == {"Backyard", "Front Door"}


# ---------------------------------------------------------------------------
# get_battery_snapshot
# ---------------------------------------------------------------------------


def test_get_battery_snapshot_empty_before_connect(dl: BlinkDownloader) -> None:
    assert dl.get_battery_snapshot() == []


def test_get_battery_snapshot_includes_fallback_only_cameras(
    dl: BlinkDownloader,
) -> None:
    back = MagicMock()
    back.battery_state = "ok"
    back.battery_level = 3
    back.battery_voltage = 165
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Backyard": back})
    dl._blink = fake_blink

    front = MagicMock()
    front.battery_state = "low"
    front.battery_level = 1
    front.battery_voltage = 110
    dl._topology_fallback_cameras = CaseInsensitiveDict({"Front Door": front})

    snapshot = dl.get_battery_snapshot()
    assert {r["camera"] for r in snapshot} == {"Backyard", "Front Door"}


def test_get_battery_snapshot_returns_reading_per_camera(dl: BlinkDownloader) -> None:
    front = MagicMock()
    front.battery_state = "ok"
    front.battery_level = 3
    front.battery_voltage = 165
    back = MagicMock()
    back.battery_state = "low"
    back.battery_level = 0
    back.battery_voltage = 105
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": front, "Backyard": back})
    dl._blink = fake_blink

    snapshot = dl.get_battery_snapshot()
    by_camera = {r["camera"]: r for r in snapshot}
    assert by_camera["Front Door"] == {
        "camera": "Front Door",
        "battery_state": "ok",
        "battery_level": 3,
        "battery_voltage": 165,
        # A MagicMock has no real temperature sensor: not a number, so "not reported".
        "temperature_f": None,
        "temperature_c": None,
    }
    assert by_camera["Backyard"]["battery_state"] == "low"


def test_get_battery_snapshot_excludes_camera_with_no_battery_state(
    dl: BlinkDownloader,
) -> None:
    wired = MagicMock()
    wired.battery_state = None
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Wired Mini": wired})
    dl._blink = fake_blink

    assert dl.get_battery_snapshot() == []


def test_get_battery_snapshot_normalizes_state_casing_and_whitespace(
    dl: BlinkDownloader,
) -> None:
    camera = MagicMock()
    camera.battery_state = " OK "
    camera.battery_level = 3
    camera.battery_voltage = 165
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    assert dl.get_battery_snapshot()[0]["battery_state"] == "ok"


def test_get_battery_snapshot_preserves_zero_level_and_voltage(
    dl: BlinkDownloader,
) -> None:
    """0 is a real reading (empty signal/voltage), not a "missing" sentinel."""
    camera = MagicMock()
    camera.battery_state = "low"
    camera.battery_level = 0
    camera.battery_voltage = 0
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    reading = dl.get_battery_snapshot()[0]
    assert reading["battery_level"] == 0
    assert reading["battery_voltage"] == 0


def test_get_battery_snapshot_passes_through_none_level_and_voltage(
    dl: BlinkDownloader,
) -> None:
    camera = MagicMock()
    camera.battery_state = "ok"
    camera.battery_level = None
    camera.battery_voltage = None
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    reading = dl.get_battery_snapshot()[0]
    assert reading["battery_level"] is None
    assert reading["battery_voltage"] is None


def _snapshot_for_temperatures(dl: BlinkDownloader, **attrs: object) -> dict:
    camera = MagicMock()
    camera.battery_state = "ok"
    camera.battery_level = 3
    camera.battery_voltage = 165
    for name, value in attrs.items():
        setattr(camera, name, value)
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink
    return dl.get_battery_snapshot()[0]


def test_get_battery_snapshot_reports_temperature_in_both_units(
    dl: BlinkDownloader,
) -> None:
    reading = _snapshot_for_temperatures(
        dl, temperature=70, temperature_calibrated=70.7
    )
    assert reading["temperature_f"] == 70.7
    assert reading["temperature_c"] == 21.5


def test_get_battery_snapshot_falls_back_to_the_raw_temperature(
    dl: BlinkDownloader,
) -> None:
    reading = _snapshot_for_temperatures(
        dl, temperature=41, temperature_calibrated=None
    )
    assert reading["temperature_f"] == 41.0
    assert reading["temperature_c"] == 5.0


def test_get_battery_snapshot_keeps_a_freezing_temperature(
    dl: BlinkDownloader,
) -> None:
    """32 °F (0 °C) and below are real readings, not "missing"."""
    reading = _snapshot_for_temperatures(
        dl, temperature=None, temperature_calibrated=23
    )
    assert reading["temperature_f"] == 23.0
    assert reading["temperature_c"] == -5.0
    zero = _snapshot_for_temperatures(dl, temperature=0, temperature_calibrated=None)
    assert zero["temperature_f"] == 0.0
    assert zero["temperature_c"] == -17.8


def test_get_battery_snapshot_temperature_is_none_when_not_reported(
    dl: BlinkDownloader,
) -> None:
    reading = _snapshot_for_temperatures(
        dl, temperature=None, temperature_calibrated=None
    )
    assert reading["temperature_f"] is None
    assert reading["temperature_c"] is None


def test_get_battery_snapshot_ignores_a_temperature_that_is_not_a_number(
    dl: BlinkDownloader,
) -> None:
    reading = _snapshot_for_temperatures(
        dl, temperature=True, temperature_calibrated="warm"
    )
    assert reading["temperature_f"] is None
    assert reading["temperature_c"] is None


# ---------------------------------------------------------------------------
# Sync Module tab: get_sync_module_snapshot / set_sync_module_armed /
# set_camera_armed
# ---------------------------------------------------------------------------


def _make_fake_sync_module(**overrides: object) -> MagicMock:
    sync = MagicMock()
    sync.network_id = 12345
    sync.serial = "ABCDEF123"
    sync.version = "2.13.30"
    sync.status = "online"
    sync.online = True
    sync.arm = True
    sync.region_id = "u001"
    sync.local_storage = False
    sync.cameras = CaseInsensitiveDict({})
    sync.async_arm = AsyncMock()
    for key, value in overrides.items():
        setattr(sync, key, value)
    return sync


def _make_fake_sync_camera(**overrides: object) -> MagicMock:
    camera = MagicMock()
    camera.camera_id = "11"
    camera.arm = True
    camera.status = "done"
    camera.camera_type = ""
    camera.version = "10.0"
    camera.battery_state = "ok"
    camera.battery_level = 3
    camera.wifi_strength = -55
    camera.product_type = "catalina"
    camera.async_arm = AsyncMock()
    for key, value in overrides.items():
        setattr(camera, key, value)
    return camera


def test_get_sync_module_snapshot_empty_before_connect(dl: BlinkDownloader) -> None:
    assert dl.get_sync_module_snapshot() == []


def test_get_sync_module_snapshot_empty_when_no_sync_modules(
    dl: BlinkDownloader,
) -> None:
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({})
    dl._blink = fake_blink

    assert dl.get_sync_module_snapshot() == []


def test_get_sync_module_snapshot_returns_info_and_cameras(
    dl: BlinkDownloader,
) -> None:
    camera = _make_fake_sync_camera()
    sync = _make_fake_sync_module(cameras=CaseInsensitiveDict({"Front Door": camera}))
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Home": sync})
    dl._blink = fake_blink

    snapshot = dl.get_sync_module_snapshot()

    assert snapshot == [
        {
            "name": "Home",
            "network_id": 12345,
            "serial": "ABCDEF123",
            "version": "2.13.30",
            "status": "online",
            "online": True,
            "armed": True,
            "region_id": "u001",
            "local_storage": False,
            "local_storage_full": False,
            "local_storage_nearly_full": False,
            "usb_storage_used": None,
            "cameras": [
                {
                    "name": "Front Door",
                    "id": "11",
                    "armed": True,
                    "online": True,
                    "battery_state": "ok",
                    "battery_level": 3,
                    "wifi_strength": -55,
                    "type": "catalina",
                }
            ],
        }
    ]


def test_get_sync_module_snapshot_includes_multiple_sync_modules(
    dl: BlinkDownloader,
) -> None:
    home = _make_fake_sync_module(cameras=CaseInsensitiveDict({}))
    garage = _make_fake_sync_module(cameras=CaseInsensitiveDict({}), arm=False)
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Home": home, "Garage": garage})
    dl._blink = fake_blink

    snapshot = dl.get_sync_module_snapshot()

    by_name = {s["name"]: s for s in snapshot}
    assert by_name["Home"]["armed"] is True
    assert by_name["Garage"]["armed"] is False


def test_get_sync_module_snapshot_normalizes_camera_battery_state_casing(
    dl: BlinkDownloader,
) -> None:
    camera = _make_fake_sync_camera(battery_state=" OK ")
    sync = _make_fake_sync_module(cameras=CaseInsensitiveDict({"Front Door": camera}))
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Home": sync})
    dl._blink = fake_blink

    snapshot = dl.get_sync_module_snapshot()
    assert snapshot[0]["cameras"][0]["battery_state"] == "ok"


def test_get_sync_module_snapshot_keeps_wired_camera_with_no_battery(
    dl: BlinkDownloader,
) -> None:
    """Unlike get_battery_snapshot, a wired camera with no battery must not
    be excluded here -- it can still be armed/disarmed like any other."""
    camera = _make_fake_sync_camera(battery_state=None, battery_level=None)
    sync = _make_fake_sync_module(cameras=CaseInsensitiveDict({"Wired Mini": camera}))
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Home": sync})
    dl._blink = fake_blink

    cameras = dl.get_sync_module_snapshot()[0]["cameras"]
    assert cameras == [
        {
            "name": "Wired Mini",
            "id": "11",
            "armed": True,
            "online": True,
            "battery_state": None,
            "battery_level": None,
            "wifi_strength": -55,
            "type": "catalina",
        }
    ]


async def test_set_sync_module_armed_returns_none_before_connect(
    dl: BlinkDownloader,
) -> None:
    assert await dl.set_sync_module_armed("Home", True) is None


async def test_set_sync_module_armed_returns_none_when_not_found(
    dl: BlinkDownloader,
) -> None:
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({})
    dl._blink = fake_blink

    assert await dl.set_sync_module_armed("Home", True) is None


async def test_set_sync_module_armed_arms_and_returns_true(
    dl: BlinkDownloader,
) -> None:
    sync = _make_fake_sync_module()
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Home": sync})
    dl._blink = fake_blink

    assert await dl.set_sync_module_armed("Home", True) is True
    sync.async_arm.assert_awaited_once_with(True)


async def test_set_sync_module_armed_disarms_and_returns_true(
    dl: BlinkDownloader,
) -> None:
    sync = _make_fake_sync_module()
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Home": sync})
    dl._blink = fake_blink

    assert await dl.set_sync_module_armed("Home", False) is True
    sync.async_arm.assert_awaited_once_with(False)


async def test_set_sync_module_armed_returns_false_on_blinkpy_error(
    dl: BlinkDownloader,
) -> None:
    sync = _make_fake_sync_module()
    sync.async_arm = AsyncMock(side_effect=RuntimeError("blink is down"))
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Home": sync})
    dl._blink = fake_blink

    assert await dl.set_sync_module_armed("Home", True) is False


async def test_set_camera_armed_returns_none_before_connect(
    dl: BlinkDownloader,
) -> None:
    assert await dl.set_camera_armed("Front Door", True) is None


async def test_set_camera_armed_returns_none_when_not_found(
    dl: BlinkDownloader,
) -> None:
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({})
    dl._blink = fake_blink

    assert await dl.set_camera_armed("Front Door", True) is None


async def test_set_camera_armed_arms_and_returns_true(dl: BlinkDownloader) -> None:
    camera = _make_fake_sync_camera()
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    assert await dl.set_camera_armed("Front Door", True) is True
    camera.async_arm.assert_awaited_once_with(True)


async def test_set_camera_armed_disarms_and_returns_true(dl: BlinkDownloader) -> None:
    camera = _make_fake_sync_camera()
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    assert await dl.set_camera_armed("Front Door", False) is True
    camera.async_arm.assert_awaited_once_with(False)


async def test_set_camera_armed_returns_false_on_blinkpy_error(
    dl: BlinkDownloader,
) -> None:
    camera = _make_fake_sync_camera()
    camera.async_arm = AsyncMock(side_effect=RuntimeError("blink is down"))
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    assert await dl.set_camera_armed("Front Door", True) is False


# ---------------------------------------------------------------------------
# Arming against real blinkpy objects. The tests above use MagicMocks, which
# cannot say what blinkpy really does after an arm (nothing: it keeps the old
# state until its next refresh) or when a request fails (it returns None).
# Only the HTTP layer is faked here.
# ---------------------------------------------------------------------------


def _real_blink(modules: dict[str, list[tuple[str, str, bool]]]) -> Blink:
    """A real Blink with real sync modules and cameras.

    *modules* maps a sync module name to its ``(camera name, camera id,
    motion enabled)`` cameras. Network ids are 100, 101, ... in order.
    """
    blink = Blink(session=MagicMock())
    blink.urls = MagicMock(base_url="https://rest.example")
    blink.auth = MagicMock()
    blink.auth.account_id = 1
    for index, (sync_name, cameras) in enumerate(modules.items()):
        network = str(100 + index)
        sync = BlinkSyncModule(blink, sync_name, network, [])
        sync.network_info = {"network": {"armed": True, "sync_module_error": False}}
        for camera_name, camera_id, enabled in cameras:
            camera = BlinkCamera(sync)
            camera.extract_config_info(
                {
                    "name": camera_name,
                    "id": camera_id,
                    "network_id": network,
                    "enabled": enabled,
                    "type": "catalina",
                }
            )
            sync.cameras[camera_name] = camera
        blink.sync[sync_name] = sync
    blink.cameras = blink.merge_cameras()
    return blink


def _real_mini_blink() -> Blink:
    """A Blink holding one sync-less Mini: its own sync module and camera."""
    blink = Blink(session=MagicMock())
    blink.urls = MagicMock(base_url="https://rest.example")
    blink.auth = MagicMock()
    blink.auth.account_id = 1
    owl = BlinkOwl(blink, "Mini", "300", {"id": 7, "serial": "S1", "enabled": True})
    camera = BlinkCameraMini(owl)
    camera.extract_config_info(
        {"name": "Mini", "id": 7, "network_id": "300", "enabled": True, "type": "mini"}
    )
    owl.cameras["Mini"] = camera
    blink.sync["Mini"] = owl
    blink.cameras = blink.merge_cameras()
    return blink


def _sync_less_blink(module_cls: type, camera_cls: type, **config: object) -> Blink:
    """A real Blink holding one Mini or doorbell with no Sync Module."""
    blink = Blink(session=MagicMock())
    blink.urls = MagicMock(base_url="https://rest.example")
    blink.auth = MagicMock()
    blink.auth.account_id = 1
    module = module_cls(
        blink, "Porch", "300", {"id": 7, "serial": "S1", "enabled": True}
    )
    camera = camera_cls(module)
    camera.extract_config_info(
        {"name": "Porch", "id": 7, "network_id": "300", "enabled": True, **config}
    )
    module.cameras["Porch"] = camera
    blink.sync["Porch"] = module
    blink.cameras = blink.merge_cameras()
    return blink


@pytest.mark.parametrize(
    ("module_cls", "camera_cls"),
    [(BlinkOwl, BlinkCameraMini), (BlinkLotus, BlinkDoorbell)],
)
@pytest.mark.parametrize(
    ("config", "online", "status"),
    [
        ({"status": "online"}, True, "online"),
        ({"status": "offline", "fw_version": "9.1"}, False, "offline"),
        ({}, None, "unknown"),
        # A newer model the older home screen lists as offline while it works.
        ({"status": "offline"}, None, "unknown"),
    ],
)
def test_sync_less_module_takes_its_online_state_from_the_device(
    dl: BlinkDownloader,
    caplog: pytest.LogCaptureFixture,
    module_cls: type,
    camera_cls: type,
    config: dict,
    online: bool | None,
    status: str,
) -> None:
    """blinkpy gives a sync-less module the device's "enabled" flag as its
    status, which its own ``online`` reads as Offline and logs an error for."""
    dl._blink = _sync_less_blink(module_cls, camera_cls, **config)

    with caplog.at_level(logging.ERROR):
        (module,) = dl.get_sync_module_snapshot()

    assert (module["online"], module["status"]) == (online, status)
    assert module["cameras"][0]["online"] is online
    assert [r for r in caplog.records if r.name.startswith("blink_downloader")] == []


@pytest.mark.parametrize("status", [None, "napping"])
def test_camera_blink_says_nothing_clear_about_is_not_called_offline(
    dl: BlinkDownloader, status: str | None
) -> None:
    camera = _make_fake_sync_camera(status=status)
    sync = _make_fake_sync_module(cameras=CaseInsensitiveDict({"Yard": camera}))
    dl._blink = MagicMock(sync=CaseInsensitiveDict({"Home": sync}))

    (module,) = dl.get_sync_module_snapshot()

    assert module["cameras"][0]["online"] is None
    # A real Sync Module still answers for itself.
    assert (module["online"], module["status"]) == (True, "online")


@pytest.fixture
def blink_accepts():
    """Blink answers every command the way it does when it accepts one."""
    posted = AsyncMock(return_value={"id": 9, "network_id": 100})
    with (
        patch("blinkpy.api.http_post", posted),
        patch("blinkpy.api.wait_for_command", AsyncMock(return_value=True)),
        patch("blinkpy.helpers.util.sleep", AsyncMock()),
    ):
        yield posted


def _camera_row(snapshot: list[dict], module: str, camera: str) -> dict:
    sync = next(s for s in snapshot if s["name"] == module)
    return next(c for c in sync["cameras"] if c["name"] == camera)


async def test_arm_reports_failure_when_blink_gets_no_request(
    dl: BlinkDownloader, caplog: pytest.LogCaptureFixture
) -> None:
    """blinkpy returns None, it does not raise, when a request fails on the
    wire (Auth.query logs the error and falls through). That used to read as
    success, so the tab said armed for a command Blink never received."""
    dl._blink = _real_blink({"Home": [("Front", "11", True)]})
    with (
        patch("blinkpy.api.http_post", AsyncMock(return_value=None)),
        patch("blinkpy.helpers.util.sleep", AsyncMock()),
        caplog.at_level(logging.WARNING),
    ):
        assert await dl.set_camera_armed("Front", False) is False
        assert await dl.set_sync_module_armed("Home", False) is False

    assert "Blink gave no answer" in caplog.text
    snapshot = dl.get_sync_module_snapshot()
    # ...and a failed arm must not be remembered as if it had worked.
    assert snapshot[0]["armed"] is True
    assert _camera_row(snapshot, "Home", "Front")["armed"] is True


async def test_snapshot_shows_an_accepted_camera_arm_straight_away(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    """blinkpy keeps the old motion_enabled until its next refresh, which
    is a poll cycle away, so the tab's own 30 s poll put the toggle back."""
    dl._blink = _real_blink({"Home": [("Front", "11", True), ("Back", "12", True)]})

    assert await dl.set_camera_armed("Front", False) is True

    snapshot = dl.get_sync_module_snapshot()
    assert _camera_row(snapshot, "Home", "Front")["armed"] is False
    assert _camera_row(snapshot, "Home", "Back")["armed"] is True
    assert snapshot[0]["armed"] is True


async def test_snapshot_shows_an_accepted_module_arm_straight_away(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    dl._blink = _real_blink({"Home": [("Front", "11", True)]})

    assert await dl.set_sync_module_armed("Home", False) is True

    snapshot = dl.get_sync_module_snapshot()
    assert snapshot[0]["armed"] is False
    # A disarmed module does not change any camera's own switch.
    assert _camera_row(snapshot, "Home", "Front")["armed"] is True
    assert await dl.set_sync_module_armed("Home", True) is True
    assert dl.get_sync_module_snapshot()[0]["armed"] is True


async def test_arm_override_ends_when_a_later_refresh_completes(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    blink = _real_blink({"Home": [("Front", "11", True)]})
    dl._blink = blink
    blink.refresh = AsyncMock(return_value=True)
    await dl.set_camera_armed("Front", False)
    assert _camera_row(dl.get_sync_module_snapshot(), "Home", "Front")["armed"] is False

    # Blink says the camera is armed after all: that refresh started after
    # the command, so it is what the tab shows now.
    assert await dl.refresh_camera_state() is True

    assert _camera_row(dl.get_sync_module_snapshot(), "Home", "Front")["armed"] is True
    assert dl._armed_overrides == {}


async def test_arm_override_survives_a_refresh_that_did_not_run(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    """blinkpy's refresh returns False when throttled, having read nothing."""
    blink = _real_blink({"Home": [("Front", "11", True)]})
    dl._blink = blink
    blink.refresh = AsyncMock(return_value=False)
    await dl.set_camera_armed("Front", False)

    assert await dl.refresh_camera_state() is False

    assert _camera_row(dl.get_sync_module_snapshot(), "Home", "Front")["armed"] is False


async def test_arm_override_does_not_outlive_its_ttl(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    """If no refresh ever completes, a command Blink accepted but never
    carried out is not remembered forever."""
    dl._blink = _real_blink({"Home": [("Front", "11", True)]})
    await dl.set_camera_armed("Front", False)
    key = ("100", "11")
    armed, _ = dl._armed_overrides[key]
    dl._armed_overrides[key] = (armed, time.monotonic() - 10_000)

    assert _camera_row(dl.get_sync_module_snapshot(), "Home", "Front")["armed"] is True
    assert key not in dl._armed_overrides


async def test_arming_a_mini_shows_on_its_module_and_its_camera(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    """A Mini is its own sync module and its only camera, with one flag at
    Blink: blinkpy reads the camera's state from the module's."""
    dl._blink = _real_mini_blink()

    assert await dl.set_camera_armed("Mini", False) is True
    snapshot = dl.get_sync_module_snapshot()
    assert snapshot[0]["armed"] is False
    assert _camera_row(snapshot, "Mini", "Mini")["armed"] is False

    assert await dl.set_sync_module_armed("Mini", True) is True
    snapshot = dl.get_sync_module_snapshot()
    assert snapshot[0]["armed"] is True
    assert _camera_row(snapshot, "Mini", "Mini")["armed"] is True


async def test_camera_arm_by_id_picks_the_camera_on_screen_not_a_namesake(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    """blinkpy merges every sync module's cameras into one name -> camera
    map, so with two cameras called "Porch" a by-name arm reaches whichever
    was merged last, not the one the user clicked."""
    dl._blink = _real_blink(
        {"Home": [("Porch", "11", True)], "Garage": [("Porch", "22", True)]}
    )

    assert (
        await dl.set_camera_armed("Porch", False, camera_id="11", network_id="100")
        is True
    )

    url = blink_accepts.await_args_list[-1].args[1]
    assert "/network/100/camera/11/" in url
    snapshot = dl.get_sync_module_snapshot()
    assert _camera_row(snapshot, "Home", "Porch")["armed"] is False
    assert _camera_row(snapshot, "Garage", "Porch")["armed"] is True


async def test_camera_arm_by_name_only_is_unchanged(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    """Home Assistant's own calls carry a name and nothing else."""
    dl._blink = _real_blink({"Home": [("Front", "11", True)]})

    assert await dl.set_camera_armed("Front", False) is True

    assert "/network/100/camera/11/" in blink_accepts.await_args_list[-1].args[1]


async def test_camera_arm_by_id_survives_a_rename(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    """The tab still shows "Front" after the topology was rebuilt with the
    camera's new name; its id still finds it, where the name is a 404."""
    blink = _real_blink({"Home": [("Front", "11", True)]})
    dl._blink = blink
    sync = blink.sync["Home"]
    camera = sync.cameras.pop("Front")
    camera.name = "Porch"
    sync.cameras["Porch"] = camera
    blink.cameras = blink.merge_cameras()

    assert await dl.set_camera_armed("Front", False) is None
    assert await dl.set_camera_armed("Front", False, camera_id="11") is True


async def test_camera_arm_by_id_never_falls_back_to_the_name(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    """The tab named a particular camera. If it is gone, arming some other
    camera that happens to share the name is the wrong answer."""
    dl._blink = _real_blink({"Home": [("Front", "11", True)]})

    assert await dl.set_camera_armed("Front", False, camera_id="999") is None
    assert (
        await dl.set_camera_armed("Front", False, camera_id="11", network_id="555")
        is None
    )
    blink_accepts.assert_not_awaited()


async def test_camera_arm_by_network_and_name_stays_inside_that_module(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    dl._blink = _real_blink(
        {"Home": [("Porch", "11", True)], "Garage": [("Porch", "22", True)]}
    )

    assert await dl.set_camera_armed("Porch", False, network_id="101") is True
    assert "/network/101/camera/22/" in blink_accepts.await_args_list[-1].args[1]
    assert await dl.set_camera_armed("Gate", False, network_id="101") is None


async def test_module_arm_by_network_id_survives_a_rename(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    dl._blink = _real_blink({"Home": [("Front", "11", True)]})

    assert await dl.set_sync_module_armed("Old Name", False) is None
    assert await dl.set_sync_module_armed("Old Name", False, network_id="100") is True
    assert await dl.set_sync_module_armed("Home", False, network_id="999") is None
    assert dl.get_sync_module_snapshot()[0]["armed"] is False


async def test_snapshot_gives_each_camera_its_id(dl: BlinkDownloader) -> None:
    dl._blink = _real_blink({"Home": [("Front", "11", True)]})

    assert _camera_row(dl.get_sync_module_snapshot(), "Home", "Front")["id"] == "11"


async def test_sync_modules_stay_visible_while_the_topology_is_rebuilt(
    dl: BlinkDownloader, blink_accepts: AsyncMock
) -> None:
    """Mid-rebuild, blinkpy's own maps are empty containers being refilled.
    Cameras already fell back to the previous map; the Sync Module tab went
    blank and arming a module 404ed for as long as the rebuild took."""
    blink = _real_blink({"Home": [("Front", "11", True)]})
    dl._blink = blink
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_setup_post_verify() -> bool:
        started.set()
        await release.wait()
        return True

    blink.setup_post_verify = slow_setup_post_verify
    rebuild = asyncio.create_task(dl._refresh_device_topology(force=True))
    await started.wait()
    try:
        assert blink.sync == {}
        snapshot = dl.get_sync_module_snapshot()
        assert [m["name"] for m in snapshot] == ["Home"]
        assert await dl.set_sync_module_armed("Home", False) is True
        assert await dl.set_camera_armed("Front", False) is True
    finally:
        release.set()
        _ = await rebuild

    # Once it has landed the fallback is gone again.
    assert dl._topology_fallback_sync is None
    assert dl.get_sync_module_snapshot() == []


async def test_failed_rebuild_restores_sync_modules(dl: BlinkDownloader) -> None:
    blink = _real_blink({"Home": [("Front", "11", True)]})
    dl._blink = blink
    blink.setup_post_verify = AsyncMock(return_value=False)

    assert await dl._refresh_device_topology(force=True) is False

    assert dl._topology_fallback_sync is None
    assert [m["name"] for m in dl.get_sync_module_snapshot()] == ["Home"]


# ---------------------------------------------------------------------------
# get_camera_snapshot (Security Feed)
# ---------------------------------------------------------------------------


async def test_get_camera_snapshot_returns_none_for_unknown_camera(
    dl: BlinkDownloader,
) -> None:
    assert await dl.get_camera_snapshot("Front Door") is None


async def test_get_camera_snapshot_prefers_cached_image(dl: BlinkDownloader) -> None:
    """No network call at all when a cached image is already available —
    the whole point of not calling snap_picture()."""
    picture = whole_jpeg()
    camera = MagicMock()
    camera.image_from_cache = picture
    camera.get_thumbnail = AsyncMock()
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    result = await dl.get_camera_snapshot("Front Door")

    assert result is picture
    camera.get_thumbnail.assert_not_awaited()


async def test_get_camera_snapshot_falls_back_to_downloading_thumbnail(
    dl: BlinkDownloader,
) -> None:
    picture = whole_jpeg()
    camera = MagicMock()
    camera.image_from_cache = None
    response = MagicMock()
    response.status = 200
    response.read = AsyncMock(return_value=picture)
    camera.get_thumbnail = AsyncMock(return_value=response)
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    result = await dl.get_camera_snapshot("Front Door")

    assert result == picture
    camera.get_thumbnail.assert_awaited_once()


async def test_get_camera_snapshot_no_thumbnail_url_available(
    dl: BlinkDownloader,
) -> None:
    """camera.get_thumbnail() itself returns None when self.thumbnail is
    unset (blinkpy logs a warning and returns early)."""
    camera = MagicMock()
    camera.image_from_cache = None
    camera.get_thumbnail = AsyncMock(return_value=None)
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    assert await dl.get_camera_snapshot("Front Door") is None


async def test_get_camera_snapshot_download_http_error(dl: BlinkDownloader) -> None:
    camera = MagicMock()
    camera.image_from_cache = None
    response = MagicMock()
    response.status = 404
    camera.get_thumbnail = AsyncMock(return_value=response)
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    assert await dl.get_camera_snapshot("Front Door") is None


async def test_get_camera_snapshot_download_exception_is_caught(
    dl: BlinkDownloader, caplog: pytest.LogCaptureFixture
) -> None:
    camera = MagicMock()
    camera.image_from_cache = None
    camera.get_thumbnail = AsyncMock(side_effect=RuntimeError("network exploded"))
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    with caplog.at_level("WARNING"):
        result = await dl.get_camera_snapshot("Front Door")

    assert result is None
    assert "network exploded" in caplog.text


async def test_get_camera_snapshot_body_cut_off_mid_transfer_is_none(
    dl: BlinkDownloader, caplog: pytest.LogCaptureFixture
) -> None:
    """A 200 whose body the connection drops part-way through: aiohttp's
    read() raises ClientPayloadError, which used to escape get_camera_snapshot
    and reach the browser as a 500. Real aiohttp objects on both ends, since
    a mocked response would never raise it."""

    async def truncated(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(headers={"Content-Length": "100"})
        await response.prepare(request)
        await response.write(b"x" * 10)
        assert request.transport is not None
        request.transport.close()
        return response

    app = web.Application()
    app.router.add_get("/thumb", truncated)
    async with TestServer(app) as server, aiohttp.ClientSession() as session:

        async def get_thumbnail() -> aiohttp.ClientResponse:
            return await session.get(server.make_url("/thumb"))

        camera = MagicMock()
        camera.image_from_cache = None
        camera.get_thumbnail = get_thumbnail
        fake_blink = MagicMock()
        fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
        dl._blink = fake_blink

        with caplog.at_level("WARNING"):
            result = await dl.get_camera_snapshot("Front Door")

    assert result is None
    # The real aiohttp error, not an incidental one from a bad stand-in.
    assert "Could not fetch snapshot for camera 'Front Door'" in caplog.text
    assert "payload" in caplog.text.lower()


async def test_get_camera_snapshot_empty_download_is_none(
    dl: BlinkDownloader,
) -> None:
    camera = MagicMock()
    camera.image_from_cache = None
    response = MagicMock()
    response.status = 200
    response.read = AsyncMock(return_value=b"")
    camera.get_thumbnail = AsyncMock(return_value=response)
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink

    assert await dl.get_camera_snapshot("Front Door") is None


def _front_door(dl: BlinkDownloader, cached: bytes | None) -> MagicMock:
    """A Front Door camera holding *cached*, whose thumbnail has not been fetched."""
    camera = MagicMock()
    camera.image_from_cache = cached
    camera.get_thumbnail = AsyncMock(return_value=None)
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    dl._blink = fake_blink
    return camera


def _thumbnail_response(body: bytes) -> MagicMock:
    response = MagicMock()
    response.status = 200
    response.read = AsyncMock(return_value=body)
    return response


async def test_get_camera_snapshot_replaces_a_cached_image_that_ends_early(
    dl: BlinkDownloader, caplog: pytest.LogCaptureFixture
) -> None:
    """The reported fault: a cached picture cut short is drawn by a browser as
    a tile that is black, or black below its top part. It must never be served,
    and the thumbnail is fetched again in its place."""
    whole = whole_jpeg(2)
    camera = _front_door(dl, cut_short(whole_jpeg(1)))
    camera.get_thumbnail = AsyncMock(return_value=_thumbnail_response(whole))

    with caplog.at_level(logging.INFO):
        first = await dl.get_camera_snapshot("Front Door")
        second = await dl.get_camera_snapshot("Front Door")

    assert first == whole
    assert second == whole
    camera.get_thumbnail.assert_awaited_once()
    assert "not a whole picture" in caplog.text


async def test_get_camera_snapshot_keeps_the_last_whole_picture_when_the_next_ends_early(
    dl: BlinkDownloader,
) -> None:
    earlier = whole_jpeg(1)
    camera = _front_door(dl, earlier)
    assert await dl.get_camera_snapshot("Front Door") is earlier

    camera.image_from_cache = cut_short(whole_jpeg(2))

    assert await dl.get_camera_snapshot("Front Door") is earlier


async def test_get_camera_snapshot_does_not_trust_a_thumbnail_blink_served_cut_short(
    dl: BlinkDownloader,
) -> None:
    """A download that ends early with the length it promised is a valid HTTP
    response, so aiohttp reads it without complaint: only decoding the picture
    shows it is not all there. Real aiohttp objects on both ends, to show it."""
    short = cut_short(whole_jpeg())

    async def thumbnail(_request: web.Request) -> web.Response:  # NOSONAR
        return web.Response(body=short, content_type="image/jpeg")

    app = web.Application()
    app.router.add_get("/thumb", thumbnail)
    async with TestServer(app) as server, aiohttp.ClientSession() as session:

        async def get_thumbnail() -> aiohttp.ClientResponse:
            return await session.get(server.make_url("/thumb"))

        camera = _front_door(dl, None)
        camera.get_thumbnail = get_thumbnail

        assert await dl.get_camera_snapshot("Front Door") is None

        # The server really did hand over a 200 with exactly those bytes.
        response = await get_thumbnail()
        assert response.status == 200
        assert await response.read() == short


async def test_the_security_feed_route_never_sends_an_image_that_ends_early(
    dl: BlinkDownloader, db
) -> None:
    """The whole chain as the browser meets it: the route, the downloader and
    blinkpy's cache."""
    whole = whole_jpeg()
    camera = _front_door(dl, cut_short(whole))
    server = MediaServer(db=db, port=0, get_camera_snapshot=dl.get_camera_snapshot)
    client = TestClient(TestServer(server._build_app()))
    await client.start_server()
    try:
        damaged = await client.get("/api/security-feed/snapshot/Front%20Door")
        assert damaged.status == 404

        camera.image_from_cache = whole
        good = await client.get("/api/security-feed/snapshot/Front%20Door")
        assert good.status == 200
        assert good.headers["Content-Type"] == "image/jpeg"
        assert await good.read() == whole
    finally:
        await client.close()


# ---------------------------------------------------------------------------
# refresh_camera_state
# ---------------------------------------------------------------------------


async def test_refresh_camera_state_returns_false_before_connect(
    dl: BlinkDownloader,
) -> None:
    assert dl._blink is None
    assert await dl.refresh_camera_state() is False


async def test_refresh_camera_state_calls_blink_refresh(dl: BlinkDownloader) -> None:
    fake_blink = MagicMock()
    fake_blink.refresh = AsyncMock(return_value=True)
    dl._blink = fake_blink

    result = await dl.refresh_camera_state()

    assert result is True
    fake_blink.refresh.assert_awaited_once_with()


def test_stale_last_records_check_ignores_empty_history(dl: BlinkDownloader) -> None:
    camera = MagicMock()
    camera.name = "New Name"
    camera.sync.last_records = {}
    dl._blink = MagicMock(cameras=CaseInsensitiveDict({"New Name": camera}))

    assert dl._has_stale_camera_last_records() is False


async def test_refresh_camera_state_rebuilds_topology_for_stale_last_records(
    dl: BlinkDownloader,
) -> None:
    sync = MagicMock()
    sync.last_records = {"Old Name": [{"clip": "/old-clip"}]}
    camera = MagicMock()
    camera.name = "New Name"
    camera.sync = sync
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Sync Module": sync})
    fake_blink.cameras = CaseInsensitiveDict({"New Name": camera})
    fake_blink.refresh = AsyncMock(return_value=True)

    async def rebuild_topology() -> bool:
        fake_blink.sync["Sync Module"] = sync
        fake_blink.cameras["New Name"] = camera
        sync.last_records = {"New Name": []}
        return True

    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink
    dl._last_topology_refresh = time.monotonic()
    dl._camera_refresh_skip_warned = True

    assert await dl.refresh_camera_state() is True

    fake_blink.setup_post_verify.assert_awaited_once_with()
    fake_blink.refresh.assert_awaited_once_with()
    assert dl._camera_refresh_skip_warned is False


async def test_refresh_camera_state_skips_blink_refresh_until_topology_recovers(
    dl: BlinkDownloader, caplog: pytest.LogCaptureFixture
) -> None:
    sync = MagicMock()
    sync.last_records = {"Old Name": [{"clip": "/old-clip"}]}
    camera = MagicMock()
    camera.name = "New Name"
    camera.sync = sync
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Sync Module": sync})
    fake_blink.cameras = CaseInsensitiveDict({"New Name": camera})
    fake_blink.refresh = AsyncMock(return_value=True)
    fake_blink.setup_post_verify = AsyncMock(return_value=False)
    dl._blink = fake_blink
    dl._last_topology_refresh = time.monotonic()

    with caplog.at_level("WARNING"):
        assert await dl.refresh_camera_state() is False
        assert await dl.refresh_camera_state() is False

    assert fake_blink.setup_post_verify.await_count == 2
    fake_blink.refresh.assert_not_awaited()
    assert caplog.text.count("Skipping Blink camera-state refresh") == 1


async def test_process_camera_renames_moves_outgoing_name_first(
    dl: BlinkDownloader,
) -> None:
    callback = AsyncMock()
    dl._on_camera_renamed = callback

    await dl._process_camera_renames(
        {("Inside House 2", "Inside Car"), ("Inside Car", "Driveway 2")}
    )

    assert [call.args for call in callback.await_args_list] == [
        ("Inside Car", "Driveway 2"),
        ("Inside House 2", "Inside Car"),
    ]


async def test_refresh_device_topology_replaces_removed_and_added_devices(
    dl: BlinkDownloader,
) -> None:
    """A module swap must remove stale maps and expose newly onboarded cameras."""
    old_sync = CaseInsensitiveDict({"Old Sync": object()})
    old_cameras = CaseInsensitiveDict({"Old Camera": object()})
    fake_blink = MagicMock()
    fake_blink.sync = old_sync
    fake_blink.cameras = old_cameras
    new_sync = MagicMock(available=True)
    new_sync.cameras = CaseInsensitiveDict()
    new_sync.network_id = "20"

    async def rebuild_topology() -> bool:
        fake_blink.sync["XR+"] = new_sync
        fake_blink.cameras["Outdoor 4 Front"] = object()
        fake_blink.cameras["Outdoor 4 Side"] = object()
        return True

    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink
    dl._last_topology_refresh = 0

    assert await dl._refresh_device_topology(force=True) is True

    assert list(fake_blink.sync) == ["XR+"]
    assert list(fake_blink.cameras) == ["Outdoor 4 Front", "Outdoor 4 Side"]
    fake_blink.setup_post_verify.assert_awaited_once_with()


async def test_refresh_device_topology_reports_camera_rename_by_stable_id(
    dl: BlinkDownloader,
) -> None:
    old_camera = MagicMock(camera_id="100")
    new_camera = MagicMock(camera_id="100")
    old_cameras = CaseInsensitiveDict({"Front Door": old_camera})
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict()
    fake_blink.cameras = old_cameras

    async def rebuild_topology() -> bool:
        fake_blink.cameras["Entryway"] = new_camera
        return True

    callback = AsyncMock()
    dl._on_camera_renamed = callback
    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True

    callback.assert_awaited_once_with("Front Door", "Entryway")


async def test_refresh_device_topology_uses_persisted_identity_after_restart(
    dl: BlinkDownloader, tmp_path: Path
) -> None:
    new_camera = MagicMock(camera_id="100")
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict()
    fake_blink.cameras = CaseInsensitiveDict()

    async def rebuild_topology() -> bool:
        fake_blink.cameras["Entryway"] = new_camera
        return True

    callback = AsyncMock()
    dl._known_camera_identities = {"Front Door": "camera_id:100"}
    dl._on_camera_renamed = callback
    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink
    identity_file = tmp_path / "camera_identities.json"

    with patch("blink_downloader.downloader.CAMERA_IDENTITIES_FILE", identity_file):
        assert await dl._refresh_device_topology(force=True) is True

    callback.assert_awaited_once_with("Front Door", "Entryway")
    assert json.loads(identity_file.read_text()) == {"Entryway": "camera_id:100"}


def test_camera_topology_changes_detects_persisted_replacement(
    dl: BlinkDownloader,
) -> None:
    dl._known_camera_identities = {"Front Door": "camera_id:old"}
    new_camera = MagicMock(camera_id="new")

    renames, replacements, identities = dl._camera_topology_changes(
        CaseInsensitiveDict(), CaseInsensitiveDict({"Front Door": new_camera})
    )

    assert not renames
    assert replacements == {"Front Door"}
    assert identities == {"Front Door": "camera_id:new"}


def test_camera_topology_changes_ignores_unchanged_and_removed_cameras(
    dl: BlinkDownloader,
) -> None:
    """A steady-state camera (same identity as last known) is neither a
    rename nor a replacement, and a camera that's simply gone from the
    account (its identity isn't anywhere in the current topology) is not a
    rename either -- both must be safe no-ops against persisted identities.
    """
    dl._known_camera_identities = {
        "Front Door": "camera_id:same",
        "Removed Camera": "camera_id:gone",
    }
    same_camera = MagicMock(camera_id="same")

    renames, replacements, identities = dl._camera_topology_changes(
        CaseInsensitiveDict(), CaseInsensitiveDict({"Front Door": same_camera})
    )

    assert not renames
    assert not replacements
    assert identities == {"Front Door": "camera_id:same"}


def test_load_camera_identities_reads_and_filters_persisted_file(
    tmp_path: Path,
) -> None:
    identities_file = tmp_path / "camera_identities.json"
    identities_file.write_text(
        json.dumps({"Front Door": "camera_id:100", "": "camera_id:ignored", "Bad": ""})
    )
    with patch("blink_downloader.downloader.CAMERA_IDENTITIES_FILE", identities_file):
        assert BlinkDownloader._load_camera_identities() == {
            "Front Door": "camera_id:100"
        }


def test_load_camera_identities_handles_invalid_files(tmp_path: Path) -> None:
    identities_file = tmp_path / "camera_identities.json"
    identities_file.write_text("{invalid")
    with patch("blink_downloader.downloader.CAMERA_IDENTITIES_FILE", identities_file):
        assert BlinkDownloader._load_camera_identities() == {}

    identities_file.write_text("[]")
    with patch("blink_downloader.downloader.CAMERA_IDENTITIES_FILE", identities_file):
        assert BlinkDownloader._load_camera_identities() == {}


def test_save_camera_identities_failure_keeps_the_known_identities(
    dl: BlinkDownloader, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A failed write is logged, and the in-memory identities stay as they
    were rather than getting ahead of what is on disk."""
    dl._known_camera_identities = {"Front Door": "camera_id:100"}
    with (
        patch(
            "blink_downloader.downloader.CAMERA_IDENTITIES_FILE",
            tmp_path / "missing" / "camera_identities.json",
        ),
        caplog.at_level("WARNING"),
    ):
        dl._save_camera_identities({"Front Door": "camera_id:200"})
    assert dl._known_camera_identities == {"Front Door": "camera_id:100"}
    assert "Could not save Blink camera identities" in caplog.text


async def test_refresh_device_topology_logs_camera_rename_migration_failure(
    dl: BlinkDownloader, caplog: pytest.LogCaptureFixture
) -> None:
    old_camera = MagicMock(camera_id="100")
    new_camera = MagicMock(camera_id="100")
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": old_camera})

    async def rebuild_topology() -> bool:
        fake_blink.cameras["Entryway"] = new_camera
        return True

    dl._on_camera_renamed = AsyncMock(side_effect=RuntimeError("disk full"))
    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    with caplog.at_level("ERROR"):
        assert await dl._refresh_device_topology(force=True) is True

    assert "Could not migrate state" in caplog.text
    assert dl._pending_camera_renames == {("Front Door", "Entryway")}

    retry_callback = AsyncMock()
    dl._on_camera_renamed = retry_callback
    fake_blink.setup_post_verify = AsyncMock(return_value=True)
    assert await dl._refresh_device_topology(force=True) is True
    retry_callback.assert_awaited_once_with("Front Door", "Entryway")
    assert not dl._pending_camera_renames


async def test_refresh_device_topology_ignores_rename_without_callback(
    dl: BlinkDownloader,
) -> None:
    old_camera = MagicMock(camera_id="100")
    new_camera = MagicMock(camera_id="100")
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": old_camera})

    async def rebuild_topology() -> bool:
        fake_blink.cameras["Entryway"] = new_camera
        return True

    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True


async def test_refresh_device_topology_detects_same_name_camera_replacement(
    dl: BlinkDownloader,
) -> None:
    old_camera = MagicMock(camera_id="old-camera")
    new_camera = MagicMock(camera_id="new-camera")
    old_sync = MagicMock()
    old_sync.cameras = CaseInsensitiveDict({"Front Door": old_camera})
    new_sync = MagicMock(available=True, network_id="20")
    new_sync.cameras = CaseInsensitiveDict({"Front Door": new_camera})
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Sync Module 2": old_sync})
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": old_camera})

    async def rebuild_topology() -> bool:
        fake_blink.sync["XR+"] = new_sync
        fake_blink.cameras["Front Door"] = new_camera
        return True

    callback = AsyncMock()
    dl._on_camera_replaced = callback
    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True

    assert fake_blink.sync == CaseInsensitiveDict({"XR+": new_sync})
    assert fake_blink.cameras["Front Door"] is new_camera
    callback.assert_awaited_once_with("Front Door")


async def test_refresh_device_topology_logs_replacement_reset_failure(
    dl: BlinkDownloader, caplog: pytest.LogCaptureFixture
) -> None:
    old_camera = MagicMock(camera_id="old-camera")
    new_camera = MagicMock(camera_id="new-camera")
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": old_camera})

    async def rebuild_topology() -> bool:
        fake_blink.cameras["Front Door"] = new_camera
        return True

    dl._on_camera_replaced = AsyncMock(side_effect=RuntimeError("database down"))
    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    with caplog.at_level("ERROR"):
        assert await dl._refresh_device_topology(force=True) is True

    assert "Could not reset state for replaced camera" in caplog.text


async def test_refresh_device_topology_skips_replacement_when_identity_is_same(
    dl: BlinkDownloader,
) -> None:
    old_camera = MagicMock(camera_id="same-camera")
    new_camera = MagicMock(camera_id="same-camera")
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": old_camera})

    async def rebuild_topology() -> bool:
        fake_blink.cameras["Front Door"] = new_camera
        return True

    callback = AsyncMock()
    dl._on_camera_replaced = callback
    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True
    callback.assert_not_awaited()


async def test_refresh_device_topology_skips_replacement_migration_without_callback(
    dl: BlinkDownloader,
) -> None:
    old_camera = MagicMock(camera_id="old-camera")
    new_camera = MagicMock(camera_id="new-camera")
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": old_camera})

    async def rebuild_topology() -> bool:
        fake_blink.cameras["Front Door"] = new_camera
        return True

    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True
    assert not dl._pending_camera_replacements


async def test_refresh_device_topology_retains_cameras_for_offline_sync(
    dl: BlinkDownloader,
) -> None:
    """An unreachable module is retained, not mistaken for removed hardware."""
    old_camera = MagicMock()
    old_camera.network_id = "10"
    old_sync = MagicMock()
    old_sync.cameras = CaseInsensitiveDict({"Front Door": old_camera})
    old_cameras = CaseInsensitiveDict({"Front Door": old_camera})
    current_sync = MagicMock(available=False, status="offline", network_id="10")
    current_sync.cameras = CaseInsensitiveDict()
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Sync Module": old_sync})
    fake_blink.cameras = old_cameras

    async def rebuild_topology() -> bool:
        fake_blink.sync["Sync Module"] = current_sync
        return True

    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True

    assert fake_blink.sync["Sync Module"] is current_sync
    assert fake_blink.cameras["Front Door"] is old_camera
    assert current_sync.cameras["Front Door"] is old_camera
    assert old_camera.sync is current_sync
    assert old_camera.network_id == "10"


async def test_refresh_device_topology_retains_cameras_for_offline_status(
    dl: BlinkDownloader,
) -> None:
    """The sync status remains authoritative even when initialization completed."""
    old_camera = MagicMock()
    old_sync = MagicMock()
    old_sync.cameras = CaseInsensitiveDict({"Front Door": old_camera})
    current_sync = MagicMock(available=True, status="offline", network_id="10")
    current_sync.cameras = CaseInsensitiveDict()
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Sync Module": old_sync})
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": old_camera})

    async def rebuild_topology() -> bool:
        fake_blink.sync["Sync Module"] = current_sync
        return True

    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True
    assert fake_blink.cameras["Front Door"] is old_camera


async def test_refresh_device_topology_keeps_camera_reported_offline_by_blinkpy(
    dl: BlinkDownloader,
) -> None:
    """An offline camera returned by blinkpy remains in the current topology."""
    offline_camera = MagicMock(status="offline")
    current_sync = MagicMock(available=True, status="online", network_id="10")
    current_sync.cameras = CaseInsensitiveDict({"Front Door": offline_camera})
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict()
    fake_blink.cameras = CaseInsensitiveDict()

    async def rebuild_topology() -> bool:
        fake_blink.sync["Sync Module"] = current_sync
        fake_blink.cameras["Front Door"] = offline_camera
        return True

    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True
    assert fake_blink.cameras["Front Door"].status == "offline"


async def test_refresh_device_topology_skips_non_mapping_camera_state(
    dl: BlinkDownloader,
) -> None:
    """Malformed blinkpy state must not make reconciliation fail."""
    old_sync = MagicMock()
    old_sync.cameras = object()
    current_sync = MagicMock(available=False, status="offline", network_id="10")
    current_sync.cameras = CaseInsensitiveDict()
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Sync Module": old_sync})
    fake_blink.cameras = CaseInsensitiveDict()

    async def rebuild_topology() -> bool:
        fake_blink.sync["Sync Module"] = current_sync
        return True

    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True


async def test_refresh_device_topology_does_not_duplicate_retained_camera(
    dl: BlinkDownloader,
) -> None:
    old_camera = MagicMock()
    old_sync = MagicMock()
    old_sync.cameras = CaseInsensitiveDict({"Front Door": old_camera})
    current_sync = MagicMock(available=False, status="offline", network_id="10")
    current_sync.cameras = CaseInsensitiveDict({"Front Door": object()})
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Sync Module": old_sync})
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": object()})

    async def rebuild_topology() -> bool:
        fake_blink.sync["Sync Module"] = current_sync
        return True

    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True
    assert current_sync.cameras["Front Door"] is not old_camera


async def test_refresh_device_topology_removes_camera_missing_from_available_sync(
    dl: BlinkDownloader,
) -> None:
    """An available topology that omits a camera means it was removed."""
    old_camera = MagicMock()
    old_sync = MagicMock()
    old_sync.cameras = CaseInsensitiveDict({"Front Door": old_camera})
    current_sync = MagicMock(available=True, network_id="10")
    current_sync.cameras = CaseInsensitiveDict()
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Sync Module": old_sync})
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": old_camera})

    async def rebuild_topology() -> bool:
        fake_blink.sync["Sync Module"] = current_sync
        return True

    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True
    assert "Front Door" not in fake_blink.cameras


async def test_refresh_device_topology_restores_maps_on_failure(
    dl: BlinkDownloader,
) -> None:
    """A transient discovery failure must not strand the previous devices."""
    old_sync = CaseInsensitiveDict({"Sync Module": object()})
    old_cameras = CaseInsensitiveDict({"Front Door": object()})
    fake_blink = MagicMock()
    fake_blink.sync = old_sync
    fake_blink.cameras = old_cameras
    fake_blink.setup_post_verify = AsyncMock(
        side_effect=ConnectionError("Blink unavailable")
    )
    dl._blink = fake_blink
    dl._last_topology_refresh = 0

    assert await dl._refresh_device_topology(force=True) is False
    assert fake_blink.sync is old_sync
    assert fake_blink.cameras is old_cameras


async def test_refresh_device_topology_returns_false_before_connect(
    dl: BlinkDownloader,
) -> None:
    assert await dl._refresh_device_topology(force=True) is False


async def test_refresh_device_topology_skips_unsupported_blinkpy(
    dl: BlinkDownloader,
) -> None:
    fake_blink = MagicMock()
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is False


async def test_refresh_device_topology_keeps_maps_when_setup_returns_false(
    dl: BlinkDownloader,
) -> None:
    old_sync = CaseInsensitiveDict({"Sync Module": object()})
    old_cameras = CaseInsensitiveDict({"Front Door": object()})
    fake_blink = MagicMock()
    fake_blink.sync = old_sync
    fake_blink.cameras = old_cameras
    fake_blink.setup_post_verify = AsyncMock(return_value=False)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is False
    assert fake_blink.sync is old_sync
    assert fake_blink.cameras is old_cameras


async def test_refresh_device_topology_reraises_auth_failures(
    dl: BlinkDownloader,
) -> None:
    old_sync = CaseInsensitiveDict({"Sync Module": object()})
    old_cameras = CaseInsensitiveDict({"Front Door": object()})
    fake_blink = MagicMock()
    fake_blink.sync = old_sync
    fake_blink.cameras = old_cameras
    fake_blink.setup_post_verify = AsyncMock(
        side_effect=TokenRefreshFailed("refresh failed")
    )
    dl._blink = fake_blink

    with pytest.raises(TokenRefreshFailed):
        await dl._refresh_device_topology(force=True)
    assert fake_blink.sync is old_sync
    assert fake_blink.cameras is old_cameras


async def test_refresh_device_topology_logs_when_devices_are_unchanged(
    dl: BlinkDownloader,
) -> None:
    fake_blink = MagicMock()
    fake_blink.sync = CaseInsensitiveDict({"Sync Module": object()})
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": object()})

    async def rebuild_topology() -> bool:
        fake_blink.sync["Sync Module"] = object()
        fake_blink.cameras["Front Door"] = object()
        return True

    fake_blink.setup_post_verify = AsyncMock(side_effect=rebuild_topology)
    dl._blink = fake_blink

    assert await dl._refresh_device_topology(force=True) is True


async def test_refresh_camera_state_returns_false_when_blink_declines(
    dl: BlinkDownloader,
) -> None:
    """blinkpy's own Throttle/refresh_rate can make refresh() a no-op that
    returns False — not an error, just "too soon since the last one"."""
    fake_blink = MagicMock()
    fake_blink.refresh = AsyncMock(return_value=False)
    dl._blink = fake_blink

    assert await dl.refresh_camera_state() is False


async def test_refresh_camera_state_swallows_non_auth_fatal_exceptions(
    dl: BlinkDownloader, caplog: pytest.LogCaptureFixture
) -> None:
    """A transient failure here must not block the rest of the poll cycle
    (clip downloading, archiving, ...) — only report it and move on."""
    fake_blink = MagicMock()
    fake_blink.refresh = AsyncMock(side_effect=ConnectionResetError("reset"))
    dl._blink = fake_blink

    with caplog.at_level("WARNING"):
        result = await dl.refresh_camera_state()

    assert result is False
    assert "reset" in caplog.text


@pytest.mark.parametrize(
    "exc",
    [
        TokenRefreshFailed("refresh failed"),
        LoginError("login failed"),
        UnauthorizedError("unauthorized"),
    ],
    ids=["TokenRefreshFailed", "LoginError", "UnauthorizedError"],
)
async def test_refresh_camera_state_reraises_auth_fatal_exceptions(
    dl: BlinkDownloader, caplog: pytest.LogCaptureFixture, exc: Exception
) -> None:
    """Unlike a generic/transient failure, this means the whole session is
    broken and must propagate so app.py's poll loop can reconnect."""
    fake_blink = MagicMock()
    fake_blink.refresh = AsyncMock(side_effect=exc)
    dl._blink = fake_blink

    with caplog.at_level("WARNING"), pytest.raises(type(exc)):
        await dl.refresh_camera_state()


# ---------------------------------------------------------------------------
# A stale local-storage manifest is asked for again once (BCD-64)
# ---------------------------------------------------------------------------


async def _ask(sync, full=False):
    await BlinkDownloader._request_manifest(sync, full)


def _blinkpy_sync(manifests):
    """A real blinkpy sync module whose requests answer with each of *manifests*
    (``(id, clips)``, or ``None`` for a request that fails).
    """
    blink = MagicMock()
    blink.account_id = 1
    blink.urls.base_url = "https://blink.invalid"
    sync = BlinkSyncModule(blink, "Net", 2, [])
    sync.sync_id = 3
    sync._local_storage["status"] = True
    sync._names_table = {"Patio": "Patio"}
    answers = []
    for manifest in manifests:
        answers.append({"id": "request"} if manifest else None)
        if manifest:
            number, clip_ids = manifest
            answers.append(
                {
                    "manifest_id": number,
                    "clips": [
                        {
                            "id": clip_id,
                            "camera_name": "Patio",
                            # The same second for all, which blinkpy takes as equal.
                            "created_at": "2026-12-01T08:00:00+00:00",
                            "size": 10,
                        }
                        for clip_id in clip_ids
                    ],
                }
            )
    sync.poll_local_storage_manifest = AsyncMock(side_effect=answers)
    return sync


def _listed(sync):
    return sorted(
        (item.id, item.url().split("/manifest/")[1].split("/")[0])
        for item in sync._local_storage["manifest"]
    )


async def test_a_new_manifest_replaces_the_id_and_drops_removed_clips(caplog):
    sync = _blinkpy_sync([(101, [1, 2]), (102, [2, 3])])

    await _ask(sync)
    assert _listed(sync) == [(1, "101"), (2, "101")]

    caplog.clear()
    with caplog.at_level(logging.INFO):
        await _ask(sync)

    assert _listed(sync) == [(2, "102"), (3, "102")]
    assert "Found 1 new clip(s)" in caplog.text


async def test_a_manifest_that_cannot_be_read_keeps_what_was_known():
    sync = _blinkpy_sync([(101, [1, 2]), None])
    await _ask(sync)

    await _ask(sync)

    assert _listed(sync) == [(1, "101"), (2, "101")]


async def test_a_failed_manifest_request_keeps_what_was_known():
    sync = _blinkpy_sync([(101, [1])])
    await _ask(sync)
    sync.poll_local_storage_manifest = AsyncMock(side_effect=TimeoutError)

    with pytest.raises(TimeoutError):
        await _ask(sync, full=True)

    assert _listed(sync) == [(1, "101")]
    assert sync._local_storage["status"] is True


async def test_a_module_with_no_set_of_clips_is_still_asked():
    sync = SimpleNamespace(update_local_storage_manifest=AsyncMock())

    await _ask(sync)

    sync.update_local_storage_manifest.assert_awaited_once_with()
    assert not hasattr(sync, "_local_storage")


def _stale_sync(first_stale, results):
    """A sync module whose manifest is stale after each call, per ``results``.

    ``results`` is the list of ``manifest_stale`` values left behind by
    successive ``update_local_storage_manifest`` calls (an exception instance
    is raised instead).
    """
    item = MagicMock()
    item.id = 1
    sync = MagicMock()
    sync.local_storage = True
    sync._local_storage = {"manifest": {item}, "manifest_stale": first_stale}
    outcomes = list(results)

    async def update():
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        if outcome is False:
            sync._local_storage["manifest"].add(item)
        sync._local_storage["manifest_stale"] = outcome

    sync.update_local_storage_manifest = AsyncMock(side_effect=update)
    return sync


async def test_a_stale_manifest_is_requested_again_once_and_used(dl, monkeypatch):
    monkeypatch.setattr("blink_downloader.downloader._MANIFEST_RETRY_DELAY_SECONDS", 0)
    sync = _stale_sync(True, [True, False])
    manifest = await dl._refresh_local_storage_manifest("Net", sync)
    assert manifest == sync._local_storage["manifest"]
    assert sync.update_local_storage_manifest.await_count == 2


async def test_a_manifest_that_stays_stale_is_a_warning_not_a_third_ask(
    dl, monkeypatch, caplog
):
    monkeypatch.setattr("blink_downloader.downloader._MANIFEST_RETRY_DELAY_SECONDS", 0)
    sync = _stale_sync(True, [True, True])
    with caplog.at_level(logging.WARNING):
        await dl._refresh_local_storage_manifest("Net", sync)
    assert sync.update_local_storage_manifest.await_count == 2
    assert "did not give a fresh local-storage manifest" in caplog.text


async def test_a_fresh_manifest_is_not_asked_for_twice(dl):
    sync = _stale_sync(False, [False])
    await dl._refresh_local_storage_manifest("Net", sync)
    assert sync.update_local_storage_manifest.await_count == 1


async def test_a_failure_while_asking_again_skips_the_sync_module(
    dl, monkeypatch, caplog
):
    monkeypatch.setattr("blink_downloader.downloader._MANIFEST_RETRY_DELAY_SECONDS", 0)
    sync = _stale_sync(True, [True, RuntimeError("boom")])
    with caplog.at_level(logging.WARNING):
        assert await dl._refresh_local_storage_manifest("Net", sync) is None
    assert "Could not refresh local-storage manifest" in caplog.text


async def test_an_auth_failure_while_asking_again_propagates(dl, monkeypatch):
    monkeypatch.setattr("blink_downloader.downloader._MANIFEST_RETRY_DELAY_SECONDS", 0)
    sync = _stale_sync(True, [True, UnauthorizedError("no")])
    with pytest.raises(UnauthorizedError):
        await dl._refresh_local_storage_manifest("Net", sync)


def test_blinkpys_stale_manifest_error_is_logged_as_info(caplog):
    logger = logging.getLogger("blinkpy.sync_module")
    with caplog.at_level(logging.INFO, logger="blinkpy.sync_module"):
        logger.error(
            "Could not extract manifest ID from response: %s",
            {"message": "Manifest stale, please rerequest", "code": 2102},
        )
        logger.error("Could not extract manifest request ID from response: %s", None)
    stale, other = caplog.records
    assert stale.levelno == logging.INFO
    assert other.levelno == logging.ERROR


async def test_two_fa_prompt_tells_the_app_before_waiting(
    base_config, storage, tracker, tmp_path
):
    """The person is told while there is still time to enter the code."""
    code_file = tmp_path / "2fa.txt"
    told: list[str] = []

    async def _told() -> None:
        told.append(downloader.auth_state)
        code_file.write_text("123456")

    base_config.two_fa_timeout = 30.0
    downloader = BlinkDownloader(
        base_config, storage, tracker, on_two_fa_required=_told
    )
    downloader._blink = AsyncMock()

    with patch("blink_downloader.downloader.TWO_FA_FILE", code_file):
        await downloader._handle_2fa()

    assert told == ["needs_2fa"]


async def test_download_batch_reports_progress_for_each_clip(
    base_config, storage, tracker, sample_clip
):
    """A long batch keeps /health from calling the poll loop stuck."""
    beats: list[int] = []
    downloader = BlinkDownloader(
        base_config, storage, tracker, on_progress=lambda: beats.append(1)
    )
    clips = [{**sample_clip, "id": 1}, {**sample_clip, "id": 2}]
    outcomes = [{"id": "1"}, RuntimeError("download failed")]

    async def _fake_download(_clip, _semaphore):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    with patch.object(downloader, "_download_clip", side_effect=_fake_download):
        results = await downloader._download_batch(clips)

    assert len(results) == 1
    assert len(beats) == 2


async def test_local_storage_download_reports_progress_for_each_clip(
    base_config, storage, tracker
):
    beats: list[int] = []
    downloader = BlinkDownloader(
        base_config, storage, tracker, on_progress=lambda: beats.append(1)
    )
    items = {MagicMock(id=1), MagicMock(id=2)}

    with patch.object(
        downloader, "_download_local_storage_item", AsyncMock(return_value=None)
    ):
        await downloader._download_local_storage_manifest(items, [])

    assert len(beats) == 2


# ---------------------------------------------------------------------------
# Clips whose file names render alike (BCD-190)
# ---------------------------------------------------------------------------


def _coarse_downloader(base_config, tracker, tmp_path, db=None):
    """A downloader whose filename_format names a day's clips alike, with a
    stand-in network that answers each URL with that URL as the video."""
    storage = StorageManager(
        base_path=tmp_path / "clips",
        max_storage_gb=10,
        retention_days=30,
        organize_by_camera=True,
        organize_by_date=True,
        filename_format="{camera}_{date}",
    )
    dl = BlinkDownloader(base_config, storage, tracker, db)

    async def stream(url: str, dest: Path) -> int:
        await asyncio.sleep(0)
        dest.write_bytes(url.encode())
        return len(url)

    dl._stream_to_file = stream  # type: ignore[method-assign]
    return dl


def _day_clip(clip_id: int, hour: int) -> dict:
    return {
        "id": clip_id,
        "device_name": "Front Door",
        "media": f"http://blink.test/{clip_id}.mp4",
        "created_at": f"2024-06-15T{hour:02d}:00:00+00:00",
        "duration": 5,
    }


async def test_clips_with_one_file_name_are_all_downloaded(
    base_config, tracker, tmp_path, db
):
    dl = _coarse_downloader(base_config, tracker, tmp_path, db)

    results = await dl._download_batch(
        [_day_clip(1, 8), _day_clip(2, 9), _day_clip(3, 10)]
    )

    # The clips are downloaded side by side, so any one of them may be first
    # to the plain name; each of the others carries its own ID.
    plain = "Front_Door_2024-06-15.mp4"
    names = {r["id"]: Path(r["path"]).name for r in results}
    assert sorted(names) == ["1", "2", "3"]
    assert list(names.values()).count(plain) == 1
    for clip_id, name in names.items():
        assert name in (plain, f"Front_Door_2024-06-15_id{clip_id}.mp4")
    for result in results:
        assert (
            Path(result["path"]).read_bytes().endswith(f"{result['id']}.mp4".encode())
        )
        row = await db.get_clip(result["id"])
        assert row is not None
        assert row["file_path"] == result["path"]


@pytest.mark.parametrize("keep_library", [True, False])
async def test_clips_already_on_disk_are_not_kept_twice_after_a_tracker_reset(
    base_config, tmp_path, db, keep_library
):
    """With the library's records no clip is fetched again; without them (a
    reinstall) a fetched clip that matches the file on disk is dropped."""
    clips = [_day_clip(1, 8), _day_clip(2, 9)]
    first = _coarse_downloader(
        base_config, ClipTracker(tmp_path / "one.json"), tmp_path, db
    )
    await first._download_batch(clips)

    again = _coarse_downloader(
        base_config,
        ClipTracker(tmp_path / "two.json"),
        tmp_path,
        db if keep_library else None,
    )
    results = await again._download_batch(clips)

    assert [r.get("skipped") for r in results] == [True, True]
    assert len(list((tmp_path / "clips").rglob("*.mp4"))) == 2
    assert again._tracker.is_downloaded("1")
    assert again._tracker.is_downloaded("2")


async def test_local_storage_copy_of_a_cloud_clip_is_not_saved_again(
    base_config, tracker, tmp_path, db
):
    dl = _coarse_downloader(base_config, tracker, tmp_path, db)
    await dl._download_batch([_day_clip(1, 8), _day_clip(2, 9)])
    item = MagicMock()
    item.id = 77
    item.name = "Front Door"
    item.created_at = datetime(2024, 6, 15, 9, tzinfo=UTC)
    item.prepare_download = AsyncMock()

    assert await dl._download_local_storage_item("local_77", item) is None

    item.prepare_download.assert_not_awaited()
    assert tracker.is_downloaded("local_77")
    assert len(list((tmp_path / "clips").rglob("*.mp4"))) == 2


@pytest.mark.parametrize("matches_file_on_disk", [True, False])
async def test_local_storage_clip_beside_an_unrecorded_file_of_its_name(
    base_config, tracker, tmp_path, matches_file_on_disk
):
    dl = _coarse_downloader(base_config, tracker, tmp_path)
    existing = tmp_path / "clips" / "Front_Door" / "2024-06-15"
    existing.mkdir(parents=True)
    (existing / "Front_Door_2024-06-15.mp4").write_bytes(b"video")

    async def download_video(_blink, path: str, **_kwargs) -> bool:
        Path(path).write_bytes(b"video" if matches_file_on_disk else b"another")
        return True

    item = MagicMock()
    item.id = 77
    item.name = "Front Door"
    item.size = 5
    item.created_at = datetime(2024, 6, 15, 9, tzinfo=UTC)
    item.prepare_download = AsyncMock()
    item.download_video = download_video
    dl._blink = MagicMock()

    with patch(
        "blink_downloader.downloader.probe_clip_duration", AsyncMock(return_value=5)
    ):
        result = await dl._download_local_storage_item("local_77", item)

    assert tracker.is_downloaded("local_77")
    files = sorted(f.name for f in existing.iterdir())
    if matches_file_on_disk:
        assert result is None
        assert files == ["Front_Door_2024-06-15.mp4"]
    else:
        assert result is not None
        assert files == [
            "Front_Door_2024-06-15.mp4",
            "Front_Door_2024-06-15_idlocal_77.mp4",
        ]


async def test_a_failed_download_leaves_its_file_name_free(
    base_config, tracker, tmp_path
):
    dl = _coarse_downloader(base_config, tracker, tmp_path)
    stream = dl._stream_to_file
    dl._stream_to_file = AsyncMock(return_value=None)  # type: ignore[method-assign]
    assert await dl._download_clip(_day_clip(1, 8), asyncio.Semaphore(1)) is None

    dl._stream_to_file = stream  # type: ignore[method-assign]
    result = await dl._download_clip(_day_clip(2, 9), asyncio.Semaphore(1))

    assert result is not None
    assert Path(result["path"]).name == "Front_Door_2024-06-15.mp4"


# ---------------------------------------------------------------------------
# A full Sync Module USB drive (BCD-209). Real Blink and BlinkSyncModule
# objects; only Blink's HTTP replies are faked, because what matters is what
# blinkpy does with the homescreen's status.
# ---------------------------------------------------------------------------


async def _real_usb_blink(status: str) -> Blink:
    """A real Blink whose one sync module reports *status* for its USB drive."""
    blink = _real_blink({"Home": [("Front", "11", True)]})
    blink.homescreen = {
        "sync_modules": [
            {
                "id": 55,
                "network_id": 100,
                "local_storage_enabled": True,
                "local_storage_compatible": True,
                "local_storage_status": status,
            }
        ]
    }
    sync = blink.sync["Home"]
    sync.sync_id = 55
    sync._names_table = {"Front": "Front"}
    await sync._init_local_storage(55)
    return blink


@pytest.fixture
def usb_replies():
    """Blink's replies to a manifest request for a drive holding one clip."""
    post = AsyncMock(return_value={"id": 9, "network_id": 100})
    manifest = {
        "manifest_id": "m1",
        "clips": [
            {
                "id": "501",
                "camera_name": "Front",
                "created_at": "2026-05-01T12:00:00+00:00",
                "size": "12",
            }
        ],
    }
    video = MagicMock(status=200)
    video.read = AsyncMock(return_value=b"V" * 64)

    async def _get(blink, url, json=True, **kwargs):
        return manifest if json else video

    with (
        patch("blinkpy.api.http_post", post),
        patch("blinkpy.api.http_get", _get),
        patch("blinkpy.api.wait_for_command", AsyncMock(return_value=True)),
    ):
        yield post


async def test_full_usb_drive_is_reported_and_its_clips_still_downloaded(
    dl: BlinkDownloader, usb_replies: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    """blinkpy calls only "active" usable, so a full drive used to be skipped
    with nothing but a DEBUG line."""
    dl._blink = await _real_usb_blink("memory_full")
    sync = dl._blink.sync["Home"]
    assert sync.local_storage is False

    with caplog.at_level(logging.WARNING, logger="blink_downloader.downloader"):
        results = await dl.download_local_storage_clips()

    assert [r["id"] for r in results] == ["local_501"]
    assert "'Home' is full" in caplog.text
    # The override is only for the add-on's own manifest request: blinkpy's
    # flag is left as blinkpy set it.
    assert sync.local_storage is False
    row = dl.get_sync_module_snapshot()[0]
    assert row["local_storage"] is True
    assert row["local_storage_full"] is True


async def test_full_usb_drive_is_warned_about_once_per_episode(
    dl: BlinkDownloader, usb_replies: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    dl._blink = await _real_usb_blink("memory_full")
    caplog.set_level(logging.INFO, logger="blink_downloader.downloader")

    def full_warnings() -> int:
        return sum(
            r.levelno == logging.WARNING and "is full" in r.getMessage()
            for r in caplog.records
        )

    await dl.download_local_storage_clips()
    await dl.download_local_storage_clips()
    assert full_warnings() == 1

    # Blink's next homescreen says the drive was cleared.
    dl._blink.homescreen["sync_modules"][0]["local_storage_status"] = "active"
    await dl.download_local_storage_clips()
    assert "no longer reported full" in caplog.text

    dl._blink.homescreen["sync_modules"][0]["local_storage_status"] = "memory_full"
    await dl.download_local_storage_clips()
    assert full_warnings() == 2


async def test_full_usb_drive_that_refuses_the_manifest_says_so(
    dl: BlinkDownloader, caplog: pytest.LogCaptureFixture
) -> None:
    """Whether Blink lists a full drive's clips is not confirmed, so a refusal
    must still end with the drive reported full and nothing raised."""
    dl._blink = await _real_usb_blink("memory_full")

    with (
        patch("blinkpy.api.http_post", AsyncMock(return_value=None)),
        patch("blinkpy.api.wait_for_command", AsyncMock(return_value=False)),
        patch("blinkpy.helpers.util.sleep", AsyncMock()),
        patch("blinkpy.sync_module.asyncio.sleep", AsyncMock()),
        patch("blink_downloader.downloader.asyncio.sleep", AsyncMock()),
        caplog.at_level(logging.WARNING),
    ):
        assert await dl.download_local_storage_clips() == []

    assert "'Home' is full" in caplog.text
    assert dl._blink.sync["Home"].local_storage is False


@pytest.mark.parametrize("status", ["unavailable", "unplugged", "not_formatted"])
async def test_other_inactive_usb_statuses_are_still_skipped(
    dl: BlinkDownloader,
    usb_replies: AsyncMock,
    caplog: pytest.LogCaptureFixture,
    status: str,
) -> None:
    dl._blink = await _real_usb_blink(status)

    with caplog.at_level(logging.WARNING):
        assert await dl.download_local_storage_clips() == []

    usb_replies.assert_not_awaited()
    assert "is full" not in caplog.text
    row = dl.get_sync_module_snapshot()[0]
    assert row["local_storage"] is False
    assert row["local_storage_full"] is False


@pytest.mark.parametrize(
    "homescreen",
    [None, {}, {"sync_modules": None}, {"sync_modules": ["junk", {"id": 99}]}],
    ids=["none", "empty", "no-list", "other-module"],
)
async def test_usb_drive_is_not_called_full_without_blink_saying_so(
    dl: BlinkDownloader, homescreen: object
) -> None:
    dl._blink = await _real_usb_blink("memory_full")
    dl._blink.homescreen = homescreen

    assert await dl.download_local_storage_clips() == []
    assert dl.get_sync_module_snapshot()[0]["local_storage_full"] is False


async def test_a_sync_less_device_never_counts_as_a_full_drive(
    dl: BlinkDownloader,
) -> None:
    """A Mini's id is not a sync module id, even when the numbers match."""
    dl._blink = _real_mini_blink()
    dl._blink.homescreen = {
        "sync_modules": [{"id": 7, "local_storage_status": "memory_full"}]
    }
    dl._blink.sync["Mini"].sync_id = 7

    assert await dl.download_local_storage_clips() == []
    assert dl.get_sync_module_snapshot()[0]["local_storage_full"] is False


# ---------------------------------------------------------------------------
# USB drive usage in the Sync Module snapshot (BCD-215)
# ---------------------------------------------------------------------------


async def test_usb_drives_are_not_checked_before_connecting(dl: BlinkDownloader):
    dl._blink = None

    await dl.check_usb_drives()

    assert dl.usb_drive_usage() == {}


@pytest.mark.parametrize(
    ("percent", "full", "nearly_full"),
    [(42, False, False), (91, False, True), (99, True, True)],
)
async def test_usb_usage_is_in_the_sync_module_snapshot(
    dl: BlinkDownloader, percent: int, full: bool, nearly_full: bool
) -> None:
    dl._blink = await _real_usb_blink("active")
    body = {"usb_storage_used": percent, "usb_storage_full": full}
    with patch.object(dl._usb, "_request", AsyncMock(return_value=_parse(body))):
        await dl.check_usb_drives()

    row = dl.get_sync_module_snapshot()[0]

    assert row["usb_storage_used"] == percent
    assert row["local_storage_full"] is full
    assert row["local_storage_nearly_full"] is nearly_full
    assert dl.usb_drive_usage() == {"Home": UsbUsage(percent, full)}
    assert [w.sync_id for w in dl.usb_drive_warnings()] == ([55] if nearly_full else [])


async def test_usb_drive_notices_are_tracked(dl: BlinkDownloader) -> None:
    dl._blink = await _real_usb_blink("active")
    replies = [_parse({"usb_storage_used": 95}), _parse({"usb_storage_used": 5})]
    with patch.object(dl._usb, "_request", AsyncMock(side_effect=replies)):
        await dl.check_usb_drives()
        [warning] = dl.usb_drive_warnings()
        dl.usb_drive_warning_sent(warning)
        dl._usb._next_read.clear()
        await dl.check_usb_drives()

    assert dl.usb_drive_ended_warnings() == {55}
    dl.usb_drive_warning_dismissed(55)
    assert dl.usb_drive_ended_warnings() == set()


# ---------------------------------------------------------------------------
# 2FA: an unanswered prompt must not keep sending codes (BCD-194)
# ---------------------------------------------------------------------------


async def _until(condition) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


def test_two_fa_prompts_stay_open_longer_each_time_then_stay_open(dl):
    dl._config.two_fa_timeout = 600.0
    waits = []
    for unanswered in range(4):
        dl._two_fa_unanswered = unanswered
        waits.append(dl._two_fa_prompt_seconds())
    assert waits == [600.0, 3600.0, None, None]


def test_two_fa_second_prompt_is_never_shorter_than_the_first(dl):
    dl._config.two_fa_timeout = 7200.0
    dl._two_fa_unanswered = 1
    assert dl._two_fa_prompt_seconds() == 7200.0


async def test_third_unanswered_prompt_waits_until_a_new_code_is_asked_for(dl):
    dl._blink = AsyncMock()
    dl._config.two_fa_timeout = 0.02
    with patch("blink_downloader.downloader._SECOND_TWO_FA_PROMPT_SECONDS", 0.02):
        for _ in range(2):
            with pytest.raises(TwoFARequired):
                await dl._handle_2fa()

        third = asyncio.create_task(dl._handle_2fa())
        await asyncio.sleep(0.2)
        assert not third.done()
        assert dl.auth_state == "needs_2fa"

        assert dl.request_new_two_fa_code() is True
        assert dl.request_new_two_fa_code() is False  # one press, one code
        with pytest.raises(TwoFARequired, match="asked for"):
            await third

    assert dl.two_fa_prompt == 3
    assert dl._two_fa_prompt_seconds() == 0.02  # asking starts the waits over


async def test_a_code_still_works_on_the_prompt_that_waits(dl):
    dl._blink = AsyncMock()
    dl._blink.send_2fa_code = AsyncMock(return_value=True)
    dl._two_fa_unanswered = 2

    prompt = asyncio.create_task(dl._handle_2fa())
    await _until(lambda: dl._two_fa_waiting)
    dl.submit_two_fa_code("123456")
    await asyncio.wait_for(prompt, 5)

    dl._blink.send_2fa_code.assert_awaited_once_with("123456")
    assert dl._two_fa_unanswered == 0


async def test_a_new_code_asked_for_while_one_is_being_accepted_is_dropped(dl):
    dl._blink = AsyncMock()

    async def _accept(_code):
        assert dl.request_new_two_fa_code() is True
        return True

    dl._blink.send_2fa_code = _accept
    prompt = asyncio.create_task(dl._handle_2fa())
    await _until(lambda: dl._two_fa_waiting)
    dl.submit_two_fa_code("123456")
    await asyncio.wait_for(prompt, 5)

    assert dl._new_code_wanted is False


def test_request_new_two_fa_code_without_a_prompt(dl):
    assert dl.request_new_two_fa_code() is False


async def test_shutting_down_leaves_a_waiting_prompt(dl):
    dl.cancel_two_fa_wait()  # before any prompt: must not raise
    dl._blink = AsyncMock()
    dl._two_fa_unanswered = 2
    dl._two_fa_wait_cancelled = False

    prompt = asyncio.create_task(dl._handle_2fa())
    await _until(lambda: dl._two_fa_waiting)
    dl.cancel_two_fa_wait()
    with pytest.raises(TwoFARequired):
        await asyncio.wait_for(prompt, 1)

    assert dl._two_fa_unanswered == 2  # not a code nobody answered


async def test_signing_in_for_a_new_code_keeps_the_prompt_on_screen(dl):
    states = []

    async def _start():
        states.append(dl.auth_state)
        raise BlinkTwoFARequiredError

    mock_blink = AsyncMock()
    mock_blink.start = _start
    mock_blink.account_id = 7
    mock_blink.auth = MagicMock()
    dl._handle_2fa = AsyncMock()
    dl._two_fa_unanswered = 1
    dl._new_code_wanted = True
    dl.auth_state = "needs_2fa"

    with (
        patch("blink_downloader.downloader.Blink", return_value=mock_blink),
        patch("blink_downloader.downloader.SignInAuth"),
    ):
        await dl.connect()
        assert states == ["needs_2fa"]
        assert dl._two_fa_unanswered == 0  # signed in
        await dl.connect()
    await dl.disconnect()

    assert states == ["needs_2fa", "authenticating"]


async def test_backfill_gives_up_on_a_video_that_cannot_be_thumbnailed(dl, tmp_path):
    """Broken videos that sort first must not fill every batch for good."""
    dl._config.download_thumbnails = True
    broken = tmp_path / "a-broken.mp4"
    broken.write_bytes(b"junk")
    good = tmp_path / "b-good.mp4"
    good.write_bytes(b"video")
    dl._db = AsyncMock()
    # A new set each time, as the library gives.
    dl._db.get_all_file_paths.side_effect = lambda: {str(broken), str(good)}

    async def fake_thumbnail(video: Path, thumb: Path) -> bool:
        if video == broken:
            return False
        thumb.write_bytes(b"jpg")
        return True

    with patch.object(dl, "_generate_thumbnail", side_effect=fake_thumbnail) as gen:
        for _ in range(3):
            assert await dl.backfill_thumbnails(1) == 0
        assert await dl.backfill_thumbnails(1) == 1
        assert gen.await_count == 4
        assert await dl.backfill_thumbnails(1) == 0
        assert gen.await_count == 4

        # Written again, the file gets fresh attempts.
        broken.write_bytes(b"a different video")
        for _ in range(4):
            await dl.backfill_thumbnails(1)
        assert gen.await_count == 7


async def test_backfill_makes_the_thumbnails_once_a_full_disk_has_room(
    dl, tmp_path, monkeypatch
):
    """A passing problem must not skip good videos until a restart (BCD-294)."""
    dl._config.download_thumbnails = True
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    thumb = video.with_suffix(".jpg")
    dl._db = AsyncMock()
    dl._db.get_all_file_paths.side_effect = lambda: {str(video)}
    full = True

    async def ffmpeg(*args: str, **_kwargs: object) -> AsyncMock:
        # A full disk still leaves the start of a file behind.
        thumb.write_bytes(b"\xff\xd8" if full else b"\xff\xd8\xff\xd9")
        return AsyncMock(returncode=1 if full else 0)

    monkeypatch.setattr(
        "blink_downloader.downloader.asyncio.create_subprocess_exec", ffmpeg
    )
    for _ in range(4):
        assert await dl.backfill_thumbnails(5) == 0
    assert not thumb.exists()

    full = False
    assert await dl.backfill_thumbnails(5) == 0  # passed over for now
    monkeypatch.setattr("blink_downloader.downloader._THUMBNAIL_RETRY_SECONDS", 0.0)
    assert await dl.backfill_thumbnails(5) == 1
    assert thumb.read_bytes() == b"\xff\xd8\xff\xd9"


@pytest.mark.parametrize("written", [None, b""])
async def test_generate_thumbnail_needs_a_picture_from_ffmpeg(dl, tmp_path, written):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    thumb = tmp_path / "clip.jpg"

    async def wait() -> int:
        if written is not None:
            thumb.write_bytes(written)
        return 0

    mock_proc = AsyncMock(returncode=0)
    mock_proc.wait = wait

    with patch(
        "blink_downloader.downloader.asyncio.create_subprocess_exec",
        AsyncMock(return_value=mock_proc),
    ):
        assert await dl._generate_thumbnail(video, thumb) is False

    assert not thumb.exists()


async def test_backfill_forgets_a_failure_once_the_thumbnail_is_made(dl, tmp_path):
    dl._config.download_thumbnails = True
    video = tmp_path / "slow.mp4"
    video.write_bytes(b"video")
    dl._db = AsyncMock()
    dl._db.get_all_file_paths.return_value = {str(video)}

    with patch.object(dl, "_generate_thumbnail", side_effect=[False, True]):
        assert await dl.backfill_thumbnails(5) == 0
        assert await dl.backfill_thumbnails(5) == 1

    assert dl._thumbnail_failures == {}


def test_a_missing_file_has_no_version(tmp_path):
    assert _file_version(str(tmp_path / "gone.mp4")) == (0, 0)
