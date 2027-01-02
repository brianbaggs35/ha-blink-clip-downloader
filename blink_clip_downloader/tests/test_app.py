"""Tests for blink_downloader.app."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import time as _time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from blinkpy.auth import LoginError, TokenRefreshFailed, UnauthorizedError

from blink_downloader.app import BlinkClipDownloaderApp, _format_size
from blink_downloader.archiver import ClipArchiver
from blink_downloader.downloader import (
    AuthenticationError,
    BlinkTwoFARequiredError,
    TwoFARequired,
)
from blink_downloader.poll_health import STALL_AFTER_SECONDS, PollHealth
from blink_downloader.problem_notices import ProblemNotices
from blink_downloader.sign_in import BlinkUnavailable
from blink_downloader.storage import StorageManager
from blink_downloader.usb_storage import UsbUsage
from blink_downloader.zip_journal import append_member
from tests.snapshot_helpers import whole_jpeg

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def health_listener(monkeypatch):
    """Keep run() from binding the watchdog's real port (base_config has the
    web UI off, so the /health-only listener would start)."""
    serve = AsyncMock(return_value=None)
    monkeypatch.setattr("blink_downloader.app.serve_health", serve)
    return serve


@pytest.fixture
def app(base_config):
    a = BlinkClipDownloaderApp(base_config)
    # Replace heavy collaborators with lightweight mocks.
    a._downloader.connect = AsyncMock()
    a._downloader.disconnect = AsyncMock()
    a._downloader.download_new_clips = AsyncMock(return_value=[])
    a._notifier.notify = AsyncMock(return_value=True)
    a._notifier.announce = AsyncMock(return_value=True)
    a._notifier.dismiss = AsyncMock(return_value=True)
    a._notifier.fire_event = AsyncMock(return_value=True)
    a._notifier.update_sensor = AsyncMock(return_value=True)
    a._notifier.call_webhook = AsyncMock(return_value=True)
    a._notifier.close = AsyncMock()
    a._problems = ProblemNotices(
        announce=AsyncMock(return_value=True),
        dismiss=AsyncMock(return_value=True),
        send_to_channels=AsyncMock(),
    )
    a._storage.apply_retention_policy_paths = MagicMock(return_value=[])
    a._storage.is_over_quota = MagicMock(return_value=False)
    a._storage.disk_stats = MagicMock(return_value={"used_mb": 1.0, "free_gb": 99.0})
    # _shutdown() always runs at the end of run(); mock save() so it doesn't
    # try to write to /data/downloaded_clips.json in the test environment.
    a._tracker.save = MagicMock()
    return a


def _announced(app) -> list[str]:
    """The ids of the persistent notifications raised, in order."""
    return [call.args[2] for call in app._problems._announce.await_args_list]


def _dismissed(app) -> list[str]:
    return [call.args[0] for call in app._problems._dismiss.await_args_list]


# ---------------------------------------------------------------------------
# _poll_cycle
# ---------------------------------------------------------------------------


async def test_poll_cycle_no_new_clips(app):
    await app._poll_cycle()
    app._downloader.download_new_clips.assert_awaited_once()
    app._notifier.notify.assert_not_awaited()


async def test_poll_cycle_publishes_download_retries_for_the_status_tab(app):
    """Clips waiting on a retry, and clips given up on, reach /api/stats
    after every poll, whether or not anything downloaded."""
    app._downloader.download_retry_status = MagicMock(
        return_value={"retrying": 2, "given_up": 1}
    )
    await app._poll_cycle()
    assert app._media_server.extra_status["download_retries"] == {
        "retrying": 2,
        "given_up": 1,
    }


async def test_a_silent_blink_feed_is_announced_once_and_again_after_it_recovers(app):
    """Blink listing nothing for hours reaches Home Assistant as one notice per
    silence, not one per poll (BCD-61)."""
    app._notifier.announce = AsyncMock(return_value=True)
    quiet = {"retrying": 0, "given_up": 0, "quiet_hours": 13}
    ok = {"retrying": 0, "given_up": 0, "quiet_hours": None}
    app._downloader.download_retry_status = MagicMock(
        side_effect=[quiet, quiet, ok, quiet]
    )

    for _ in range(2):
        await app._poll_cycle()
    app._notifier.announce.assert_awaited_once()
    kwargs = app._notifier.announce.await_args.kwargs
    assert kwargs["notification_id"] == "blink_clip_feed_quiet"
    assert "13 hours" in app._notifier.announce.await_args.args[0]
    assert "still in the Library" in app._notifier.announce.await_args.args[0]

    await app._poll_cycle()  # recovered
    await app._poll_cycle()  # silent again
    assert app._notifier.announce.await_count == 2


async def test_poll_cycle_refreshes_camera_state(app):
    """Every poll cycle must refresh Blink's own camera state (images,
    motion, battery, online status) — nothing else in the app does this,
    and Security Feed images can otherwise never change (see
    BlinkDownloader.refresh_camera_state)."""
    app._downloader.refresh_camera_state = AsyncMock(return_value=True)

    await app._poll_cycle()

    app._downloader.refresh_camera_state.assert_awaited_once_with()


async def test_poll_cycle_checks_battery_monitor(app):
    app._battery_monitor.check_and_alert = AsyncMock()

    await app._poll_cycle()

    app._battery_monitor.check_and_alert.assert_awaited_once_with()


@pytest.mark.parametrize(("refreshed", "checks"), [(True, 1), (False, 0)])
async def test_poll_cycle_checks_camera_health_only_on_fresh_readings(
    app, refreshed, checks
):
    app._downloader.refresh_camera_state = AsyncMock(return_value=refreshed)
    app._camera_health.check = AsyncMock()

    await app._poll_cycle()

    assert app._camera_health.check.await_count == checks


async def test_camera_health_follows_the_current_camera_filter(app):
    app._downloader.get_health_snapshot = MagicMock(return_value=[])
    app._camera_health._snapshot = app._downloader.get_health_snapshot
    app._config.camera_filter = ["Porch"]

    assert app._camera_health._camera_filter() == ["Porch"]


async def test_poll_cycle_checks_battery_when_the_library_is_full(app):
    """Battery monitoring has nothing to do with download quota — a full
    library must not silently stop battery checks every cycle."""
    app._storage.is_over_quota = MagicMock(return_value=True)
    app._battery_monitor.check_and_alert = AsyncMock()

    await app._poll_cycle()

    app._battery_monitor.check_and_alert.assert_awaited_once_with()


async def test_camera_rename_updates_ai_filters_and_event_watcher(app, tmp_path):
    app._db.rename_camera = AsyncMock(return_value=True)
    app._media_server.rename_camera = AsyncMock()
    app._analyzer = MagicMock()
    app._config.camera_filter = ["Front Door", "Garage"]
    app._config.event_cameras = ["Front Door"]
    app._config.ai_car_cameras = ["Front Door"]
    app._config.ai_camera_prompts = [
        {"camera": "Front Door", "prompt": "Watch"},
        {"camera": "Garage", "prompt": "Watch the garage"},
    ]
    app._config.ai_camera_descriptions = [
        {"camera": "Front Door", "description": "Entry"},
        {"camera": "Garage", "description": "Garage door"},
    ]
    app._auto_analysis_disabled_cameras = {"Front Door"}
    app._camera_name_aliases = {"Legacy Door": "Front Door"}
    app._event_watcher.rename_camera = MagicMock()

    with patch(
        "blink_downloader.app.CAMERA_NAME_ALIASES_FILE",
        tmp_path / "camera_name_aliases.json",
    ):
        await app._handle_camera_renamed("Front Door", "Entryway")

    app._db.rename_camera.assert_awaited_once_with("Front Door", "Entryway")
    app._media_server.rename_camera.assert_awaited_once_with("Front Door", "Entryway")
    app._analyzer.rename_camera.assert_called_once_with("Front Door", "Entryway")
    assert app._config.camera_filter == ["Entryway", "Garage"]
    assert app._config.event_cameras == ["Entryway"]
    assert app._config.ai_car_cameras == ["Entryway"]
    assert app._config.ai_camera_prompts[0]["camera"] == "Entryway"
    assert app._config.ai_camera_descriptions[0]["camera"] == "Entryway"
    assert app._config.ai_camera_prompts[1]["camera"] == "Garage"
    assert app._config.ai_camera_descriptions[1]["camera"] == "Garage"
    assert app._auto_analysis_disabled_cameras == {"Entryway"}
    assert app._camera_name_aliases == {
        "Legacy Door": "Entryway",
        "Front Door": "Entryway",
    }
    app._event_watcher.rename_camera.assert_called_once_with("Front Door", "Entryway")


async def test_camera_rename_updates_the_alias_before_the_database_is_touched(
    app, tmp_path
):
    """What a camera learns is filed by its current name, so the alias has to
    be in place before any row moves, or an analysis running meanwhile files
    under the old one."""
    seen: dict[str, str] = {}

    async def rename(old, new):
        seen["name"] = app._current_camera_name(old)

    app._db.rename_camera = AsyncMock(side_effect=rename)
    app._media_server.rename_camera = AsyncMock()
    app._analyzer = None
    app._downloader = MagicMock()
    app._downloader.list_camera_names = MagicMock(return_value=["Entryway"])
    app._event_watcher.rename_camera = MagicMock()

    with patch(
        "blink_downloader.app.CAMERA_NAME_ALIASES_FILE",
        tmp_path / "camera_name_aliases.json",
    ):
        await app._handle_camera_renamed("Front Door", "Entryway")

    assert seen["name"] == "Entryway"


def test_current_camera_name_follows_a_rename_until_a_live_name(app):
    app._camera_name_aliases = {"Front Door": "Entryway", "Entryway": "Porch"}
    app._downloader = MagicMock()
    app._downloader.list_camera_names = MagicMock(return_value=["Entryway", "Garage"])
    assert app._current_camera_name("front door") == "Entryway"
    assert app._current_camera_name("Garage") == "Garage"
    app._downloader.list_camera_names = MagicMock(return_value=["Porch"])
    assert app._current_camera_name("Front Door") == "Porch"


def test_current_camera_name_before_a_downloader_exists(app):
    """Start-up: nothing is live yet, so every alias applies."""
    app._camera_name_aliases = {"Front Door": "Entryway"}
    app._downloader = None
    assert app._current_camera_name("Front Door") == "Entryway"
    assert app._current_camera_name("Other") == "Other"


async def test_camera_rename_drops_a_stale_alias_for_the_name_it_takes(app, tmp_path):
    """A camera renamed into a name an older rename once left behind must not
    stay shadowed by that alias.

    "Garage" was renamed to "Driveway" some time ago, so ``Garage -> Driveway``
    is on disk. When another camera is now renamed *to* "Garage", that alias
    would send its settings to the Driveway camera on every save, so the
    rename drops it. Aliases that still describe a real rename stay.
    """
    app._db.rename_camera = AsyncMock(return_value=True)
    app._media_server.rename_camera = AsyncMock()
    app._analyzer = None
    app._camera_name_aliases = {"Garage": "Driveway", "Legacy Door": "Front Door"}
    alias_file = tmp_path / "camera_name_aliases.json"

    with patch("blink_downloader.app.CAMERA_NAME_ALIASES_FILE", alias_file):
        await app._handle_camera_renamed("Shed", "garage")

    expected = {"Legacy Door": "Front Door", "Shed": "garage"}
    assert app._camera_name_aliases == expected
    assert json.loads(alias_file.read_text()) == expected


async def test_camera_rename_that_only_changes_capitalisation_keeps_its_alias(
    app, tmp_path
):
    """The alias for a case-only rename is recorded after the stale one is
    dropped, not removed along with it."""
    app._db.rename_camera = AsyncMock(return_value=True)
    app._media_server.rename_camera = AsyncMock()
    app._analyzer = None
    app._camera_name_aliases = {}

    with patch(
        "blink_downloader.app.CAMERA_NAME_ALIASES_FILE",
        tmp_path / "camera_name_aliases.json",
    ):
        await app._handle_camera_renamed("Front door", "Front Door")

    assert app._camera_name_aliases == {"Front door": "Front Door"}


async def test_camera_rename_skips_event_watcher_when_not_yet_constructed(
    app, tmp_path
):
    """Defensive: _handle_camera_renamed is wired as BlinkDownloader's rename
    callback before __init__ finishes, so it must tolerate running before
    self._event_watcher exists rather than raising AttributeError."""
    app._db.rename_camera = AsyncMock(return_value=True)
    app._media_server.rename_camera = AsyncMock()
    app._analyzer = None
    del app._event_watcher

    with patch(
        "blink_downloader.app.CAMERA_NAME_ALIASES_FILE",
        tmp_path / "camera_name_aliases.json",
    ):
        await app._handle_camera_renamed("Front Door", "Entryway")

    assert not hasattr(app, "_event_watcher")


def test_apply_camera_name_aliases_to_restart_sensitive_options(base_config):
    base_config.camera_filter = ["Front Door"]
    base_config.event_cameras = ["Front Door"]
    base_config.ai_car_cameras = ["Front Door"]
    base_config.ai_camera_prompts = [
        {"camera": "Front Door", "prompt": "Watch"},
        {"camera": "", "prompt": "Not yet assigned to a camera"},
    ]
    base_config.ai_camera_descriptions = [
        {"camera": "Front Door", "description": "Entry"}
    ]

    BlinkClipDownloaderApp._apply_camera_name_aliases(
        base_config, {"Front Door": "Entryway", "Old Entry": "Front Door"}
    )

    assert base_config.camera_filter == ["Entryway"]
    assert base_config.event_cameras == ["Entryway"]
    assert base_config.ai_car_cameras == ["Entryway"]
    assert base_config.ai_camera_prompts[0]["camera"] == "Entryway"
    assert base_config.ai_camera_prompts[1]["camera"] == ""
    assert base_config.ai_camera_descriptions[0]["camera"] == "Entryway"


def test_load_camera_name_aliases_handles_invalid_files(tmp_path):
    alias_file = tmp_path / "camera_name_aliases.json"
    alias_file.write_text("{invalid")
    with patch("blink_downloader.app.CAMERA_NAME_ALIASES_FILE", alias_file):
        assert BlinkClipDownloaderApp._load_camera_name_aliases() == {}

    alias_file.write_text("[]")
    with patch("blink_downloader.app.CAMERA_NAME_ALIASES_FILE", alias_file):
        assert BlinkClipDownloaderApp._load_camera_name_aliases() == {}

    alias_file.write_text(json.dumps({"Front Door": "Entryway"}))
    with patch("blink_downloader.app.CAMERA_NAME_ALIASES_FILE", alias_file):
        assert BlinkClipDownloaderApp._load_camera_name_aliases() == {
            "Front Door": "Entryway"
        }


async def test_camera_rename_alias_write_failure_is_retried(app, tmp_path):
    app._db.rename_camera = AsyncMock()
    app._media_server.rename_camera = AsyncMock()
    aliases = tmp_path / "aliases.json"
    aliases.write_text('{"Old": "Front Door"}')
    with (
        patch("blink_downloader.app.CAMERA_NAME_ALIASES_FILE", aliases),
        patch("os.fsync", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full"),
    ):
        await app._handle_camera_renamed("Front Door", "Entryway")

    assert json.loads(aliases.read_text()) == {"Old": "Front Door"}
    assert list(tmp_path.glob(".*.tmp")) == []


async def test_camera_replacement_resets_battery_history_and_ai_baselines(app):
    app._db.reset_battery_history = AsyncMock()
    app._db.reset_camera_baselines = AsyncMock()

    await app._handle_camera_replaced("Front Door")

    app._db.reset_battery_history.assert_awaited_once_with("Front Door")
    app._db.reset_camera_baselines.assert_awaited_once_with("Front Door")


async def test_poll_cycle_with_new_clips(app):
    clips = [
        {
            "id": "1",
            "camera": "Porch",
            "path": "/share/blink-clips/1.mp4",
            "timestamp": "2024-06-01T08:30:00+00:00",
            "size_bytes": 1024,
        }
    ]
    app._downloader.download_new_clips = AsyncMock(return_value=clips)

    await app._poll_cycle()

    app._notifier.notify.assert_awaited_once()
    assert app._session_downloads == 1


async def test_poll_cycle_skipped_clips_trigger_no_notifications_or_analysis(app):
    """Clips re-linked into the tracker (already on disk) are not "new".

    This happens when the tracker/database falls behind the files under
    download_path (e.g. after restoring an older HA backup) — the downloader
    re-links them instead of re-downloading, but they must not be treated as
    freshly downloaded clips or they'd trigger AI re-analysis and burn tokens
    on clips that were likely already analyzed before the restore.
    """
    clips = [
        {
            "id": "1",
            "camera": "Porch",
            "path": "/share/blink-clips/1.mp4",
            "timestamp": "2024-06-01T08:30:00+00:00",
            "size_bytes": 1024,
            "skipped": True,
        }
    ]
    app._downloader.download_new_clips = AsyncMock(return_value=clips)
    app._on_clips_downloaded = AsyncMock()

    await app._poll_cycle()

    app._on_clips_downloaded.assert_not_awaited()
    app._notifier.notify.assert_not_awaited()
    assert app._session_downloads == 0


async def test_poll_cycle_mix_of_skipped_and_new_clips(app):
    clips = [
        {
            "id": "1",
            "camera": "Porch",
            "path": "/p/1.mp4",
            "timestamp": "t",
            "size_bytes": 1,
            "skipped": True,
        },
        {
            "id": "2",
            "camera": "Porch",
            "path": "/p/2.mp4",
            "timestamp": "t",
            "size_bytes": 1,
        },
    ]
    app._downloader.download_new_clips = AsyncMock(return_value=clips)
    app._on_clips_downloaded = AsyncMock()

    await app._poll_cycle()

    app._on_clips_downloaded.assert_awaited_once_with([clips[1]])
    assert app._session_downloads == 1


async def test_poll_cycle_quota_exceeded_pauses_only_the_download_step(app):
    """A full library stops downloading; the rest of the cycle still runs."""
    app._storage.is_over_quota = MagicMock(return_value=True)
    app._config.download_local_storage = True
    app._downloader.download_local_storage_clips = AsyncMock(return_value=[])
    app._downloader.backfill_thumbnails = AsyncMock(return_value=0)
    app._digest.check_and_send = AsyncMock()
    app._write_stats = AsyncMock()

    await app._poll_cycle()

    app._downloader.download_new_clips.assert_not_awaited()
    app._downloader.download_local_storage_clips.assert_not_awaited()
    app._downloader.backfill_thumbnails.assert_awaited_once()
    app._digest.check_and_send.assert_awaited_once()
    app._write_stats.assert_awaited_once()
    assert app._media_server.extra_status["disk"] == {
        "used_mb": 1.0,
        "free_gb": 99.0,
    }


async def test_a_full_library_is_announced_once_with_clips_and_archives(app, caplog):
    """One notice per episode, under a fixed id, saying what fills the folder."""
    download_path = app._config.download_path
    (download_path / "archives").mkdir(parents=True)
    (download_path / "Front").mkdir()
    (download_path / "Front" / "clip.mp4").write_bytes(b"x" * 1024 * 1024)
    (download_path / "archives" / "2026-11.zip").write_bytes(b"x" * 3 * 1024 * 1024)
    app._storage.is_over_quota = MagicMock(return_value=True)

    with caplog.at_level(logging.WARNING, logger="blink_downloader.app"):
        await app._poll_cycle()
        await app._poll_cycle()
        await app._poll_cycle()

    app._notifier.announce.assert_awaited_once()
    message = app._notifier.announce.call_args[0][0]
    assert "1.0 MB of clips and other files, 3.0 MB of monthly archives" in message
    assert app._notifier.announce.call_args.kwargs == {
        "title": "Blink Downloader: Storage Full",
        "notification_id": "blink_storage_full",
    }
    assert caplog.text.count("storage limit") == 1
    app._notifier.notify.assert_not_awaited()
    app._notifier.dismiss.assert_not_awaited()


async def test_a_full_library_notice_that_failed_to_send_is_tried_again(app, caplog):
    app._storage.is_over_quota = MagicMock(return_value=True)
    app._notifier.announce = AsyncMock(side_effect=[False, True])

    with caplog.at_level(logging.WARNING, logger="blink_downloader.app"):
        for _ in range(3):
            await app._poll_cycle()

    assert app._notifier.announce.await_count == 2
    assert caplog.text.count("storage limit") == 1


async def test_the_full_library_notice_is_dismissed_once_there_is_room(app):
    """Downloads resume under the limit; the notice stays until there is some
    margin, so a single expired clip does not raise it all over again."""
    app._storage.is_over_quota = MagicMock(return_value=True)
    await app._poll_cycle()

    app._storage.is_over_quota = MagicMock(return_value=False)
    app._storage.is_below_quota_share = MagicMock(return_value=False)
    await app._poll_cycle()
    app._downloader.download_new_clips.assert_awaited_once()
    app._notifier.dismiss.assert_not_awaited()

    # Full again within the same episode: nothing new is said.
    app._storage.is_over_quota = MagicMock(return_value=True)
    await app._poll_cycle()
    app._notifier.announce.assert_awaited_once()

    app._storage.is_over_quota = MagicMock(return_value=False)
    app._storage.is_below_quota_share = MagicMock(return_value=True)
    await app._poll_cycle()
    await app._poll_cycle()
    app._notifier.dismiss.assert_awaited_once_with("blink_storage_full")
    app._storage.is_below_quota_share.assert_called_once_with(0.95)

    # A later episode is announced again.
    app._storage.is_over_quota = MagicMock(return_value=True)
    await app._poll_cycle()
    assert app._notifier.announce.await_count == 2


async def test_a_notice_left_from_before_a_restart_is_dismissed_once(app):
    """Also retried until Home Assistant takes it."""
    app._notifier.dismiss = AsyncMock(side_effect=[False, True])

    for _ in range(3):
        await app._poll_cycle()

    assert app._notifier.dismiss.await_count == 2
    app._notifier.announce.assert_not_awaited()


@pytest.mark.parametrize(
    ("size", "shown"),
    [(0, "0.0 MB"), (5 * 1024**2, "5.0 MB"), (int(1.5 * 1024**3), "1.50 GB")],
)
def test_storage_sizes_are_shown_as_the_web_ui_does(size, shown):
    assert _format_size(size) == shown


async def test_poll_cycle_calls_retention(app):
    await app._poll_cycle()
    app._storage.apply_retention_policy_paths.assert_called_once()


async def test_poll_cycle_retention_removes_orphaned_db_rows(app):
    """Files deleted by retention must have their DB row removed too, or the
    library keeps a dead entry for a clip that no longer exists on disk."""
    app._config.enable_library_db = True
    app._db.delete_clip_by_path = AsyncMock(return_value=True)
    app._storage.apply_retention_policy_paths = MagicMock(
        return_value=[Path("/share/blink-clips/old.mp4")]
    )

    await app._poll_cycle()

    app._db.delete_clip_by_path.assert_awaited_once_with("/share/blink-clips/old.mp4")


async def test_poll_cycle_retention_skips_db_cleanup_when_library_db_disabled(app):
    """With enable_library_db=False, there's no library DB row to clean up
    at all -- retention-deleted files must not trigger a delete_clip_by_path
    call in that mode."""
    app._config.enable_library_db = False
    app._db.delete_clip_by_path = AsyncMock(return_value=True)
    app._storage.apply_retention_policy_paths = MagicMock(
        return_value=[Path("/share/blink-clips/old.mp4")]
    )

    await app._poll_cycle()

    app._db.delete_clip_by_path.assert_not_awaited()


async def test_poll_cycle_retention_is_told_which_files_are_the_add_ons(app):
    """Recorded clips and known cameras decide what retention may delete."""
    app._config.enable_library_db = True
    app._db.get_recorded_clip_times = AsyncMock(
        return_value=[
            {
                "camera": "Old Name",
                "file_path": "/share/a.mp4",
                "timestamp": "t1",
                "archived": False,
            },
            {
                "camera": "Old Name",
                "file_path": "/share/b.mp4",
                "timestamp": "t2",
                "archived": True,
            },
        ]
    )
    app._downloader.list_camera_names = MagicMock(return_value=["Front Door"])

    await app._poll_cycle()

    app._db.get_recorded_clip_times.assert_awaited_once_with("import-")
    app._storage.apply_retention_policy_paths.assert_called_once_with(
        {"/share/a.mp4": "t1", "/share/b.mp4": "t2"},
        {"Old Name", "Front Door"},
        set(),
        {"/share/b.mp4"},
    )


async def test_poll_cycle_retention_reads_no_records_without_a_library(app):
    app._config.enable_library_db = False
    app._db.get_recorded_clip_times = AsyncMock()

    await app._poll_cycle()

    app._db.get_recorded_clip_times.assert_not_awaited()
    app._storage.apply_retention_policy_paths.assert_called_once_with(
        {}, set(), set(), set()
    )


async def test_poll_cycle_logs_when_archiver_compresses_clips(app):
    app._archiver.run = AsyncMock(
        return_value=[
            {"id": "c1", "camera": "Cam", "path": "/share/blink-clips/c1.mp4"},
            {"id": "c2", "camera": "Cam", "path": "/share/blink-clips/c2.mp4"},
            {"id": "c3", "camera": "Cam", "path": "/share/blink-clips/c3.mp4"},
        ]
    )
    await app._poll_cycle()
    app._archiver.run.assert_awaited_once()


async def test_poll_cycle_enqueues_archived_clips_for_gdrive_backup(app):
    """Every archived clip is enqueued for Drive backup regardless of
    backup_policy — both "archived_only" and "all_clips" cover archived
    clips; the policy only affects *regular* clips (see
    _handle_downloaded_clip)."""
    archived = [
        {"id": "c1", "camera": "Cam", "file_path": "/share/blink-clips/c1.mp4"},
        {"id": "c2", "camera": "Cam", "file_path": "/share/blink-clips/c2.mp4"},
    ]
    app._archiver.run = AsyncMock(return_value=archived)
    app._gdrive_queue.enqueue = AsyncMock()

    await app._poll_cycle()

    assert app._gdrive_queue.enqueue.await_count == 2
    enqueued_ids = {c[0][0]["id"] for c in app._gdrive_queue.enqueue.call_args_list}
    assert enqueued_ids == {"c1", "c2"}


async def test_poll_cycle_no_gdrive_enqueue_when_nothing_archived(app):
    app._archiver.run = AsyncMock(return_value=[])
    app._gdrive_queue.enqueue = AsyncMock()

    await app._poll_cycle()

    app._gdrive_queue.enqueue.assert_not_awaited()


async def test_poll_cycle_archiver_runs_before_retention(app):
    """Archiving a clip removes its source file as a side effect (see
    ClipArchiver._archive_month) — running the archiver first means that by
    the time retention's own filesystem sweep runs moments later, a
    just-archived clip's file is already gone and can't be raced away.
    Doing this the other way around (as it used to) meant any clip whose
    retention_days cutoff was reached at or before its archive_after_days
    cutoff — true of this add-on's own shipped defaults before they were
    fixed — got permanently deleted (file *and* DB row) before the archiver
    ever got a chance to see it, silently defeating archiving/Drive backup
    for most of the library."""
    call_order: list[str] = []

    async def _fake_archive():
        call_order.append("archive")
        return []

    def _fake_retention(*_args):
        call_order.append("retention")
        return []

    app._archiver.run = AsyncMock(side_effect=_fake_archive)
    app._storage.apply_retention_policy_paths = MagicMock(side_effect=_fake_retention)

    await app._poll_cycle()

    assert call_order == ["archive", "retention"]


async def test_retention_keeps_a_clip_that_could_not_be_archived(app, tmp_path):
    """One clip failing to go into its ZIP does not fail the run, so without
    this retention would delete it with no copy of it anywhere."""
    old = datetime.now(UTC) - timedelta(days=45)
    folder = app._config.download_path / "Cam" / f"{old:%Y-%m-%d}"
    folder.mkdir(parents=True)
    stuck, fine = (folder / f"Cam_{old:%Y%m%d}_{n}.mp4" for n in ("010000", "020000"))
    clips = []
    for number, path in enumerate((stuck, fine)):
        path.write_bytes(b"video")
        clips.append(
            {
                "id": str(number),
                "camera": "Cam",
                "file_path": str(path),
                "timestamp": old.isoformat(),
            }
        )
    thumbnail = stuck.with_suffix(".jpg")
    thumbnail.write_bytes(b"picture")

    app._config.enable_library_db = True
    app._archiver = ClipArchiver(app._db, tmp_path / "archives", 10, enabled=True)
    app._storage = StorageManager(
        app._config.download_path, 0, 30, True, True, "{camera}_{timestamp}"
    )
    app._db.get_clips_to_archive = AsyncMock(return_value=clips)
    app._db.mark_archived = AsyncMock()
    app._db.get_recorded_clip_times = AsyncMock(return_value=clips)
    app._db.get_cleanup_clips = AsyncMock(return_value=[])
    app._db.delete_clip_by_path = AsyncMock()

    def _no_room_for_the_stuck_one(zip_path, src, arcname):
        if src == stuck:
            raise OSError("No space left on device")
        append_member(zip_path, src, arcname)

    with patch("blink_downloader.archiver.append_member", _no_room_for_the_stuck_one):
        await app._archiver.run()
    # The other clip is gone from disk already, into the ZIP.
    assert not fine.exists()

    await app._remove_expired_clips()

    assert stuck.exists()
    assert thumbnail.exists()
    app._db.delete_clip_by_path.assert_not_awaited()

    # Once it can be archived it leaves the folder through the ZIP.
    app._db.get_clips_to_archive.return_value = clips[:1]
    await app._archiver.run()
    await app._remove_expired_clips()

    assert not stuck.exists()
    assert app._db.mark_archived.await_args.args[0] == "0"


# ---------------------------------------------------------------------------
# _warn_if_archive_after_retention
# ---------------------------------------------------------------------------


def test_warns_when_archive_after_days_not_less_than_retention(app, caplog):
    app._config.archive_enabled = True
    app._config.retention_days = 30
    app._config.archive_after_days = 60

    with caplog.at_level("WARNING", logger="blink_downloader.app"):
        app._warn_if_archive_after_retention()

    assert "archive_after_days" in caplog.text
    assert "retention_days" in caplog.text


def test_warns_when_archive_after_days_equals_retention(app, caplog):
    """A tie is still a bug — retention runs first each cycle (before this
    fix) and would win every time, so >= (not just >) must warn."""
    app._config.archive_enabled = True
    app._config.retention_days = 30
    app._config.archive_after_days = 30

    with caplog.at_level("WARNING", logger="blink_downloader.app"):
        app._warn_if_archive_after_retention()

    assert "archive_after_days" in caplog.text


def test_no_warning_when_archive_after_days_less_than_retention(app, caplog):
    app._config.archive_enabled = True
    app._config.retention_days = 30
    app._config.archive_after_days = 21

    with caplog.at_level("WARNING", logger="blink_downloader.app"):
        app._warn_if_archive_after_retention()

    assert [r for r in caplog.records if r.name.startswith("blink_downloader")] == []


def test_no_warning_when_archiving_disabled(app, caplog):
    app._config.archive_enabled = False
    app._config.retention_days = 30
    app._config.archive_after_days = 60

    with caplog.at_level("WARNING", logger="blink_downloader.app"):
        app._warn_if_archive_after_retention()

    assert [r for r in caplog.records if r.name.startswith("blink_downloader")] == []


def test_no_warning_when_retention_kept_forever(app, caplog):
    """retention_days=0 means "keep forever" — retention can never race
    archiving away, regardless of archive_after_days."""
    app._config.archive_enabled = True
    app._config.retention_days = 0
    app._config.archive_after_days = 60

    with caplog.at_level("WARNING", logger="blink_downloader.app"):
        app._warn_if_archive_after_retention()

    assert [r for r in caplog.records if r.name.startswith("blink_downloader")] == []


# ---------------------------------------------------------------------------
# _on_clips_downloaded
# ---------------------------------------------------------------------------


async def test_on_clips_downloaded_fires_event_per_clip(app):
    clips = [
        {
            "id": "a",
            "camera": "Cam1",
            "path": "/p/a.mp4",
            "timestamp": "t",
            "size_bytes": 10,
        },
        {
            "id": "b",
            "camera": "Cam2",
            "path": "/p/b.mp4",
            "timestamp": "t",
            "size_bytes": 20,
        },
    ]
    await app._on_clips_downloaded(clips)
    assert app._notifier.fire_event.await_count == 2


async def test_on_clips_downloaded_lists_cameras_in_notification(app):
    clips = [
        {"id": "1", "camera": "Alpha", "path": "/x", "timestamp": "t", "size_bytes": 1},
        {"id": "2", "camera": "Beta", "path": "/y", "timestamp": "t", "size_bytes": 1},
    ]
    await app._on_clips_downloaded(clips)
    notify_msg = app._notifier.notify.call_args[0][0]
    assert "Alpha" in notify_msg
    assert "Beta" in notify_msg


async def test_on_clips_downloaded_updates_sensor(app):
    clips = [
        {"id": "1", "camera": "C", "path": "/p", "timestamp": "t", "size_bytes": 5}
    ]
    await app._on_clips_downloaded(clips)
    app._notifier.update_sensor.assert_awaited_once()
    entity_id = app._notifier.update_sensor.call_args[0][0]
    assert entity_id == "sensor.blink_downloader_status"


async def test_status_sensor_keeps_counts_and_last_download_after_a_restart(app):
    """A REST state is gone when Home Assistant or the add-on restarts, so the
    whole sensor is written at startup, not only after the next download."""
    app._tracker.mark_downloaded("1", size_bytes=5)
    app._tracker.set_last_download("2026-12-30T01:02:03+00:00")

    await app._publish_status_sensor({"used_mb": 7, "free_gb": 9})

    entity_id, state, attributes = app._notifier.update_sensor.call_args[0]
    assert (entity_id, state) == ("sensor.blink_downloader_status", "1")
    assert attributes["total_downloaded"] == 1
    assert attributes["last_download"] == "2026-12-30T01:02:03+00:00"
    assert (attributes["used_mb"], attributes["free_gb"]) == (7, 9)


async def test_startup_and_every_poll_write_the_status_sensor(app):
    app._tracker.set_last_download("2026-12-30T01:02:03+00:00")
    app._publish_status_sensor = AsyncMock()

    await app._finish_startup()

    app._publish_status_sensor.assert_awaited_once()
    assert (
        app._media_server.extra_status["last_download"] == "2026-12-30T01:02:03+00:00"
    )
    app._downloader.download_new_clips = AsyncMock(return_value=[])
    await app._poll_cycle()
    assert app._publish_status_sensor.await_count == 2


async def test_on_clips_downloaded_calls_webhook(app):
    clips = [
        {"id": "1", "camera": "C", "path": "/p", "timestamp": "t", "size_bytes": 5}
    ]
    await app._on_clips_downloaded(clips)
    app._notifier.call_webhook.assert_awaited_once()


async def test_on_clips_downloaded_appends_manifest(app):
    app._config.create_clip_manifest = True
    app._manifest.append = MagicMock()
    clips = [
        {"id": "1", "camera": "C", "path": "/p", "timestamp": "t", "size_bytes": 5}
    ]
    await app._on_clips_downloaded(clips)
    app._manifest.append.assert_called_once_with(clips[0])


async def test_on_clips_downloaded_skips_manifest_when_disabled(app):
    app._config.create_clip_manifest = False
    app._manifest.append = MagicMock()
    clips = [
        {"id": "1", "camera": "C", "path": "/p", "timestamp": "t", "size_bytes": 5}
    ]
    await app._on_clips_downloaded(clips)
    app._manifest.append.assert_not_called()


async def test_on_clips_downloaded_enqueues_for_analysis_when_configured(app):
    """When the AI analysis queue is wired up, every downloaded clip must be
    enqueued for analysis — the base test config has ai_analysis_enabled=False
    so _analysis_queue is normally None and this path is never exercised."""
    app._analysis_queue = MagicMock()
    app._analysis_queue.enqueue = AsyncMock()
    clips = [
        {"id": "1", "camera": "C", "path": "/p", "timestamp": "t", "size_bytes": 5}
    ]

    await app._on_clips_downloaded(clips)

    app._analysis_queue.enqueue.assert_awaited_once_with(clips[0])


async def test_new_clips_join_the_baselines_oldest_first_before_being_queued(app):
    """Each clip is scored against what came before it, so all of a batch is
    recorded, in order, before anything is handed to the analysis queue."""
    calls: list[str] = []
    app._config.enable_library_db = True
    app._db.record_clip_baseline = AsyncMock(
        side_effect=lambda **kw: calls.append(f"baseline {kw['clip_id']}")
    )
    app._db.add_clip = AsyncMock()
    app._analysis_queue = MagicMock()
    app._analysis_queue.enqueue = AsyncMock(
        side_effect=lambda clip: calls.append(f"queue {clip['id']}")
    )
    clips = [
        {"id": "new", "camera": "C", "timestamp": "2024-06-01T09:00:00+00:00"},
        {"id": "old", "camera": "C", "timestamp": "2024-06-01T08:00:00+00:00"},
    ]

    await app._on_clips_downloaded(clips)

    assert calls == ["baseline old", "baseline new", "queue new", "queue old"]


async def test_on_clips_downloaded_skips_disabled_camera_analysis(app):
    """Camera-level automatic analysis exclusions leave the clip available
    for manual Analyze Now requests in the library."""
    app._analysis_queue = MagicMock()
    app._analysis_queue.enqueue = AsyncMock()
    app._auto_analysis_disabled_cameras = {"C"}
    clips = [
        {"id": "1", "camera": "C", "path": "/p", "timestamp": "t", "size_bytes": 5}
    ]

    await app._on_clips_downloaded(clips)

    app._notifier.notify.assert_awaited_once()
    app._notifier.fire_event.assert_awaited_once()
    app._analysis_queue.enqueue.assert_not_awaited()


async def test_on_clips_downloaded_still_analyzes_enabled_camera_when_another_is_disabled(
    app,
):
    """Disabling one camera must not suppress automatic analysis for another."""
    app._analysis_queue = MagicMock()
    app._analysis_queue.enqueue = AsyncMock()
    app._auto_analysis_disabled_cameras = {"C"}
    clips = [
        {
            "id": "disabled",
            "camera": "C",
            "path": "/disabled",
            "timestamp": "t",
            "size_bytes": 5,
        },
        {
            "id": "enabled",
            "camera": "D",
            "path": "/enabled",
            "timestamp": "t",
            "size_bytes": 5,
        },
    ]

    await app._on_clips_downloaded(clips)

    app._analysis_queue.enqueue.assert_awaited_once_with(clips[1])


async def test_on_clips_downloaded_skips_disabled_camera_whatever_its_capitalisation(
    app,
):
    """A setting saved as "Front door" holds for a clip Blink names "Front
    Door" -- compared exactly, the switch silently did nothing."""
    app._analysis_queue = MagicMock()
    app._analysis_queue.enqueue = AsyncMock()
    app._auto_analysis_disabled_cameras = {"Front door"}
    clips = [
        {
            "id": "1",
            "camera": "Front Door",
            "path": "/p",
            "timestamp": "t",
            "size_bytes": 5,
        }
    ]

    await app._on_clips_downloaded(clips)

    app._analysis_queue.enqueue.assert_not_awaited()


