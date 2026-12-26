"""Telling someone that the add-on has stopped doing its job.

A failed Blink sign-in and a pending 2FA code both stop new clips being
downloaded, a full Google Drive stops them being backed up, and a broken AI
provider stops suspicious activity alerts. None of that
may depend on ``notify_ha``, which is off by default and is about routine
messages: each problem raises one Home Assistant persistent notification with
a fixed id, goes out once on the configured alert channels, and is dismissed
when the problem ends.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

_LOGGER = logging.getLogger(__name__)

SIGN_IN_ID = "blink_downloader_sign_in"
TWO_FA_ID = "blink_downloader_two_fa"
DRIVE_FULL_ID = "blink_downloader_gdrive_full"
DRIVE_LIMIT_ID = "blink_downloader_gdrive_limit"
ANALYSIS_ID = "blink_downloader_ai_analysis"

#: Failed sign-in attempts in a row (about 15 minutes, with the doubling wait)
#: before saying that Blink cannot be reached, so a network blip raises nothing.
UNREACHABLE_AFTER_ATTEMPTS = 5

#: How long to leave between tries when Home Assistant did not take a notice.
_RETRY_SECONDS = 60.0


@dataclass(frozen=True)
class Problem:
    """One thing that is wrong, as a person should read it."""

    notification_id: str
    title: str
    message: str


INVALID_CREDENTIALS = Problem(
    SIGN_IN_ID,
    "Blink Downloader: Sign-in failed",
    "Blink rejected the username or password, so no new clips are being "
    "downloaded. Fix them in the add-on's Configuration tab and restart the "
    "add-on. It will not retry by itself, to avoid locking the account.",
)

BLINK_UNREACHABLE = Problem(
    SIGN_IN_ID,
    "Blink Downloader: Cannot sign in to Blink",
    "The add-on has not been able to sign in to Blink, so no new clips are "
    "being downloaded. It keeps trying. The add-on log says why.",
)

TWO_FA_REQUIRED = Problem(
    TWO_FA_ID,
    "Blink Downloader: Verification code needed",
    "Blink wants a verification code, so no new clips are being downloaded. "
    "Open the Blink Clips panel and enter the 6-digit code Blink sent you. If it "
    "has expired, press Send a new code there.",
)


DRIVE_FULL = Problem(
    DRIVE_FULL_ID,
    "Blink Downloader: Google Drive Full",
    "Google Drive is full, so backups to Drive are paused. Clips waiting to "
    "upload are kept. Free up space in Drive (or upgrade your plan), then "
    "press Resume Uploads on the add-on's Storage tab.",
)


DRIVE_LIMIT = Problem(
    DRIVE_LIMIT_ID,
    "Blink Downloader: Google Drive backup limit reached",
    "Google Drive backups have reached the size limit you set, so new backups "
    "are waiting. On the add-on's Storage tab, raise the limit or let it delete "
    "the oldest backups. Backups of starred clips, and of suspicious ones while "
    "Keep Suspicious Clips is on, are never deleted, so if they fill the limit "
    "on their own, raise it.",
)


_ANALYSIS_REASONS = {
    "unreachable": "The AI provider is not answering: check its API key, the "
    "account and your network.",
    "refused": "The AI provider is refusing requests, for example because of a "
    "rate limit or an empty account balance.",
    "failing": "The last clips could not be analyzed. The AI tab shows why.",
}


def analysis_stopped(reason: str, minutes: int) -> Problem:
    """No clip has been analyzed for *minutes*, for *reason* (see
    ``analysis_watch.py``)."""
    why = _ANALYSIS_REASONS.get(reason, _ANALYSIS_REASONS["failing"])
    duration = "1 minute" if minutes == 1 else f"{minutes} minutes"
    return Problem(
        ANALYSIS_ID,
        "Blink Downloader: AI analysis has stopped",
        f"AI analysis has not worked for {duration}, so suspicious activity "
        f"alerts are not being sent. {why} Clips are still downloaded. Retry "
        "any that are marked failed on the AI tab.",
    )


ANALYSIS_RECOVERED = Problem(
    ANALYSIS_ID,
    "Blink Downloader: AI analysis is working again",
    "Clips are being analyzed again, so suspicious activity alerts are back on. "
    "Retry any clips marked failed on the AI tab.",
)


def configuration_error(detail: str) -> Problem:
    """The options could not be read, so nothing runs but the web UI."""
    return Problem(
        SIGN_IN_ID,
        "Blink Downloader: Configuration error",
        f"The add-on configuration has an error, so no clips are being "
        f"downloaded: {detail}. Fix it and restart the add-on.",
    )


class ProblemNotices:
    """Raises each problem once and takes it down again when it ends.

    Nothing here raises: a notification that cannot be sent must not stop
    the poll loop that was trying to send it.
    """

    def __init__(
        self,
        announce: Callable[[str, str, str], Awaitable[bool]],
        dismiss: Callable[[str], Awaitable[bool]],
        send_to_channels: Callable[[str, str], Awaitable[None]],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._announce = announce
        self._dismiss = dismiss
        self._send_to_channels = send_to_channels
        self._clock = clock
        # What Home Assistant is showing now, by notification id.
        self._shown: dict[str, Problem] = {}
        # Ids known to be dismissed. An id in neither has not been looked at
        # since start-up, and may still be showing from before a restart.
        self._cleared: set[str] = set()
        self._retry_at: dict[str, float] = {}
        # The title the alert channels last carried for a problem still going.
        self._sent: dict[str, str] = {}

    async def report(self, problem: Problem) -> None:
        """Say that *problem* is happening. Safe to call every time round."""
        key = problem.notification_id
        self._cleared.discard(key)
        if self._shown.get(key) != problem and self._clock() >= self._retry_at.get(
            key, 0.0
        ):
            if await self._announce(problem.message, problem.title, key):
                self._shown[key] = problem
                self._retry_at.pop(key, None)
            else:
                self._shown.pop(key, None)
                self._retry_at[key] = self._clock() + _RETRY_SECONDS
        await self._send_once(problem)

    def mark_sent(self, problem: Problem) -> None:
        """Note that the alert channels already carry *problem*, from before a
        restart."""
        self._sent[problem.notification_id] = problem.title

    async def resolve(self, notification_id: str) -> None:
        """Say that the problem with this id is over, or was never there."""
        if notification_id in self._cleared:
            return
        self._sent.pop(notification_id, None)
        self._shown.pop(notification_id, None)
        self._retry_at.pop(notification_id, None)
        # A failed dismissal leaves the id unmarked, so the next call retries.
        if await self._dismiss(notification_id):
            self._cleared.add(notification_id)

    async def _send_once(self, problem: Problem) -> None:
        """Put *problem* on the alert channels, once for as long as it lasts."""
        key = problem.notification_id
        if self._sent.get(key) == problem.title:
            return
        self._sent[key] = problem.title
        try:
            await self._send_to_channels(problem.title, problem.message)
        except Exception:  # noqa: BLE001 pylint: disable=broad-exception-caught
            _LOGGER.warning("Could not send %r to the alert channels", problem.title)
