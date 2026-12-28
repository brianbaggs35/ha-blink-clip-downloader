"""Connection lifecycle, and the state every query mixin reads.

``_DatabaseBase`` exists so each domain mixin can be type-checked on its
own: it declares the two attributes they all reach for without any of them
having to redeclare (or guess at) them.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import asyncpg
from asyncpg.pool import PoolConnectionProxy

from ..log_text import loggable
from .schema import _MIGRATIONS, _SCHEMA
from .search import SEARCH_SCHEMA

_LOGGER = logging.getLogger(__name__)

#: Times in a row an analysis may be cut off by the add-on stopping before the
#: clip is listed as failed instead. A judgement call: a restart or an update
#: can cut one off once or twice without the clip being to blame.
_MAX_INTERRUPTIONS = 3
_INTERRUPTED_ERROR = (
    "The add-on stopped three times in a row while analyzing this clip, so it "
    "was not tried again. Retry it here."
)

# What a release before 6.3.0 saved as "not suspicious" for a clip no frame
# could be read from. Today's analyzer raises instead (NoFramesError).
_UNREAD_SUMMARY = "No frames could be extracted"
_UNREAD_ERROR = (
    "No frames could be extracted when this clip was analyzed before 6.3.0, "
    "so it was never checked. Retry to analyze it."
)
_IS_UNREAD = "{0}.summary = $1 AND {0}.frame_count = 0 AND {0}.response_text = ''"

# Every part of the statement sees the tables as they were before the delete.
# Only the constant above is interpolated.
_DROP_UNREAD_VERDICTS = f"""
    WITH removed AS (
        DELETE FROM analysis_results AS old
        WHERE {_IS_UNREAD.format("old")}
          AND NOT EXISTS (
              SELECT 1 FROM analysis_results AS later
              WHERE later.clip_id = old.clip_id
                AND (later.analyzed_at, later.id) > (old.analyzed_at, old.id)
                AND NOT ({_IS_UNREAD.format("later")})
          )
          AND NOT EXISTS (
              SELECT 1 FROM analysis_feedback AS f WHERE f.clip_id = old.clip_id
          )
        RETURNING old.clip_id
    ),
    listed AS (
        INSERT INTO analysis_queue
          (clip_id, camera, clip_path, status, queued_at, completed_at,
           error_message)
        SELECT c.id, c.camera, c.file_path, 'failed', $2, $2, $3
        FROM clips AS c
        WHERE c.id IN (SELECT clip_id FROM removed)
          AND NOT c.archived AND NOT c.media_missing
          AND NOT EXISTS (
              SELECT 1 FROM analysis_results AS checked
              WHERE checked.clip_id = c.id AND NOT ({_IS_UNREAD.format("checked")})
          )
        ON CONFLICT (clip_id) DO UPDATE
        SET status = 'failed', completed_at = EXCLUDED.completed_at,
            error_message = EXCLUDED.error_message, retry_count = 0,
            clip_path = EXCLUDED.clip_path
        WHERE analysis_queue.status IN ('completed', 'skipped')
    )
    SELECT COUNT(DISTINCT clip_id) FROM removed
