"""``rootfs/usr/bin/blink-db-ensure``, run for real against the test server.

It repairs a first start that stopped between ``initdb`` and creating the
add-on's role and database, and must leave an existing library alone.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import AsyncGenerator
from pathlib import Path
from urllib.parse import unquote, urlsplit

import asyncpg
import pytest

from .conftest import TEST_DB_DSN

SCRIPT = Path(__file__).resolve().parent.parent / "rootfs/usr/bin/blink-db-ensure"
ROLE = "blink_ensure_test_role"
DATABASE = "blink_ensure_test_db"

pytestmark = pytest.mark.skipif(
    shutil.which("psql") is None, reason="the psql client is not installed"
)


def _run() -> subprocess.CompletedProcess[str]:
    server = urlsplit(TEST_DB_DSN)
    env = {
        **os.environ,
        "PGHOST": server.hostname or "localhost",
        "PGPORT": str(server.port or 5432),
        "PGUSER": unquote(server.username or "postgres"),
        "PGPASSWORD": unquote(server.password or ""),
        "BLINK_DB_ROLE": ROLE,
        "BLINK_DB_NAME": DATABASE,
    }
    return subprocess.run(
        ["bash", str(SCRIPT)],
        check=False,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


async def _drop(admin: asyncpg.Connection) -> None:
    await admin.execute(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)")
    await admin.execute(f"DROP ROLE IF EXISTS {ROLE}")


@pytest.fixture
async def admin() -> AsyncGenerator[asyncpg.Connection]:
    connection = await asyncpg.connect(TEST_DB_DSN)
    await _drop(connection)
    yield connection
    await _drop(connection)
    await connection.close()


async def _owner(admin: asyncpg.Connection) -> str | None:
    return await admin.fetchval(
        "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = $1",
        DATABASE,
    )


async def _can_log_in(admin: asyncpg.Connection) -> bool | None:
    return await admin.fetchval(
        "SELECT rolcanlogin FROM pg_roles WHERE rolname = $1", ROLE
    )


async def test_it_creates_both_when_neither_exists(admin) -> None:
    result = _run()

    assert result.returncode == 0, result.stderr
    assert await _can_log_in(admin) is True
    assert await _owner(admin) == ROLE


async def test_it_creates_the_database_when_only_the_role_exists(admin) -> None:
    await admin.execute(f"CREATE ROLE {ROLE} LOGIN")

    result = _run()

    assert result.returncode == 0, result.stderr
    assert await _owner(admin) == ROLE


async def test_it_leaves_an_existing_database_and_its_data_alone(admin) -> None:
    assert _run().returncode == 0
    server = urlsplit(TEST_DB_DSN)
    library = await asyncpg.connect(TEST_DB_DSN.replace(server.path, f"/{DATABASE}", 1))
    await library.execute("CREATE TABLE kept (id int)")
    await library.execute("INSERT INTO kept VALUES (1)")

    result = _run()

    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert await library.fetchval("SELECT id FROM kept") == 1
    await library.close()


async def test_a_server_it_cannot_reach_is_a_failure_not_a_missing_role(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "tests.test_db_ensure.TEST_DB_DSN", "postgresql://nobody@127.0.0.1:1/none"
    )

    result = _run()

    assert result.returncode != 0
    assert "creating it" not in result.stdout