def test_set_auto_analysis_disabled_cameras_replaces_the_runtime_set(app):
    disabled = {"Front Door"}

    app._set_auto_analysis_disabled_cameras(disabled)
    disabled.add("Driveway")

    assert app._auto_analysis_disabled_cameras == {"Front Door"}


async def test_on_clips_downloaded_skips_analysis_for_liveview_source(app):
    """A clip recorded from a Live View session must not be auto-queued for
    AI analysis — the user was already watching live when it was recorded,
    so an automatic analysis would just spend tokens summarizing something
    already seen firsthand. Manual "Analyze Now" from the clip modal
    (media_server/ai.py's _handle_ai_analyze_now) is a separate, unconditional
    code path and still works for these clips on request."""
    app._analysis_queue = MagicMock()
    app._analysis_queue.enqueue = AsyncMock()
    clips = [
        {
            "id": "1",
            "camera": "C",
            "path": "/p",
            "timestamp": "t",
            "size_bytes": 5,
            "source": "liveview",
        }
    ]

    await app._on_clips_downloaded(clips)

    app._analysis_queue.enqueue.assert_not_awaited()


async def test_on_clips_downloaded_analyzes_non_liveview_clips_in_mixed_batch(app):
    """A liveview clip alongside regular clips in the same batch must not
    suppress analysis for the others — only the liveview clip is skipped."""
    app._analysis_queue = MagicMock()
    app._analysis_queue.enqueue = AsyncMock()
    clips = [
        {
            "id": "1",
            "camera": "C",
            "path": "/p1",
            "timestamp": "t",
            "size_bytes": 5,
            "source": "liveview",
        },
        {
            "id": "2",
            "camera": "C",
            "path": "/p2",
            "timestamp": "t",
            "size_bytes": 5,
            "source": "pir",
        },
    ]

    await app._on_clips_downloaded(clips)

    app._analysis_queue.enqueue.assert_awaited_once_with(clips[1])


