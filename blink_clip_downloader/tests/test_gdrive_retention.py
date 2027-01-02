"""Tests for the cleanup rules on the add-on's Google Drive backups.

Everything here runs the real client, queue, database and web routes against a
stand-in for the Drive API, so that what is deleted is decided by what a listing
actually returns rather than by what a mock was told to say.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from blink_downloader import gdrive_client, gdrive_retention
from blink_downloader.database import ClipDatabase
from blink_downloader.gdrive_client import GDriveClient
from blink_downloader.gdrive_queue import GDriveUploadQueue
from blink_downloader.gdrive_retention import (
    BackupFile,
    Backups,
    DriveRetention,
    backup_files,
    plan_cleanup,
)
from blink_downloader.gdrive_rules import DELETE_OLDEST, STOP_UPLOADING, CleanupRules
from blink_downloader.media_server import MediaServer
from blink_downloader.problem_notices import DRIVE_LIMIT_ID, ProblemNotices

_FOLDER = "application/vnd.google-apps.folder"
# One "GB" in these tests is this many bytes, so limits stay readable.
_KB = 1 / 1024**2
_NOW = datetime(2026, 6, 30, tzinfo=UTC)


def _ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


class FakeDrive:
    """The parts of the Drive v3 API the client uses, over a dict."""

    def __init__(self) -> None:
        self.files: dict[str, dict[str, Any]] = {}
        self.page_size = 1000
        self.fail_list = False
        self.refuse_delete: int | None = None
        self._next = 0
        self._uploading: dict[str, dict[str, Any]] = {}
        self.url = ""

    def add(
        self,
        name: str,
        parent: str,
        *,
        size: int = 0,
        days_old: float = 0,
        mime: str = "video/mp4",
        file_id: str = "",
    ) -> str:
        self._next += 1
        file_id = file_id or f"id{self._next}"
        self.files[file_id] = {
            "id": file_id,
            "name": name,
            "parents": [parent],
            "size": str(size),
            "createdTime": _ago(days_old),
            "mimeType": mime,
            "trashed": False,
        }
        return file_id

    def folder(self, name: str, parent: str, file_id: str = "") -> str:
        return self.add(name, parent, mime=_FOLDER, file_id=file_id)

    def clip(
        self,
        file_id: str,
        date: str,
        size: int = 1000,
        days_old: float = 0,
        camera: str = "Front",
    ) -> str:
        """A clip backup where the queue would have put it, under ``root``."""
        date_id = f"d-{date}"
        camera_id = f"{date_id}-{camera}"
        if date_id not in self.files:
            self.folder(date, "root", date_id)
        if camera_id not in self.files:
            self.folder(camera, date_id, camera_id)
        return self.add(
            f"{file_id}.mp4",
            camera_id,
            size=size,
            days_old=days_old,
            file_id=file_id,
        )

    def present(self) -> set[str]:
        """Ids of the files (not folders) that are not in the trash."""
        return {
            f["id"]
            for f in self.files.values()
            if not f["trashed"] and f["mimeType"] != _FOLDER
        }

    async def _list(self, request: web.Request) -> web.Response:
        if self.fail_list:
            return web.Response(status=500)
        query = request.query["q"]
        found = [f for f in self.files.values() if not f["trashed"]]
        if match := re.search(r"mimeType(!?=)'([^']+)'", query):
            operator, mime = match.groups()
            found = [f for f in found if (f["mimeType"] == mime) == (operator == "=")]
        if match := re.search(r"'([^']+)' in parents", query):
            found = [f for f in found if match.group(1) in f["parents"]]
        start = int(request.query.get("pageToken", "0"))
        body: dict[str, Any] = {"files": found[start : start + self.page_size]}
        if start + self.page_size < len(found):
            body["nextPageToken"] = str(start + self.page_size)
        return web.json_response(body)

    async def _get(self, request: web.Request) -> web.Response:
        entry = self.files.get(request.match_info["file_id"])
        if entry is None:
            return web.Response(status=404)
        return web.json_response({"trashed": entry["trashed"]})

    async def _create(self, request: web.Request) -> web.Response:
        data = await request.json()
        file_id = self.folder(data["name"], data["parents"][0])
        return web.json_response({"id": file_id, "name": data["name"]})

    async def _update(self, request: web.Request) -> web.Response:
        if self.refuse_delete is not None:
            return web.Response(status=self.refuse_delete)
        entry = self.files.get(request.match_info["file_id"])
        if entry is None:
            return web.Response(status=404)
        entry["trashed"] = True
        return web.json_response({})

    async def _start_upload(self, request: web.Request) -> web.Response:
        self._next += 1
        key = str(self._next)
        self._uploading[key] = await request.json()
        return web.Response(headers={"Location": f"{self.url}/upload/{key}"})

    async def _finish_upload(self, request: web.Request) -> web.Response:
        meta = self._uploading.pop(request.match_info["key"])
        content = await request.read()
        file_id = self.add(meta["name"], meta["parents"][0], size=len(content))
        return web.json_response({"id": file_id})

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/files", self._list)
        app.router.add_post("/files", self._create)
        app.router.add_get("/files/{file_id}", self._get)
        app.router.add_patch("/files/{file_id}", self._update)
        app.router.add_post("/upload", self._start_upload)
        app.router.add_put("/upload/{key}", self._finish_upload)
        return app


@pytest.fixture
async def drive(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[FakeDrive]:
    fake = FakeDrive()
    server = TestServer(fake.app())
    await server.start_server()
    fake.url = str(server.make_url("")).rstrip("/")
    monkeypatch.setattr(gdrive_client, "_DRIVE_API", fake.url)
    monkeypatch.setattr(gdrive_client, "_DRIVE_UPLOAD_API", f"{fake.url}/upload")
    yield fake
    await server.close()


@pytest.fixture
async def client(drive: FakeDrive) -> AsyncGenerator[GDriveClient]:
    c = GDriveClient()
    c._access_token = "token"
    c._refresh_token = "refresh"
    c._expires_at = time.time() + 3600
    c._folder_id = "root"
    c.connected = True
    yield c
    await c.close()


async def _add_clip(
    db: ClipDatabase,
    tmp_path: Path,
    clip_id: str,
    *,
    size: int = 1000,
    file_id: str = "",
    starred: bool = False,
    timestamp: str = "2026-06-01T12:00:00+00:00",
) -> dict[str, Any]:
    path = tmp_path / f"{clip_id}.mp4"
    path.write_bytes(b"x" * size)
    await db.add_clip(
        {
            "id": clip_id,
            "camera": "Front",
            "path": str(path),
            "timestamp": timestamp,
            "size_bytes": size,
        }
    )
    if file_id:
        await db.enqueue_for_gdrive_upload(clip_id, "Front", str(path))
        await db.mark_gdrive_uploaded(clip_id, file_id)
        await db.update_gdrive_queue_status(clip_id, "completed")
    if starred:
        await db.star_clip(clip_id, True)
    clip = await db.get_clip(clip_id)
    assert clip is not None
    return clip


async def _queue_statuses(db: ClipDatabase) -> dict[str, str]:
    assert db._pool is not None
    rows = await db._pool.fetch("SELECT clip_id, status FROM gdrive_upload_queue")
    return {r["clip_id"]: r["status"] for r in rows}


def _queue(client: GDriveClient, db: ClipDatabase) -> GDriveUploadQueue:
    queue = GDriveUploadQueue(client, db, batch_size=5)
    queue._running = True
    return queue


def _problems() -> tuple[ProblemNotices, AsyncMock, AsyncMock]:
    announce = AsyncMock(return_value=True)
    dismiss = AsyncMock(return_value=True)
    return ProblemNotices(announce, dismiss, AsyncMock()), announce, dismiss


async def _flag(db: ClipDatabase, clip_id: str) -> None:
    await db.add_analysis_result(
        {
            "clip_id": clip_id,
            "camera": "Front",
            "is_suspicious": True,
            "analyzed_at": "2026-06-02T12:00:00+00:00",
        }
    )


@pytest.mark.parametrize("keep_suspicious", [True, False])
async def test_a_suspicious_clips_backup_is_kept_while_the_option_is_on(
    drive: FakeDrive,
    client: GDriveClient,
    db: ClipDatabase,
    tmp_path: Path,
    keep_suspicious: bool,
) -> None:
    drive.clip("flagged", "2026-01-01", days_old=90)
    drive.clip("plain", "2026-01-01", days_old=90)
    await _add_clip(db, tmp_path, "c-flagged", file_id="flagged")
    await _add_clip(db, tmp_path, "c-plain", file_id="plain")
    await _flag(db, "c-flagged")
    client.set_cleanup_rules(CleanupRules(retention_days=30))
    queue = GDriveUploadQueue(client, db, keep_suspicious=keep_suspicious)
    doomed = 1 if keep_suspicious else 2

    preview = await queue.retention.preview(client.cleanup_rules)
    assert preview is not None
    assert preview["delete_files"] == doomed
    assert await queue.retention.run() == doomed

    assert ("flagged" in drive.present()) is keep_suspicious
    assert "plain" not in drive.present()


# ------------------------------------------------------------------
# Rules
# ------------------------------------------------------------------


def test_rules_are_off_until_set() -> None:
    rules = CleanupRules()

    assert not rules.deletes
    assert rules.max_bytes == 0
    assert rules.limit_action == STOP_UPLOADING
    assert CleanupRules.from_mapping({}) == rules


def test_only_an_age_or_delete_oldest_rule_can_delete() -> None:
    assert CleanupRules(retention_days=1).deletes
    assert CleanupRules(max_size_gb=1, limit_action=DELETE_OLDEST).deletes
    assert not CleanupRules(max_size_gb=1).deletes
    assert not CleanupRules(limit_action=DELETE_OLDEST).deletes


@pytest.mark.parametrize(
    "data",
    [
        {"retention_days": -1},
        {"retention_days": 1.5},
        {"retention_days": "30"},
        {"retention_days": True},
        {"retention_days": 4000},
        {"max_size_gb": -1},
        {"max_size_gb": "10"},
        {"max_size_gb": float("nan")},
        {"max_size_gb": float("inf")},
        {"max_size_gb": 1e9},
        {"limit_action": "delete_everything"},
    ],
)
def test_rules_that_are_not_clearly_a_limit_are_refused(data: dict) -> None:
    with pytest.raises(ValueError):
        CleanupRules.from_mapping(data)


def _file(file_id: str, date: str, size: int = 1000, days: int = 0) -> BackupFile:
    return BackupFile(file_id, size, _NOW - timedelta(days=days), date, "Front")


def _planned(backups: Backups, rules: CleanupRules) -> list[str]:
    return [f.file_id for f in plan_cleanup(backups, rules, _NOW)]


def test_age_rule_deletes_only_what_was_uploaded_longer_ago() -> None:
    backups = Backups(
        [
            _file("old", "2026-01-01", days=31),
            _file("starred", "2026-01-01", days=90),
            _file("edge", "2026-05-31", days=30),
            _file("new", "2026-06-29", days=1),
        ],
        frozenset({"starred"}),
    )

    assert _planned(backups, CleanupRules(retention_days=30)) == ["old"]


def test_size_rule_deletes_the_oldest_recordings_until_it_fits() -> None:
    backups = Backups(
        [
            _file("c", "2026-03-01"),
            _file("a", "2026-01-01"),
            _file("b", "2026-02-01"),
        ],
        frozenset(),
    )
    rules = CleanupRules(max_size_gb=1.5 * _KB, limit_action=DELETE_OLDEST)

    assert _planned(backups, rules) == ["a", "b"]
    # A limit smaller than any one file takes every backup.
    assert _planned(backups, replace(rules, max_size_gb=0.5 * _KB)) == ["a", "b", "c"]
    assert _planned(backups, replace(rules, max_size_gb=3 * _KB)) == []
    assert _planned(backups, replace(rules, limit_action=STOP_UPLOADING)) == []


def test_size_rule_counts_starred_clips_but_never_deletes_them() -> None:
    backups = Backups(
        [_file("a", "2026-01-01"), _file("b", "2026-02-01"), _file("c", "2026-03-01")],
        frozenset({"a"}),
    )
    rules = CleanupRules(max_size_gb=2 * _KB, limit_action=DELETE_OLDEST)

    assert _planned(backups, rules) == ["b"]


def test_starred_clips_that_fill_the_limit_alone_cost_nothing_else() -> None:
    backups = Backups(
        [_file("a", "2026-01-01", 3000), _file("b", "2026-02-01", days=60)],
        frozenset({"a"}),
    )
    rules = CleanupRules(max_size_gb=2 * _KB, limit_action=DELETE_OLDEST)

    assert _planned(backups, rules) == []
    # The age rule still applies to what is not starred.
    assert _planned(backups, replace(rules, retention_days=30)) == ["b"]


def test_age_and_size_rules_together_do_not_delete_twice() -> None:
    backups = Backups(
        [
            _file("a", "2026-01-01", days=60),
            _file("b", "2026-02-01"),
            _file("c", "2026-03-01"),
        ],
        frozenset(),
    )
    rules = CleanupRules(
        retention_days=30, max_size_gb=1 * _KB, limit_action=DELETE_OLDEST
    )

    assert _planned(backups, rules) == ["a", "b"]


def test_only_clips_where_the_queue_puts_them_are_backups() -> None:
    def item(file_id: str, parent: str, name: str = "", created: str = "") -> dict:
        return {
            "id": file_id,
            "name": name or file_id,
            "parents": [parent],
            "size": "5",
            "createdTime": created or "2026-01-01T00:00:00.000Z",
        }

    folders = [
        item("date", "root", "2026-01-01"),
        item("cam", "date", "Front"),
        item("backups", "root", "Backups"),
        item("in-backups", "backups", "Front"),
        item("elsewhere", "other", "2026-01-01"),
        item("cam-elsewhere", "elsewhere", "Front"),
    ]
    files = [
        item("yes", "cam"),
        item("loose", "root"),
        item("in-date", "date"),
        item("not-a-date", "in-backups"),
        item("other-root", "cam-elsewhere"),
        item("no-time", "cam", created="soon"),
        {"id": "no-parent", "createdTime": "2026-01-01T00:00:00Z"},
    ]

    found = backup_files(folders, files, "root")

    assert [f.file_id for f in found] == ["yes"]
    assert (found[0].date_folder, found[0].camera, found[0].size) == (
        "2026-01-01",
        "Front",
        5,
    )


# ------------------------------------------------------------------
# Running the rules against Drive and the library
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_trashes_old_backups_and_leaves_everything_else(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase, tmp_path: Path
) -> None:
    drive.page_size = 2
    drive.clip("old", "2026-01-01", days_old=40)
    drive.clip("starred", "2026-01-01", days_old=40)
    drive.clip("gone-from-library", "2026-01-02", days_old=40)
    drive.clip("new", "2026-06-01", days_old=2)
    drive.folder("Backups", "root", "zips")
    drive.add("library.zip", "zips", days_old=400, mime="application/zip")
    drive.add("holiday.mp4", "root", days_old=400)
    await _add_clip(db, tmp_path, "c-old", file_id="old")
    await _add_clip(db, tmp_path, "c-star", file_id="starred", starred=True)
    await _add_clip(db, tmp_path, "c-new", file_id="new")
    client.set_cleanup_rules(CleanupRules(retention_days=30))
    retention = DriveRetention(client, db)
    before = drive.present()

    assert await retention.run() == 2

    assert before - drive.present() == {"old", "gone-from-library"}
    old = await db.get_clip("c-old")
    assert old is not None
    assert not old["gdrive_backed_up"]
    assert old["gdrive_file_id"] == ""
    assert old["gdrive_uploaded_at"]
    starred = await db.get_clip("c-star")
    assert starred is not None
    assert starred["gdrive_file_id"] == "starred"
    assert await _queue_statuses(db) == {
        "c-old": "expired",
        "c-star": "completed",
        "c-new": "completed",
    }
    # The expired marker is not counted as anything waiting or done.
    assert await db.get_gdrive_queue_counts() == {
        "pending": 0,
        "processing": 0,
        "completed": 2,
        "failed": 0,
    }
    assert retention.last_cleanup is not None
    assert retention.last_cleanup["files"] == 2
    assert retention.last_cleanup["bytes"] == 2000


@pytest.mark.asyncio
async def test_an_expired_backup_comes_back_only_when_asked_for(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase, tmp_path: Path
) -> None:
    drive.clip("old", "2026-01-01", days_old=40)
    clip = await _add_clip(db, tmp_path, "c1", file_id="old")
    client.set_cleanup_rules(CleanupRules(retention_days=30))
    queue = _queue(client, db)
    await queue.retention.run()

    # Neither "Back Up Existing Clips Now" nor the automatic paths.
    assert await db.get_clips_pending_gdrive_backup(True) == []
    assert not await queue.enqueue(clip)
    assert await queue.enqueue(clip, again=True)
    assert await _queue_statuses(db) == {"c1": "pending"}


@pytest.mark.asyncio
async def test_nothing_is_deleted_when_drive_cannot_be_listed_in_full(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase, monkeypatch: Any
) -> None:
    drive.clip("old", "2026-01-01", days_old=40)
    drive.clip("older", "2026-01-01", days_old=50)
    client.set_cleanup_rules(CleanupRules(retention_days=30))
    retention = DriveRetention(client, db)

    drive.fail_list = True
    assert await retention.run() == 0
    assert await retention.preview(client.cleanup_rules) is None

    # A listing cut off part way is not the whole listing either.
    drive.fail_list = False
    drive.page_size = 1
    monkeypatch.setattr(gdrive_client, "_MAX_LIST_PAGES", 1)
    assert await retention.run() == 0

    assert drive.present() == {"old", "older"}


@pytest.mark.asyncio
async def test_a_listing_that_breaks_off_or_has_no_sign_in_is_none(
    client: GDriveClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gdrive_client, "_DRIVE_API", "http://127.0.0.1:1")
    assert await client.list_files("trashed=false", "id") is None

    client._access_token = ""
    client._refresh_token = ""
    assert await client.list_files("trashed=false", "id") is None


@pytest.mark.asyncio
async def test_a_failed_file_listing_after_the_folders_is_none(
    client: GDriveClient, db: ClipDatabase
) -> None:
    client.list_files = AsyncMock(side_effect=[[], None])  # type: ignore[method-assign]

    assert await DriveRetention(client, db).read_backups() is None


@pytest.mark.asyncio
async def test_nothing_is_deleted_without_the_library(
    drive: FakeDrive, client: GDriveClient, tmp_path: Path
) -> None:
    """Without it there is no telling which clips are starred."""
    drive.clip("old", "2026-01-01", days_old=40)
    client.set_cleanup_rules(CleanupRules(retention_days=30))
    closed = ClipDatabase("postgresql://unused")

    assert await DriveRetention(client, closed).run() == 0
    assert await closed.get_protected_gdrive_file_ids() is None
    await closed.expire_gdrive_backup("old")
    assert drive.present() == {"old"}


@pytest.mark.asyncio
async def test_nothing_is_read_without_a_connection_or_a_folder(
    client: GDriveClient, db: ClipDatabase
) -> None:
    retention = DriveRetention(client, db)

    client._folder_id = ""
    assert await retention.read_backups() is None
    client._folder_id = "root"
    client.connected = False
    assert await retention.read_backups() is None


@pytest.mark.asyncio
async def test_rules_that_cannot_delete_do_not_even_list(
    client: GDriveClient, db: ClipDatabase
) -> None:
    client.list_files = AsyncMock()  # type: ignore[method-assign]

    assert await DriveRetention(client, db).run() == 0

    client.list_files.assert_not_awaited()


@pytest.mark.asyncio
async def test_preview_counts_without_deleting(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase
) -> None:
    drive.clip("old", "2026-01-01", size=700, days_old=40)
    drive.clip("new", "2026-06-01", days_old=2)

    preview = await DriveRetention(client, db).preview(CleanupRules(retention_days=30))

    assert preview == {"delete_files": 1, "delete_bytes": 700}
    assert drive.present() == {"old", "new"}


@pytest.mark.parametrize(("status", "attempts"), [(500, 3), (429, 1)])
@pytest.mark.asyncio
async def test_drive_refusing_to_delete_stops_the_run(
    drive: FakeDrive,
    client: GDriveClient,
    db: ClipDatabase,
    status: int,
    attempts: int,
) -> None:
    for n in range(5):
        drive.clip(f"f{n}", "2026-01-01", days_old=40)
    client.set_cleanup_rules(CleanupRules(retention_days=30))
    drive.refuse_delete = status
    real = client.delete_file
    client.delete_file = AsyncMock(side_effect=real)  # type: ignore[method-assign]
    retention = DriveRetention(client, db)

    assert await retention.run() == 0

    assert client.delete_file.await_count == attempts
    assert retention.last_cleanup is None


@pytest.mark.asyncio
async def test_one_refused_file_does_not_stop_the_others(
    client: GDriveClient, drive: FakeDrive, db: ClipDatabase
) -> None:
    for n in range(3):
        drive.clip(f"f{n}", "2026-01-01", days_old=40)
    client.set_cleanup_rules(CleanupRules(retention_days=30))
    client.delete_file = AsyncMock(  # type: ignore[method-assign]
        side_effect=[True, False, True]
    )

    assert await DriveRetention(client, db).run() == 2


@pytest.mark.asyncio
async def test_a_run_is_bounded_and_the_next_carries_on(
    drive: FakeDrive,
    client: GDriveClient,
    db: ClipDatabase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gdrive_retention, "MAX_DELETES_PER_RUN", 2)
    for n in range(3):
        drive.clip(f"f{n}", f"2026-01-0{n + 1}", days_old=40)
    client.set_cleanup_rules(CleanupRules(retention_days=30))
    retention = DriveRetention(client, db)

    assert await retention.run() == 2
    assert drive.present() == {"f2"}
    assert await retention.run() == 1


@pytest.mark.asyncio
async def test_changing_the_rules_stops_a_run_under_way(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase
) -> None:
    for n in range(3):
        drive.clip(f"f{n}", "2026-01-01", days_old=40)
    client.set_cleanup_rules(CleanupRules(retention_days=30))

    async def delete_then_turn_off(_file_id: str) -> bool:
        client.set_cleanup_rules(CleanupRules())
        return True

    client.delete_file = delete_then_turn_off  # type: ignore[method-assign]

    assert await DriveRetention(client, db).run() == 1


@pytest.mark.asyncio
async def test_a_clip_starred_during_a_run_keeps_its_backup(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase, tmp_path: Path
) -> None:
    for n in range(3):
        drive.clip(f"f{n}", "2026-01-01", days_old=40)
        await _add_clip(db, tmp_path, f"c{n}", file_id=f"f{n}")
    client.set_cleanup_rules(CleanupRules(retention_days=30))
    real_delete = client.delete_file

    async def delete_then_star(file_id: str) -> bool:
        await db.star_clip("c1", True)
        return await real_delete(file_id)

    client.delete_file = delete_then_star  # type: ignore[method-assign]

    assert await DriveRetention(client, db).run() == 2
    assert drive.present() == {"f1"}


@pytest.mark.asyncio
async def test_a_database_lost_during_a_run_stops_it(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase
) -> None:
    for n in range(3):
        drive.clip(f"f{n}", "2026-01-01", days_old=40)
    client.set_cleanup_rules(CleanupRules(retention_days=30))
    # The listing's own read works; the check before the first deletion fails.
    db.get_protected_gdrive_file_ids = AsyncMock(side_effect=[set(), None])  # type: ignore[method-assign]

    assert await DriveRetention(client, db).run() == 0
    assert drive.present() == {"f0", "f1", "f2"}


# ------------------------------------------------------------------
# The saved rules
# ------------------------------------------------------------------


def test_rules_survive_a_restart() -> None:
    rules = CleanupRules(30, 12.5, DELETE_OLDEST)
    GDriveClient().set_cleanup_rules(rules)

    assert GDriveClient().cleanup_rules == rules


def test_saved_rules_that_cannot_be_read_are_off() -> None:
    GDriveClient().set_settings("cid", "secret", "all_clips")
    data = json.loads(gdrive_client.SETTINGS_FILE.read_text())
    data["retention_days"] = "soon"
    gdrive_client.SETTINGS_FILE.write_text(json.dumps(data))

    reloaded = GDriveClient()

    assert reloaded.cleanup_rules == CleanupRules()
    assert reloaded.backup_policy == "all_clips"


def test_rules_that_cannot_be_saved_do_not_take_effect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = GDriveClient()
    monkeypatch.setattr(
        gdrive_client, "_write_private", MagicMock(side_effect=OSError("full"))
    )

    with pytest.raises(OSError):
        client.set_cleanup_rules(CleanupRules(retention_days=1))

    assert client.cleanup_rules == CleanupRules()


# ------------------------------------------------------------------
# The upload queue
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_at_the_limit_uploads_wait_and_nothing_is_deleted(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase, tmp_path: Path
) -> None:
    drive.clip("there", "2026-01-01", size=1000, days_old=2)
    client.set_cleanup_rules(CleanupRules(max_size_gb=2.5 * _KB))
    queue = _queue(client, db)
    problems, announce, dismiss = _problems()
    queue.attach_problem_notices(problems)
    for clip_id in ("c1", "c2"):
        await queue.enqueue(await _add_clip(db, tmp_path, clip_id))

    await queue._process_pending()
    await queue._report_limit()

    assert await _queue_statuses(db) == {"c1": "completed", "c2": "pending"}
    assert "there" in drive.present()
    assert (await queue.get_queue_status())["limit_reached"] is True
    assert announce.await_args.args[2] == DRIVE_LIMIT_ID

    # Lifting the limit lets the rest go and takes the notice down.
    client.set_cleanup_rules(CleanupRules())
    queue.request_cleanup()
    await queue._process_pending()
    await queue._report_limit()

    assert await _queue_statuses(db) == {"c1": "completed", "c2": "completed"}
    dismiss.assert_awaited_with(DRIVE_LIMIT_ID)


@pytest.mark.asyncio
async def test_the_limit_does_not_hold_clips_sent_to_another_folder(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase, tmp_path: Path
) -> None:
    drive.folder("Holiday", "my-drive", "holiday")
    client.set_cleanup_rules(CleanupRules(max_size_gb=0.5 * _KB))
    queue = _queue(client, db)
    await queue.enqueue(await _add_clip(db, tmp_path, "auto"))
    await queue.enqueue(await _add_clip(db, tmp_path, "by-hand"), folder_id="holiday")

    await queue._process_pending()

    assert await _queue_statuses(db) == {"auto": "pending", "by-hand": "completed"}
    # Sent first, it goes without being counted against the limit.
    await queue.enqueue(await _add_clip(db, tmp_path, "c3"), folder_id="holiday")
    assert db._pool is not None
    await db._pool.execute(
        "UPDATE gdrive_upload_queue SET queued_at='' WHERE clip_id='c3'"
    )
    await queue._process_pending()
    assert (await _queue_statuses(db))["c3"] == "completed"


@pytest.mark.asyncio
async def test_a_hold_off_stops_the_clips_sent_elsewhere_too(
    client: GDriveClient, db: ClipDatabase, tmp_path: Path
) -> None:
    queue = _queue(client, db)
    for clip_id in ("a", "b"):
        await queue.enqueue(
            await _add_clip(db, tmp_path, clip_id), folder_id="elsewhere"
        )
    queue._process_one = AsyncMock()  # type: ignore[method-assign]
    queue._hold_off_for_drive_state = AsyncMock(  # type: ignore[method-assign]
        return_value=True
    )

    await queue._upload_sent_elsewhere()

    queue._process_one.assert_awaited_once()


@pytest.mark.asyncio
async def test_delete_oldest_uploads_and_then_makes_room(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase, tmp_path: Path
) -> None:
    drive.clip("oldest", "2026-01-01", size=1000, days_old=2)
    drive.clip("older", "2026-02-01", size=1000, days_old=2)
    client.set_cleanup_rules(
        CleanupRules(max_size_gb=2.5 * _KB, limit_action=DELETE_OLDEST)
    )
    queue = _queue(client, db)
    await queue.enqueue(await _add_clip(db, tmp_path, "c1"))

    await queue._process_pending()

    assert await _queue_statuses(db) == {"c1": "completed"}
    assert "oldest" not in drive.present()
    assert "older" in drive.present()


@pytest.mark.asyncio
async def test_delete_oldest_waits_when_starred_clips_fill_the_limit(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase, tmp_path: Path
) -> None:
    drive.clip("starred", "2026-01-01", size=2000, days_old=2)
    drive.clip("plain", "2026-02-01", size=100, days_old=2)
    await _add_clip(db, tmp_path, "kept", file_id="starred", starred=True)
    client.set_cleanup_rules(
        CleanupRules(max_size_gb=2.5 * _KB, limit_action=DELETE_OLDEST)
    )
    queue = _queue(client, db)
    await queue.enqueue(await _add_clip(db, tmp_path, "c1"))

    await queue._process_pending()

    assert (await _queue_statuses(db))["c1"] == "pending"
    assert drive.present() == {"starred", "plain"}


@pytest.mark.asyncio
async def test_nothing_goes_up_while_the_limit_cannot_be_checked(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase, tmp_path: Path
) -> None:
    client.set_cleanup_rules(CleanupRules(max_size_gb=1))
    queue = _queue(client, db)
    await queue.enqueue(await _add_clip(db, tmp_path, "c1"))
    drive.fail_list = True

    await queue._process_pending()

    assert await _queue_statuses(db) == {"c1": "pending"}
    assert drive.present() == set()


@pytest.mark.asyncio
async def test_the_queue_checks_on_a_schedule_and_at_once_when_asked(
    client: GDriveClient, db: ClipDatabase
) -> None:
    queue = _queue(client, db)
    queue.retention.run = AsyncMock()  # type: ignore[method-assign]

    await queue._clean_up_if_due()
    queue.retention.run.assert_not_awaited()

    client.set_cleanup_rules(CleanupRules(retention_days=30))
    await queue._clean_up_if_due()
    await queue._clean_up_if_due()
    assert queue.retention.run.await_count == 1

    queue.request_cleanup()
    await queue._clean_up_if_due()
    assert queue.retention.run.await_count == 2

    client.connected = False
    queue.request_cleanup()
    await queue._clean_up_if_due()
    assert queue.retention.run.await_count == 2


@pytest.mark.asyncio
async def test_disconnecting_drive_takes_the_limit_notice_down(
    client: GDriveClient, db: ClipDatabase
) -> None:
    client.set_cleanup_rules(CleanupRules(max_size_gb=1))
    queue = _queue(client, db)
    problems, announce, dismiss = _problems()
    queue.attach_problem_notices(problems)
    queue._limit_reached = True

    await queue._report_limit()
    announce.assert_awaited_once()

    client.connected = False
    await queue._report_limit()
    dismiss.assert_awaited_once_with(DRIVE_LIMIT_ID)


@pytest.mark.asyncio
async def test_saving_rules_wakes_the_running_queue(
    drive: FakeDrive, client: GDriveClient, db: ClipDatabase
) -> None:
    drive.clip("old", "2026-01-01", days_old=40)
    queue = GDriveUploadQueue(client, db, check_interval=3600)
    problems, _announce, dismiss = _problems()
    queue.attach_problem_notices(problems)
    task = asyncio.create_task(queue.start())
    try:
        # With no limit set there is no notice to speak of.
        await asyncio.sleep(0.2)
        assert call(DRIVE_LIMIT_ID) not in dismiss.await_args_list

        client.set_cleanup_rules(CleanupRules(retention_days=30))
        queue.request_cleanup()
        for _ in range(400):
            if not drive.present():
                break
            await asyncio.sleep(0.02)
        assert drive.present() == set()
        # Saved rules also take down a notice about an earlier limit.
        for _ in range(200):
            if call(DRIVE_LIMIT_ID) in dismiss.await_args_list:
                break
            await asyncio.sleep(0.02)
        dismiss.assert_any_await(DRIVE_LIMIT_ID)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


# ------------------------------------------------------------------
# The web API
# ------------------------------------------------------------------


@pytest.fixture
async def web_client(
    client: GDriveClient, db: ClipDatabase
) -> AsyncGenerator[tuple[TestClient, GDriveUploadQueue]]:
    queue = GDriveUploadQueue(client, db)
    server = MediaServer(db=db, port=0, gdrive_client=client, gdrive_queue=queue)
    async with TestClient(TestServer(server._build_app())) as http:
        yield http, queue


_URL = "/api/storage/gdrive/retention"


@pytest.mark.asyncio
async def test_the_rules_are_read_previewed_and_saved(
    drive: FakeDrive,
    client: GDriveClient,
    web_client: tuple[TestClient, GDriveUploadQueue],
) -> None:
    http, queue = web_client
    drive.clip("old", "2026-01-01", size=700, days_old=40)

    body = await (await http.get(_URL)).json()
    assert body["retention_days"] == 0
    assert body["usage"] == {
        "files": 1,
        "bytes": 700,
        "protected_files": 0,
        "protected_bytes": 0,
    }
    assert body["last_cleanup"] is None

    rules = {"retention_days": 30, "max_size_gb": 0, "limit_action": "stop"}
    preview = await (await http.post(f"{_URL}/preview", json=rules)).json()
    assert preview == {"available": True, "delete_files": 1, "delete_bytes": 700}
    assert drive.present() == {"old"}

    assert (await http.put(_URL, json=rules)).status == 200
    assert client.cleanup_rules == CleanupRules(retention_days=30)
    assert queue._cleanup_requested

    drive.fail_list = True
    assert (await (await http.get(_URL)).json())["usage"] is None
    unread = await (await http.post(f"{_URL}/preview", json=rules)).json()
    assert unread == {"available": False}


@pytest.mark.asyncio
async def test_the_api_refuses_what_it_cannot_use(
    client: GDriveClient,
    web_client: tuple[TestClient, GDriveUploadQueue],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http, _ = web_client

    assert (await http.put(_URL, json={"retention_days": -1})).status == 400
    assert (await http.post(f"{_URL}/preview", data=b"nope")).status == 400
    assert client.cleanup_rules == CleanupRules()

    monkeypatch.setattr(
        client, "set_cleanup_rules", MagicMock(side_effect=OSError("full"))
    )
    assert (await http.put(_URL, json={"retention_days": 1})).status == 500


@pytest.mark.asyncio
async def test_the_api_without_drive(db: ClipDatabase) -> None:
    server = MediaServer(db=db, port=0)
    async with TestClient(TestServer(server._build_app())) as http:
        body = await (await http.get(_URL)).json()
        assert body["retention_days"] == 0
        assert body["usage"] is None
        assert (await http.put(_URL, json={})).status == 503
        assert (await http.post(f"{_URL}/preview", json={})).status == 503
