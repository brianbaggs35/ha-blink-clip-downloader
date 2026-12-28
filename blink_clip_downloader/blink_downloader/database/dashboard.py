"""What the Dashboard tab counts: the last week of clips, today, and the
last 24 hours, plus the newest clips that need a look."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import Any

from ..security.tracks import ANIMAL_LABELS, PERSON_LABEL, VEHICLE_LABELS
from .core import _DatabaseBase
from .protection import SUSPICIOUS_CLIP_IDS
from .sql import _qm

DASHBOARD_DAYS = 7
DASHBOARD_ATTENTION = 5

# The latest analysis of each clip, and whether it needs a look: a person's
# thumbs or "Not a threat" wins over the AI, as it does for cleanup. Only the
# constant is interpolated.
_DASHBOARD_CLIPS = f"""
    SELECT c.id, c.camera, c.timestamp,
           latest.id IS NOT NULL AS analyzed,
           COALESCE(latest.severity, '') AS severity,
           COALESCE(latest.summary, '') AS summary,
           COALESCE(latest.approved_faces_seen, FALSE) AS household,
           c.id IN ({SUSPICIOUS_CLIP_IDS}) AS suspicious
    FROM clips c
    LEFT JOIN LATERAL (
        SELECT id, severity, summary, approved_faces_seen
        FROM analysis_results
        WHERE clip_id = c.id
        ORDER BY analyzed_at DESC, id DESC
        LIMIT 1
    ) AS latest ON TRUE
    WHERE c.timestamp >= ?
    ORDER BY c.timestamp DESC, c.id DESC
"""


def _main_subject(labels: set[str]) -> str:
    """The one thing a clip is counted as, so hourly stacks add up to clips."""
    if PERSON_LABEL in labels:
        return "person"
    if labels & VEHICLE_LABELS:
        return "vehicle"
    if labels & ANIMAL_LABELS:
        return "animal"
    return "other"


def _verdict(row: dict[str, Any]) -> str:
    """Which slice of "today's clips" *row* belongs to."""
    if row["suspicious"]:
        return "attention"
    if not row["analyzed"]:
        return "unchecked"
    return "noted" if row["severity"] not in ("", "routine") else "clear"


def _local_time(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone()


def summarize_dashboard(
    rows: list[dict[str, Any]], labels: dict[str, set[str]], now: datetime
) -> dict[str, Any]:
    """Turn the window's clips (newest first) into the Dashboard's figures.

    Days and hours are the household's local ones. *now* must be aware.
    """
    today = now.date()
    days = {
        today - timedelta(days=ago): {
            "clips": 0,
            "attention": 0,
            "people": 0,
            "household": 0,
        }
        for ago in reversed(range(DASHBOARD_DAYS))
    }
    verdicts = {"attention": 0, "noted": 0, "clear": 0, "unchecked": 0}
    first_hour = now.astimezone(UTC).replace(
        minute=0, second=0, microsecond=0
    ) - timedelta(hours=23)
    hours = [
        {
            "hour": (first_hour + timedelta(hours=i)).astimezone().hour,
            "person": 0,
            "vehicle": 0,
            "animal": 0,
            "other": 0,
        }
        for i in range(24)
    ]
    attention: list[dict[str, Any]] = []
    detection = False

    for row in rows:
        recorded = _local_time(row["timestamp"])
        if recorded is None:
            continue
        subject = _main_subject(labels.get(row["id"], set()))
        detection = detection or row["id"] in labels
        day = days.get(recorded.date())
        if day is not None:
            day["clips"] += 1
            day["attention"] += bool(row["suspicious"])
            day["people"] += subject == "person"
            day["household"] += bool(row["household"])
        if recorded.date() == today:
            verdicts[_verdict(row)] += 1
        index = int((recorded - first_hour).total_seconds() // 3600)
        if 0 <= index < 24:
            hours[index][subject] += 1
        recent = recorded.date() >= today - timedelta(days=1)
        if row["suspicious"] and recent and len(attention) < DASHBOARD_ATTENTION:
            attention.append(
                {
                    "clip_id": row["id"],
                    "camera": row["camera"],
                    "timestamp": row["timestamp"],
                    "summary": row["summary"],
                }
            )

    return {
        "days": [{"date": day.isoformat(), **counts} for day, counts in days.items()],
        "today": verdicts,
        "hours": hours,
        "attention": attention,
        "detection": detection,
    }


class DashboardMixin(_DatabaseBase):
    """The Dashboard tab's one read of the library."""

    async def get_dashboard(self) -> dict[str, Any]:
        """See :func:`summarize_dashboard`; empty without a database."""
        now = datetime.now(UTC).astimezone()
        if self._pool is None:
            return summarize_dashboard([], {}, now)
        first = now.date() - timedelta(days=DASHBOARD_DAYS - 1)
        since = datetime.combine(first, time.min).astimezone(UTC).isoformat()
        rows = await self._pool.fetch(_qm(_DASHBOARD_CLIPS), since)
        found = await self._pool.fetch(
            _qm(
                "SELECT DISTINCT d.clip_id, d.label FROM detected_objects d "
                "JOIN clips c ON c.id = d.clip_id WHERE c.timestamp >= ?"
            ),
            since,
        )
        labels: dict[str, set[str]] = {}
        for row in found:
            labels.setdefault(row["clip_id"], set()).add(row["label"])
        return summarize_dashboard([dict(r) for r in rows], labels, now)