async def test_on_clips_downloaded_still_backs_up_liveview_clips_to_gdrive(app):
    """The liveview AI-analysis exclusion is deliberately narrow — Drive
    backup (unlike paid-per-token AI analysis) still covers these clips
    normally under the "all_clips" policy."""
    app._gdrive_client.backup_policy = "all_clips"
    app._gdrive_queue.enqueue = AsyncMock()
    clips = [
        {
            "id": "1",
            "camera": "C",
            "path": "/p",
            "timestamp": "t",
            "size_bytes": 5,
            "source": "liveview",
        }
    ]

    await app._on_clips_downloaded(clips)

    app._gdrive_queue.enqueue.assert_awaited_once_with(clips[0])


async def test_on_clips_downloaded_enqueues_for_gdrive_under_all_clips_policy(app):
    """Regular (not-yet-archived) clips only get backed up under the
    "all_clips" policy — the base test config's client defaults to
    "archived_only", where regular clips are NOT enqueued here (they're
    enqueued later, once archived — see _poll_cycle)."""
    app._gdrive_client.backup_policy = "all_clips"
    app._gdrive_queue.enqueue = AsyncMock()
    clips = [
        {"id": "1", "camera": "C", "path": "/p", "timestamp": "t", "size_bytes": 5}
    ]

    await app._on_clips_downloaded(clips)

    app._gdrive_queue.enqueue.assert_awaited_once_with(clips[0])


async def test_on_clips_downloaded_skips_gdrive_under_archived_only_policy(app):
    assert app._gdrive_client.backup_policy == "archived_only"
    app._gdrive_queue.enqueue = AsyncMock()
    clips = [
        {"id": "1", "camera": "C", "path": "/p", "timestamp": "t", "size_bytes": 5}
    ]

    await app._on_clips_downloaded(clips)

    app._gdrive_queue.enqueue.assert_not_awaited()


async def test_on_clips_downloaded_gdrive_enqueue_not_gated_on_analyze_flag(app):
    """Unlike the AI analysis queue, Drive backup isn't gated on the
    burst-analyze limiter — a backlog of more than _MAX_AUTO_ANALYZE_BURST
    clips still enqueues *every* clip for Drive backup, not just the newest
    few, since Drive uploads aren't billed per-token like AI analysis is."""
    app._gdrive_client.backup_policy = "all_clips"
    app._gdrive_queue.enqueue = AsyncMock()
    clips = [
        {
            "id": str(i),
            "camera": "C",
            "path": f"/p{i}",
            "timestamp": "t",
            "size_bytes": 5,
        }
        for i in range(10)
    ]

    await app._on_clips_downloaded(clips)

    assert app._gdrive_queue.enqueue.await_count == 10


async def test_on_clips_downloaded_analyzes_every_clip_at_the_burst_cap(app):
    """Exactly _MAX_AUTO_ANALYZE_BURST (5) clips in one batch is still the
    normal case, not a backlog — all of them get analyzed."""
    app._analysis_queue = MagicMock()
    app._analysis_queue.enqueue = AsyncMock()
    clips = [
        {
            "id": str(i),
            "camera": "C",
            "path": f"/p{i}",
            "timestamp": f"2026-01-01T00:0{i}:00",
            "size_bytes": 1,
        }
        for i in range(5)
    ]

    await app._on_clips_downloaded(clips)

    assert app._analysis_queue.enqueue.await_count == 5


async def test_on_clips_downloaded_caps_analysis_to_newest_clips_on_backlog(app):
    """A burst bigger than _MAX_AUTO_ANALYZE_BURST (5) — e.g. a fresh
    install's first poll, or catch-up after downtime — must still download
    and notify about every clip, but only auto-analyze the most recent 5;
    the rest stay in the library, un-analyzed, until requested on demand.
    Regression test: this used to enqueue every downloaded clip for
    analysis unconditionally, which could burn real API tokens re-analyzing
    a whole backlog of clips that were already days old."""
    app._analysis_queue = MagicMock()
    app._analysis_queue.enqueue = AsyncMock()
    # Deliberately out of chronological order, to prove the cap picks the
    # newest by timestamp rather than by list position.
    clips = [
        {
            "id": "old-1",
            "camera": "C",
            "path": "/p",
            "timestamp": "2026-01-01T00:00:00",
            "size_bytes": 1,
        },
        {
            "id": "new-1",
            "camera": "C",
            "path": "/p",
            "timestamp": "2026-01-07T00:05:00",
            "size_bytes": 1,
        },
        {
            "id": "old-2",
            "camera": "C",
            "path": "/p",
            "timestamp": "2026-01-02T00:00:00",
            "size_bytes": 1,
        },
        {
            "id": "new-2",
            "camera": "C",
            "path": "/p",
            "timestamp": "2026-01-07T00:04:00",
            "size_bytes": 1,
        },
        {
            "id": "old-3",
            "camera": "C",
            "path": "/p",
            "timestamp": "2026-01-03T00:00:00",
            "size_bytes": 1,
        },
        {
            "id": "new-3",
            "camera": "C",
            "path": "/p",
            "timestamp": "2026-01-07T00:03:00",
            "size_bytes": 1,
        },
        {
            "id": "new-4",
            "camera": "C",
            "path": "/p",
            "timestamp": "2026-01-07T00:02:00",
            "size_bytes": 1,
        },
        {
            "id": "new-5",
            "camera": "C",
            "path": "/p",
            "timestamp": "2026-01-07T00:01:00",
            "size_bytes": 1,
        },
    ]

    await app._on_clips_downloaded(clips)

    assert app._analysis_queue.enqueue.await_count == 5
    analyzed_ids = {c[0][0]["id"] for c in app._analysis_queue.enqueue.await_args_list}
    assert analyzed_ids == {"new-1", "new-2", "new-3", "new-4", "new-5"}
    # Every clip (analyzed or not) still gets its event/webhook/manifest.
    assert app._notifier.fire_event.await_count == len(clips)
    assert app._notifier.call_webhook.await_count == len(clips)


async def test_on_clips_downloaded_records_baseline_when_library_db_enabled(app):
    """With enable_library_db=True, each clip's camera/hour/duration is
    recorded into the anomaly-detection baseline."""
    app._config.enable_library_db = True
    app._db.record_clip_baseline = AsyncMock()
    clips = [
        {
            "id": "1",
            "camera": "Front Door",
            "path": "/p",
            "timestamp": "2024-06-01T08:30:00+00:00",
            "size_bytes": 5,
            "duration": 12,
        }
    ]

    await app._on_clips_downloaded(clips)

    local = datetime.fromisoformat("2024-06-01T08:30:00+00:00").astimezone()
    app._db.record_clip_baseline.assert_awaited_once_with(
        camera="Front Door",
        hour=local.hour,
        duration=12.0,
        clip_id="1",
        day=local.date().isoformat(),
    )


async def test_on_clips_downloaded_baseline_failure_is_swallowed(app, caplog):
    """A failure recording the anomaly baseline (e.g. DB error) must not
    interrupt the rest of the post-download flow (notifications, sensor
    update, etc.), but must still be logged rather than silently dropped."""
    app._config.enable_library_db = True
    app._db.record_clip_baseline = AsyncMock(side_effect=RuntimeError("db locked"))
    clips = [
        {"id": "1", "camera": "C", "path": "/p", "timestamp": "t", "size_bytes": 5}
    ]

    with caplog.at_level("DEBUG", logger="blink_downloader.app"):
        await app._on_clips_downloaded(clips)  # must not raise

    app._notifier.update_sensor.assert_awaited_once()
    assert "Could not record behavior baseline" in caplog.text


# ---------------------------------------------------------------------------
# _write_stats
# ---------------------------------------------------------------------------


async def test_write_stats_creates_file(app, tmp_path):
    stats_path = tmp_path / "stats.json"
    with patch("blink_downloader.app.STATS_FILE", stats_path):
        await app._write_stats()

    data = json.loads(stats_path.read_text())
    assert "last_poll" in data
    assert "total_downloaded" in data
    assert "disk" in data


async def test_write_stats_handles_oserror(app, tmp_path):
    # Should not raise even if the file can't be written.
    with patch("blink_downloader.app.STATS_FILE", Path("/nonexistent/deep/stats.json")):
        await app._write_stats()  # no exception


async def test_write_stats_does_not_block_the_event_loop(app, tmp_path):
    """disk_stats() walks and stats every file under download_path, so the
    whole write is handed to a worker thread rather than run inline twice
    per poll cycle while the web UI is served from the same loop."""
    import threading

    caller: dict[str, int] = {}
    app._storage.disk_stats = MagicMock(
        side_effect=lambda: (
            caller.setdefault("thread", threading.get_ident()) and {} or {}
        )
    )
    with patch("blink_downloader.app.STATS_FILE", tmp_path / "stats.json"):
        await app._write_stats()
    assert caller["thread"] != threading.get_ident()


# ---------------------------------------------------------------------------
# _wait_with_trigger_check
# ---------------------------------------------------------------------------


async def test_trigger_file_causes_early_return(app, tmp_path):
    trigger = tmp_path / "trigger"
    trigger.write_text("")
    app._config.poll_interval = 300
    app._running = True

    with patch("blink_downloader.app.TRIGGER_FILE", trigger):
        await app._wait_with_trigger_check()

    assert not trigger.exists()


async def test_no_trigger_waits_full_interval(app):
    # Use a very short interval so the test is fast.
    app._config.poll_interval = 0
    app._running = True
    # Should return quickly without error.
    await app._wait_with_trigger_check()


async def test_running_false_exits_wait_early(app):
    app._config.poll_interval = 300
    app._running = False
    # Should return immediately because _running is False.
    await app._wait_with_trigger_check()


async def test_wait_logs_fast_poll_mode(app):
    """When fast-poll mode is active, the (short) fast_poll_interval is used
    and logged instead of the normal poll_interval."""
    app._config.fast_poll_interval = 0
    app._fast_poll_until = _time.monotonic() + 100
    app._running = True

    await app._wait_with_trigger_check()  # in_fast_mode branch, returns immediately


async def test_wait_ignores_trigger_file_unlink_oserror(app):
    """If the trigger file can't be deleted (e.g. permissions), the manual
    trigger must still be honored rather than raising."""
    app._config.poll_interval = 300
    app._running = True
    trigger = MagicMock()
    trigger.exists.return_value = True
    trigger.unlink.side_effect = OSError("permission denied")

    with patch("blink_downloader.app.TRIGGER_FILE", trigger):
        await app._wait_with_trigger_check()  # must not raise

    trigger.unlink.assert_called_once()


async def test_wait_returns_early_when_fast_poll_activated_mid_sleep(app, monkeypatch):
    """If motion activates fast-poll mode while _wait_with_trigger_check is
    already sleeping toward the (longer) normal poll_interval, it must notice
    on the next re-check and return early instead of sleeping out the full
    interval."""
    app._config.poll_interval = 10
    app._fast_poll_until = 0.0  # not in fast mode at the start of the wait
    app._running = True

    sleep_calls = 0

    async def _fake_sleep(_delay):
        nonlocal sleep_calls
        sleep_calls += 1
        # Simulate motion being detected partway through the wait.
        app._fast_poll_until = _time.monotonic() + 100

    monkeypatch.setattr("blink_downloader.app.asyncio.sleep", _fake_sleep)

    await app._wait_with_trigger_check()

    assert sleep_calls == 1


async def test_wait_loops_normally_to_completion_when_fast_poll_never_activates(
    app, monkeypatch
):
    """The ordinary case: fast-poll is never activated during the wait, so
    the re-check on every loop iteration keeps coming back false and the
    loop just runs out its own remaining-time countdown, rather than either
    of the two early-return paths (trigger file, fast-poll activated
    mid-sleep)."""
    app._config.poll_interval = 5
    app._fast_poll_until = 0.0
    app._running = True

    sleep_calls = 0

    async def _fake_sleep(_delay):
        nonlocal sleep_calls
        sleep_calls += 1

    monkeypatch.setattr("blink_downloader.app.asyncio.sleep", _fake_sleep)

    await app._wait_with_trigger_check()

    assert sleep_calls == 1


# ---------------------------------------------------------------------------
# Shutdown
# ---------------------------------------------------------------------------


async def test_shutdown_disconnects_and_saves_tracker(app):
    app._tracker.save = MagicMock()

    await app._shutdown()

    app._downloader.disconnect.assert_awaited_once()
    app._notifier.close.assert_awaited_once()
    app._tracker.save.assert_called_once()


async def test_shutdown_stops_gdrive_queue_and_closes_client(app):
    """GDriveClient/GDriveUploadQueue are constructed unconditionally (no
    config-level enable flag — see app.py), so unlike the analysis queue
    these must always be stopped/closed, not just "when present"."""
    app._tracker.save = MagicMock()
    app._gdrive_queue.stop = MagicMock()
    app._gdrive_client.close = AsyncMock()

    await app._shutdown()

    app._gdrive_queue.stop.assert_called_once()
    app._gdrive_client.close.assert_awaited_once()


async def test_shutdown_stops_live_view_and_closes_session(app):
    """LiveViewManager is constructed unconditionally (no config-level
    enable flag — see app.py), like GDriveClient/GDriveUploadQueue, so it
    must always be stopped/closed, not just "when present"."""
    app._tracker.save = MagicMock()
    app._live_view.stop = MagicMock()
    app._live_view.close = AsyncMock()

    await app._shutdown()

    app._live_view.stop.assert_called_once()
    app._live_view.close.assert_awaited_once()


async def test_shutdown_isolates_step_failures(app):
    """A failing cleanup step must not skip the remaining ones (esp. db.close/tracker.save)."""
    app._media_server.stop = AsyncMock(side_effect=RuntimeError("boom"))
    app._event_watcher.stop = AsyncMock(side_effect=RuntimeError("boom"))
    app._downloader.disconnect = AsyncMock(side_effect=RuntimeError("boom"))
    app._db.close = AsyncMock(side_effect=RuntimeError("boom"))
    app._tracker.save = MagicMock(side_effect=RuntimeError("boom"))

    await app._shutdown()

    app._media_server.stop.assert_awaited_once()
    app._event_watcher.stop.assert_awaited_once()
    app._downloader.disconnect.assert_awaited_once()
    app._notifier.close.assert_awaited_once()
    app._db.close.assert_awaited_once()
    app._tracker.save.assert_called_once()


