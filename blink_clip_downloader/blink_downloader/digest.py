"""Daily activity digest sent via HA notification."""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .atomic_write import write_atomic
from .clock_time import parse_hhmm
from .database import ClipDatabase
from .library_scanner import IMPORTED_CLIP_ID_PREFIX
from .notifier import HANotifier

_LOGGER = logging.getLogger(__name__)

_LAST_DIGEST_FILE = Path("/data/last_digest.json")


class DailyDigest:
    """Checks once per poll cycle whether it's time to send a daily summary."""

    def __init__(
        self,
        notifier: HANotifier,
        db: ClipDatabase,
        digest_time: str,
        enabled: bool,
        last_digest_file: Path | None = None,
    ) -> None:
        self._notifier = notifier
        self._db = db
        self._digest_time = digest_time  # "HH:MM"
        self._enabled = enabled
        # None looks the module default up at call time, so tests can redirect it.
        self._state_file = last_digest_file or _LAST_DIGEST_FILE
        self._last_sent: date | None = self._load_last_sent()
        # Where the next digest's figures start: where the last one's ended.
        self._covered_until: datetime | None = self._load_covered_until()
        # The day a failure was last warned about; it is retried every poll.
        self._failed_on: date | None = None

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    async def check_and_send(self) -> None:
        """Send the digest if it's due (called every poll cycle)."""
        if not self._enabled:
            return

        # Digest scheduling deliberately uses naive local wall-clock time —
        # digest_time is documented as local HH:MM, matching ai_schedule_*.
        today = date.today()
        if self._last_sent == today:
            return

        due = parse_hhmm(self._digest_time)
        if due is None:
            _LOGGER.warning("Invalid digest_time %r; skipping", self._digest_time)
            return

        if datetime.now().time() < due:
            return  # Not yet time today.

        until = datetime.now(UTC)
        if not await self.send(until):
            return  # Not marked as sent, so the next poll tries again.
        self._last_sent = today
        self._covered_until = until
        self._save_last_sent()

    async def send(self, until: datetime | None = None) -> bool:
        """Build and dispatch the daily digest notification.

        The daily figures cover the time from the previous digest to *until*
        (now by default), or the last 24 hours when there is no previous one.
        Returns False when Home Assistant did not take it and it should be
        tried again.
        """
        until = until or datetime.now(UTC)
        since = self._covered_until
        if since is None or since >= until:
            since = until - timedelta(days=1)
        stats = await self._db.get_stats()
        camera_stats = await self._db.get_camera_stats()
        counts = await self._db.get_digest_counts(
            since.isoformat(), until.isoformat(), IMPORTED_CLIP_ID_PREFIX
        )
        new_by_camera: dict[str, int] = counts["new_by_camera"]

        today_count = sum(new_by_camera.values())
        archived = stats.get("archived_count", 0)
        # The size includes archived clips, so the count beside it does too.
        total_count = stats.get("total_count", 0) + archived
        total_mb = stats.get("total_size_bytes", 0) / 1024**2
        starred = stats.get("starred_count", 0)

        library = f"  Library total     : {total_count} clips ({total_mb:.0f} MB)"
        if archived:
            library += f", {archived} archived"
        lines = [
            f"📅 {date.today().strftime('%A, %B %-d')}",
            f"  Since             : {since.astimezone():%a %b %-d, %H:%M}",
            f"  New clips         : {today_count}",
        ]
        if counts["flagged"]:
            lines.append(f"  Flagged suspicious: {counts['flagged']}")
        lines += [library, f"  Starred           : {starred}"]

        if camera_stats:
            lines.append("\nBy camera (top 5):")
            # Busiest since the last digest first, so a quiet camera with a
            # large library can't push an active one off the list.
            by_new = sorted(
                (
                    (new_by_camera.get(cam["camera"].lower(), 0), cam)
                    for cam in camera_stats
                ),
                key=lambda pair: (pair[0], pair[1]["this_week"]),
                reverse=True,
            )
            for new, cam in by_new[:5]:
                lines.append(
                    f"  • {cam['camera']}: {new} new, {cam['this_week']} this week"
                )

        if await self._notifier.notify("\n".join(lines), title="Blink Daily Digest"):
            _LOGGER.info("Daily digest sent (%d clips today)", today_count)
        elif not self._notifier.enabled:
            _LOGGER.info(
                "Daily digest not sent (%d clips today): notify_ha is off", today_count
            )
        else:
            level = logging.DEBUG
            if self._failed_on != date.today():
                self._failed_on = date.today()
                level = logging.WARNING
            _LOGGER.log(
                level,
                "Daily digest could not be sent to Home Assistant; "
                "trying again on each poll",
            )
            return False
        return True

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _load_last_sent(self) -> date | None:
        if not self._state_file.exists():
            return None
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
            return date.fromisoformat(data["last_sent"])
        except (OSError, KeyError, ValueError, TypeError) as exc:
            # json.JSONDecodeError is a ValueError subclass, already covered.
            _LOGGER.warning(
                "Digest state file %s is corrupt or unreadable, treating as "
                "never sent: %s",
                self._state_file,
                exc,
            )
            return None

    def _load_covered_until(self) -> datetime | None:
        """Where the last digest's figures ended, if the state file says."""
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
            return datetime.fromisoformat(data["covered_until"]).astimezone(UTC)
        except (OSError, KeyError, ValueError, TypeError):
            # Missing, damaged (_load_last_sent warns) or written by an
            # older version: the next digest covers the last 24 hours.
            return None

    def _save_last_sent(self) -> None:
        """Save last digest send time to state file."""
        try:
            if self._last_sent is None:
                return
            state = {"last_sent": self._last_sent.isoformat()}
            if self._covered_until is not None:
                state["covered_until"] = self._covered_until.isoformat()
            write_atomic(self._state_file, json.dumps(state))
        except OSError as exc:
            _LOGGER.warning("Could not save digest state: %s", exc)
