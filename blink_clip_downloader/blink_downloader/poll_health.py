"""What ``/health`` answers, and whether the poll loop is stuck.

The image's ``HEALTHCHECK`` asks ``/health``, and Supervisor's watchdog
restarts an add-on whose container turns unhealthy. A restart only helps a poll loop that
has stopped moving, so that is the one thing answered with a 503: being
signed out, waiting for a 2FA code or a Blink outage all answer 200, or the
watchdog would restart the add-on over and over (and ask Blink for a new
code every time).

The endpoint is open to anyone who can reach the port, so it carries the
sign-in state and an age, never a camera name or an account detail.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from aiohttp import web

_LOGGER = logging.getLogger(__name__)

#: The container port the Dockerfile's ``HEALTHCHECK`` asks.
HEALTH_PORT = 8099

#: How long a signed-in poll loop may go without finishing a step or a clip
#: before it counts as stuck. A judgement call: well past the longest single
#: step (archiving a large backlog), since a false restart interrupts work.
STALL_AFTER_SECONDS = 3600.0


class PollHealth:
    """Tracks the poll loop's progress for ``/health``."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._polling = False
        self._last_progress = clock()
        self._last_poll: float | None = None

    def start_polling(self) -> None:
        """The signed-in poll loop is running, so it can now get stuck."""
        self._polling = True
        self.beat()

    def stop_polling(self) -> None:
        """Signing in again, or done: waiting is expected from here."""
        self._polling = False

    def beat(self) -> None:
        """Something moved."""
        self._last_progress = self._clock()

    def poll_succeeded(self) -> None:
        """A whole poll cycle finished without an error."""
        self._last_poll = self._clock()

    def stalled(self) -> bool:
        return (
            self._polling and self._clock() - self._last_progress > STALL_AFTER_SECONDS
        )

    def report(self, sign_in: str) -> dict[str, Any]:
        """The body of ``/health``, given the downloader's sign-in state."""
        age = None
        if self._last_poll is not None:
            age = int(self._clock() - self._last_poll)
        return {
            "status": "stalled" if self.stalled() else "ok",
            "sign_in": sign_in,
            "last_poll_age_seconds": age,
        }


def health_response(report: dict[str, Any]) -> web.Response:
    """*report* as JSON: 503 only for a stuck poll loop."""
    status = 503 if report.get("status") == "stalled" else 200
    return web.json_response(report, status=status)


async def serve_health(
    report: Callable[[], dict[str, Any]], port: int = HEALTH_PORT
) -> web.AppRunner | None:
    """Serve ``/health`` alone on *port*, for when the web UI is turned off.

    Nothing else would answer the health check then, and a healthy add-on
    would be restarted for ever.
    """

    async def handle(_request: web.Request) -> web.Response:  # NOSONAR
        return health_response(report())

    app = web.Application()
    app.router.add_get("/health", handle)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "0.0.0.0", port).start()  # nosec B104
    except OSError as exc:
        _LOGGER.warning("Could not serve /health on port %d: %s", port, exc)
        await runner.cleanup()
        return None
    return runner