async def test_shutdown_closes_analysis_queue_analyzer_and_dispatcher_when_present(
    app,
):
    """When AI analysis is configured, _shutdown() must also stop the
    analysis queue and close the analyzer — these are skipped entirely when
    ai_analysis_enabled=False (the base test config), so this path is
    otherwise never exercised."""
    app._tracker.save = MagicMock()
    app._analysis_queue = MagicMock()
    app._analysis_queue.stop = MagicMock()
    app._analyzer = MagicMock()
    app._analyzer.close = AsyncMock()
    app._analyzer.escalation_analyzer = None

    await app._shutdown()

    app._analysis_queue.stop.assert_called_once()
    app._analyzer.close.assert_awaited_once()


async def test_shutdown_closes_escalation_analyzer_when_present(app):
    """When cross-provider escalation is configured, _shutdown() must also
    close the tier-2 escalation analyzer (app.py only holds a reference to
    the tier-1 analyzer, so this can't be exercised by analyzer.close() alone)."""
    app._tracker.save = MagicMock()
    app._analyzer = MagicMock()
    app._analyzer.close = AsyncMock()
    app._analyzer.escalation_analyzer = MagicMock()
    app._analyzer.escalation_analyzer.close = AsyncMock()

    await app._shutdown()

    app._analyzer.close.assert_awaited_once()
    app._analyzer.escalation_analyzer.close.assert_awaited_once()


async def test_shutdown_skips_alert_dispatcher_close_when_absent(app):
    """_alert_dispatcher is normally constructed unconditionally in
    __init__, but the shutdown step still guards on it defensively -- must
    not crash if it's ever unset."""
    app._tracker.save = MagicMock()
    app._alert_dispatcher = None

    await app._shutdown()  # must not raise


# ---------------------------------------------------------------------------
# _reimport_library
# ---------------------------------------------------------------------------


async def test_reimport_library_logs_when_clips_imported(app):
    with (
        patch("blink_downloader.app.migrate_legacy_sqlite", new=AsyncMock()),
        patch(
            "blink_downloader.app.import_existing_clips",
            new=AsyncMock(return_value=3),
        ) as mock_import,
    ):
        await app._reimport_library()

    mock_import.assert_awaited_once()


async def test_reimport_library_reports_restored_clips_whose_video_is_back(app):
    with (
        patch("blink_downloader.app.migrate_legacy_sqlite", new=AsyncMock()),
        patch(
            "blink_downloader.app.import_existing_clips", new=AsyncMock(return_value=0)
        ),
        patch(
            "blink_downloader.app.reconcile_restored_media",
            new=AsyncMock(return_value=4),
        ) as mock_reconcile,
    ):
        await app._reimport_library()

    mock_reconcile.assert_awaited_once_with(app._db)


async def test_reimport_library_no_log_when_nothing_imported(app):
    with (
        patch("blink_downloader.app.migrate_legacy_sqlite", new=AsyncMock()),
        patch(
            "blink_downloader.app.import_existing_clips",
            new=AsyncMock(return_value=0),
        ) as mock_import,
    ):
        await app._reimport_library()  # must not raise either way

    mock_import.assert_awaited_once()


# ---------------------------------------------------------------------------
# run() – 2FA failure path: retries, never exits
# ---------------------------------------------------------------------------


async def test_run_2fa_required_sends_notification_and_retries(app):
    """2FA timeout is not fatal; the app stays alive and retries."""
    app._reconnect_interval = 0  # no sleep between retries in tests
    attempt = 0

    async def _connect():
        nonlocal attempt
        attempt += 1
        if attempt == 1:
            raise TwoFARequired("needs code")
        # Second attempt: stop so the test finishes
        app._running = False
        raise RuntimeError("test stop")

    app._downloader.connect = _connect
    app._storage.ensure_directory = MagicMock()

    await app.run()

    assert attempt == 2  # retried at least once


async def test_a_day_of_unanswered_2fa_prompts_sends_three_codes(app):
    """Three password sign-ins (each sends a code), then none until asked."""
    del app._downloader.connect  # the real one
    sign_ins = 0

    class _Blink:
        def __init__(self, **_kwargs):
            self.account_id = None
            self.auth = MagicMock()

        async def start(self):
            nonlocal sign_ins
            sign_ins += 1
            raise BlinkTwoFARequiredError

        async def send_2fa_code(self, _code):
            self.account_id = 7
            return True

    async def _until(condition):
        async with asyncio.timeout(5):
            while not condition():
                await asyncio.sleep(0.01)

    app._running = True
    app._reconnect_interval = 60  # not waited after a prompt
    app._downloader._config.two_fa_timeout = 0.02
    with (
        patch("blink_downloader.downloader.Blink", _Blink),
        patch("blink_downloader.downloader._SECOND_TWO_FA_PROMPT_SECONDS", 0.05),
    ):
        connecting = asyncio.create_task(app._connect_with_retry())
        await _until(lambda: sign_ins == 3)
        await asyncio.sleep(0.3)  # many times the two waits
        assert sign_ins == 3
        assert app._downloader.auth_state == "needs_2fa"

        assert app._downloader.request_new_two_fa_code() is True
        await _until(lambda: sign_ins == 4 and app._downloader.two_fa_prompt == 4)

        app._downloader.submit_two_fa_code("123456")
        assert await asyncio.wait_for(connecting, 5) is True
    await app._downloader._session.close()


async def test_shutting_down_stops_waiting_for_a_2fa_code(app):
    app._handle_shutdown()
    assert app._downloader._two_fa_wait_cancelled is True


# ---------------------------------------------------------------------------
# run() – connect error path: retries, never exits
# ---------------------------------------------------------------------------


async def test_run_generic_connect_error_retries(app):
    """Connection errors cause retry, not immediate exit."""
    app._reconnect_interval = 0
    attempt = 0

    async def _connect():
        nonlocal attempt
        attempt += 1
        if attempt == 1:
            raise RuntimeError("network down")
        app._running = False
        raise RuntimeError("test stop")

    app._downloader.connect = _connect
    app._storage.ensure_directory = MagicMock()

    await app.run()

    app._downloader.download_new_clips.assert_not_awaited()
    assert attempt == 2


# ---------------------------------------------------------------------------
# run() – startup_error mode: web server stays up, connect() never called
# ---------------------------------------------------------------------------


async def test_run_startup_error_never_connects(app):
    """With startup_error set the app enters web-only mode without calling connect()."""
    import dataclasses

    app._config = dataclasses.replace(
        app._config,
        startup_error="options.json not found",
        enable_media_server=False,
    )
    app._startup_poll_interval = 0  # instant loop in tests
    app._storage.ensure_directory = MagicMock()

    task = asyncio.create_task(app.run())
    await asyncio.sleep(0)  # let run() reach the wait loop
    app._handle_shutdown()  # trigger graceful stop
    await asyncio.wait_for(task, timeout=2.0)

    app._downloader.connect.assert_not_awaited()


async def test_run_startup_error_sets_auth_state(app):
    """startup_error mode sets downloader auth_state to 'error' for the web UI."""
    import dataclasses

    app._config = dataclasses.replace(
        app._config,
        startup_error="missing credentials",
        enable_media_server=False,
    )
    app._startup_poll_interval = 0
    app._storage.ensure_directory = MagicMock()

    task = asyncio.create_task(app.run())
    await asyncio.sleep(0)
    app._handle_shutdown()
    await asyncio.wait_for(task, timeout=2.0)

    assert app._downloader.auth_state == "error"
    assert "missing credentials" in app._downloader.auth_message


async def test_run_startup_error_marks_disconnected(app):
    """Config-error mode must report connected=False (not an absent/None
    key) via extra_status, so the sidebar badge shows "Disconnected"
    instead of an indefinite "Unknown"."""
    import dataclasses

    app._config = dataclasses.replace(
        app._config,
        startup_error="options.json not found",
        enable_media_server=False,
    )
    app._startup_poll_interval = 0
    app._storage.ensure_directory = MagicMock()

    task = asyncio.create_task(app.run())
    await asyncio.sleep(0)
    app._handle_shutdown()
    await asyncio.wait_for(task, timeout=2.0)

    assert app._media_server.extra_status.get("connected") is False


async def test_run_e2e_mode_skips_library_maintenance(app):
    import dataclasses

    from blink_downloader.e2e_fixtures import E2EFixtures

    app._e2e_fixtures = E2EFixtures()
    app._config = dataclasses.replace(
        app._config,
        enable_library_db=True,
        enable_media_server=False,
    )
    app._storage.ensure_directory = MagicMock()
    app._db.init = AsyncMock()
    app._db.close = AsyncMock()
    app._media_server.stop = AsyncMock()
    app._event_watcher.stop = AsyncMock()
    app._gdrive_queue.start = AsyncMock()
    app._gdrive_queue.stop = MagicMock()
    app._gdrive_client.close = AsyncMock()
    app._live_view.close = AsyncMock()
    app._downloader.connect = AsyncMock(side_effect=RuntimeError("test stop"))
    app._downloader.disconnect = AsyncMock()
    app._notifier.close = AsyncMock()
    app._ha_config_writer.close = AsyncMock()
    app._alert_dispatcher.close = AsyncMock()
    app._tracker.save = MagicMock()
    app._interruptible_wait = AsyncMock(return_value=False)
    app._reimport_library = AsyncMock()
    app._backfill_clip_durations = AsyncMock()
    app._archiver.prune_orphaned_archives = AsyncMock()
    app._alert_outbox.run = AsyncMock()

    await app.run()

    app._reimport_library.assert_not_awaited()
    app._backfill_clip_durations.assert_not_awaited()
    app._archiver.prune_orphaned_archives.assert_not_awaited()
    # Alerts saved before a restart are retried without waiting for Blink.
    app._alert_outbox.run.assert_called_once()


def test_alerts_are_saved_and_retried_through_the_outbox(app):
    assert app._alert_dispatcher._outbox is app._alert_outbox


async def test_run_invalid_credentials_marks_disconnected(app):
    """AuthenticationError during startup must report connected=False via
    extra_status — before this fix, extra_status only ever gained a
    "connected" key on a *successful* connect, so a bad-credentials add-on
    reported "Unknown" instead of "Disconnected" for its entire lifetime."""
    app._downloader.connect = AsyncMock(
        side_effect=AuthenticationError("Blink rejected the configured credentials")
    )
    app._startup_poll_interval = 0
    app._storage.ensure_directory = MagicMock()

    task = asyncio.create_task(app.run())
    await asyncio.sleep(0)
    app._handle_shutdown()
    await asyncio.wait_for(task, timeout=2.0)

    assert app._media_server.extra_status.get("connected") is False


async def test_run_successful_connect_marks_connected(app, tmp_path):
    """A normal successful startup still flips extra_status["connected"]
    to True via _finish_startup, confirming the new default-False set at
    the top of run() doesn't shadow the existing success path."""
    from blink_downloader.tracker import ClipTracker

    app._storage.ensure_directory = MagicMock()
    app._tracker = ClipTracker(tmp_path / "tracker.json")

    async def _fake_poll():
        app._running = False

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()

    await app.run()

    assert app._media_server.extra_status.get("connected") is True


# ---------------------------------------------------------------------------
# _connect_with_retry() unit tests
# ---------------------------------------------------------------------------


async def test_connect_with_retry_succeeds_first_attempt(app):
    app._running = True
    result = await app._connect_with_retry()
    assert result is True
    app._downloader.connect.assert_awaited_once()


async def test_connect_with_retry_retries_on_error(app):
    """Retries until connect() succeeds."""
    app._running = True
    app._reconnect_interval = 0
    attempt = 0

    async def _connect():
        nonlocal attempt
        attempt += 1
        if attempt < 3:
            raise RuntimeError("transient failure")

    app._downloader.connect = _connect

    result = await app._connect_with_retry()
    assert result is True
    assert attempt == 3


async def test_connect_with_retry_backs_off_up_to_the_cap(app, caplog):
    """While Blink cannot be reached the wait doubles, then stays at the cap."""
    app._running = True
    delays = []
    errors = [BlinkUnavailable("HTTP 503"), RuntimeError("boom")] * 4

    async def _connect():
        if errors:
            raise errors.pop(0)

    async def _wait(seconds):
        delays.append(seconds)
        return True

    app._downloader.connect = _connect
    app._interruptible_wait = _wait

    assert await app._connect_with_retry() is True
    assert delays == [60, 120, 240, 480, 600, 600, 600, 600]
    assert "keeping the saved sign-in" in caplog.text
    app._notifier.notify.assert_not_awaited()


async def test_connect_with_retry_returns_false_on_sigterm(app):
    """Returns False immediately when _running is cleared during a retry wait."""
    app._running = True
    app._reconnect_interval = 0

    async def _connect():
        app._running = False
        raise RuntimeError("fail")

    app._downloader.connect = _connect

    result = await app._connect_with_retry()
    assert result is False


async def test_connect_with_retry_interruptible_wait_returns_false(app, monkeypatch):
    """The interruptible per-second wait between retries must notice
    _running being cleared mid-wait (not just at the top of the outer while
    loop) and return False promptly rather than sleeping out the full
    reconnect_interval."""
    app._running = True
    app._reconnect_interval = 5

    async def _connect():
        raise RuntimeError("fail")

    app._downloader.connect = _connect

    sleep_calls = 0

    async def _fake_sleep(_delay):
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls == 1:
            app._running = False

    monkeypatch.setattr("blink_downloader.app.asyncio.sleep", _fake_sleep)

    result = await app._connect_with_retry()

    assert result is False
    assert sleep_calls == 1


async def test_connect_with_retry_stops_on_authentication_error(app):
    """AuthenticationError sends a notification and stops retrying to prevent account lockout."""
    app._running = True
    app._reconnect_interval = 0
    app._startup_poll_interval = 0.0
    attempt = 0

    async def _connect():
        nonlocal attempt
        attempt += 1
        raise AuthenticationError("Blink rejected the configured credentials")

    app._downloader.connect = _connect

    # Simulate _running being cleared (e.g. SIGTERM) so the wait loop exits.
    async def _stop_running() -> None:
        await asyncio.sleep(0)
        app._running = False

    asyncio.create_task(_stop_running())
    result = await app._connect_with_retry()

    assert result is False
    assert attempt == 1  # did NOT retry — would risk account lockout
    assert _announced(app) == ["blink_downloader_sign_in"]
    assert app._downloader.auth_state == "error"


# ---------------------------------------------------------------------------
# _reconnect_after_auth_failure() unit tests (v5.0.5)
# ---------------------------------------------------------------------------


async def test_reconnect_after_auth_failure_succeeds(app):
    """A successful reconnect restores extra_status to reflect the
    now-working connection."""
    app._running = True
    app._media_server.extra_status = {"connected": True, "account_id": "old"}
    app._downloader._blink = MagicMock(account_id="new-account")

    result = await app._reconnect_after_auth_failure(TokenRefreshFailed("broken"))

    assert result is True
    app._downloader.connect.assert_awaited_once()
    assert app._media_server.extra_status["connected"] is True
    assert app._media_server.extra_status["account_id"] == "new-account"


async def test_reconnect_after_auth_failure_marks_disconnected_during_retry(app):
    """extra_status must reflect the broken state while reconnecting is in
    progress, not just after it succeeds -- otherwise the Status tab keeps
    showing "Connected" throughout an outage the add-on already knows
    about."""
    app._running = True
    app._reconnect_interval = 0
    observed_connected_during_retry = None
    attempt = 0

    async def _connect():
        nonlocal attempt, observed_connected_during_retry
        attempt += 1
        if attempt == 1:
            observed_connected_during_retry = app._media_server.extra_status.get(
                "connected"
            )
            raise RuntimeError("still broken")

    app._downloader.connect = _connect

    result = await app._reconnect_after_auth_failure(LoginError("broken"))

    assert result is True
    assert observed_connected_during_retry is False


async def test_reconnect_after_auth_failure_returns_false_on_sigterm(app):
    """When the retry loop is interrupted by shutdown, propagate False so
    the poll loop stops instead of looping forever with a broken session."""
    app._running = True
    app._reconnect_interval = 0

    async def _connect():
        app._running = False
        raise RuntimeError("still broken")

    app._downloader.connect = _connect

    result = await app._reconnect_after_auth_failure(UnauthorizedError("broken"))

    assert result is False


# ---------------------------------------------------------------------------
# run() – single successful iteration
# ---------------------------------------------------------------------------


async def test_run_one_iteration_then_stop(app, tmp_path):
    """run() polls once then exits because _running is set to False."""
    app._storage.ensure_directory = MagicMock()
    # Give the tracker a writable file so _shutdown() can save it.
    from blink_downloader.tracker import ClipTracker

    app._tracker = ClipTracker(tmp_path / "tracker.json")
    poll_count = 0

    async def _fake_poll():
        nonlocal poll_count
        poll_count += 1
        app._running = False  # Stop after first cycle

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()

    await app.run()

    assert poll_count == 1
    app._downloader.connect.assert_awaited_once()
    app._downloader.disconnect.assert_awaited_once()


async def test_run_poll_cycle_exception_is_caught_and_loop_continues(app, tmp_path):
    """An unhandled exception from _poll_cycle must be logged and swallowed,
    not crash the whole run() loop — a transient failure in one poll cycle
    shouldn't take down the add-on."""
    from blink_downloader.tracker import ClipTracker

    app._storage.ensure_directory = MagicMock()
    app._tracker = ClipTracker(tmp_path / "tracker.json")

    call_count = 0

    async def _fake_poll():
        nonlocal call_count
        call_count += 1
        raise RuntimeError("boom")

    async def _fake_wait():
        app._running = False

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = _fake_wait

    await app.run()

    assert call_count == 1
    app._downloader.disconnect.assert_awaited_once()


async def test_run_reconnects_after_auth_fatal_exception(app, tmp_path):
    """An AUTH_FATAL_EXCEPTIONS error from _poll_cycle must trigger a
    reconnect and keep polling afterwards -- unlike a generic exception,
    this means Blink's session itself is broken and would otherwise fail
    identically forever (see CHANGELOG 5.0.5: an 11.5-hour stuck session
    that only recovered via a manual restart)."""
    from blink_downloader.tracker import ClipTracker

    app._storage.ensure_directory = MagicMock()
    app._tracker = ClipTracker(tmp_path / "tracker.json")

    call_count = 0

    async def _fake_poll():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise TokenRefreshFailed("broken")
        app._running = False

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()

    await app.run()

    assert call_count == 2  # polled again after reconnecting
    assert app._downloader.connect.await_count == 2  # startup + reconnect
    app._downloader.disconnect.assert_awaited_once()