"""  # nosec B608

# Overridable via BLINK_DB_DSN for local dev/testing against a different
# PostgreSQL instance; the container always uses the bundled server.
#
# SonarCloud flags this connection as unprotected by a password — but (see
# the module docstring above, and rootfs/etc/cont-init.d/01-postgres-init.sh)
# this server has no TCP listener at all (listen_addresses=''), only a Unix
# socket reachable from inside this exact container, with
# --auth-host=reject on top. A password here would have to live in the
# same trust boundary this process already reads from, so it would add
# real complexity (generation, migration, breaking the BLINK_DB_DSN
# override below) for no actual defense-in-depth.
DEFAULT_DSN = os.environ.get(
    "BLINK_DB_DSN",
    "postgresql://blink@/blink_clips?host=/var/run/postgresql",  # NOSONAR
)


def utc_hour_shift() -> int:
    """Whole hours local time is ahead of UTC at the moment."""
    offset = datetime.now().astimezone().utcoffset() or timedelta()
    return int(offset.total_seconds() // 3600)


async def relabel_utc_hours(conn: asyncpg.Connection | PoolConnectionProxy) -> None:
    """Move activity-baseline rows still bucketed by UTC hour to local hours.

    Up to 6.2.5 the hour was the clip's UTC one. Such rows (``hour_basis``
    'utc', from before the upgrade) are moved once by the current UTC offset, so the history is kept. History recorded
    under the other daylight saving offset lands one hour out, and washes out
    as new clips arrive. A row already recorded for the same camera and local
    hour is left as it is.
    """
    shift = utc_hour_shift()
    async with conn.transaction():
        rows = await conn.fetch(
            "DELETE FROM camera_baselines WHERE hour_basis <> 'local' "
            "RETURNING camera, hour, count"
        )
        await conn.executemany(
            "INSERT INTO camera_baselines (camera, hour, count, hour_basis) "
            "VALUES ($1, $2, $3, 'local') ON CONFLICT (camera, hour) DO NOTHING",
            [(r["camera"], (r["hour"] + shift) % 24, r["count"]) for r in rows],
        )


class _DatabaseBase:
    """The connection state shared by every :class:`ClipDatabase` mixin."""

    _dsn: str
    _pool: asyncpg.Pool | None
    _camera_resolver: Callable[[str], str] | None

    @property
    def is_open(self) -> bool:
        """False while the library is off: every query then answers as if empty."""
        return self._pool is not None

    def set_camera_resolver(self, resolver: Callable[[str], str] | None) -> None:
        """Say how to find which camera a name now belongs to (see
        :func:`~blink_downloader.camera_names.current_camera_name`)."""
        self._camera_resolver = resolver

    def current_camera_name(self, name: str) -> str:
        """The camera *name* has become after renames; *name* itself when no
        resolver is set or it has not been renamed.

        A clip keeps the name its camera had when it was recorded, but what a
        camera learns (baselines, feedback, threshold tuning) is kept under
        its current name -- so the methods keyed that way take a clip's name
        and call this on it, and no caller can forget to.
        """
        return self._camera_resolver(name) if self._camera_resolver else name


class ConnectionMixin(_DatabaseBase):
    """Opening the pool, applying the schema, and shutting down cleanly."""

    def __init__(self, dsn: str = DEFAULT_DSN) -> None:
        self._dsn = dsn
        self._pool: asyncpg.Pool | None = None
        self._camera_resolver: Callable[[str], str] | None = None

    async def init(self) -> None:
        """Connect to PostgreSQL and create tables if needed."""
        self._pool = await asyncpg.create_pool(
            self._dsn,
            # One connection is made up front so a wrong DSN fails at start,
            # but there is no floor to maintain (``min_size=0``): asyncpg 0.32
            # otherwise retries a lost connection in the background and logs
            # a warning with a traceback each time, which is all it could do
            # while the bundled server stops at shutdown ("the database
            # system is shutting down"). A query reconnects on demand.
            init_size=1,
            min_size=0,
            max_size=10,
            # Every timestamp column in this schema is a UTC ISO-8601 TEXT
            # string (see datetime.now(timezone.utc).isoformat() throughout
            # this module) compared/bucketed with plain string ops
            # (LIKE 'YYYY-MM-DD%') or cast to timestamptz for date/hour
            # extraction — EXTRACT()/::date on a timestamptz apply the
            # *session* time zone, so without pinning it here those casts
            # would silently bucket by the server's local zone instead of
            # UTC, shifting every "today"/hourly-activity figure.
            server_settings={"timezone": "UTC"},
        )
        await self._pool.execute(_SCHEMA)
        await self._pool.execute(_MIGRATIONS)
        # After the migrations: its triggers name columns they add.
        await self._pool.execute(SEARCH_SCHEMA)
        async with self._pool.acquire() as conn:
            await relabel_utc_hours(conn)
        await self._reset_stale_processing()
        await self.drop_unread_verdicts()
        _LOGGER.debug("Clip database connected (dsn=%s)", self._dsn)

    async def drop_unread_verdicts(self) -> int:
        """Remove the "not suspicious" verdicts saved before 6.3.0 for clips
        no frame could be read from. Returns how many clips had one.

        Only the latest verdict counts, so an earlier real one takes its
        place again. A clip left with none is listed as a failed analysis
        (unless its video is archived or missing, where a retry could not
        run): nothing is queued, so no old clip is analyzed or alerted on
        unless someone asks. A clip a person has given feedback on keeps its
        verdict. Safe to repeat.
        """
        if self._pool is None:
            return 0
        count = await self._pool.fetchval(
            _DROP_UNREAD_VERDICTS,
            _UNREAD_SUMMARY,
            datetime.now(UTC).isoformat(),
            _UNREAD_ERROR,
        )
        if count:
            _LOGGER.info(
                "%d clip(s) saved as not suspicious without any frame having "
                "been read are no longer marked as checked",
                count,
            )
        return int(count or 0)

    async def _reset_stale_processing(self) -> None:
        """Reset any items stuck in 'processing' back to 'pending'.

        Items land in 'processing' when the app crashes or is restarted
        mid-analysis/mid-upload. They are never retried otherwise because
        each queue only fetches status='pending'. An analysis is counted each
        time, see :meth:`_reset_interrupted_analyses`.
        """
        assert self._pool is not None
        await self._reset_interrupted_analyses()
        count = await self._pool.fetchval(
            "SELECT COUNT(*) FROM gdrive_upload_queue WHERE status='processing'"
        )
        if count:
            await self._pool.execute(
                "UPDATE gdrive_upload_queue SET status='pending', completed_at='', "
                "error_message='' WHERE status='processing'"
            )
            _LOGGER.info("Reset %d stale Google Drive upload(s) to pending", count)
        # An alert still marked as being sent was cut off with the add-on:
        # sending it again is better than losing it.
        await self._pool.execute(
            "UPDATE alert_deliveries SET status='pending' WHERE status='sending'"
        )

    async def _reset_interrupted_analyses(self) -> None:
        """Put analyses that were running when the add-on stopped back in the
        queue, and give up on one that has been cut off
        :data:`_MAX_INTERRUPTIONS` times in a row: it may be what stops it.
        """
        assert self._pool is not None
        rows = await self._pool.fetch(
            """
            UPDATE analysis_queue SET
                interrupted_count = interrupted_count + 1,
                status = CASE WHEN interrupted_count + 1 < $1
                    THEN 'pending' ELSE 'failed' END,
                completed_at = CASE WHEN interrupted_count + 1 < $1
                    THEN '' ELSE $2 END,
                error_message = CASE WHEN interrupted_count + 1 < $1
                    THEN '' ELSE $3 END
            WHERE status='processing'
            RETURNING clip_id, status
            """,
            _MAX_INTERRUPTIONS,
            datetime.now(UTC).isoformat(),
            _INTERRUPTED_ERROR,
        )
        for row in rows:
            if row["status"] == "failed":
                _LOGGER.warning(
                    "Gave up analyzing clip %s: %s",
                    loggable(row["clip_id"]),
                    _INTERRUPTED_ERROR,
                )
            else:
                _LOGGER.info(
                    "Reset interrupted analysis of clip %s to pending",
                    loggable(row["clip_id"]),
                )

    async def close(self) -> None:
        if self._pool:
            await self._pool.close()
            self._pool = None
