"""A failing step of the poll must not stop the others (BCD-168)."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from blinkpy.auth import TokenRefreshFailed

from blink_downloader.app import BlinkClipDownloaderApp
from blink_downloader.poll_steps import LOG_AGAIN_AFTER_SECONDS, PollSteps

_CLIP = {"id": "1", "camera": "Front", "path": "/x.mp4"}


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def _fail() -> None:
    raise OSError("share offline")


async def _succeed() -> str:
    return "done"


def _messages(caplog, level: int = logging.INFO) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == "blink_downloader.poll_steps" and r.levelno >= level
    ]


# ---------------------------------------------------------------------------
# PollSteps
# ---------------------------------------------------------------------------


async def test_a_step_that_works_gives_its_result_and_logs_nothing(caplog):
    with caplog.at_level(logging.INFO):
        assert await PollSteps().run("battery check", _succeed) == "done"
    assert _messages(caplog) == []


async def test_a_repeated_failure_is_logged_once_then_at_intervals(caplog):
    clock = _Clock()
    steps = PollSteps(clock)
    with caplog.at_level(logging.INFO):
        assert await steps.run("archiving", _fail) is None
        first = _messages(caplog)
        assert first == [
            "The archiving step of the poll failed; the rest of the poll carries on"
        ]
        assert caplog.records[-1].exc_info

        clock.now += LOG_AGAIN_AFTER_SECONDS - 1
        await steps.run("archiving", _fail)
        assert _messages(caplog) == first

        clock.now += 1
        await steps.run("archiving", _fail)
        again = (
            "The archiving step of the poll is still failing (3 times in a row): "
            "OSError('share offline')"
        )
        assert _messages(caplog)[1:] == [again]

        # The interval starts again from the last line written.
        await steps.run("archiving", _fail)
        assert len(_messages(caplog)) == 2


async def test_a_recovery_is_logged_and_a_new_failure_starts_over(caplog):
    steps = PollSteps(_Clock())
    with caplog.at_level(logging.INFO):
        await steps.run("retention", _fail)
        await steps.run("retention", _succeed)
        await steps.run("retention", _succeed)
        await steps.run("retention", _fail)
    assert _messages(caplog) == [
        "The retention step of the poll failed; the rest of the poll carries on",
        "The retention step of the poll works again",
        "The retention step of the poll failed; the rest of the poll carries on",
    ]


async def test_each_step_is_tracked_on_its_own(caplog):
    steps = PollSteps(_Clock())
    with caplog.at_level(logging.INFO):
        await steps.run("retention", _fail)
        await steps.run("daily digest", _fail)
    assert len(_messages(caplog)) == 2


@pytest.mark.parametrize(
    "error", [TokenRefreshFailed("expired"), asyncio.CancelledError()]
)
async def test_a_broken_session_and_cancellation_are_not_swallowed(error):
    step = AsyncMock(side_effect=error)
    with pytest.raises(type(error)):
        await PollSteps().run("camera refresh", step)


# ---------------------------------------------------------------------------
# The poll cycle
# ---------------------------------------------------------------------------


def _build_app(config) -> tuple[BlinkClipDownloaderApp, dict[str, AsyncMock]]:
    """An app whose every poll step is a mock, keyed by the step's log name.

    ``"download"`` is the download itself, which is not a step.
    """
    app = BlinkClipDownloaderApp(config)
    steps = {
        "camera refresh": AsyncMock(return_value=True),
        "battery check": AsyncMock(),
        "camera health check": AsyncMock(),
        "archiving": AsyncMock(return_value=[_CLIP]),
        "Google Drive queueing": AsyncMock(),
        "retention": AsyncMock(return_value=[]),
        "storage limit check": AsyncMock(return_value=False),
        "thumbnail backfill": AsyncMock(return_value=0),
        "daily digest": AsyncMock(),
        "disk usage": AsyncMock(),
        "stats file": AsyncMock(),
        "storage sensors": AsyncMock(),
        "USB drive check": AsyncMock(),
        "download": AsyncMock(return_value=[]),
    }
    app._downloader.refresh_camera_state = steps["camera refresh"]
    app._downloader.download_new_clips = steps["download"]
    app._downloader.backfill_thumbnails = steps["thumbnail backfill"]
    app._battery_monitor.check_and_alert = steps["battery check"]
    app._camera_health.check = steps["camera health check"]
    app._archiver.run = steps["archiving"]
    app._gdrive_queue.enqueue = steps["Google Drive queueing"]
    app._apply_retention = steps["retention"]
    app._protection.is_full = steps["storage limit check"]
    app._digest.check_and_send = steps["daily digest"]
    app._refresh_disk_stats = steps["disk usage"]
    app._write_stats = steps["stats file"]
    app._publish_storage_sensors = steps["storage sensors"]
    app._check_usb_drives = steps["USB drive check"]
    app._media_server.extra_status = {"disk": {"used_mb": 1.0}}
    app._notifier.dismiss = AsyncMock(return_value=True)
    return app, steps


_STEP_NAMES = [
    "camera refresh",
    "battery check",
    "camera health check",
    "archiving",
    "Google Drive queueing",
    "retention",
    "storage limit check",
    "thumbnail backfill",
    "daily digest",
    "disk usage",
    "stats file",
    "storage sensors",
    "USB drive check",
]


@pytest.mark.parametrize("broken", _STEP_NAMES)
async def test_downloads_and_the_other_steps_run_when_one_step_fails(
    base_config, caplog, broken
):
    app, steps = _build_app(base_config)
    steps[broken].side_effect = OSError("boom")

    await app._poll_cycle()

    steps["download"].assert_awaited_once()
    # Without a camera refresh there are no fresh readings to check, and
    # without an archiving run nothing new to queue for Drive.
    skipped = {
        "camera refresh": {"camera health check"},
        "archiving": {"Google Drive queueing"},
    }.get(broken, set())
    for name, step in steps.items():
        assert step.await_count == (0 if name in skipped else 1), name
    assert f"The {broken} step of the poll failed" in caplog.text


async def test_downloads_run_when_the_archive_folder_cannot_be_made(
    base_config, tmp_path, caplog
):
    base_config.archive_enabled = True
    app = BlinkClipDownloaderApp(base_config)
    not_a_folder = tmp_path / "share"
    not_a_folder.write_text("offline")
    app._archiver._archive_dir = not_a_folder / "archive"
    app._db.get_clips_to_archive = AsyncMock(return_value=[_CLIP])
    app._archiver._leave_alone = None
    download = AsyncMock(return_value=[])
    app._downloader.download_new_clips = download

    await app._poll_cycle()

    download.assert_awaited_once()
    assert "The archiving step of the poll failed" in caplog.text


@pytest.mark.parametrize(
    ("enabled", "archive_after", "retention", "retention_runs"),
    [
        (True, 7, 30, False),
        (True, 60, 30, True),
        (True, 30, 30, True),
        (False, 7, 30, True),
    ],
)
async def test_retention_waits_only_for_clips_that_were_to_be_archived(
    base_config, enabled, archive_after, retention, retention_runs
):
    base_config.archive_enabled = enabled
    base_config.archive_after_days = archive_after
    base_config.retention_days = retention
    app, steps = _build_app(base_config)
    steps["archiving"].side_effect = OSError("share offline")

    await app._poll_cycle()

    assert steps["retention"].await_count == int(retention_runs)
    steps["download"].assert_awaited_once()


async def test_the_pause_on_retention_is_said_once_and_ends_with_the_fault(
    base_config, caplog
):
    base_config.archive_enabled = True
    base_config.archive_after_days = 7
    app, steps = _build_app(base_config)
    steps["archiving"].side_effect = OSError("share offline")

    await app._poll_cycle()
    await app._poll_cycle()
    assert caplog.text.count("Retention is paused") == 1
    steps["retention"].assert_not_awaited()

    steps["archiving"].side_effect = None
    steps["archiving"].return_value = []
    await app._poll_cycle()
    steps["retention"].assert_awaited_once()

    # A later fault is said again.
    steps["archiving"].side_effect = OSError("share offline")
    await app._poll_cycle()
    assert caplog.text.count("Retention is paused") == 2


async def test_a_broken_blink_session_still_leaves_the_poll(base_config):
    app, steps = _build_app(base_config)
    steps["camera refresh"].side_effect = TokenRefreshFailed("expired")

    with pytest.raises(TokenRefreshFailed):
        await app._poll_cycle()

    steps["download"].assert_not_awaited()


async def test_cancelling_the_poll_stops_it_where_it_is(base_config):
    app, steps = _build_app(base_config)
    steps["battery check"].side_effect = asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await app._poll_cycle()

    steps["archiving"].assert_not_awaited()
    steps["download"].assert_not_awaited()


async def test_a_failed_disk_reading_keeps_the_last_one_for_the_sensors(
    base_config,
):
    app, steps = _build_app(base_config)
    steps["disk usage"].side_effect = OSError("boom")

    await app._poll_cycle()

    steps["storage sensors"].assert_awaited_once_with({"used_mb": 1.0})


async def test_retention_removes_the_library_rows_of_deleted_files(base_config):
    base_config.enable_library_db = True
    app, steps = _build_app(base_config)
    app._db.delete_clip_by_path = AsyncMock()
    app._finish_held_clips = AsyncMock()
    steps["retention"].return_value = [MagicMock(__str__=lambda _: "/old.mp4")]

    await app._poll_cycle()

    app._db.delete_clip_by_path.assert_awaited_once_with("/old.mp4")