async def test_run_stops_cleanly_when_reconnect_fails_after_auth_fatal_exception(
    app, tmp_path
):
    """If reconnecting after an auth-fatal failure can't succeed before
    shutdown (e.g. SIGTERM during the retry wait), the poll loop must stop
    instead of spinning on a broken session."""
    from blink_downloader.tracker import ClipTracker

    app._storage.ensure_directory = MagicMock()
    app._tracker = ClipTracker(tmp_path / "tracker.json")
    app._reconnect_interval = 0

    poll_calls = 0

    async def _fake_poll():
        nonlocal poll_calls
        poll_calls += 1
        raise LoginError("broken")

    connect_attempts = 0

    async def _fake_connect():
        nonlocal connect_attempts
        connect_attempts += 1
        if connect_attempts == 1:
            return  # initial startup connect succeeds
        # Every reconnect attempt after the poll failure fails, and
        # _running is cleared during the retry wait (simulating SIGTERM).
        app._running = False
        raise RuntimeError("still down")

    app._downloader.connect = _fake_connect
    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()

    await app.run()

    assert poll_calls == 1  # loop broke before polling again
    assert connect_attempts == 2  # startup + one failed reconnect attempt
    app._downloader.disconnect.assert_awaited_once()


async def test_run_does_not_reconnect_on_non_auth_fatal_exception(app, tmp_path):
    """A generic/unrelated exception from _poll_cycle must NOT trigger a
    reconnect -- only AUTH_FATAL_EXCEPTIONS should (regression guard for
    the original log-and-continue behavior covered by
    test_run_poll_cycle_exception_is_caught_and_loop_continues above)."""
    from blink_downloader.tracker import ClipTracker

    app._storage.ensure_directory = MagicMock()
    app._tracker = ClipTracker(tmp_path / "tracker.json")

    call_count = 0

    async def _fake_poll():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise RuntimeError("unrelated bug")
        app._running = False

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()

    await app.run()

    assert call_count == 2
    app._downloader.connect.assert_awaited_once()  # only the initial startup connect


async def test_run_starts_media_server_event_watcher_and_analysis_queue(app, tmp_path):
    """run() must launch the media server, HA event watcher, and analysis
    queue as background tasks when their respective config flags are on —
    the base test config disables all three (enable_media_server=False,
    watch_ha_events=False, ai_analysis_enabled=False) so this path is
    otherwise never exercised."""
    import dataclasses

    from blink_downloader.tracker import ClipTracker

    app._config = dataclasses.replace(
        app._config,
        enable_media_server=True,
        watch_ha_events=True,
        supervisor_token="test_supervisor_token",
    )
    app._storage.ensure_directory = MagicMock()
    app._tracker = ClipTracker(tmp_path / "tracker.json")

    app._media_server.start = AsyncMock()
    app._media_server.stop = AsyncMock()
    app._event_watcher.start = AsyncMock()
    app._event_watcher.stop = AsyncMock()
    app._analysis_queue = MagicMock()
    app._analysis_queue.start = AsyncMock()
    app._analysis_queue.stop = MagicMock()

    async def _fake_poll():
        # Let the just-launched background tasks get a turn before we stop
        # and _shutdown() cancels them.
        await asyncio.sleep(0)
        app._running = False

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()

    await app.run()

    app._media_server.start.assert_awaited_once()
    app._event_watcher.start.assert_awaited_once()
    app._analysis_queue.start.assert_awaited_once()
    app._analysis_queue.stop.assert_called_once()


async def test_finish_startup_logs_configured_model_for_active_provider(app, caplog):
    """The startup log line must report the model actually configured for
    ai_provider, not always ollama_model — previously it hardcoded
    ollama_model regardless of provider, so any non-Ollama provider (e.g.
    openai, anthropic) always logged "model=(auto)" even with a real model
    configured."""
    import dataclasses

    app._config = dataclasses.replace(
        app._config,
        ai_provider="openai",
        openai_model="gpt-5.4-nano",
    )
    app._analysis_queue = MagicMock()
    app._analysis_queue.start = AsyncMock()

    with caplog.at_level("INFO", logger="blink_downloader.app"):
        await app._finish_startup()

    assert "provider=openai, model=gpt-5.4-nano" in caplog.text
    assert "(auto)" not in caplog.text


async def test_finish_startup_logs_anthropic_model_not_ollama(app, caplog):
    """Same bug, different provider — confirms the fix maps every provider to
    its own model field rather than special-casing openai alone."""
    import dataclasses

    app._config = dataclasses.replace(
        app._config,
        ai_provider="anthropic",
        anthropic_model="claude-opus-4-5",
    )
    app._analysis_queue = MagicMock()
    app._analysis_queue.start = AsyncMock()

    with caplog.at_level("INFO", logger="blink_downloader.app"):
        await app._finish_startup()

    assert "provider=anthropic, model=claude-opus-4-5" in caplog.text


# ---------------------------------------------------------------------------
# Signal handler
# ---------------------------------------------------------------------------


def test_handle_shutdown_sets_running_false(app):
    app._running = True
    app._handle_shutdown()
    assert app._running is False


# ---------------------------------------------------------------------------
# Fast-poll / motion helpers
# ---------------------------------------------------------------------------


def test_on_blink_motion_sets_fast_poll_until(app):
    app._config.fast_poll_duration = 60
    before = _time.monotonic()
    app._on_blink_motion("Front Door")
    assert app._fast_poll_until >= before + 59


async def test_trigger_immediate_download_activates_fast_poll(app):
    """The media server's Sync Now button calls this to force a near-term
    poll rather than waiting out the full poll_interval."""
    before = _time.monotonic()
    app._trigger_immediate_download()
    assert app._fast_poll_until >= before + 29


def test_activate_fast_poll_sets_fast_poll_until(app):
    app._config.fast_poll_duration = 30
    before = _time.monotonic()
    app._activate_fast_poll()
    assert app._fast_poll_until >= before + 29


def test_on_blink_motion_cleared_schedules_timer(app):
    """_on_blink_motion_cleared should call loop.call_later without raising."""
    loop = MagicMock()
    app._loop = loop
    app._config.post_motion_delay = 15

    app._on_blink_motion_cleared("Garage")

    loop.call_later.assert_called_once_with(15, app._activate_fast_poll)


def test_on_blink_motion_cleared_handles_no_running_event_loop(app):
    """When called with no _loop cached and no event loop running (this is a
    plain sync test — there's genuinely no loop running here), the
    RuntimeError from asyncio.get_running_loop() must be caught rather than
    propagating out to the HAEventWatcher callback."""
    app._loop = None
    app._config.post_motion_delay = 15

    app._on_blink_motion_cleared("Garage")  # must not raise

    assert app._loop is None


# ---------------------------------------------------------------------------
# Disk stats propagation to media server extra_status (v2.5.4)
# ---------------------------------------------------------------------------


async def test_poll_cycle_updates_disk_stats_in_extra_status(app):
    """_poll_cycle must refresh extra_status['disk'] even when no clips downloaded."""
    fake_disk = {
        "used_mb": 42.0,
        "free_gb": 8.5,
        "used_bytes": 0,
        "free_bytes": 0,
        "total_bytes": 0,
        "total_gb": 0.0,
        "quota_bytes": 0,
        "quota_gb": 0,
    }
    app._storage.disk_stats = MagicMock(return_value=fake_disk)
    app._downloader.download_new_clips = AsyncMock(return_value=[])

    await app._poll_cycle()

    assert app._media_server.extra_status.get("disk") == fake_disk


async def test_on_clips_downloaded_updates_disk_stats_in_extra_status(app):
    """After a successful download batch, extra_status['disk'] must be set."""
    fake_disk = {
        "used_mb": 100.0,
        "free_gb": 5.0,
        "used_bytes": 0,
        "free_bytes": 0,
        "total_bytes": 0,
        "total_gb": 0.0,
        "quota_bytes": 0,
        "quota_gb": 0,
    }
    app._storage.disk_stats = MagicMock(return_value=fake_disk)

    clips = [
        {"id": "1", "camera": "Cam", "path": "/p", "timestamp": "t", "size_bytes": 1}
    ]
    await app._on_clips_downloaded(clips)

    assert app._media_server.extra_status.get("disk") == fake_disk


# ---------------------------------------------------------------------------
# Local storage integration in poll cycle (v2.5.5)
# ---------------------------------------------------------------------------


async def test_poll_cycle_calls_local_storage_when_enabled(app):
    """When download_local_storage=True, the poll cycle fetches USB clips."""
    app._config.download_local_storage = True
    local_clip = {
        "id": "local_1",
        "camera": "Front Door",
        "path": "/p/local_1.mp4",
        "timestamp": "2024-06-01T08:00:00+00:00",
        "size_bytes": 500_000,
        "source": "local_storage",
    }
    app._downloader.download_local_storage_clips = AsyncMock(return_value=[local_clip])

    await app._poll_cycle()

    app._downloader.download_local_storage_clips.assert_awaited_once()
    assert app._session_downloads == 1  # local clip counted


async def test_poll_cycle_skips_local_storage_when_disabled(app):
    """When download_local_storage=False, local-storage method is never called."""
    app._config.download_local_storage = False
    app._downloader.download_local_storage_clips = AsyncMock(return_value=[])

    await app._poll_cycle()

    app._downloader.download_local_storage_clips.assert_not_awaited()


# ---------------------------------------------------------------------------
# Library re-import on startup (v2.6.6)
# ---------------------------------------------------------------------------


async def test_run_imports_existing_clips_with_library_db_enabled(app, tmp_path):
    """run() re-populates a fresh library DB from files left under download_path.

    Simulates a reinstall: /data/clip_library.db is gone (fresh ClipDatabase)
    but download_path still has clips from before the uninstall.
    """
    import dataclasses

    from blink_downloader.database import ClipDatabase
    from blink_downloader.tracker import ClipTracker
    from tests.conftest import _ALL_TABLES, TEST_DB_DSN

    app._config = dataclasses.replace(app._config, enable_library_db=True)
    app._db = ClipDatabase(TEST_DB_DSN)
    # "Fresh ClipDatabase" (simulating a reinstall) means empty tables, not a
    # new connection — unlike SQLite's per-file isolation, this suite's
    # Postgres database is shared, so start this test from a clean slate.
    await app._db.init()
    assert app._db._pool is not None
    await app._db._pool.execute(f"TRUNCATE {_ALL_TABLES} RESTART IDENTITY CASCADE")
    app._storage.ensure_directory = MagicMock()
    app._tracker = ClipTracker(tmp_path / "tracker.json")

    clip_dir = app._config.download_path / "Front_Door" / "2024-06-01"
    clip_dir.mkdir(parents=True)
    clip_path = clip_dir / "Front_Door_20240601_080000.mp4"
    clip_path.write_bytes(b"old-clip")

    poll_count = 0

    async def _fake_poll():
        nonlocal poll_count
        poll_count += 1
        # The library reimport now runs as a background task (so it never
        # delays the media server from binding — see app.py). Let it finish
        # before we stop the run loop, since _shutdown() cancels bg tasks
        # rather than waiting for them.
        for t in app._bg_tasks:
            if t.get_name() == "library_reimport":
                _ = await t
        app._running = False

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()

    await app.run()

    check_db = ClipDatabase(TEST_DB_DSN)
    await check_db.init()
    try:
        paths = await check_db.get_all_file_paths()
    finally:
        await check_db.close()

    assert str(clip_path) in paths


async def test_run_starts_gdrive_queue_task_when_library_db_enabled(app, tmp_path):
    """The Drive upload queue's background task starts in the same
    unconditional block as library_reimport/duration_backfill — not gated
    behind Blink auth like the AI analysis queue (_finish_startup), since
    Drive backup only needs already-downloaded clips and the DB."""
    import dataclasses

    from blink_downloader.database import ClipDatabase
    from blink_downloader.tracker import ClipTracker
    from tests.conftest import TEST_DB_DSN

    app._config = dataclasses.replace(app._config, enable_library_db=True)
    app._db = ClipDatabase(TEST_DB_DSN)
    app._storage.ensure_directory = MagicMock()
    app._tracker = ClipTracker(tmp_path / "tracker.json")
    app._gdrive_queue.start = AsyncMock()
    app._gdrive_queue.stop = MagicMock()

    async def _fake_poll():
        await asyncio.sleep(0)
        app._running = False

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()

    await app.run()

    app._gdrive_queue.start.assert_awaited_once()
    assert any(t.get_name() == "gdrive_queue" for t in app._bg_tasks)


async def test_run_starts_archive_prune_task_when_library_db_enabled(app, tmp_path):
    """The one-time orphaned-archive cleanup (ClipArchiver.prune_orphaned_archives)
    starts in the same unconditional block as library_reimport/gdrive_queue,
    ahead of gdrive_queue so it doesn't spend a cycle attempting uploads for
    rows it's about to remove — see app.py's archive_prune wiring comment."""
    import dataclasses

    from blink_downloader.database import ClipDatabase
    from blink_downloader.tracker import ClipTracker
    from tests.conftest import TEST_DB_DSN

    app._config = dataclasses.replace(app._config, enable_library_db=True)
    app._db = ClipDatabase(TEST_DB_DSN)
    app._storage.ensure_directory = MagicMock()
    app._tracker = ClipTracker(tmp_path / "tracker.json")
    app._gdrive_queue.start = AsyncMock()
    app._gdrive_queue.stop = MagicMock()
    app._archiver.prune_orphaned_archives = AsyncMock(return_value=0)

    async def _fake_poll():
        for t in app._bg_tasks:
            if t.get_name() == "archive_prune":
                _ = await t
        app._running = False

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()

    await app.run()

    app._archiver.prune_orphaned_archives.assert_awaited_once()
    assert any(t.get_name() == "archive_prune" for t in app._bg_tasks)


async def test_run_starts_live_view_sweep_task_when_media_server_enabled(app):
    """Live View is only reachable through the media server's HTTP routes,
    so its idle/hard-cap sweep loop is started in the same
    enable_media_server-gated block as the media_server task itself."""
    import dataclasses

    app._config = dataclasses.replace(app._config, enable_media_server=True)
    app._media_server.start = AsyncMock()
    app._live_view.start = AsyncMock()

    async def _fake_poll():
        await asyncio.sleep(0)
        app._running = False

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()

    await app.run()

    app._live_view.start.assert_awaited_once()
    assert any(t.get_name() == "live_view_sweep" for t in app._bg_tasks)


async def test_startup_runs_the_arming_scheduler_in_the_background(base_config) -> None:
    app = _app_with(base_config)
    app._notifier.update_sensor = AsyncMock(return_value=True)
    app._arming_scheduler.run = AsyncMock()

    await app._finish_startup()
    await asyncio.gather(*app._bg_tasks)

    app._arming_scheduler.run.assert_awaited_once()
    assert any(t.get_name() == "arming_schedule" for t in app._bg_tasks)


def test_live_view_wired_to_downloader_camera_accessors(app):
    from requests.structures import CaseInsensitiveDict

    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": MagicMock()})
    app._downloader._blink = fake_blink

    assert app._live_view.list_cameras() == ["Front Door"]


def test_media_server_wired_to_downloader_camera_accessors(app):
    """Security Feed's list_camera_names/get_camera_snapshot are injected
    directly from the downloader (not routed through LiveViewManager) so
    Security Feed works independently of it — see media_server/'s
    MediaServer.__init__ comment."""
    from requests.structures import CaseInsensitiveDict

    camera = MagicMock()
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    app._downloader._blink = fake_blink

    assert app._media_server._list_camera_names() == ["Front Door"]
    # Bound methods aren't `is`-identical across separate attribute
    # accesses even for the same underlying function+instance - compare by
    # equality (which bound methods do support) instead.
    assert app._media_server._get_camera_snapshot == app._downloader.get_camera_snapshot
    assert (
        app._media_server._get_battery_snapshot == app._downloader.get_battery_snapshot
    )


def test_ci_e2e_mode_replaces_only_external_media_server_collaborators(
    base_config, monkeypatch
):
    from blink_downloader.media_server import faces as faces_routes

    original_availability_check = faces_routes.is_face_recognition_available
    monkeypatch.setattr(
        faces_routes,
        "is_face_recognition_available",
        original_availability_check,
    )
    monkeypatch.setenv("BLINK_E2E_FIXTURES", "1")

    app = BlinkClipDownloaderApp(base_config)
    fixtures = app._e2e_fixtures

    assert fixtures is not None
    assert app._live_view is fixtures.live_view
    assert app._media_server._two_fa_callback == fixtures.auth.submit_two_fa
    assert app._media_server._new_two_fa_code_callback == fixtures.auth.request_new_code
    assert app._media_server._auth_state_getter == fixtures.auth.status
    assert app._media_server._list_camera_names == fixtures.list_camera_names
    assert app._media_server._get_camera_snapshot == fixtures.get_camera_snapshot
    assert app._media_server._get_battery_snapshot == fixtures.get_battery_snapshot
    assert app._media_server._get_sync_module_snapshot == fixtures.sync_module.snapshot
    assert app._media_server._arm_sync_module == fixtures.sync_module.arm_module
    assert app._media_server._arm_camera == fixtures.sync_module.arm_camera
    assert app._media_server._face_embedder is fixtures.face_embedder


async def test_media_server_get_camera_snapshot_reaches_real_camera(app):
    from requests.structures import CaseInsensitiveDict

    picture = whole_jpeg()
    camera = MagicMock()
    camera.image_from_cache = picture
    fake_blink = MagicMock()
    fake_blink.cameras = CaseInsensitiveDict({"Front Door": camera})
    app._downloader._blink = fake_blink

    result = await app._media_server._get_camera_snapshot("Front Door")
    assert result is picture


async def test_run_skips_import_when_library_db_disabled(app, tmp_path):
    """When enable_library_db is False, no DB is created or scanned."""
    app._storage.ensure_directory = MagicMock()
    from blink_downloader.tracker import ClipTracker

    app._tracker = ClipTracker(tmp_path / "tracker.json")

    clip_dir = app._config.download_path / "Front_Door" / "2024-06-01"
    clip_dir.mkdir(parents=True)
    (clip_dir / "Front_Door_20240601_080000.mp4").write_bytes(b"old-clip")

    poll_count = 0

    async def _fake_poll():
        nonlocal poll_count
        poll_count += 1
        app._running = False

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()

    await app.run()

    assert app._db._pool is None  # never initialised


