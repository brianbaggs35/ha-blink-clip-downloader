"""How the app wires cleanup protection into retention and the storage limit."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from blink_downloader.app import BlinkClipDownloaderApp
from blink_downloader.tracker import HeldClip


@pytest.fixture
def app(base_config):
    """An app with its library on and nothing leaving the process."""
    base_config.enable_library_db = True
    a = BlinkClipDownloaderApp(base_config)
    a._downloader.download_new_clips = AsyncMock(return_value=[])
    a._notifier.dismiss = AsyncMock(return_value=True)
    a._notifier.update_sensor = AsyncMock(return_value=True)
    a._storage.apply_retention_policy_paths = MagicMock(return_value=[])
    a._storage.is_over_quota = MagicMock(return_value=False)
    a._tracker.save = MagicMock()
    return a


async def test_poll_cycle_retention_is_told_which_clips_to_keep(app):
    app._db.get_recorded_clip_times = AsyncMock(return_value=[])
    app._db.get_cleanup_clips = AsyncMock(
        return_value=[
            {
                "id": "s",
                "camera": "Front",
                "file_path": "/share/starred.mp4",
                "timestamp": "t",
                "size_bytes": 1,
                "starred": True,
                "suspicious": False,
                "upload_pending": False,
                "media_missing": False,
            }
        ]
    )
    await app._poll_cycle()

    keep = app._storage.apply_retention_policy_paths.call_args[0][2]
    assert keep == {"/share/starred.mp4"}


def test_clips_still_to_be_handed_over_are_known_to_protection(app):
    app._tracker.held_clips = MagicMock(
        return_value=[HeldClip({"id": "h", "path": "/share/held.mp4"})]
    )

    assert app._held_paths() == ["/share/held.mp4"]


async def test_the_downloader_asks_protection_whether_storage_is_full(app):
    assert app._downloader.storage_full == app._protection.is_full


@pytest.mark.parametrize(
    ("connected", "lapsed", "possible"),
    [(True, False, True), (False, True, True), (False, False, False)],
)
def test_queued_uploads_count_only_while_drive_can_take_them(
    app, connected, lapsed, possible
):
    app._gdrive_client = MagicMock(connected=connected, needs_reauthorization=lapsed)

    assert app._drive_upload_possible() is possible


async def test_delete_oldest_makes_room_and_clears_the_notice_at_once(base_config):
    """Deleting keeps usage just under the limit, so the notice does not wait
    for the margin that pausing does."""
    base_config.storage_full_action = "delete_oldest"
    base_config.enable_library_db = True
    app = BlinkClipDownloaderApp(base_config)
    app._notifier.dismiss = AsyncMock(return_value=True)
    app._storage.is_over_quota = MagicMock(return_value=False)
    app._storage.is_below_quota_share = MagicMock(return_value=True)
    app._storage_full = True

    await app._clear_storage_full_notice()

    app._storage.is_below_quota_share.assert_called_once_with(1.0)
    app._notifier.dismiss.assert_awaited_once()


@pytest.mark.parametrize("action", ["stop", "delete_oldest"])
async def test_the_full_notice_says_what_is_protected(base_config, action):
    base_config.storage_full_action = action
    base_config.enable_library_db = True
    app = BlinkClipDownloaderApp(base_config)
    app._protection.summary = AsyncMock(
        return_value={"protected": {"count": 4, "bytes": 5 * 1024**2}}
    )

    message = await app._storage_full_message()

    assert "4 clip(s) using 5.0 MB are protected from cleanup" in message
    assert ("cannot make enough room" in message) is (action == "delete_oldest")


def test_delete_oldest_without_the_library_is_warned_about(base_config, caplog):
    base_config.storage_full_action = "delete_oldest"
    base_config.enable_library_db = False

    with caplog.at_level(logging.WARNING, logger="blink_downloader.app"):
        app = BlinkClipDownloaderApp(base_config)

    assert "needs the clip library" in caplog.text
    assert app._protection.deletes_oldest is False


async def test_retention_off_does_not_ask_what_to_keep(app):
    app._config.retention_days = 0
    app._protection.protected_paths = AsyncMock()
    app._db.get_recorded_clip_times = AsyncMock()

    await app._apply_retention()

    app._protection.protected_paths.assert_not_awaited()
    app._db.get_recorded_clip_times.assert_not_awaited()
    app._storage.apply_retention_policy_paths.assert_called_once_with(
        {}, set(), set(), set()
    )
