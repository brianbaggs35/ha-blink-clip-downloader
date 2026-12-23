"""A full Google Drive is reported whatever ``notify_ha`` says (BCD-200)."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

from blink_downloader.app import BlinkClipDownloaderApp
from blink_downloader.config import AppConfig
from blink_downloader.database import ClipDatabase
from blink_downloader.gdrive_client import GDriveClient
from blink_downloader.gdrive_queue import GDriveUploadQueue
from blink_downloader.notifier import HANotifier
from blink_downloader.problem_notices import DRIVE_FULL_ID, ProblemNotices

_CREATE = "persistent_notification/create"
_DISMISS = "persistent_notification/dismiss"


class Setup:
    """A real client, notifier and notices; only Home Assistant is faked."""

    def __init__(self, db: ClipDatabase, client: GDriveClient | None = None) -> None:
        self.client = client or GDriveClient()
        self.client.connected = True
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.channels = AsyncMock()
        notifier = HANotifier("token", enabled=False, title="Blink")

        async def post(url: str, payload: dict[str, Any]) -> bool:
            self.posts.append((url, payload))
            return True

        notifier._post = post  # type: ignore[method-assign]
        self.queue = GDriveUploadQueue(
            self.client, db, notifier=notifier, check_interval=1
        )
        self.queue.attach_problem_notices(
            ProblemNotices(notifier.announce, notifier.dismiss, self.channels)
        )

    async def cycle(self) -> None:
        """One turn of the real queue loop."""
        task = asyncio.create_task(self.queue.start())
        await asyncio.sleep(0.2)
        self.queue.stop()
        await asyncio.wait_for(task, timeout=5)

    def raised(self) -> list[str]:
        return [p["notification_id"] for url, p in self.posts if url.endswith(_CREATE)]

    def dismissed(self) -> list[str]:
        return [p["notification_id"] for url, p in self.posts if url.endswith(_DISMISS)]


async def test_full_drive_is_raised_once_with_notify_ha_off(db: ClipDatabase) -> None:
    setup = Setup(db)
    setup.client.quota_exceeded = True

    await setup.queue._hold_off_for_drive_state()
    await setup.cycle()

    assert setup.raised() == [DRIVE_FULL_ID]
    setup.channels.assert_awaited_once()
    title, message = setup.channels.call_args.args
    assert title == "Blink Downloader: Google Drive Full"
    assert "Resume Uploads" in message


async def test_notice_is_dismissed_once_uploads_are_resumed(db: ClipDatabase) -> None:
    setup = Setup(db)
    setup.client.quota_exceeded = True
    await setup.queue._hold_off_for_drive_state()

    setup.client.set_uploads_paused(False)  # Resume Uploads on the Storage tab
    await setup.cycle()

    assert setup.dismissed() == [DRIVE_FULL_ID]


async def test_notice_comes_back_after_a_restart(db: ClipDatabase) -> None:
    """The pause is saved, so a Drive left full is still reported."""
    first = Setup(db)
    first.client.quota_exceeded = True
    await first.queue._hold_off_for_drive_state()

    restarted = Setup(db)
    assert restarted.client.uploads_paused
    await restarted.cycle()

    assert restarted.raised() == [DRIVE_FULL_ID]


async def test_a_pause_the_user_chose_raises_nothing(db: ClipDatabase) -> None:
    setup = Setup(db)
    setup.client.set_uploads_paused(True)

    await setup.cycle()

    assert setup.raised() == []
    setup.channels.assert_not_awaited()


async def test_disconnecting_drive_takes_the_notice_down(db: ClipDatabase) -> None:
    setup = Setup(db)
    setup.client.quota_exceeded = True
    await setup.queue._hold_off_for_drive_state()

    await setup.client.disconnect()
    await setup.cycle()

    assert setup.dismissed() == [DRIVE_FULL_ID]


async def test_a_lost_sign_in_leaves_the_notice_up(db: ClipDatabase) -> None:
    setup = Setup(db)
    setup.client.quota_exceeded = True
    await setup.queue._hold_off_for_drive_state()

    setup.client.connected = False
    setup.client.needs_reauthorization = True
    await setup.queue._report_drive_full()

    assert DRIVE_FULL_ID not in setup.dismissed()


def test_the_app_gives_the_drive_queue_its_problem_notices(
    base_config: AppConfig,
) -> None:
    app = BlinkClipDownloaderApp(base_config)

    assert isinstance(app._problems, ProblemNotices)
    assert app._gdrive_queue._problems is app._problems