async def test_poll_cycle_local_storage_clips_trigger_notification(app):
    """Local-storage clips trigger the same HA notification as cloud clips."""
    app._config.download_local_storage = True
    local_clip = {
        "id": "local_2",
        "camera": "Garage",
        "path": "/p",
        "timestamp": "t",
        "size_bytes": 1,
        "source": "local_storage",
    }
    app._downloader.download_local_storage_clips = AsyncMock(return_value=[local_clip])

    await app._poll_cycle()

    app._notifier.notify.assert_awaited_once()
    notify_msg = app._notifier.notify.call_args[0][0]
    assert "Garage" in notify_msg


# ---------------------------------------------------------------------------
# Thumbnail backfill in poll cycle
# ---------------------------------------------------------------------------


async def test_poll_cycle_backfills_thumbnails(app):
    from blink_downloader.app import _THUMBNAIL_BACKFILL_BATCH

    app._downloader.backfill_thumbnails = AsyncMock(return_value=0)

    await app._poll_cycle()

    app._downloader.backfill_thumbnails.assert_awaited_once_with(
        _THUMBNAIL_BACKFILL_BATCH
    )


async def test_poll_cycle_logs_when_thumbnails_backfilled(app):
    app._downloader.backfill_thumbnails = AsyncMock(return_value=2)
    await app._poll_cycle()
    app._downloader.backfill_thumbnails.assert_awaited_once()


# ---------------------------------------------------------------------------
# _backfill_clip_durations — startup catch-up for duration=0 rows already
# in the DB, see probe_clip_duration in downloader.py
# ---------------------------------------------------------------------------


async def test_backfill_clip_durations_noop_when_nothing_missing(app):
    app._db.get_clips_missing_duration = AsyncMock(return_value=[])
    app._db.update_clip_duration = AsyncMock()

    await app._backfill_clip_durations()

    app._db.update_clip_duration.assert_not_awaited()


async def test_backfill_clip_durations_probes_and_updates(app, tmp_path):
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"fake")
    app._db.get_clips_missing_duration = AsyncMock(
        return_value=[{"id": "c1", "file_path": str(clip_path)}]
    )
    app._db.update_clip_duration = AsyncMock(return_value=True)

    with patch("blink_downloader.app.probe_clip_duration", AsyncMock(return_value=17)):
        await app._backfill_clip_durations()

    app._db.update_clip_duration.assert_awaited_once_with("c1", 17)


async def test_backfill_clip_durations_skips_when_probe_still_zero(app, tmp_path):
    """A clip ffprobe genuinely can't determine duration for must not
    trigger a pointless UPDATE — it stays in the "missing" set and gets
    tried again next startup instead."""
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"fake")
    app._db.get_clips_missing_duration = AsyncMock(
        return_value=[{"id": "c1", "file_path": str(clip_path)}]
    )
    app._db.update_clip_duration = AsyncMock(return_value=True)

    with patch("blink_downloader.app.probe_clip_duration", AsyncMock(return_value=0)):
        await app._backfill_clip_durations()

    app._db.update_clip_duration.assert_not_awaited()


async def test_backfill_clip_durations_skips_missing_file(app, tmp_path):
    """A clip whose file no longer exists on disk (deleted/moved outside
    the app) must be skipped rather than wasting a probe call that can
    only fail."""
    missing_path = tmp_path / "gone.mp4"
    app._db.get_clips_missing_duration = AsyncMock(
        return_value=[{"id": "c1", "file_path": str(missing_path)}]
    )
    app._db.update_clip_duration = AsyncMock()

    with patch(
        "blink_downloader.app.probe_clip_duration", AsyncMock(return_value=17)
    ) as mock_probe:
        await app._backfill_clip_durations()

    mock_probe.assert_not_awaited()
    app._db.update_clip_duration.assert_not_awaited()


# ---------------------------------------------------------------------------
# __init__ — AI analyzer wiring: camera_configs.json (web UI) merged with
# options.json, then passed to create_analyzer(). This is the machinery
# that gives each camera its own perspective/description/car-camera flag.
# ---------------------------------------------------------------------------


def _build_app_with_camera_configs(
    base_config, tmp_path, cfg_entries, **config_overrides
):
    """Construct a BlinkClipDownloaderApp with AI enabled and a fake
    camera_configs.json, capturing the kwargs passed to create_analyzer()."""
    import dataclasses

    cfg_file = tmp_path / "camera_configs.json"
    if cfg_entries is not None:
        cfg_file.write_text(json.dumps(cfg_entries))

    config = dataclasses.replace(
        base_config,
        ai_analysis_enabled=True,
        ollama_url="http://localhost:11434",
        **config_overrides,
    )

    with (
        patch("blink_downloader.app.CAMERA_CONFIGS_FILE", cfg_file),
        patch("blink_downloader.app.create_analyzer") as mock_create_analyzer,
    ):
        mock_create_analyzer.return_value = MagicMock()
        app = BlinkClipDownloaderApp(config)

    return app, mock_create_analyzer


def test_init_wires_vision_pipeline_from_config(
    base_config, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The optional CV pipeline config fields must reach the analyzer via
    attach_vision_pipeline(), so enabling a toggle in options.json actually
    turns the corresponding vision-pipeline stage on."""
    from blink_downloader.vision import VisionPipeline

    monkeypatch.delenv("HF_TOKEN", raising=False)
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        None,
        ai_enhanced_detection_enabled=True,
        ai_object_detection_model="yolo11s.pt",
        ai_depth_estimation_model="depth-anything/Depth-Anything-V2-Base-hf",
        ai_face_recognition_enabled=True,
        hf_token="hf_test_token",
    )

    mock_analyzer = mock_create_analyzer.return_value
    mock_analyzer.attach_vision_pipeline.assert_called_once()
    pipeline = mock_analyzer.attach_vision_pipeline.call_args.args[0]
    assert isinstance(pipeline, VisionPipeline)
    config = pipeline._config
    assert config.enhanced_detection_enabled is True
    assert config.object_detection_model == "yolo11s.pt"
    assert config.depth_estimation_model == "depth-anything/Depth-Anything-V2-Base-hf"
    assert config.face_recognition_enabled is True
    assert config.face_frame_width == 640
    assert config.hf_token == "hf_test_token"


def test_face_recognition_resolution_reaches_recognition_and_enrollment(
    base_config, tmp_path
) -> None:
    """Recognition and the Biometrics tab's enrollment scans must use the
    same width — a face enrolled at one size matches poorly at another."""
    app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        None,
        ai_face_recognition_enabled=True,
        ai_face_recognition_resolution="very_high",
    )
    pipeline = mock_create_analyzer.return_value.attach_vision_pipeline.call_args.args[
        0
    ]
    assert pipeline._config.face_frame_width == 1280
    assert app._media_server._face_frame_width == 1280
    assert app._media_server._face_recognition_enabled is True


@pytest.mark.parametrize(
    ("backend", "model"), [("facenet", "facenet-vggface2"), ("opencv", "opencv-sface")]
)
def test_face_recognition_backend_reaches_recognition_and_enrollment(
    base_config, tmp_path, backend, model
) -> None:
    """Recognition and the Biometrics tab must read faces in the same
    embedding space, or enrolling someone could never match them."""
    app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        None,
        ai_face_recognition_enabled=True,
        ai_face_recognition_backend=backend,
    )
    pipeline = mock_create_analyzer.return_value.attach_vision_pipeline.call_args.args[
        0
    ]
    assert pipeline._config.face_backend == backend
    assert pipeline._face_embedder.model.name == model
    assert app._media_server._face_backend == backend
    assert app._media_server._face_model.name == model
    assert app._media_server._face_embedder.model.name == model


@pytest.mark.parametrize(
    ("overrides", "active", "named"),
    [
        ({"ai_routine_door_use_enabled": False}, False, None),
        ({"ai_routine_door_use_enabled": True}, False, "ai_enhanced_detection_enabled"),
        (
            {
                "ai_routine_door_use_enabled": True,
                "ai_enhanced_detection_enabled": True,
                "ai_security_events_enabled": False,
            },
            False,
            "ai_security_events_enabled",
        ),
        (
            {
                "ai_routine_door_use_enabled": True,
                "ai_enhanced_detection_enabled": True,
                "ai_temporal_scan_frames": 0,
            },
            False,
            "ai_temporal_scan_frames above 0",
        ),
        (
            {
                "ai_routine_door_use_enabled": True,
                "ai_enhanced_detection_enabled": True,
            },
            True,
            None,
        ),
    ],
    ids=["off", "no-detection", "no-security-layer", "no-scan", "on"],
)
def test_routine_door_use_reaches_the_analyzer_only_when_it_can_work(
    base_config,
    tmp_path,
    caplog: pytest.LogCaptureFixture,
    overrides: dict,
    active: bool,
    named: str | None,
) -> None:
    """It reads tracked people off the evenly spaced scan, so turned on
    without those it must do nothing -- and say why, because a switch that
    silently does nothing looks like a feature that does not work."""
    with caplog.at_level(logging.WARNING, logger="blink_downloader.app"):
        _app, mock_create_analyzer = _build_app_with_camera_configs(
            base_config, tmp_path, None, **overrides
        )

    settings = mock_create_analyzer.call_args.kwargs["settings"].security_settings
    assert settings.routine_door_use is active
    if named is None:
        assert "ai_routine_door_use_enabled is on but" not in caplog.text
    else:
        assert "ai_routine_door_use_enabled is on but will do nothing" in caplog.text
        assert named in caplog.text


@pytest.mark.parametrize("ignore_unclear", [False, True])
def test_ignore_unclear_faces_reaches_the_vision_pipeline(
    base_config, tmp_path, ignore_unclear: bool
) -> None:
    """Off by default and only on when asked: the option decides whether the
    bypass can lean on faces too poor to identify, so it has to arrive at the
    recognizer exactly as set."""
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        None,
        ai_face_recognition_enabled=True,
        ai_face_recognition_ignore_unclear_faces=ignore_unclear,
    )
    pipeline = mock_create_analyzer.return_value.attach_vision_pipeline.call_args.args[
        0
    ]
    assert pipeline._config.face_ignore_unclear is ignore_unclear


def test_init_sets_huggingface_token_environment(base_config, monkeypatch) -> None:
    import dataclasses

    monkeypatch.delenv("HF_TOKEN", raising=False)
    config = dataclasses.replace(base_config, hf_token="hf_test_token")

    BlinkClipDownloaderApp(config)

    assert os.environ["HF_TOKEN"] == "hf_test_token"

    monkeypatch.delenv("HF_TOKEN", raising=False)
    BlinkClipDownloaderApp(dataclasses.replace(base_config, hf_token=""))

    assert "HF_TOKEN" not in os.environ


def test_init_camera_configs_ui_file_populates_descriptions_and_car_cameras(
    base_config, tmp_path
):
    """Each camera's own description and car-camera flag from the web UI
    AI tab must reach the analyzer, giving cameras independent perspectives
    (e.g. a driveway camera watching the car vs. a front-door camera
    watching for package theft)."""
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        [
            {
                "camera": "Driveway",
                "description": "Watches the driveway and the owner's car",
                "custom_prompt": "",
                "is_car_camera": True,
            },
            {
                "camera": "Front Door",
                "description": "Watches for package theft and unauthorized entry",
                "custom_prompt": "Flag anyone lingering near the porch.",
                "is_car_camera": False,
                "auto_analyze": False,
            },
        ],
    )

    kwargs = mock_create_analyzer.call_args.kwargs
    assert kwargs["settings"].camera_descriptions == {
        "Driveway": "Watches the driveway and the owner's car",
        "Front Door": "Watches for package theft and unauthorized entry",
    }
    assert kwargs["settings"].camera_prompts == {
        "Front Door": "Flag anyone lingering near the porch."
    }
    assert kwargs["settings"].car_cameras == ["Driveway"]
    assert _app._auto_analysis_disabled_cameras == {"Front Door"}


def test_init_camera_configs_car_zone_reaches_analyzer(base_config, tmp_path) -> None:
    """A valid car_zone rectangle in camera_configs.json must reach
    create_analyzer() as a normalised float dict keyed by camera name."""
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        [
            {
                "camera": "Driveway",
                "description": "",
                "custom_prompt": "",
                "is_car_camera": True,
                "car_zone": {
                    "x_min": "0.2",
                    "y_min": 0.3,
                    "x_max": 0.8,
                    "y_max": 0.9,
                },
            },
            {
                "camera": "Front Door",
                "description": "",
                "custom_prompt": "",
                "is_car_camera": False,
            },
        ],
    )

    kwargs = mock_create_analyzer.call_args.kwargs
    assert kwargs["settings"].car_zones == {
        "Driveway": {
            "shape": "rect",
            "x_min": 0.2,
            "y_min": 0.3,
            "x_max": 0.8,
            "y_max": 0.9,
        }
    }


def test_init_camera_configs_polygon_car_zone_reaches_analyzer(
    base_config, tmp_path
) -> None:
    """A freeform polygon car_zone in camera_configs.json must reach
    create_analyzer() normalised the same way a rectangle does."""
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        [
            {
                "camera": "Driveway",
                "description": "",
                "custom_prompt": "",
                "is_car_camera": True,
                "car_zone": {
                    "shape": "polygon",
                    "points": [[0.1, 0.1], [0.5, 0.1], [0.3, 0.5]],
                },
            }
        ],
    )

    kwargs = mock_create_analyzer.call_args.kwargs
    assert kwargs["settings"].car_zones == {
        "Driveway": {
            "shape": "polygon",
            "points": [[0.1, 0.1], [0.5, 0.1], [0.3, 0.5]],
        }
    }


def test_init_camera_configs_malformed_car_zone_is_ignored(
    base_config, tmp_path
) -> None:
    """A car_zone missing a required key must be skipped rather than crash
    startup or reach the analyzer as a broken/partial rectangle."""
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        [
            {
                "camera": "Driveway",
                "description": "",
                "custom_prompt": "",
                "is_car_camera": True,
                "car_zone": {"x_min": 0.2, "y_min": 0.3, "x_max": 0.8},
            }
        ],
    )

    assert mock_create_analyzer.call_args.kwargs["settings"].car_zones is None


def test_init_camera_configs_inverted_car_zone_is_ignored(
    base_config, tmp_path
) -> None:
    """An inverted rectangle (x_min >= x_max) — e.g. from hand-editing
    camera_configs.json outside the web UI — must be rejected the same way
    the PUT handler rejects it, not silently reach the live analyzer as a
    degenerate zone. Both paths share MediaServer._normalize_car_zone so
    they can't drift out of sync."""
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        [
            {
                "camera": "Driveway",
                "description": "",
                "custom_prompt": "",
                "is_car_camera": True,
                "car_zone": {"x_min": 0.9, "y_min": 0.3, "x_max": 0.1, "y_max": 0.9},
            }
        ],
    )

    assert mock_create_analyzer.call_args.kwargs["settings"].car_zones is None


def test_init_camera_configs_options_json_fills_gaps_not_covered_by_ui(
    base_config, tmp_path
):
    """options.json ai_camera_descriptions/ai_camera_prompts only apply to
    cameras the web UI file doesn't already cover (backward compatibility)."""
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        [
            {
                "camera": "Driveway",
                "description": "UI description",
                "custom_prompt": "",
                "is_car_camera": False,
            }
        ],
        ai_camera_descriptions=[
            {
                "camera": "Driveway",
                "description": "options.json description (should be ignored)",
            },
            {"camera": "Backyard", "description": "options.json backyard description"},
        ],
    )

    kwargs = mock_create_analyzer.call_args.kwargs
    assert kwargs["settings"].camera_descriptions == {
        "Driveway": "UI description",
        "Backyard": "options.json backyard description",
    }


def test_init_camera_prompts_options_json_fills_gaps_not_covered_by_ui(
    base_config, tmp_path
):
    """options.json ai_camera_prompts mirrors the descriptions fallback: it
    only fills in cameras the web UI file doesn't already cover, and
    malformed entries in the UI file (no "camera" key) are skipped."""
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        [
            {
                "camera": "Driveway",
                "description": "",
                "custom_prompt": "UI prompt",
                "is_car_camera": False,
            },
            {"description": "missing camera key, should be skipped"},
            "not even a dict",
        ],
        ai_camera_prompts=[
            {"camera": "Driveway", "prompt": "options.json prompt (should be ignored)"},
            {"camera": "Backyard", "prompt": "options.json backyard prompt"},
        ],
    )

    kwargs = mock_create_analyzer.call_args.kwargs
    assert kwargs["settings"].camera_prompts == {
        "Driveway": "UI prompt",
        "Backyard": "options.json backyard prompt",
    }


def test_init_car_cameras_ui_checkboxes_take_priority_over_options(
    base_config, tmp_path
):
    """A non-empty web-UI car-camera selection overrides options.json's
    legacy ai_car_cameras list entirely (not merged)."""
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        [
            {
                "camera": "Driveway",
                "description": "",
                "custom_prompt": "",
                "is_car_camera": True,
            }
        ],
        ai_car_cameras=["Front Door"],
    )

    assert mock_create_analyzer.call_args.kwargs["settings"].car_cameras == ["Driveway"]


def test_init_car_cameras_falls_back_to_options_when_ui_file_has_none_checked(
    base_config, tmp_path
):
    """No web-UI file at all falls back to options.json's ai_car_cameras."""
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        None,  # no camera_configs.json written
        ai_car_cameras=["Front Door"],
    )

    assert mock_create_analyzer.call_args.kwargs["settings"].car_cameras == [
        "Front Door"
    ]


def test_init_corrupt_camera_configs_file_falls_back_to_options_json(
    base_config, tmp_path, caplog
):
    """A corrupt camera_configs.json must not crash startup — options.json
    values should still reach the analyzer, and the failure must be logged
    rather than silently swallowed (this is the only place a user would
    learn why their per-camera settings stopped applying)."""
    import dataclasses

    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text("{not valid json")

    config = dataclasses.replace(
        base_config,
        ai_analysis_enabled=True,
        ollama_url="http://localhost:11434",
        ai_camera_descriptions=[
            {"camera": "Driveway", "description": "fallback description"}
        ],
    )

    with (
        patch("blink_downloader.app.CAMERA_CONFIGS_FILE", cfg_file),
        patch("blink_downloader.app.create_analyzer") as mock_create_analyzer,
        caplog.at_level("WARNING"),
    ):
        mock_create_analyzer.return_value = MagicMock()
        BlinkClipDownloaderApp(config)

    assert mock_create_analyzer.call_args.kwargs["settings"].camera_descriptions == {
        "Driveway": "fallback description"
    }
    assert "Could not load" in caplog.text


