"""Keeping a suspicious-activity alert until it has been delivered.

One row per channel is saved before anything is sent, so an alert survives a
network that is down and a restart in the middle of it. Each channel has its
own retry loop, so one that is failing (or merely slow) never holds up
another. A send that fails for good — a bad webhook, a refused login — is
not repeated, and a channel that keeps failing raises one Home Assistant
notification.

Nothing here may stop an alert going out: if the database cannot take the
row, the alert is still sent once.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Self

from .delivery import Delivery
from .rich_alerts import AlertExtras

if TYPE_CHECKING:
    from .database import ClipDatabase

_LOGGER = logging.getLogger(__name__)

#: Channel ids as stored and reported, with the name a person knows each by.
CHANNEL_LABELS = {
    "mobile": "Mobile app push",
    "email": "Email",
    "discord": "Discord",
    "ha": "Home Assistant notification",
}
# The wait after the first, second and later failures; the last one repeats.
RETRY_DELAYS_SECONDS = (30, 120, 600)
# An alert older than this is no longer news, and is dropped.
MAX_AGE = timedelta(hours=2)
# A first attempt made this long after the alert was saved says it is late.
_LATE_AFTER = timedelta(minutes=1)
# How long a channel fails in a row before Home Assistant is told.
FAILURES_BEFORE_NOTICE = 3
_SWEEP_SECONDS = 10
_NOTICE_TITLE = "Blink Clip Downloader: alerts are not being delivered"

Sender = Callable[[str, "AlertMessage"], Awaitable[Delivery]]
Announcer = Callable[[str, str, str], Awaitable[bool]]
RowUpdate = Callable[[], Awaitable[None]]


@dataclass(frozen=True)
class AlertMessage:
    """One alert, holding everything any channel needs to send it."""

    title: str
    body: str
    camera: str
    summary: str
    confidence: float
    risk: float | None
    severity: str
    risk_override: bool
    extras: AlertExtras

    def with_extras(self, **changes: Any) -> Self:
        """A copy with *changes* made to its extras."""
        return replace(self, extras=replace(self.extras, **changes))

    def followed_by(self, line: str) -> Self:
        """A copy with *line* added under its text."""
        return replace(
            self,
            body=f"{self.body.rstrip()}\n{line}",
            summary=f"{self.summary}\n{line}",
        )

    def late(self) -> Self:
        """This alert as a delayed send words it: saying when it was recorded."""
        note = "This alert was delayed."
        if self.extras.recorded_local:
            note += f" The clip was recorded {self.extras.recorded_local}."
        return replace(
            self, body=f"{note}\n{self.body}", summary=f"{note}\n{self.summary}"
        )

    def to_stored(self) -> tuple[str, bytes | None]:
        """The text as JSON, and the picture on its own."""
        fields = asdict(replace(self, extras=replace(self.extras, image=None)))
        return json.dumps(fields), self.extras.image

    @classmethod
    def from_stored(cls, payload: str, image: bytes | None) -> AlertMessage:
        fields = json.loads(payload)
        extras = AlertExtras(**fields.pop("extras"))
        return cls(**fields, extras=replace(extras, image=image))


class AlertOutbox:
    """Saves alerts, sends them, and retries the ones that did not arrive."""

    def __init__(
        self,
        db: ClipDatabase,
        send: Sender,
        *,
        announce: Announcer | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._db = db
        self._send = send
        self._announce = announce
        self._clock = clock
        self._failures: dict[str, int] = {}
        # What became of alerts whose rows could not be updated, per channel.
        self._unsaved: dict[str, list[RowUpdate]] = {}
        self._announced: set[str] = set()

    # ------------------------------------------------------------------
    # Sending
    # ------------------------------------------------------------------

    async def submit(
        self,
        channels: list[str],
        message: AlertMessage,
        *,
        replaces: dict[str, list[str]] | None = None,
    ) -> None:
        """Save *message* for each of *channels* and try them all at once.

        *replaces* names, per channel, clips whose alerts still waiting there
        are superseded by this one.
        """
        await asyncio.gather(
            *(
                self._submit_one(c, message, (replaces or {}).get(c, []))
                for c in channels
            )
        )

    async def delivery_state(self, channel: str, clip_ids: list[str]) -> str:
        """What became of the alerts about *clip_ids* on *channel*:
        ``pending`` while one is still to be sent, ``delivered`` when one
        arrived, else ``none``."""
        try:
            return await self._db.get_alert_delivery_state(channel, clip_ids)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Could not read what was delivered: %s", exc)
            return "none"

    async def _submit_one(
        self, channel: str, message: AlertMessage, replaced: list[str]
    ) -> None:
        now = self._clock()
        row_id = None
        try:
            if replaced:
                await self._db.drop_waiting_alerts(channel, replaced)
            payload, image = message.to_stored()
            row_id = await self._db.add_alert_delivery(
                message.extras.clip_id, channel, payload, image, now.isoformat()
            )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Could not save the %s alert, so it gets one attempt: %s",
                CHANNEL_LABELS[channel],
                exc,
            )
        await self._attempt(channel, message, row_id, attempts=1, created=now)

    async def _attempt(
        self,
        channel: str,
        message: AlertMessage,
        row_id: int | None,
        *,
        attempts: int,
        created: datetime,
    ) -> None:
        try:
            outcome = await self._send(channel, message)
        except Exception as exc:  # noqa: BLE001
            outcome = Delivery(error=f"Unexpected error ({type(exc).__name__})")
        await self._record(
            channel, message, row_id, outcome, attempts=attempts, created=created
        )

    async def _save(self, channel: str, update: RowUpdate) -> None:
        """Make *update* to a row, or keep it for the channel's next sweep.

        A row left as ``sending`` would never be tried again, and would count
        as still on its way, until the add-on restarts.
        """
        try:
            await update()
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Could not record the %s alert's outcome, trying again shortly: %s",
                CHANNEL_LABELS[channel],
                exc,
            )
            self._unsaved.setdefault(channel, []).append(update)

    async def _record(
        self,
        channel: str,
        message: AlertMessage,
        row_id: int | None,
        outcome: Delivery,
        *,
        attempts: int,
        created: datetime,
    ) -> None:
        """Mark the row delivered, waiting for its next try, or given up on."""
        now = self._clock()
        if outcome.ok or outcome.skipped:
            if outcome.ok:
                self._failures.pop(channel, None)
                self._announced.discard(channel)
            if row_id is not None:
                status = "delivered" if outcome.ok else "dropped"
                await self._save(
                    channel,
                    partial(
                        self._db.finish_alert_delivery,
                        row_id,
                        status,
                        attempts,
                        now.isoformat(),
                    ),
                )
            return

        self._failures[channel] = self._failures.get(channel, 0) + 1
        delay = RETRY_DELAYS_SECONDS[min(attempts, len(RETRY_DELAYS_SECONDS)) - 1]
        next_attempt = now + timedelta(seconds=delay)
        status = self._status_after_failure(
            outcome, stored=row_id is not None, too_old=next_attempt > created + MAX_AGE
        )
        self._log_failure(
            channel, message, outcome, status, attempts=attempts, delay=delay
        )
        if row_id is not None and status == "pending":
            await self._save(
                channel,
                partial(
                    self._db.reschedule_alert_delivery,
                    row_id,
                    attempts,
                    next_attempt.isoformat(),
                    outcome.error,
                    now.isoformat(),
                ),
            )
        elif row_id is not None:
            await self._save(
                channel,
                partial(
                    self._db.finish_alert_delivery,
                    row_id,
                    status,
                    attempts,
                    now.isoformat(),
                    outcome.error,
                ),
            )
        await self._maybe_announce(channel, outcome)

    @staticmethod
    def _status_after_failure(outcome: Delivery, *, stored: bool, too_old: bool) -> str:
        """What a failed row becomes; only a saved alert can be tried again."""
        if outcome.permanent or not stored:
            return "failed"
        return "expired" if too_old else "pending"

    @staticmethod
    def _log_failure(
        channel: str,
        message: AlertMessage,
        outcome: Delivery,
        status: str,
        *,
        attempts: int,
        delay: int,
    ) -> None:
        about = (
            f"{CHANNEL_LABELS[channel]} alert for clip "
            f"{message.extras.clip_id or '(unknown)'}"
        )
        if outcome.permanent:
            _LOGGER.warning("%s will not be retried: %s", about, outcome.error)
        elif status == "failed":
            _LOGGER.warning("%s was lost: %s", about, outcome.error)
        elif status == "expired":
            _LOGGER.warning(
                "Dropping the %s, still failing after %d attempts: %s",
                about,
                attempts,
                outcome.error,
            )
        else:
            _LOGGER.warning(
                "%s failed, trying again in %d seconds: %s", about, delay, outcome.error
            )

    async def _maybe_announce(self, channel: str, outcome: Delivery) -> None:
        """Tell Home Assistant, once, that *channel* keeps failing."""
        if self._announce is None or channel in self._announced:
            return
        if not outcome.permanent and self._failures[channel] < FAILURES_BEFORE_NOTICE:
            return
        label = CHANNEL_LABELS[channel]
        self._announced.add(channel)
        sent = await self._announce(
            f"{label} alerts are failing: {outcome.error}. Check the settings for "
            "this channel, then send a test from the add-on's Automations tab.",
            _NOTICE_TITLE,
            f"blink_alert_delivery_{channel}",
        )
        if not sent:
            self._announced.discard(channel)

    # ------------------------------------------------------------------
    # Retrying
    # ------------------------------------------------------------------

    async def run(self) -> None:
        """Retry what is due, every channel on its own, until cancelled."""
        await asyncio.gather(*(self._run_channel(c) for c in CHANNEL_LABELS))

    async def _run_channel(self, channel: str) -> None:
        while True:
            try:
                await self.deliver_due(channel)
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "Could not retry %s alerts: %s", CHANNEL_LABELS[channel], exc
                )
            await asyncio.sleep(_SWEEP_SECONDS)

    async def deliver_due(self, channel: str) -> None:
        """Send *channel*'s alerts whose turn has come, oldest first."""
        for update in self._unsaved.pop(channel, []):
            await self._save(channel, update)
        while row := await self._db.claim_alert_delivery(
            channel, self._clock().isoformat()
        ):
            await self._retry(channel, row)

    async def _retry(self, channel: str, row: dict[str, Any]) -> None:
        now = self._clock()
        created = datetime.fromisoformat(row["created_at"])
        try:
            message = AlertMessage.from_stored(row["payload"], row["image"])
        except (ValueError, TypeError, KeyError) as exc:
            _LOGGER.warning("Dropping an unreadable saved alert: %s", exc)
            await self._finish_unsent(channel, row, "failed", now)
            return
        if now - created > MAX_AGE:
            _LOGGER.warning(
                "Dropping the %s alert for clip %s: it is more than %d hours old",
                CHANNEL_LABELS[channel],
                row["clip_id"] or "(unknown)",
                MAX_AGE.total_seconds() // 3600,
            )
            await self._finish_unsent(channel, row, "expired", now)
            return
        # A row with no recorded attempt was cut off mid-send by a restart,
        # which is only worth mentioning if that was a while ago.
        late = bool(row["attempts"]) or now - created > _LATE_AFTER
        await self._attempt(
            channel,
            message.late() if late else message,
            row["id"],
            attempts=row["attempts"] + 1,
            created=created,
        )

    async def _finish_unsent(
        self, channel: str, row: dict[str, Any], status: str, now: datetime
    ) -> None:
        """Close a saved alert that will not be sent at all."""
        await self._save(
            channel,
            partial(
                self._db.finish_alert_delivery,
                row["id"],
                status,
                row["attempts"],
                now.isoformat(),
            ),
        )
