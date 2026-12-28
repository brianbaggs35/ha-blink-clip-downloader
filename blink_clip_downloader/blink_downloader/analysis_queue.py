"""Background queue that schedules and processes AI clip analysis."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from .clock_time import parse_hhmm

if TYPE_CHECKING:
    from .ai_budget import AIBudget
    from .analysis_watch import AnalysisWatch
    from .analyzer import BaseAnalyzer
    from .database import ClipDatabase
    from .notification_channels import NotificationDispatcher

_LOGGER = logging.getLogger(__name__)

# Bounded retry cap for a clip whose analysis failed for a transient reason
# (see BaseAnalyzer.transient_error) — after this many retries it's marked
# 'failed' for real instead of requeued again, so a genuine misconfiguration
# still surfaces rather than retrying forever.
_MAX_ANALYSIS_RETRIES = 3

# Longest error text stored on a queue row. It used to be 500 characters, which
# cut a provider's own explanation off mid-sentence; the AI tab's Failed
# Analyses details now show all of it, so this only guards against a runaway.
_MAX_ERROR_CHARS = 4000

# The newest recording is analyzed first, so that an alert about something
# happening now does not wait behind a backlog. So that a busy camera cannot
# starve that backlog, after this many new clips the oldest waiting one goes.
_NEW_CLIPS_PER_BACKLOG_TURN = 3

# A clip recorded no longer ago than this counts as new for that turn-taking.
_NEW_CLIP_AGE = timedelta(hours=1)


def _is_new(clip_timestamp: str) -> bool:
    """Whether a clip was recorded recently enough to count as new."""
    try:
        moment = datetime.fromisoformat(clip_timestamp)
    except ValueError:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return datetime.now(UTC) - moment < _NEW_CLIP_AGE


def describe_error(exc: BaseException) -> str:
    """What to store for a failed analysis: the exception's class and message.

    The class name matters when the message is empty (``TimeoutError()``) and
    says what kind of failure it was when the message alone does not.
    """
    name = type(exc).__name__
    text = str(exc).strip()
    return (f"{name}: {text}" if text else name)[:_MAX_ERROR_CHARS]


def _local_time(clip_timestamp: str) -> datetime:
    """When a clip was recorded, in the add-on's local time (now, for a clip
    with no timestamp)."""
    moment = (
        datetime.fromisoformat(clip_timestamp) if clip_timestamp else datetime.now(UTC)
    )
    return moment.astimezone()


def local_hour(clip_timestamp: str) -> int:
    """The local hour of day at which a clip was recorded. Activity baselines
    are kept in local hours so that a daily routine stays put when the clocks
    change."""
    return _local_time(clip_timestamp).hour


def local_day(clip_timestamp: str) -> str:
    """The local date (``YYYY-MM-DD``) on which a clip was recorded."""
    return _local_time(clip_timestamp).date().isoformat()


async def compute_anomaly_score(
    db: ClipDatabase, camera: str, clip: dict[str, Any] | None
) -> float:
    """Compute anomaly score before analysis so the prompt can reference it.

    The score the clip was given when it arrived is used when there is one.
    Otherwise it is worked out now, leaving the clip itself out of its
    camera's history.

    Shared by the queue and the on-demand "Re-analyze"/Test routes: the score
    also gates ``ai_routine_door_use_enabled`` (a visit at an hour the camera
    rarely sees stays flagged), so an analysis run by hand must not skip it
    and clear what the queue would have kept.
    """
    row = clip or {}
    stored = row.get("arrival_anomaly_score")
    if stored is not None:
        return float(stored)
    try:
        return await db.get_anomaly_score(
            camera=camera,
            hour=local_hour(str(row.get("timestamp") or "")),
            duration=float(row.get("duration") or 0),
            counted=clip is not None,
        )
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("Could not compute anomaly score for camera %s: %s", camera, exc)
        return 0.0


class AnalysisQueue:
    """Manages a queue of clips awaiting AI analysis.

    Runs as a background ``asyncio.Task``.  Periodically checks if Ollama
    is reachable and the current time falls within the configured schedule
    window, then processes pending clips in batches.
    """

    def __init__(
        self,
        analyzer: BaseAnalyzer,
        db: ClipDatabase,
        dispatcher: NotificationDispatcher | None,
        schedule_start: str = "",
        schedule_end: str = "",
        batch_size: int = 10,
        check_interval: int = 60,
        min_confidence: float = 0.0,
        on_analyzed: Callable[[Any, dict[str, Any] | None], Awaitable[Any]]
        | None = None,
        budget: AIBudget | None = None,
        watch: AnalysisWatch | None = None,
    ) -> None:
        self._analyzer = analyzer
        self._db = db
        self._dispatcher = dispatcher
        self._schedule_start = self._parse_time(schedule_start)
        self._schedule_end = self._parse_time(schedule_end)
        self._batch_size = batch_size
        self._check_interval = check_interval
        self._min_confidence = min_confidence
        # Fires blink_clip_analyzed in HA (see ha_entities.py). Called for
        # every completed analysis, suspicious or not — an automation that
        # wants only the suspicious ones filters on the payload, while one
        # that wants "a clip finished analyzing" (a dashboard counter, a
        # log) has no other way to hear about it.
        self._on_analyzed = on_analyzed
        # The monthly AI budget, which can hold paid calls back.
        self._budget = budget
        # Says so when analysis stops working (see analysis_watch.py).
        self._watch = watch
        self._running = False
        # New clips analyzed since the oldest waiting one last had a turn.
        self._new_since_backlog_turn = 0

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Run the analysis queue loop (blocks until stopped)."""
        self._running = True
        _LOGGER.info("Analysis queue started (check every %ds)", self._check_interval)

        while self._running:
            try:
                await self._run_cycle()
            except asyncio.CancelledError:
                _LOGGER.info("Analysis queue stopped")
                raise
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("Analysis queue error: %s", exc)

            for _ in range(self._check_interval):
                if not self._running:
                    return
                await asyncio.sleep(1)

        _LOGGER.info("Analysis queue stopped")

    async def _run_cycle(self) -> None:
        """Analyze what is waiting, if analysis may run now."""
        # health_check() is a real authenticated API call for every
        # cloud provider (OpenAI, Anthropic, Ollama Cloud, Moondream
        # Cloud) — its own cache (_HEALTH_CHECK_CACHE_SECONDS, 30s)
        # is shorter than this loop's default 60s check_interval, so
        # it never actually avoided a call here; every single idle
        # cycle (nothing queued) was still hitting the provider just
        # to immediately find no work. A pending-count check is one
        # cheap local DB query, versus a real network round-trip on
        # every cycle regardless of whether there's anything to do.
        # Checked even with nothing queued or outside the schedule:
        # this is also what sends the budget's notices for spending
        # the queue did not do itself.
        held = await self._held_by_budget()
        counts = await self._db.get_queue_counts()
        active = not held and self._is_in_schedule()
        waiting = bool(counts.get("pending"))
        if active and waiting:
            if await self._analyzer.health_check():
                await self._process_pending()
            elif self._watch is not None:
                self._watch.note_unreachable()
        if self._watch is not None:
            await self._watch.check(active=active, waiting=waiting)

    def stop(self) -> None:
        self._running = False

    @property
    def min_confidence(self) -> float:
        """Confidence threshold a suspicious result must meet to notify.

        Also used to determine whether a clip counts as "notified" for the
        media server's notification filter, so that filter always reflects
        the currently configured threshold.
        """
        return self._min_confidence

    @min_confidence.setter
    def min_confidence(self, value: float) -> None:
        self._min_confidence = value

    # ------------------------------------------------------------------
    # Enqueue
    # ------------------------------------------------------------------

    async def enqueue(self, clip: dict[str, Any]) -> None:
        """Add a clip to the analysis queue."""
        clip_id = str(clip.get("id") or "")
        camera = str(clip.get("camera") or "")
        clip_path = str(clip.get("path") or "")
        if not clip_id or not clip_path:
            return
        await self._db.enqueue_for_analysis(clip_id, camera, clip_path)
        _LOGGER.debug("Enqueued clip %s for analysis", clip_id)

    async def skip(self, clip: dict[str, Any]) -> None:
        """Record a clip that is deliberately not being analyzed, so that the
        AI tab can say how many there are.
        """
        clip_id = str(clip.get("id") or "")
        camera = str(clip.get("camera") or "")
        clip_path = str(clip.get("path") or "")
        if not clip_id or not clip_path:
            return
        await self._db.record_skipped_analysis(clip_id, camera, clip_path)

    # ------------------------------------------------------------------
    # Processing
    # ------------------------------------------------------------------

    async def _process_pending(self) -> None:
        """Analyze up to one batch of waiting clips, newest recording first.

        Clips are claimed one at a time, so one that arrives while the batch is
        running is analyzed next instead of waiting for the rest of it. A clip
        requeued after a failure is not tried again until the next cycle.
        """
        tried: list[str] = []
        while self._running and len(tried) < self._batch_size:
            if await self._held_by_budget():
                break
            backlog_turn = self._new_since_backlog_turn >= _NEW_CLIPS_PER_BACKLOG_TURN
            pending = await self._db.get_pending_analysis(
                limit=1, oldest_first=backlog_turn, exclude=tried
            )
            if not pending:
                break
            item = pending[0]
            if not tried:
                _LOGGER.info("Processing pending clips for AI analysis")
            tried.append(item["clip_id"])
            await self._process_one(item)
            if self._analyzer.rate_limited:
                # Every other clip would hit the exact same limit immediately
                # (each retrying internally via the provider SDK before
                # failing again) — that's pure wasted time and log noise, not
                # a real attempt. Stop now and let the next check_interval
                # cycle retry with a cooled-down quota. The turn is not
                # counted, so a clip the limit held back keeps it.
                counts = await self._db.get_queue_counts()
                _LOGGER.info(
                    "Pausing this batch after a rate limit — %d clip(s) remain "
                    "pending and will be retried next cycle",
                    counts.get("pending", 0),
                )
                break
            if backlog_turn:
                self._new_since_backlog_turn = 0
            elif _is_new(str(item.get("clip_timestamp") or "")):
                self._new_since_backlog_turn += 1

    async def _held_by_budget(self) -> bool:
        """True when the monthly budget has paused automatic analysis."""
        if self._budget is None:
            return False
        return bool((await self._budget.check())["paused"])

    async def _budget_limits(self) -> dict[str, Any]:
        """Extra arguments for ``analyze_clip`` while only the second, paid
        model has to be held back."""
        if self._budget is None:
            return {}
        if (await self._budget.status())["escalation_paused"]:
            return {"allow_escalation": False}
        return {}

    def _note_success(self) -> None:
        if self._watch is not None:
            self._watch.note_success()

    def _note_failure(self, clip_id: str) -> None:
        if self._watch is not None:
            self._watch.note_failure(clip_id, refused=self._analyzer.rate_limited)

    async def _process_one(self, item: dict[str, Any]) -> None:
        clip_id = item["clip_id"]
        await self._db.update_queue_status(clip_id, "processing")

        try:
            # Look up clip metadata to enrich analysis with temporal context
            clip = await self._db.get_clip(clip_id)
            clip_timestamp = str(clip.get("timestamp", "")) if clip else ""
            clip_duration = float((clip or {}).get("duration") or 0)
            anomaly_score = await compute_anomaly_score(self._db, item["camera"], clip)
            recent_corrections = await self._db.get_prompt_corrections(item["camera"])
            # Only a clip's first analysis teaches the camera's learned
            # background. The queue can meet a clip that already has a verdict
            # (Analyze now ran while it was pending, or a restart requeued it
            # after the result was saved), and folding its frame in again
            # would count one clip as several; media_server/ai.py does the same.
            learn_scene = await self._db.get_analysis_for_clip(clip_id) is None

            result = await self._analyzer.analyze_clip(
                clip_path=item["clip_path"],
                clip_id=clip_id,
                camera=item["camera"],
                anomaly_score=anomaly_score,
                clip_timestamp=clip_timestamp,
                clip_duration=clip_duration,
                recent_corrections=recent_corrections,
                learn_scene=learn_scene,
                **await self._budget_limits(),
            )
            await self._db.save_analysis(result)
            await self._db.update_queue_status(clip_id, "completed")
            self._log_result(clip_id, result)
            self._note_success()

        except Exception as exc:  # noqa: BLE001
            retry_count = int(item.get("retry_count") or 0)
            self._note_failure(clip_id)
            if self._analyzer.rate_limited:
                # A rate limit or an empty account balance is a fact about
                # the provider, not about this clip — it would have failed
                # identically whichever clip was at the front of the queue.
                # Counting it against the clip's own retry budget means an
                # outage lasting more than a few cycles permanently marks
                # every queued clip "failed", a status nothing reselects, so
                # topping the account back up would silently leave a gap in
                # the library. Requeued at the same count instead: the clip
                # keeps its place and its remaining real attempts.
                _LOGGER.info(
                    "Provider unavailable while analyzing clip %s (%s) — "
                    "requeuing without using a retry, since this is not a "
                    "failure of the clip",
                    clip_id,
                    exc,
                )
                await self._db.requeue_for_retry(
                    clip_id, retry_count, error=describe_error(exc)
                )
                return
            if self._analyzer.transient_error and retry_count < _MAX_ANALYSIS_RETRIES:
                retry_count += 1
                _LOGGER.info(
                    "Transient failure analyzing clip %s (retry %d/%d): %s — "
                    "requeuing for the next cycle",
                    clip_id,
                    retry_count,
                    _MAX_ANALYSIS_RETRIES,
                    exc,
                )
                await self._db.requeue_for_retry(
                    clip_id, retry_count, error=describe_error(exc)
                )
                return
            _LOGGER.warning("Failed to analyze clip %s: %s", clip_id, exc)
            await self._db.update_queue_status(
                clip_id, "failed", error=describe_error(exc)
            )
            return

        # Dispatch is intentionally outside the try/except above: the
        # analysis result is already correctly persisted and the queue
        # status already flipped to "completed" at this point, so a
        # dispatch-time failure (e.g. a transient DB error computing the
        # adaptive confidence threshold) must not overwrite that status
        # with "failed" — doing so would both trigger a wasted re-analysis
        # of an already-analyzed clip and, worse, silently drop the alert
        # for a genuinely suspicious clip without surfacing the error.
        try:
            await self._maybe_dispatch_alert(item, clip_id, result, clip_timestamp)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Clip %s was analyzed successfully but alert dispatch failed: %s",
                clip_id,
                exc,
            )

        # Same reasoning as the dispatch above, and separately caught so one
        # of the two failing still leaves the other to run.
        if self._on_analyzed is not None:
            try:
                await self._on_analyzed(result, clip)
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "Could not fire the analyzed event for clip %s: %s", clip_id, exc
                )

    @staticmethod
    def _log_result(clip_id: str, result: Any) -> None:
        if result.is_suspicious:
            _LOGGER.info(
                "Analyzed clip %s: SUSPICIOUS confidence=%.2f — %s",
                clip_id,
                result.confidence,
                result.summary[:100] if result.summary else "",
            )
        else:
            _LOGGER.debug(
                "Analyzed clip %s: no suspicious activity (confidence=%.2f)",
                clip_id,
                result.confidence,
            )

    async def _maybe_dispatch_alert(
        self,
        item: dict[str, Any],
        clip_id: str,
        result: Any,
        clip_timestamp: str = "",
    ) -> None:
        effective_threshold = await self._db.get_effective_confidence_threshold(
            item["camera"], self._min_confidence
        )
        # The adaptive threshold calibrates *the AI model's* confidence from
        # feedback about the model's own verdicts. A clip flagged by
        # ai_risk_alert_threshold did not get its verdict from the model at
        # all, so comparing it against that threshold measures the wrong
        # thing — and a clip shown as critical in the UI that silently
        # produced no alert is the most confusing failure this path has.
        # Users who don't want these at all set ai_risk_alert_threshold to 0.
        meets_threshold = getattr(result, "risk_override_applied", False) or (
            result.confidence >= effective_threshold
        )
        should_alert = (
            result.is_suspicious and meets_threshold and self._dispatcher is not None
        )
        if should_alert and self._dispatcher:
            clip_data = {
                "id": clip_id,
                "camera": item["camera"],
                "path": item["clip_path"],
                # When the clip was recorded, which an alert reports in local
                # time — not when it happened to be analyzed.
                "timestamp": clip_timestamp,
            }
            await self._dispatcher.dispatch(result, clip_data)

    # ------------------------------------------------------------------
    # Schedule
    # ------------------------------------------------------------------

    def _is_in_schedule(self) -> bool:
        """Return True if the current time is within the analysis window.

        If no schedule is configured (both start and end are None),
        analysis is always allowed.
        """
        if self._schedule_start is None or self._schedule_end is None:
            return True

        # ai_schedule_start/end are documented as local HH:MM (matching
        # digest_time elsewhere in the app) — use local wall-clock time, not
        # UTC, or the analysis window silently runs on the wrong hours.
        now = datetime.now().time()
        start = self._schedule_start
        end = self._schedule_end

        if start <= end:
            return start <= now <= end
        # Overnight window (e.g. 22:00 → 06:00)
        return now >= start or now <= end

    @staticmethod
    def _parse_time(value: str) -> time | None:
        """Parse ``"HH:MM"`` into a :class:`time`, or None if empty or invalid."""
        parsed = parse_hhmm(value)
        if parsed is None and value.strip():
            _LOGGER.warning("Invalid schedule time %r, ignoring", value)
        return parsed

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    async def get_queue_status(self) -> dict[str, Any]:
        counts = await self._db.get_queue_counts()
        return {
            "schedule_start": (
                self._schedule_start.strftime("%H:%M") if self._schedule_start else None
            ),
            "schedule_end": (
                self._schedule_end.strftime("%H:%M") if self._schedule_end else None
            ),
            "in_schedule": self._is_in_schedule(),
            "min_confidence": self._min_confidence,
            "oldest_pending": await self._db.get_oldest_pending_recorded_at(),
            **counts,
        }