def _build_app_with_vehicle_settings(
    base_config, tmp_path, vehicle_settings_content, **config_overrides
):
    """Construct a BlinkClipDownloaderApp with AI enabled and a fake
    vehicle_settings.json, capturing the kwargs passed to create_analyzer().
    camera_configs.json stays unwritten (conftest's data_dir fixture)."""
    import dataclasses

    vehicle_file = tmp_path / "vehicle_settings.json"
    if vehicle_settings_content is not None:
        vehicle_file.write_text(json.dumps(vehicle_settings_content))

    config = dataclasses.replace(
        base_config,
        ai_analysis_enabled=True,
        ollama_url="http://localhost:11434",
        **config_overrides,
    )

    with (
        patch("blink_downloader.app.VEHICLE_SETTINGS_FILE", vehicle_file),
        patch("blink_downloader.app.create_analyzer") as mock_create_analyzer,
    ):
        mock_create_analyzer.return_value = MagicMock()
        app = BlinkClipDownloaderApp(config)

    return app, mock_create_analyzer


def test_init_vehicle_settings_ui_file_overrides_options_json(
    base_config, tmp_path
) -> None:
    """A protected-vehicle description saved via the Vehicles tab
    (vehicle_settings.json) must survive a restart and reach the analyzer,
    taking priority over options.json's ai_car_description — the same "web
    UI file overrides config.yaml option once written" contract
    camera_configs.json already has (see CLAUDE.md)."""
    _app, mock_create_analyzer = _build_app_with_vehicle_settings(
        base_config,
        tmp_path,
        {"car_description": "Silver Kia Forte"},
        ai_car_description="options.json description (should be ignored)",
    )

    assert (
        mock_create_analyzer.call_args.kwargs["settings"].car_description
        == "Silver Kia Forte"
    )


def test_init_vehicle_settings_falls_back_to_options_when_file_missing(
    base_config, tmp_path
) -> None:
    """No vehicle_settings.json yet (never saved from the Vehicles tab)
    falls back to options.json's ai_car_description, matching the "falls
    back to config.yaml only until first written" contract."""
    _app, mock_create_analyzer = _build_app_with_vehicle_settings(
        base_config,
        tmp_path,
        None,  # no vehicle_settings.json written
        ai_car_description="options.json description",
    )

    assert (
        mock_create_analyzer.call_args.kwargs["settings"].car_description
        == "options.json description"
    )


def _build_app_with_finetune_state(
    base_config, tmp_path, finetune_state_content, **config_overrides
):
    """Same pattern as _build_app_with_vehicle_settings, but for the
    activated-Moondream-checkpoint state file."""
    import dataclasses

    state_file = tmp_path / "finetune_state.json"
    if finetune_state_content is not None:
        state_file.write_text(json.dumps(finetune_state_content))

    config = dataclasses.replace(
        base_config,
        ai_analysis_enabled=True,
        ollama_url="http://localhost:11434",
        **config_overrides,
    )

    with (
        patch("blink_downloader.app.FINETUNE_STATE_FILE", state_file),
        patch("blink_downloader.app.create_analyzer") as mock_create_analyzer,
    ):
        mock_create_analyzer.return_value = MagicMock()
        app = BlinkClipDownloaderApp(config)

    return app, mock_create_analyzer


def test_init_finetune_state_ui_file_overrides_options_json(
    base_config, tmp_path
) -> None:
    """An activated fine-tune checkpoint (finetune_state.json, written by
    MediaServer._handle_finetune_activate) must survive a restart and reach
    the analyzer, taking priority over options.json's
    moondream_finetune_model — without this, activating a checkpoint from
    the AI tab would silently revert to the base model on every restart."""
    _app, mock_create_analyzer = _build_app_with_finetune_state(
        base_config,
        tmp_path,
        {"active_model_id": "moondream3-preview/abc123@50"},
        moondream_finetune_model="options.json model (should be ignored)",
    )

    assert (
        mock_create_analyzer.call_args.kwargs["credentials"].moondream_finetune_model
        == "moondream3-preview/abc123@50"
    )


def test_init_finetune_state_falls_back_to_options_when_file_missing(
    base_config, tmp_path
) -> None:
    """No finetune_state.json yet (no checkpoint ever activated) falls back
    to options.json's moondream_finetune_model."""
    _app, mock_create_analyzer = _build_app_with_finetune_state(
        base_config,
        tmp_path,
        None,  # no finetune_state.json written
        moondream_finetune_model="options.json model",
    )

    assert (
        mock_create_analyzer.call_args.kwargs["credentials"].moondream_finetune_model
        == "options.json model"
    )


def test_init_corrupt_vehicle_settings_file_falls_back_to_options_json(
    base_config, tmp_path, caplog
) -> None:
    """A corrupt vehicle_settings.json must not crash startup — options.json
    should still reach the analyzer, mirroring camera_configs.json's
    corrupt-file handling — and the failure must be logged, not silently
    swallowed."""
    vehicle_file = tmp_path / "vehicle_settings.json"
    vehicle_file.write_text("{not valid json")

    import dataclasses

    config = dataclasses.replace(
        base_config,
        ai_analysis_enabled=True,
        ollama_url="http://localhost:11434",
        ai_car_description="options.json fallback description",
    )

    with (
        patch("blink_downloader.app.VEHICLE_SETTINGS_FILE", vehicle_file),
        patch("blink_downloader.app.create_analyzer") as mock_create_analyzer,
        caplog.at_level("WARNING"),
    ):
        mock_create_analyzer.return_value = MagicMock()
        BlinkClipDownloaderApp(config)

    assert (
        mock_create_analyzer.call_args.kwargs["settings"].car_description
        == "options.json fallback description"
    )
    assert "Could not load" in caplog.text


def test_init_corrupt_finetune_state_file_falls_back_to_options_json(
    base_config, tmp_path, caplog
) -> None:
    """A corrupt finetune_state.json must not crash startup either — the
    moondream_finetune_model option still reaches the analyzer, and the
    failure is logged."""
    state_file = tmp_path / "finetune_state.json"
    state_file.write_text("{not valid json")

    import dataclasses

    config = dataclasses.replace(
        base_config,
        ai_analysis_enabled=True,
        ollama_url="http://localhost:11434",
        moondream_finetune_model="options.json model",
    )

    with (
        patch("blink_downloader.app.FINETUNE_STATE_FILE", state_file),
        patch("blink_downloader.app.create_analyzer") as mock_create_analyzer,
        caplog.at_level("WARNING"),
    ):
        mock_create_analyzer.return_value = MagicMock()
        BlinkClipDownloaderApp(config)

    assert (
        mock_create_analyzer.call_args.kwargs["credentials"].moondream_finetune_model
        == "options.json model"
    )
    assert "moondream_finetune_model option" in caplog.text


def test_init_attaches_db_and_creates_analysis_queue(base_config, tmp_path):
    """When create_analyzer() succeeds, the app must wire up the scene
    baseline DB and background analysis queue so the smart-brain baseline
    and long-clip frame doubling actually run."""
    app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config, tmp_path, None
    )

    mock_create_analyzer.return_value.attach_database.assert_called_once_with(app._db)
    assert app._analysis_queue is not None
    assert app._alert_dispatcher is not None


def test_init_analyzer_disabled_skips_queue_creation(base_config, tmp_path):
    """create_analyzer() returning None (e.g. missing ollama_url) must leave
    the analysis queue unset rather than wiring up a queue around a
    nonexistent analyzer. The notification dispatcher is still constructed
    unconditionally so the web UI's "Send Test Email" button works even
    before AI analysis is configured."""
    import dataclasses

    config = dataclasses.replace(
        base_config,
        ai_analysis_enabled=True,
        ollama_url="",  # ClipAnalyzer requires this; create_analyzer returns None
    )
    app = BlinkClipDownloaderApp(config)

    assert app._analyzer is None
    assert app._analysis_queue is None
    assert app._alert_dispatcher is not None


def test_init_constructs_gdrive_client_and_queue_unconditionally(base_config):
    """Unlike AI analysis (gated on ai_analysis_enabled), Google Drive backup
    has no config-level enable flag — client_id/secret/backup_policy are all
    set later from the Storage tab, so GDriveClient/GDriveUploadQueue must
    always exist (just inert/disconnected until the user configures/connects
    them), the same way _alert_dispatcher is unconditional above."""
    app = BlinkClipDownloaderApp(base_config)

    assert app._gdrive_client is not None
    assert app._gdrive_queue is not None
    assert app._gdrive_client.connected is False


# ---------------------------------------------------------------------------
# _publish_storage_sensors (see ha_entities.py)
# ---------------------------------------------------------------------------


async def test_poll_cycle_publishes_both_storage_sensors(app):
    app._gdrive_queue.get_queue_status = AsyncMock(
        return_value={"pending": 2, "failed": 0, "completed": 7}
    )

    await app._poll_cycle()

    written = {
        call.args[0]: call.args for call in app._notifier.update_sensor.await_args_list
    }
    assert "sensor.blink_local_storage" in written
    assert "sensor.blink_cloud_storage" in written
    assert written["sensor.blink_cloud_storage"][2]["pending_uploads"] == 2


async def test_storage_sensors_skip_the_drive_quota_call_when_not_connected(app):
    app._gdrive_client.connected = False
    app._gdrive_client.get_quota = AsyncMock(return_value=None)

    await app._poll_cycle()

    app._gdrive_client.get_quota.assert_not_awaited()


async def test_storage_sensors_report_the_drive_quota_when_connected(app):
    app._gdrive_client.connected = True
    # is_configured is a read-only property over the OAuth client pair.
    app._gdrive_client._client_id = "id"
    app._gdrive_client._client_secret = "secret"
    app._gdrive_client.get_quota = AsyncMock(
        return_value=SimpleNamespace(
            limit=100 * 1024**3, usage=90 * 1024**3, usage_in_drive=1024**3
        )
    )

    await app._poll_cycle()

    cloud = next(
        call.args
        for call in app._notifier.update_sensor.await_args_list
        if call.args[0] == "sensor.blink_cloud_storage"
    )
    assert cloud[1] == "90.0"
    assert cloud[2]["provider"] == "google_drive"


async def test_storage_sensors_are_published_when_the_quota_stops_downloads(app):
    """A full library is exactly when a storage-threshold automation needs
    the sensor to be current."""
    app._storage.is_over_quota = MagicMock(return_value=True)

    await app._poll_cycle()

    names = [call.args[0] for call in app._notifier.update_sensor.await_args_list]
    assert "sensor.blink_local_storage" in names
    assert "sensor.blink_cloud_storage" in names
    app._downloader.download_new_clips.assert_not_awaited()


def test_init_hands_marked_assets_to_the_analyzer(
    base_config, tmp_path, monkeypatch
) -> None:
    """Assets marked on the Assets tab must reach the analyzer on startup,
    not only after the next save from the tab."""
    import dataclasses

    from blink_downloader import protected_assets

    assets_file = tmp_path / "protected_assets.json"
    asset = {
        "id": "abc123def456",
        "camera": "Porch",
        "name": "Front door",
        "asset_type": "door",
        "description": "",
        "zone": {
            "shape": "rect",
            "x_min": 0.1,
            "y_min": 0.1,
            "x_max": 0.3,
            "y_max": 0.9,
        },
        "enabled": True,
        "created_at": "",
        "updated_at": "",
    }
    assets_file.write_text(json.dumps({"assets": [asset]}))
    monkeypatch.setattr(protected_assets, "ASSETS_FILE", assets_file)
    config = dataclasses.replace(
        base_config, ai_analysis_enabled=True, ollama_url="http://localhost:11434"
    )
    with patch("blink_downloader.app.create_analyzer") as mock_create_analyzer:
        mock_create_analyzer.return_value = MagicMock()
        BlinkClipDownloaderApp(config)

    analyzer = mock_create_analyzer.return_value
    analyzer.update_protected_assets.assert_called_once_with([asset])


# ---------------------------------------------------------------------------
# Rich alerts: the "Not a threat" button's wiring
# ---------------------------------------------------------------------------


def _app_with(base_config, **changes) -> BlinkClipDownloaderApp:
    import dataclasses

    return BlinkClipDownloaderApp(dataclasses.replace(base_config, **changes))


def test_the_watcher_hears_the_button_only_for_a_companion_app_target(
    base_config,
) -> None:
    phone = _app_with(
        base_config, mobile_app_enabled=True, mobile_app_target="mobile_app_pixel"
    )
    assert (
        phone._event_watcher._on_notification_action
        == phone._alert_action_handler.handle
    )

    group = _app_with(
        base_config, mobile_app_enabled=True, mobile_app_target="family_group"
    )
    assert group._event_watcher._on_notification_action is None

    off = _app_with(
        base_config, mobile_app_enabled=False, mobile_app_target="mobile_app_pixel"
    )
    assert off._event_watcher._on_notification_action is None


def test_the_dispatcher_builds_rich_alerts_with_the_configured_image_choice(
    base_config,
) -> None:
    app = _app_with(base_config, alert_include_image=False)
    rich = app._alert_dispatcher._rich
    assert rich is not None
    assert rich._include_image is False
    assert rich._signer is app._alert_action_signer


async def test_the_watcher_starts_for_the_button_alone(base_config) -> None:
    """Turning off event-driven downloads must not also turn off the button:
    the watcher still starts, subscribed to the button's event only."""
    app = _app_with(
        base_config,
        watch_ha_events=False,
        supervisor_token="tok",
        mobile_app_enabled=True,
        mobile_app_target="mobile_app_pixel",
    )
    app._notifier.update_sensor = AsyncMock(return_value=True)
    app._event_watcher.start = AsyncMock()
    assert app._event_watcher._event_types() == ["mobile_app_notification_action"]

    await app._finish_startup()
    # The arming scheduler's loop never returns, so it is not waited for.
    await asyncio.gather(
        *(t for t in app._bg_tasks if t.get_name() != "arming_schedule")
    )

    app._event_watcher.start.assert_awaited_once()
    for task in app._bg_tasks:
        task.cancel()


async def test_the_watcher_stays_off_with_nothing_to_hear(base_config) -> None:
    app = _app_with(
        base_config,
        watch_ha_events=False,
        supervisor_token="tok",
        mobile_app_enabled=False,
    )
    app._notifier.update_sensor = AsyncMock(return_value=True)
    app._event_watcher.start = AsyncMock()

    await app._finish_startup()

    app._event_watcher.start.assert_not_awaited()
    assert not [t for t in app._bg_tasks if t.get_name() == "event_watcher"]


async def _run_once_with_media_server(app, tracker_path):
    import dataclasses

    from blink_downloader.tracker import ClipTracker

    app._config = dataclasses.replace(
        app._config, enable_media_server=True, media_server_port=8123
    )
    app._tracker = ClipTracker(tracker_path)
    app._media_server.start = AsyncMock()
    app._live_view.start = AsyncMock()
    app._notifier.announce = AsyncMock(return_value=True)

    async def _fake_poll():
        await asyncio.sleep(0)
        app._running = False

    app._poll_cycle = _fake_poll
    app._wait_with_trigger_check = AsyncMock()
    await app.run()


async def test_run_tells_an_existing_install_once_that_sign_in_is_on(app, tmp_path):
    """The first start with direct-port sign-in, on an install that has run
    before, says what changed for anything Home Assistant points at 8099."""
    tracker_path = tmp_path / "tracker.json"
    tracker_path.write_text("{}")

    await _run_once_with_media_server(app, tracker_path)

    app._notifier.announce.assert_awaited_once()
    message = app._notifier.announce.call_args.args[0]
    assert "port 8123 now asks for your Home Assistant username" in message
    assert "Automations tab" in message
    assert (
        app._notifier.announce.call_args.kwargs["notification_id"]
        == "blink_direct_access_login"
    )

    # The secrets exist now, so the next start says nothing.
    app._running = True
    await _run_once_with_media_server(app, tracker_path)
    app._notifier.announce.assert_not_awaited()


async def test_run_says_nothing_to_a_fresh_install(app, tmp_path):
    await _run_once_with_media_server(app, tmp_path / "never-written.json")
    app._notifier.announce.assert_not_awaited()


async def test_run_says_nothing_with_sign_in_off(app, tmp_path):
    import dataclasses

    tracker_path = tmp_path / "tracker.json"
    tracker_path.write_text("{}")
    app._media_server._access.enabled = False
    app._config = dataclasses.replace(app._config, direct_access_login=False)

    await _run_once_with_media_server(app, tracker_path)
    app._notifier.announce.assert_not_awaited()


# ---------------------------------------------------------------------------
# HTTPS for the direct port
# ---------------------------------------------------------------------------


def _ssl_config(app, **changes):
    import dataclasses

    return dataclasses.replace(app._config, **{"enable_media_server": True, **changes})


def test_no_certificate_is_loaded_with_https_off(app):
    with patch("blink_downloader.app.load_ssl_context") as load:
        assert app._load_ssl_context(_ssl_config(app, ssl=False)) is None
    load.assert_not_called()


def test_no_certificate_is_loaded_with_the_web_ui_off(app):
    with patch("blink_downloader.app.load_ssl_context") as load:
        config = _ssl_config(app, ssl=True, enable_media_server=False)
        assert app._load_ssl_context(config) is None
    load.assert_not_called()


def test_the_configured_certificate_is_loaded(app):
    config = _ssl_config(app, ssl=True, certfile="a.crt", keyfile="a.key")
    with patch("blink_downloader.app.load_ssl_context") as load:
        assert app._load_ssl_context(config) is load.return_value
    load.assert_called_once_with("a.crt", "a.key")


def test_a_bad_certificate_is_an_error_not_a_crash(app, caplog):
    from blink_downloader.media_server.tls import TlsConfigError

    config = _ssl_config(app, ssl=True)
    with patch(
        "blink_downloader.app.load_ssl_context",
        side_effect=TlsConfigError("/ssl/fullchain.pem does not exist"),
    ):
        assert app._load_ssl_context(config) is None
    assert "/ssl/fullchain.pem does not exist" in caplog.text
    assert "stays on plain HTTP" in caplog.text


# ---------------------------------------------------------------------------
# Hugging Face and Replicate (6.1.2): credentials, and where detection runs
# ---------------------------------------------------------------------------


def test_new_provider_credentials_and_models_reach_create_analyzer(
    base_config, tmp_path
) -> None:
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        None,
        ai_provider="huggingface",
        huggingface_api_key="hf_dedicated",
        huggingface_model="Qwen/Qwen3.5-9B:cheapest",
        replicate_api_key="r8_token",
        replicate_model="google/gemini-2.5-flash",
    )
    credentials = mock_create_analyzer.call_args.kwargs["credentials"]
    assert credentials.huggingface_api_key == "hf_dedicated"
    assert credentials.huggingface_model == "Qwen/Qwen3.5-9B:cheapest"
    assert credentials.replicate_api_key == "r8_token"
    assert credentials.replicate_model == "google/gemini-2.5-flash"


