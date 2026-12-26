"""Suspicious-activity alerts waiting to be delivered, one row per channel.

``alert_outbox.py`` decides what happens to a row; this only stores it. A row
is ``sending`` while an attempt is under way, ``pending`` while it waits for
its next one, and otherwise finished: ``delivered``, ``failed``, ``expired``
or ``dropped``. A finished row gives up the alert's text and picture and
keeps only what the notification settings report.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .core import _DatabaseBase
from .sql import _qm

# How long a finished row is kept for the "last problem" the settings show.
_KEEP_FINISHED = timedelta(days=30)


class AlertDeliveriesMixin(_DatabaseBase):
    """The alert outbox: save, claim, reschedule, finish and summarise."""

    async def add_alert_delivery(
        self,
        clip_id: str,
        channel: str,
        payload: str,
        image: bytes | None,
        now: str,
    ) -> int | None:
        """Save an alert about to be sent; its row id, or None with no database.

        A newer alert about the same clip replaces one still waiting on that
        channel, so re-analyzing a clip never delivers both.
        """
        if self._pool is None:
            return None
        cutoff = (datetime.fromisoformat(now) - _KEEP_FINISHED).isoformat()
        await self._pool.execute(
            _qm(
                "DELETE FROM alert_deliveries WHERE "
                "(finished_at <> '' AND finished_at < ?) OR "
                "(status = 'pending' AND clip_id <> '' AND clip_id = ? "
                "AND channel = ?)"
            ),
            cutoff,
            clip_id,
            channel,
        )
        return await self._pool.fetchval(
            _qm(
                """
                INSERT INTO alert_deliveries
                  (clip_id, channel, payload, image, status, created_at,
                   next_attempt_at)
                VALUES (?, ?, ?, ?, 'sending', ?, ?)
                RETURNING id
                """
            ),
            clip_id,
            channel,
            payload,
            image,
            now,
            now,
        )

    async def get_alert_delivery_state(self, channel: str, clip_ids: list[str]) -> str:
        """``pending`` if an alert about any of *clip_ids* is still to be sent
        on *channel*, else ``delivered`` if one arrived, else ``none``."""
        if self._pool is None:
            return "none"
        row = await self._pool.fetchrow(
            _qm(
                """
                SELECT
                    COUNT(*) FILTER (WHERE status IN ('pending', 'sending'))
                        AS waiting,
                    COUNT(*) FILTER (WHERE status = 'delivered') AS arrived
                FROM alert_deliveries
                WHERE channel = ? AND clip_id = ANY(?::text[])
                """
            ),
            channel,
            clip_ids,
        )
        if row is not None and row["waiting"]:
            return "pending"
        return "delivered" if row is not None and row["arrived"] else "none"

    async def drop_waiting_alerts(self, channel: str, clip_ids: list[str]) -> None:
        """Forget alerts still waiting on *channel* that a newer one replaces."""
        if self._pool is None:
            return
        await self._pool.execute(
            _qm(
                "DELETE FROM alert_deliveries WHERE status = 'pending' "
                "AND channel = ? AND clip_id = ANY(?::text[])"
            ),
            channel,
            clip_ids,
        )

    async def any_marked_not_a_threat(self, clip_ids: list[str]) -> bool:
        """Whether the latest feedback on any of *clip_ids* says it was not
        suspicious, however that was given (phone button or Library)."""
        if self._pool is None:
            return False
        return bool(
            await self._pool.fetchval(
                _qm(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM (
                            SELECT DISTINCT ON (clip_id)
                                correct, original_suspicious, corrected_suspicious
                            FROM analysis_feedback
                            WHERE clip_id = ANY(?::text[])
                            ORDER BY clip_id, id DESC
                        ) latest
                        WHERE NOT CASE
                            WHEN correct THEN original_suspicious
                            ELSE COALESCE(
                                corrected_suspicious, NOT original_suspicious)
                        END
                    )
                    """
                ),
                clip_ids,
            )
        )

    async def claim_alert_delivery(
        self, channel: str, now: str
    ) -> dict[str, Any] | None:
        """Take *channel*'s oldest alert that is due, marking it ``sending``."""
        if self._pool is None:
            return None
        row = await self._pool.fetchrow(
            _qm(
                """
                UPDATE alert_deliveries SET status = 'sending'
                WHERE id = (
                    SELECT id FROM alert_deliveries
                    WHERE status = 'pending' AND channel = ?
                      AND next_attempt_at <= ?
                    ORDER BY id LIMIT 1
                )
                RETURNING *
                """
            ),
            channel,
            now,
        )
        return dict(row) if row else None

    async def reschedule_alert_delivery(
        self,
        delivery_id: int,
        attempts: int,
        next_attempt_at: str,
        error: str,
        now: str,
    ) -> None:
        if self._pool is None:
            return
        await self._pool.execute(
            _qm(
                """
                UPDATE alert_deliveries
                SET status = 'pending', attempts = ?, next_attempt_at = ?,
                    last_error = ?, last_error_at = ?
                WHERE id = ?
                """
            ),
            attempts,
            next_attempt_at,
            error,
            now,
            delivery_id,
        )

    async def finish_alert_delivery(
        self,
        delivery_id: int,
        status: str,
        attempts: int,
        now: str,
        error: str = "",
    ) -> None:
        """Close a row; an *error* also becomes its last recorded problem."""
        if self._pool is None:
            return
        await self._pool.execute(
            _qm(
                """
                UPDATE alert_deliveries
                SET status = ?, attempts = ?, finished_at = ?, payload = '',
                    image = NULL,
                    last_error = COALESCE(NULLIF(?, ''), last_error),
                    last_error_at = COALESCE(NULLIF(?, ''), last_error_at)
                WHERE id = ?
                """
            ),
            status,
            attempts,
            now,
            error,
            now if error else "",
            delivery_id,
        )

    async def get_alert_delivery_status(self) -> dict[str, dict[str, Any]]:
        """Per channel: how many wait, the last problem and the last success."""
        if self._pool is None:
            return {}
        rows = await self._pool.fetch(
            """
            SELECT channel,
                   COUNT(*) FILTER (WHERE status IN ('pending', 'sending'))
                       AS pending,
                   MAX(finished_at) FILTER (WHERE status = 'delivered')
                       AS last_delivered_at,
                   (ARRAY_AGG(last_error ORDER BY last_error_at DESC)
                       FILTER (WHERE last_error <> ''))[1] AS last_error,
                   MAX(last_error_at) AS last_error_at
            FROM alert_deliveries
            GROUP BY channel
            """
        )
        return {
            r["channel"]: {
                "pending": r["pending"],
                "last_delivered_at": r["last_delivered_at"] or "",
                "last_error": r["last_error"] or "",
                "last_error_at": r["last_error_at"] or "",
            }
            for r in rows
        }
