"""Noticing that AI analysis has stopped working, and saying so once.

A clip that cannot be analyzed only waits in the queue or shows as failed on
the AI tab, so an expired key or a provider outage could turn suspicious
activity alerts off for weeks without anyone knowing. ``AnalysisQueue`` notes
what became of each attempt here; after ``ai_outage_alert_minutes`` with
nothing analyzed one notice goes out, and another once a clip is analyzed
again.

Only time in which analysis was meant to run counts: not the hours outside
``ai_schedule_start``/``ai_schedule_end``, nor while the monthly budget has
paused it (which has a notice of its own).
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from .atomic_write import write_atomic
from .problem_notices import (
    ANALYSIS_ID,
    ANALYSIS_RECOVERED,
    ProblemNotices,
    analysis_stopped,
)

_LOGGER = logging.getLogger(__name__)

STATE_FILE = Path("/data/ai_outage_state.json")

#: Different clips that have to fail, with none succeeding between them,
#: before failures alone count: one unreadable clip says nothing about the
#: provider. A judgement call.
FAILED_CLIPS_NEEDED = 3

#: Why nothing is being analyzed, as kept in the state file.
UNREACHABLE = "unreachable"
REFUSED = "refused"
FAILING = "failing"


class AnalysisWatch:
    """Keeps track of how long analysis has not been working.

    The ``note_*`` methods only record; :meth:`check`, called once per queue
    cycle, is what tells someone. Nothing here raises.
    """

    def __init__(
        self,
        notices: ProblemNotices,
        delay_minutes: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._notices = notices
        self._delay_minutes = delay_minutes
        self._clock = clock
        # The provider itself not answering or refusing, or "".
        self._provider = ""
        # Seconds that has lasted, and seconds since anything first went wrong.
        self._provider_waited = 0.0
        self._waited = 0.0
        # The ids of the clips that failed since the last success.
        self._failed: list[str] = []
        # The reason the notice now out was given, or "" when none is.
        self._notified = ""
        self._recovered = False
        # When time was last counted; None while it is not being counted.
        self._counted_at: float | None = None
        self._saved = ""
        self._load()

    # ------------------------------------------------------------------
    # What happened
    # ------------------------------------------------------------------

    def note_unreachable(self) -> None:
        """The provider's health check failed with clips waiting."""
        self._start_counting()
        self._provider = UNREACHABLE

    def note_failure(self, clip_id: str, *, refused: bool) -> None:
        """Analyzing a clip failed. *refused* is a rate limit or an empty
        balance: the provider's doing rather than the clip's."""
        self._start_counting()
        if refused:
            self._provider = REFUSED
        else:
            self._provider, self._provider_waited = "", 0.0
        if clip_id not in self._failed and len(self._failed) < FAILED_CLIPS_NEEDED:
            self._failed.append(clip_id)

    def note_success(self) -> None:
        """A clip was analyzed, so analysis works."""
        if self._notified:
            self._recovered = True
        self._notified = ""
        self._provider = ""
        self._failed = []
        self._provider_waited = self._waited = 0.0
        self._counted_at = None

    def _troubled(self) -> bool:
        return bool(self._provider or self._failed)

    def _start_counting(self) -> None:
        if not self._troubled():
            self._provider_waited = self._waited = 0.0
            self._counted_at = self._clock()

    # ------------------------------------------------------------------
    # Telling someone
    # ------------------------------------------------------------------

    async def check(self, *, active: bool, waiting: bool) -> None:
        """Send whatever is due. *active* is whether analysis is meant to run
        now, *waiting* whether any clip is waiting for it."""
        self._count(active)
        # With no clip left to try, the provider is no longer being asked, so
        # how long it was failing says nothing about the next clip.
        if not waiting and not self._notified:
            self._provider, self._provider_waited = "", 0.0
        if self._troubled():
            # A new outage: the all-clear from the last one is out of date.
            if active and not self._notified:
                self._notified = self._due()
            if active and self._notified:
                self._recovered = False
                await self._notices.report(
                    analysis_stopped(self._notified, self._delay_minutes)
                )
        if self._recovered:
            # Safe to repeat: it is only sent again if Home Assistant has not
            # taken it yet.
            await self._notices.report(ANALYSIS_RECOVERED)
        self._save()

    def _count(self, active: bool) -> None:
        if not active or not self._troubled():
            self._counted_at = None
            return
        now = self._clock()
        if self._counted_at is not None:
            elapsed = now - self._counted_at
            self._waited += elapsed
            if self._provider:
                self._provider_waited += elapsed
        self._counted_at = now

    def _due(self) -> str:
        """The reason to give now, or "" if it is not yet time to say anything."""
        delay = self._delay_minutes * 60
        if self._provider and self._provider_waited >= delay:
            return self._provider
        if len(self._failed) >= FAILED_CLIPS_NEEDED and self._waited >= delay:
            return FAILING
        return ""

    # ------------------------------------------------------------------
    # Persisted state
    # ------------------------------------------------------------------

    def _load(self) -> None:
        """Carry on from before a restart, which is how a new API key is
        applied: the all-clear still has to follow."""
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            self._provider = str(data["provider"])
            self._provider_waited = float(data["provider_waited"])
            self._waited = float(data["waited"])
            self._failed = [str(c) for c in data["failed"]][:FAILED_CLIPS_NEEDED]
            self._notified = str(data["notified"])
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, KeyError) as exc:
            _LOGGER.warning("Could not load the AI outage state: %s", exc)
            return
        if self._notified:
            # The alert channels carried it before the restart.
            self._notices.mark_sent(
                analysis_stopped(self._notified, self._delay_minutes)
            )

    def _save(self) -> None:
        text = json.dumps(
            {
                "provider": self._provider,
                "provider_waited": self._provider_waited,
                "waited": self._waited,
                "failed": self._failed,
                "notified": self._notified,
            }
        )
        if text == self._saved:
            return
        try:
            write_atomic(STATE_FILE, text)
        except OSError as exc:
            _LOGGER.warning("Could not save the AI outage state: %s", exc)
            return
        self._saved = text


async def forget_outage(dismiss: Callable[[str], Awaitable[bool]]) -> None:
    """With the notice turned off (or AI analysis), take down one still
    showing and drop the state, so that nothing stale is said later."""
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        showing = bool(data["notified"])
    except FileNotFoundError:
        return
    except (OSError, ValueError, TypeError, KeyError):
        showing = True
    # Kept when Home Assistant did not take it, to try again next start.
    if showing and not await dismiss(ANALYSIS_ID):
        return
    try:
        STATE_FILE.unlink(missing_ok=True)
    except OSError as exc:
        _LOGGER.warning("Could not remove the AI outage state: %s", exc)