def test_hf_token_stands_in_for_a_blank_huggingface_api_key(
    base_config, tmp_path
) -> None:
    """One token with the inference permission should not have to be typed
    twice: the download token is the fallback."""
    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        None,
        ai_provider="huggingface",
        hf_token="hf_download",
    )
    credentials = mock_create_analyzer.call_args.kwargs["credentials"]
    assert credentials.huggingface_api_key == "hf_download"


def test_remote_detection_settings_reach_the_vision_pipeline(
    base_config, tmp_path
) -> None:
    from blink_downloader.vision import RemoteObjectDetector

    _app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config,
        tmp_path,
        None,
        ai_enhanced_detection_enabled=True,
        ai_vision_backend="huggingface",
        ai_remote_detection_model="facebook/detr-resnet-101",
        huggingface_api_key="hf_dedicated",
        hf_token="hf_download",
    )
    pipeline = mock_create_analyzer.return_value.attach_vision_pipeline.call_args.args[
        0
    ]
    assert pipeline._config.vision_backend == "huggingface"
    assert pipeline._config.remote_detection_model == "facebook/detr-resnet-101"
    # Model downloads keep using hf_token; the remote detector gets the key
    # made for calling Hugging Face's servers.
    assert pipeline._config.hf_token == "hf_download"
    assert pipeline._config.remote_detection_token == "hf_dedicated"
    assert isinstance(pipeline._detector, RemoteObjectDetector)


def test_detection_stays_local_by_default(base_config, tmp_path) -> None:
    from blink_downloader.vision import ObjectDetector

    app, mock_create_analyzer = _build_app_with_camera_configs(
        base_config, tmp_path, None, ai_enhanced_detection_enabled=True
    )
    pipeline = mock_create_analyzer.return_value.attach_vision_pipeline.call_args.args[
        0
    ]
    assert isinstance(pipeline._detector, ObjectDetector)
    assert app._remote_vision is False
    assert app._media_server._remote_vision is False


def test_remote_detection_is_announced_and_told_to_the_media_server(
    base_config, tmp_path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="blink_downloader.app"):
        app, _ = _build_app_with_camera_configs(
            base_config,
            tmp_path,
            None,
            ai_enhanced_detection_enabled=True,
            ai_vision_backend="huggingface",
            huggingface_api_key="hf_dedicated",
        )
    assert app._remote_vision is True
    assert app._media_server._remote_vision is True
    assert "object detection runs on Hugging Face" in caplog.text
    assert "never leave this device" in caplog.text
    assert "cannot run" not in caplog.text


def test_remote_detection_without_a_token_warns_that_it_cannot_run(
    base_config, tmp_path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="blink_downloader.app"):
        app, _ = _build_app_with_camera_configs(
            base_config,
            tmp_path,
            None,
            ai_enhanced_detection_enabled=True,
            ai_vision_backend="huggingface",
        )
    assert app._remote_vision is True
    assert "neither huggingface_api_key nor hf_token is set" in caplog.text


@pytest.mark.parametrize(
    "overrides",
    [
        {"ai_vision_backend": "huggingface"},  # detection itself is off
        {"ai_enhanced_detection_enabled": True},  # backend is local
    ],
    ids=["detection-off", "backend-local"],
)
def test_nothing_is_uploaded_unless_detection_is_on_and_set_to_huggingface(
    base_config, tmp_path, caplog: pytest.LogCaptureFixture, overrides: dict
) -> None:
    with caplog.at_level(logging.INFO, logger="blink_downloader.app"):
        app, _ = _build_app_with_camera_configs(
            base_config, tmp_path, None, **overrides
        )
    assert app._remote_vision is False
    assert "Hugging Face" not in caplog.text


def test_routine_door_use_says_it_needs_local_detection(
    base_config, tmp_path, caplog: pytest.LogCaptureFixture
) -> None:
    """Remote detection returns boxes without tracks, and a door visit is one
    person's continuous track -- so the switch would do nothing, silently."""
    with caplog.at_level(logging.WARNING, logger="blink_downloader.app"):
        _app, mock_create_analyzer = _build_app_with_camera_configs(
            base_config,
            tmp_path,
            None,
            ai_routine_door_use_enabled=True,
            ai_enhanced_detection_enabled=True,
            ai_vision_backend="huggingface",
        )
    settings = mock_create_analyzer.call_args.kwargs["settings"].security_settings
    assert settings.routine_door_use is False
    assert "ai_vision_backend set to local" in caplog.text


@pytest.mark.parametrize(
    ("provider", "overrides", "expected"),
    [
        ("huggingface", {"huggingface_model": "Qwen/Qwen3.5-9B"}, "Qwen/Qwen3.5-9B"),
        ("replicate", {"replicate_model": "openai/gpt-4o"}, "openai/gpt-4o"),
    ],
)
async def test_finish_startup_logs_the_model_of_the_new_providers(
    app, caplog, provider: str, overrides: dict, expected: str
):
    import dataclasses

    app._config = dataclasses.replace(app._config, ai_provider=provider, **overrides)
    app._analysis_queue = MagicMock()
    app._analysis_queue.start = AsyncMock()

    with caplog.at_level("INFO", logger="blink_downloader.app"):
        await app._finish_startup()

    assert f"provider={provider}, model={expected}" in caplog.text
    assert "(auto)" not in caplog.text


async def test_damaged_archive_is_announced(app: BlinkClipDownloaderApp) -> None:
    app._notifier.announce = AsyncMock(return_value=True)
    path = app._config.download_path / "archives" / "blink_archive_2026-09.zip"

    assert app._archiver._on_damaged is not None
    assert await app._archiver._on_damaged(path) is True

    args = app._notifier.announce.await_args
    assert args is not None
    assert path.name in args.args[0]
    assert "kept" in args.args[0]
    assert args.kwargs["notification_id"].endswith("blink_archive_2026-09")


# ---------------------------------------------------------------------------
# Problems that are reported whatever notify_ha says (BCD-158)
# ---------------------------------------------------------------------------


async def test_problems_reach_home_assistant_with_notify_ha_off(base_config):
    """Through the real notifier: a 2FA prompt raises one persistent
    notification with notify_ha off, and signing in dismisses it."""
    base_config.notify_ha = False
    base_config.supervisor_token = "token"
    app = BlinkClipDownloaderApp(base_config)
    posts: list[tuple[str, dict]] = []

    async def _post(url, payload):
        posts.append((url.rsplit("/", 1)[-1], payload))
        return True

    app._notifier._post = _post
    app._downloader.connect = AsyncMock()
    app._running = True
    prompt = app._downloader._on_two_fa_required
    assert prompt is not None

    await prompt()
    await prompt()

    assert [name for name, _ in posts] == ["create"]
    assert posts[0][1]["notification_id"] == "blink_downloader_two_fa"

    assert await app._connect_with_retry() is True

    assert [name for name, _ in posts] == ["create", "dismiss", "dismiss"]
    assert posts[2][1] == {"notification_id": "blink_downloader_two_fa"}


async def test_connecting_dismisses_the_sign_in_and_2fa_notices(app):
    app._running = True

    assert await app._connect_with_retry() is True

    assert _dismissed(app) == ["blink_downloader_sign_in", "blink_downloader_two_fa"]
    assert _announced(app) == []


async def test_two_fa_prompt_raises_a_notice(app):
    await app._downloader._on_two_fa_required()

    assert _announced(app) == ["blink_downloader_two_fa"]


@pytest.mark.parametrize("failure", [BlinkUnavailable, RuntimeError])
async def test_blink_unreachable_is_reported_after_five_failed_attempts(app, failure):
    app._running = True
    app._reconnect_interval = 0
    attempts = 0

    async def _connect():
        nonlocal attempts
        attempts += 1
        if attempts < 5:
            assert _announced(app) == []
        if attempts == 7:
            app._running = False
        raise failure("no network")

    app._downloader.connect = _connect

    assert await app._connect_with_retry() is False

    assert _announced(app) == ["blink_downloader_sign_in"]
    app._problems._send_to_channels.assert_awaited_once()


async def test_config_error_mode_reports_the_problem(app):
    app._config.startup_error = "username is required and cannot be empty"
    app._startup_poll_interval = 0.0
    app._running = True
    app._shutdown = AsyncMock()

    async def _stop_running() -> None:
        await asyncio.sleep(0)
        app._running = False

    stopper = asyncio.create_task(_stop_running())
    await app._run_config_error_mode()
    await stopper

    assert _announced(app) == ["blink_downloader_sign_in"]
    message = app._problems._announce.await_args_list[0].args[0]
    assert "username is required" in message


async def test_health_reports_sign_in_state_and_is_not_stalled_while_signing_in(app):
    app._downloader.auth_state = "needs_2fa"

    assert app._health_report() == {
        "status": "ok",
        "sign_in": "needs_2fa",
        "last_poll_age_seconds": None,
    }


async def test_only_a_successful_poll_cycle_counts_as_the_last_poll(app):
    app._running = True
    app._wait_with_trigger_check = AsyncMock()
    ages: list[int | None] = []

    async def _cycle():
        ages.append(app._health_report()["last_poll_age_seconds"])
        if len(ages) == 1:
            raise RuntimeError("Blink is down")
        if len(ages) == 3:
            app._running = False

    app._poll_cycle = _cycle

    await app._run_poll_loop()

    assert ages == [None, None, 0]


async def test_reconnecting_mid_run_does_not_count_as_a_stuck_loop(app):
    now = 0.0
    app._health = PollHealth(clock=lambda: now)
    app._health.start_polling()
    app._media_server.extra_status = {}
    stalled: list[bool] = []

    async def _connect():
        nonlocal now
        now += 2 * STALL_AFTER_SECONDS
        stalled.append(app._health.stalled())
        return True

    app._connect_with_retry = _connect

    assert await app._reconnect_after_auth_failure(RuntimeError("expired")) is True

    assert stalled == [False]
    assert app._health.stalled() is False


@pytest.mark.parametrize(
    ("enabled", "starts"),
    [(True, False), (False, True)],
)
async def test_health_is_served_on_its_own_only_without_the_web_ui(
    app, health_listener, enabled, starts
):
    app._config.enable_media_server = enabled

    await app._start_health_listener()

    assert health_listener.await_count == (1 if starts else 0)


async def test_shutdown_closes_the_health_listener(app):
    app._health_runner = MagicMock(cleanup=AsyncMock())
    app._db.close = AsyncMock()

    await app._shutdown()

    app._health_runner.cleanup.assert_awaited_once()


async def test_a_downloaded_clip_counts_as_poll_progress(app):
    now = 0.0
    app._health = PollHealth(clock=lambda: now)
    app._health.start_polling()
    now = STALL_AFTER_SECONDS + 1

    app._downloader._on_progress()

    assert app._health.stalled() is False


# ---------------------------------------------------------------------------
# Sync Module USB drive usage (BCD-215)
# ---------------------------------------------------------------------------


def _usb_drive(app, percent: int, *, full: bool = False) -> None:
    """Give the app's downloader one module with a reading of *percent*."""
    sync = SimpleNamespace(sync_id=55)
    app._downloader._sync_modules = MagicMock(return_value={"Home": sync})
    app._downloader._usb._readings[55] = (
        UsbUsage(percent, full),
        time.monotonic(),
    )
    app._downloader.check_usb_drives = AsyncMock()


async def test_a_filling_usb_drive_is_announced_once(app):
    _usb_drive(app, 92)

    await app._check_usb_drives()
    await app._check_usb_drives()

    app._notifier.announce.assert_awaited_once()
    message = app._notifier.announce.await_args.args[0]
    assert "'Home' is 92% full" in message
    assert app._notifier.announce.await_args.kwargs["notification_id"] == (
        "blink_usb_drive_full_55"
    )


async def test_a_full_usb_drive_is_said_to_be_full(app):
    _usb_drive(app, 100, full=True)

    await app._check_usb_drives()

    assert "'Home' is full" in app._notifier.announce.await_args.args[0]


async def test_a_usb_notice_that_did_not_arrive_is_sent_again(app):
    _usb_drive(app, 92)
    app._notifier.announce = AsyncMock(side_effect=[False, True])

    for _ in range(3):
        await app._check_usb_drives()

    assert app._notifier.announce.await_count == 2


async def test_the_usb_notice_is_taken_down_once_there_is_room(app):
    _usb_drive(app, 92)
    await app._check_usb_drives()
    app._downloader._usb._ended.add(55)
    app._downloader._usb._readings.clear()
    app._notifier.dismiss = AsyncMock(side_effect=[False, True])

    for _ in range(3):
        await app._check_usb_drives()

    assert app._notifier.dismiss.await_count == 2
    app._notifier.dismiss.assert_awaited_with("blink_usb_drive_full_55")


async def test_no_usb_reading_means_no_sensor_and_no_notice(app):
    await app._check_usb_drives()

    app._notifier.announce.assert_not_awaited()
    app._notifier.update_sensor.assert_not_awaited()


async def test_the_poll_cycle_reads_the_usb_drives(app):
    app._downloader.check_usb_drives = AsyncMock()

    await app._poll_cycle()

    app._downloader.check_usb_drives.assert_awaited_once()


def test_keep_suspicious_reaches_the_drive_cleanup_rules(base_config):
    base_config.retention_keep_suspicious = True

    app = BlinkClipDownloaderApp(base_config)

    assert app._gdrive_queue.retention._keep_suspicious


# ---------------------------------------------------------------------------
# The AI outage notice
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("minutes", "watched"), [(60, True), (0, False)])
def test_the_outage_watcher_follows_its_option(base_config, minutes, watched):
    import dataclasses

    config = dataclasses.replace(
        base_config,
        ai_analysis_enabled=True,
        ollama_url="http://localhost:11434",
        ai_outage_alert_minutes=minutes,
    )

    built = BlinkClipDownloaderApp(config)

    assert built._analysis_queue is not None
    assert (built._analysis_watch is not None) is watched
    assert built._analysis_queue._watch is built._analysis_watch


async def test_a_leftover_outage_notice_is_taken_down_with_analysis_off(app):
    with patch("blink_downloader.app.forget_outage", AsyncMock()) as forget:
        await app._finish_startup()

    forget.assert_awaited_once_with(app._notifier.dismiss)


async def test_the_outage_notice_is_left_alone_while_analysis_is_watched(app):
    app._analysis_watch = MagicMock()
    with patch("blink_downloader.app.forget_outage", AsyncMock()) as forget:
        await app._finish_startup()

    forget.assert_not_awaited()


def test_the_alert_rules_are_wired_to_alerts_the_phone_and_the_web_ui(app):
    assert app._alert_dispatcher._rules is app._alert_rules
    assert app._alert_action_handler._mute == app._alert_rules.mute
    assert app._media_server._alert_rules is app._alert_rules


async def test_a_rename_reaches_the_alert_rules(app, tmp_path):
    app._db.rename_camera = AsyncMock()
    app._media_server.rename_camera = AsyncMock()
    app._alert_rules.mute("Front Door", 60)

    with patch(
        "blink_downloader.app.CAMERA_NAME_ALIASES_FILE",
        tmp_path / "camera_name_aliases.json",
    ):
        await app._handle_camera_renamed("Front Door", "Entryway")

    assert [mute["camera"] for mute in app._alert_rules.mutes()] == ["Entryway"]


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, True),
        ({"ai_analysis_enabled": False}, False),
        ({"ai_enhanced_detection_enabled": False}, False),
        ({"ai_security_events_enabled": False}, False),
    ],
)
def test_severity_is_available_only_with_the_security_layer(
    base_config, changes, expected
):
    base_config.ai_analysis_enabled = True
    base_config.ai_enhanced_detection_enabled = True
    base_config.ai_security_events_enabled = True
    for name, value in changes.items():
        setattr(base_config, name, value)

    assert BlinkClipDownloaderApp._severity_available(base_config) is expected


def _manifest_clips(app, tmp_path: Path, *ids: str) -> None:
    for clip_id in ids:
        app._manifest.append({"id": clip_id, "path": str(tmp_path / f"{clip_id}.mp4")})


async def test_a_poll_clears_deleted_clips_from_the_manifest_once_an_hour(
    app, tmp_path, monkeypatch
):
    app._config.create_clip_manifest = True
    app._config.enable_library_db = True
    monkeypatch.setattr(type(app._db), "is_open", True)
    app._db.get_all_clip_ids = AsyncMock(return_value={"kept"})
    app._db.get_all_file_paths = AsyncMock(return_value=set())
    _manifest_clips(app, tmp_path, "kept", "deleted")

    await app._prune_manifest()
    assert [r["id"] for r in app._manifest.read_all()] == ["kept"]

    _manifest_clips(app, tmp_path, "deleted-later")
    await app._prune_manifest()
    assert app._manifest.count() == 2

    app._manifest_pruned_at -= 3600
    await app._prune_manifest()
    assert app._manifest.count() == 1


async def test_the_manifest_is_cleared_by_files_alone_without_a_library(app, tmp_path):
    app._config.create_clip_manifest = True
    app._config.enable_library_db = False
    app._db.get_all_clip_ids = AsyncMock()
    (tmp_path / "kept.mp4").write_bytes(b"video")
    _manifest_clips(app, tmp_path, "kept", "deleted")

    await app._prune_manifest()

    assert [r["id"] for r in app._manifest.read_all()] == ["kept"]
    app._db.get_all_clip_ids.assert_not_awaited()


async def test_a_manifest_with_nothing_deleted_is_not_rewritten(app, tmp_path):
    app._config.create_clip_manifest = True
    app._config.enable_library_db = False
    (tmp_path / "kept.mp4").write_bytes(b"video")
    _manifest_clips(app, tmp_path, "kept")
    written = app._manifest._file.stat()

    await app._prune_manifest()

    assert app._manifest._file.stat().st_ino == written.st_ino


@pytest.mark.parametrize(("manifest", "library_open"), [(False, True), (True, False)])
async def test_the_manifest_is_left_alone(
    app, tmp_path, monkeypatch, manifest, library_open
):
    """Switched off, or with a library that cannot say which clips it has."""
    app._config.create_clip_manifest = manifest
    app._config.enable_library_db = True
    monkeypatch.setattr(type(app._db), "is_open", library_open)
    app._db.get_all_clip_ids = AsyncMock(return_value=set())
    _manifest_clips(app, tmp_path, "deleted")

    await app._prune_manifest()

    assert app._manifest.count() == 1
    app._db.get_all_clip_ids.assert_not_awaited()
