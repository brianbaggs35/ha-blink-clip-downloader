"""Running a poll's housekeeping steps so that one failing stops nothing else.

The steps around the downloads (archiving, retention, battery checks, the
digest, sensors, ...) are independent of each other and of the downloads, so
each runs through :meth:`PollSteps.run`: its failure is logged by name and
the poll carries on.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .downloader import AUTH_FATAL_EXCEPTIONS

_LOGGER = logging.getLogger(__name__)

#: A step that keeps failing is logged when it starts and then this often, so
#: a fast poll cannot fill the log. A judgement call.
LOG_AGAIN_AFTER_SECONDS = 3600.0


@dataclass
class _Failing:
    """A step's current run of failures."""

    polls: int
    logged_at: float


class PollSteps:
    """Runs the steps of a poll and remembers which of them are failing."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._failing: dict[str, _Failing] = {}

    async def run[T](self, name: str, step: Callable[[], Awaitable[T]]) -> T | None:
        """What *step* returns, or ``None`` if it failed.

        A failure that means the Blink session is broken is raised, so the
        poll loop can sign in again. Cancellation is never caught.
        """
        try:
            result = await step()
        except AUTH_FATAL_EXCEPTIONS:
            raise
        except Exception as exc:  # noqa: BLE001
            self._note_failure(name, exc)
            return None
        if self._failing.pop(name, None) is not None:
            _LOGGER.info("The %s step of the poll works again", name)
        return result

    def _note_failure(self, name: str, exc: Exception) -> None:
        now = self._clock()
        failing = self._failing.get(name)
        if failing is None:
            self._failing[name] = _Failing(polls=1, logged_at=now)
            _LOGGER.error(
                "The %s step of the poll failed; the rest of the poll carries on",
                name,
                exc_info=exc,
            )
            return
        failing.polls += 1
        if now - failing.logged_at >= LOG_AGAIN_AFTER_SECONDS:
            failing.logged_at = now
            _LOGGER.error(
                "The %s step of the poll is still failing (%d times in a row): %r",
                name,
                failing.polls,
                exc,
            )
