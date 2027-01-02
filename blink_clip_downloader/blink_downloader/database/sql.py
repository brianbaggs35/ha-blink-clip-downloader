"""SQL text helpers shared by every query module in this package.

Nothing here touches a connection: these are pure functions over strings,
rows and dates — placeholder renumbering, row decoding, the local-timezone
date arithmetic the stats queries need, and the WHERE-clause fragments more
than one domain builds. Being pure is what lets them be tested directly and
reused from any mixin without an import cycle.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import asyncpg

# Names the sibling modules import (private by convention, or shared
# constants): the clip and detection mixins build their queries from these.
__all__ = [
    "SUSPICIOUS_PERIODS",
    "_SEVERITY_RANK_SQL",
    "_WHERE_CAMERA",
    "_WHERE_SINCE",
    "_WHERE_UNTIL",
    "local_date_bounds",
]

# Shared WHERE-clause fragments for the camera/since/until clip filters that
# get_clips/get_archive_groups/get_archive_clips each build independently.
_WHERE_CAMERA = "LOWER(camera) = LOWER(?)"

_WHERE_SINCE = "timestamp >= ?"

_WHERE_UNTIL = "timestamp <= ?"


def _qm(sql: str) -> str:
    """Convert ``?``-style positional placeholders to asyncpg's ``$1, $2, ...``.

    Every query in this module is written with SQLite-style ``?``
    placeholders (readable, and lets WHERE-clause-building code append
    ``"col=?"`` fragments without tracking a running placeholder index) and
    passed through this helper immediately before execution — it only
    renumbers ``?`` occurrences in final positional order, so dynamically
    assembled queries need no other change to run against PostgreSQL.
    """
    parts = sql.split("?")
    return parts[0] + "".join(
        f"${i}{part}" for i, part in enumerate(parts[1:], start=1)
    )


def _affected(status: str) -> int:
    """Extract the row count from an asyncpg command-tag string (e.g. ``"UPDATE 1"``)."""
    try:
        return int(status.rsplit(" ", 1)[-1])
    except (ValueError, IndexError):
        return 0


def _like_literal(text: str) -> str:
    """*text* as a ``LIKE`` pattern that matches only itself (``ESCAPE '\\'``)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _row_to_dict(row: asyncpg.Record) -> dict[str, Any]:
    d = dict(row)
    try:
        d["tags"] = json.loads(d.get("tags", "[]") or "[]")
    except (json.JSONDecodeError, TypeError):
        d["tags"] = []
    return d


def _local_day_bounds(days_ago: int = 0) -> tuple[str, str]:
    """UTC ISO-8601 ``[start, end)`` instants bounding the local calendar
    day that was *days_ago* days before today, in the system's configured
    timezone — the same TZ HA Supervisor gives the container that
    ``prompt_segments.time_of_day_segment`` already relies on via
    ``astimezone()``. Every timestamp in this schema is stored as UTC text
    (see ``init()``'s ``server_settings`` comment), so "today" must be
    resolved via local midnight and converted back to UTC here rather than
    compared as a bare UTC calendar-date string — otherwise evenings in any
    timezone behind UTC roll over into "tomorrow" hours early. Each midnight
    takes the UTC offset in force on its own date (see
    :func:`local_date_bounds`), so a clock change does not shift past days.
    """
    day = datetime.now(UTC).astimezone().date() - timedelta(days=days_ago)
    return _local_midnight(day), _local_midnight(day + timedelta(days=1))


def _local_midnight(day: date) -> str:
    """The UTC instant at which the local calendar *day* begins."""
    return datetime.combine(day, time.min).astimezone(UTC).isoformat()


def _local_days(days: int) -> tuple[list[str], list[str]]:
    """The last *days* local calendar days, oldest first, and the UTC instant
    each begins at. The two lists are what a query needs to group rows by local
    day with ``width_bucket``, whatever the clocks did in between.
    """
    today = datetime.now(UTC).astimezone().date()
    wanted = [today - timedelta(days=n) for n in reversed(range(max(days, 1)))]
    return [day.isoformat() for day in wanted], [_local_midnight(d) for d in wanted]


