"""Connection lifecycle, and the state every query mixin reads.

``_DatabaseBase`` exists so each domain mixin can be type-checked on its
own: it declares the two attributes they all reach for without any of them
having to redeclare (or guess at) them.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from datetime import datetime, timedelta

import asyncpg
from asyncpg.pool import PoolConnectionProxy

from .schema import _MIGRATIONS, _SCHEMA
from .search import SEARCH_SCHEMA

_LOGGER = logging.getLogger(__name__)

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
        _LOGGER.debug("Clip database connected (dsn=%s)", self._dsn)

    async def _reset_stale_processing(self) -> None:
        """Reset any items stuck in 'processing' back to 'pending'.

        Items land in 'processing' when the app crashes or is restarted
        mid-analysis/mid-upload. They are never retried otherwise because
        each queue only fetches status='pending'. Covers both background
        queue tables (analysis_queue, gdrive_upload_queue) — table names
        are hardcoded literals from this tuple, not user input, so an
        f-string is safe here (asyncpg placeholders can't parameterize
        identifiers).
        """
        assert self._pool is not None
        for table in ("analysis_queue", "gdrive_upload_queue"):
            count = await self._pool.fetchval(
                f"SELECT COUNT(*) FROM {table} WHERE status='processing'"
            )
            if count:
                await self._pool.execute(
                    f"UPDATE {table} SET status='pending', completed_at='', "
                    "error_message='' WHERE status='processing'"
                )
                _LOGGER.info(
                    "Reset %d stale processing item(s) to pending in %s", count, table
                )
        # An alert still marked as being sent was cut off with the add-on:
        # sending it again is better than losing it.
        await self._pool.execute(
            "UPDATE alert_deliveries SET status='pending' WHERE status='sending'"
        )

    async def close(self) -> None:
        if self._pool:
            await self._pool.close()
            self._pool = None