def local_date_bounds(day: date) -> tuple[str, str]:
    """First and last UTC instants of the local calendar *day*, as ISO-8601.

    Both ends are inclusive, to match ``_WHERE_SINCE``/``_WHERE_UNTIL``. Each
    midnight takes the UTC offset in force on that date, so the 23- and 25-hour
    days around a DST change are bounded correctly. Raises ``OverflowError`` or
    ``ValueError`` for a day at the very edge of what a datetime can hold.
    """
    start = datetime.combine(day, time.min).astimezone(UTC)
    next_start = datetime.combine(day + timedelta(days=1), time.min).astimezone(UTC)
    return start.isoformat(), (next_start - timedelta(microseconds=1)).isoformat()


# Suspicious-feed period filter keywords accepted by get_suspicious_clips()/
# count_suspicious_clips() — see _suspicious_period_bounds().
SUSPICIOUS_PERIODS: frozenset[str] = frozenset({"today", "yesterday", "week", "month"})


def _learning_time(recorded_at: str) -> str:
    """A clip's recording time as learned state keeps it: UTC, so that two
    compare as text, and never in the future, which would stop all later
    learning. Empty when the clip does not say.
    """
    try:
        moment = datetime.fromisoformat(recorded_at)
    except ValueError:
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return min(moment.astimezone(UTC), datetime.now(UTC)).isoformat(
        timespec="microseconds"
    )


def _suspicious_period_bounds(period: str | None) -> tuple[str | None, str | None]:
    """Resolve a suspicious-feed filter keyword to UTC ``[start, end)`` bounds.

    ``today``/``yesterday`` are single local calendar days (see
    _local_day_bounds). ``week``/``month`` are rolling windows anchored at
    local midnight and open-ended through now — the same "rolling, not
    calendar-boundary" convention get_stats()'s ``week_count`` already uses
    (``timestamp >= week_start`` with no upper bound). Returns (None, None)
    for an unrecognized or missing period, meaning "no filter, all time".
    """
    if period == "today":
        return _local_day_bounds(0)
    if period == "yesterday":
        return _local_day_bounds(1)
    if period == "week":
        return _local_day_bounds(7)[0], None
    if period == "month":
        return _local_day_bounds(30)[0], None
    return None, None


#: Severity names in ascending order, mirroring
#: ``security.events.Severity``. Kept as plain strings because severity is
#: stored as text and this module must not depend on the security package's
#: enum ordering staying in lockstep with a column's contents written by an
#: older build.
_SEVERITY_ORDER: tuple[str, ...] = ("routine", "noteworthy", "suspicious", "critical")


#: SQL expression ranking a ``security_events.severity`` value, so "most
#: severe event for this clip" and "at least this severe" can both be
#: answered in the database rather than by fetching everything and sorting
#: in Python.
def _severity_rank_sql(column: str) -> str:
    """SQL turning the severity name in *column* into its rank in ``_SEVERITY_ORDER``."""
    return (
        f"CASE {column} "
        + " ".join(
            f"WHEN '{name}' THEN {rank}" for rank, name in enumerate(_SEVERITY_ORDER)
        )
        + " ELSE 0 END"
    )


_SEVERITY_RANK_SQL = _severity_rank_sql("se.severity")


def _severities_at_or_above(severity: str) -> list[str]:
    """Severity names at least as severe as *severity*.

    An unrecognized name matches everything rather than nothing — a filter
    this build doesn't understand must not silently hide a critical event.
    """
    try:
        index = _SEVERITY_ORDER.index(severity)
    except ValueError:
        return list(_SEVERITY_ORDER)
    return list(_SEVERITY_ORDER[index:])


def _decode_security_event(row: dict[str, Any]) -> dict[str, Any]:
    """Turn a stored row into the API's event shape, decoding its evidence."""
    try:
        row["evidence"] = json.loads(row.get("evidence") or "{}")
    except (json.JSONDecodeError, TypeError):
        row["evidence"] = {}
    return row


def _suspicious_clips_where(period: str | None) -> tuple[str, list[str]]:
    """Shared ``WHERE`` clause + bind params for get_suspicious_clips() and
    count_suspicious_clips(), so the two queries can never drift out of
    sync on which rows count as "suspicious for this period". Both join
    each clip's latest analysis (as ``ar``) to ``clips c``; the period is when the
    clip was recorded, however long it then waited to be analyzed."""
    start, end = _suspicious_period_bounds(period)
    where = "WHERE ar.is_suspicious"
    params: list[str] = []
    if start is not None:
        where += " AND c.timestamp >= ?"
        params.append(start)
    if end is not None:
        where += " AND c.timestamp < ?"
        params.append(end)
    return where, params
