"""The Library's bulk download and delete report what really happened (BCD-171)."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

from blink_downloader import archive_cache, clip_export
from blink_downloader.database import ClipDatabase
from blink_downloader.media_server import MediaServer


@pytest.fixture
async def client(db: ClipDatabase) -> AsyncGenerator[TestClient]:
    tc = TestClient(TestServer(MediaServer(db=db, port=0)._build_app()))
    await tc.start_server()
    yield tc
    await tc.close()


async def _add(
    db: ClipDatabase,
    clip_id: str,
    path: Path,
    content: bytes | None = None,
    camera: str = "Front Door",
    timestamp: str = "2024-06-01T08:00:00+00:00",
) -> None:
    """Record a clip at *path*, writing its file when *content* is given."""
    if content is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    await db.add_clip(
        {
            "id": clip_id,
            "camera": camera,
            "path": str(path),
            "timestamp": timestamp,
            "size_bytes": 1,
            "duration": 1,
            "source": "pir",
            "network_id": 1,
        }
    )


async def _export(client: TestClient, ids: list[str]) -> tuple[dict, dict[str, bytes]]:
    """Export *ids*; return the response headers and the ZIP's members."""
    resp = await client.post("/api/clips/export-zip", json={"ids": ids})
    assert resp.status == 200, await resp.text()
    with zipfile.ZipFile(io.BytesIO(await resp.read())) as zf:
        members = {name: zf.read(name) for name in zf.namelist()}
    return dict(resp.headers), members


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


async def test_export_holds_every_selected_clip(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    ids = [f"m{n}" for n in range(30)]
    for n, clip_id in enumerate(ids):
        await _add(db, clip_id, tmp_path / f"{clip_id}.mp4", str(n).encode())

    headers, members = await _export(client, [*ids, "m0"])

    assert sorted(members) == sorted(f"{clip_id}.mp4" for clip_id in ids)
    assert headers["X-Export-Clips"] == "30"
    assert json.loads(headers["X-Export-Left-Out"]) == {}


async def test_export_larger_than_the_limit_is_refused_and_says_so(
    client: TestClient,
) -> None:
    ids = [str(n) for n in range(clip_export.MAX_CLIPS + 1)]
    resp = await client.post("/api/clips/export-zip", json={"ids": ids})
    assert resp.status == 400
    text = await resp.text()
    assert "at most 100 clips" in text
    assert "101 are selected" in text


async def test_export_takes_an_archived_clip_out_of_its_zip(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    archive = tmp_path / "blink_archive_2024-06.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Front Door/old.mp4", b"archived video")
    await _add(db, "old", tmp_path / "old.mp4")
    await db.mark_archived("old", str(archive))

    headers, members = await _export(client, ["old"])

    assert members == {"old.mp4": b"archived video"}
    assert headers["X-Export-Clips"] == "1"


async def test_export_keeps_clips_that_share_a_file_name_apart(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _add(db, "a", tmp_path / "a" / "clip.mp4", b"a")
    await _add(db, "b", tmp_path / "b" / "CLIP.mp4", b"b", camera="Back Yard")
    await _add(db, "c", tmp_path / "c" / "clip.mp4", b"c")
    await _add(db, "d", tmp_path / "d" / "other.mp4", b"d")

    _, members = await _export(client, ["a", "b", "c", "d"])

    assert members == {
        "Front_Door_2024-06-01T080000_clip.mp4": b"a",
        "Back_Yard_2024-06-01T080000_CLIP.mp4": b"b",
        "Front_Door_2024-06-01T080000_clip_2.mp4": b"c",
        "other.mp4": b"d",
    }
    assert len({name.lower() for name in members}) == 4


async def test_export_lists_what_it_had_to_leave_out(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    emptied = tmp_path / "emptied.zip"
    with zipfile.ZipFile(emptied, "w") as zf:
        zf.writestr("Front Door/someone-else.mp4", b"x")
    await _add(db, "good", tmp_path / "good.mp4", b"good")
    await _add(db, "gone", tmp_path / "gone.mp4")
    await _add(db, "damaged", tmp_path / "damaged.mp4")
    await db.mark_archived("damaged", str(broken))
    await _add(db, "absent", tmp_path / "absent.mp4")
    await db.mark_archived("absent", str(emptied))

    headers, members = await _export(
        client, ["good", "gone", "damaged", "absent", "nobody"]
    )

    assert headers["X-Export-Clips"] == "1"
    assert json.loads(headers["X-Export-Left-Out"]) == {
        "no_file": 3,
        "not_found": 1,
    }
    note = members.pop(clip_export.NOT_INCLUDED_NAME).decode()
    assert members == {"good.mp4": b"good"}
    assert "gone: its video file is missing" in note
    assert "nobody: no longer in the library" in note


async def test_export_reports_a_clip_it_cannot_read(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Front Door/bad.mp4", b"video")
    await _add(db, "bad", tmp_path / "bad.mp4")
    await db.mark_archived("bad", str(archive))
    await _add(db, "good", tmp_path / "good.mp4", b"good")

    with patch.object(
        clip_export, "extract_archive_member", side_effect=zipfile.BadZipFile("CRC")
    ):
        headers, members = await _export(client, ["good", "bad"])

    assert json.loads(headers["X-Export-Left-Out"]) == {"unreadable": 1}
    assert "could not be read" in members[clip_export.NOT_INCLUDED_NAME].decode()


@pytest.mark.parametrize("fails_on", ["open", "read"])
async def test_one_clip_that_fails_part_way_does_not_fail_the_export(
    client: TestClient, db: ClipDatabase, tmp_path: Path, fails_on: str
) -> None:
    await _add(db, "bad", tmp_path / "bad.mp4", b"bad")
    await _add(db, "good", tmp_path / "good.mp4", b"good")
    real = Path.open
    opens = 0

    class _Failing(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            raise OSError("I/O error")

    def opened(self: Path, *args: Any, **kwargs: Any) -> Any:
        nonlocal opens
        if self.name == "bad.mp4":
            opens += 1
            # The first open is the check that the file can be opened at all.
            if opens > 1:
                if fails_on == "open":
                    raise OSError("vanished")
                return _Failing()
        return real(self, *args, **kwargs)

    with patch.object(Path, "open", opened):
        headers, members = await _export(client, ["bad", "good"])

    assert json.loads(headers["X-Export-Left-Out"]) == {"unreadable": 1}
    note = members.pop(clip_export.NOT_INCLUDED_NAME).decode()
    assert "could not be read" in note
    assert members == {"good.mp4": b"good"}


async def test_export_that_cannot_be_written_says_so(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _add(db, "c", tmp_path / "c.mp4", b"c")
    with patch.object(zipfile.ZipFile, "write", side_effect=OSError("disk full")):
        resp = await client.post("/api/clips/export-zip", json={"ids": ["c"]})
    assert resp.status == 500
    assert "Could not write the ZIP" in await resp.text()


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------


def _stuck(name: str) -> Any:
    """Make deleting the file called *name* fail, as a read-only share would."""
    real = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == name:
            raise PermissionError("read-only")
        real(self, missing_ok=missing_ok)

    return patch.object(Path, "unlink", unlink)


async def test_bulk_delete_reports_the_clip_it_could_not_delete(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    ids = [f"d{n}" for n in range(5)]
    for clip_id in ids:
        await _add(db, clip_id, tmp_path / f"{clip_id}.mp4", b"v")
        (tmp_path / f"{clip_id}.jpg").write_bytes(b"t")

    with _stuck("d2.mp4"):
        resp = await client.post("/api/clips/bulk-delete", json={"ids": ids})

    assert resp.status == 200
    assert await resp.json() == {
        "deleted": ["d0", "d1", "d3", "d4"],
        "missing": [],
        "failed": [{"id": "d2", "reason": "file"}],
        "drive_failed": 0,
    }
    # The one that stayed is whole: file, thumbnail and record.
    assert (tmp_path / "d2.mp4").exists()
    assert (tmp_path / "d2.jpg").exists()
    assert await db.get_clip("d2") is not None
    assert not (tmp_path / "d0.mp4").exists()
    assert not (tmp_path / "d0.jpg").exists()
    assert await db.get_clip("d0") is None


async def test_a_stuck_thumbnail_does_not_keep_the_clip(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _add(db, "t", tmp_path / "t.mp4", b"v")
    (tmp_path / "t.jpg").write_bytes(b"t")
    with _stuck("t.jpg"):
        resp = await client.delete("/api/clips/t")
    assert resp.status == 200
    assert await db.get_clip("t") is None


async def test_a_clip_with_no_path_recorded_can_be_deleted(
    client: TestClient, db: ClipDatabase
) -> None:
    await _add(db, "nopath", Path(""))
    resp = await client.delete("/api/clips/nopath")
    assert resp.status == 200
    assert await db.get_clip("nopath") is None


async def test_deleting_an_archived_clip_removes_its_played_copy(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    archive_cache.ARCHIVE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached = archive_cache.ARCHIVE_CACHE_DIR / "old.mp4"
    cached.write_bytes(b"copy")
    await _add(db, "old", tmp_path / "old.mp4")
    await db.mark_archived("old", str(tmp_path / "a.zip"))

    resp = await client.post("/api/clips/bulk-delete", json={"ids": ["old"]})

    assert (await resp.json())["deleted"] == ["old"]
    assert not cached.exists()


async def test_the_played_copy_is_removed_only_once_the_record_has_gone(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A slow Drive delete must not leave time for a player to make it again."""
    archive_cache.ARCHIVE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached = archive_cache.ARCHIVE_CACHE_DIR / "slow.mp4"
    await _add(db, "slow", tmp_path / "slow.mp4")
    await db.mark_gdrive_uploaded("slow", "file-1")

    async def delete_file(_file_id: str) -> bool:
        cached.write_bytes(b"made again during the delete")
        return True

    gdrive = MagicMock()
    gdrive.delete_file = delete_file
    tc = TestClient(
        TestServer(MediaServer(db=db, port=0, gdrive_client=gdrive)._build_app())
    )
    await tc.start_server()
    try:
        resp = await tc.delete("/api/clips/slow")
        assert resp.status == 200
    finally:
        await tc.close()

    assert not cached.exists()


async def test_starting_the_server_empties_the_archive_cache(
    db: ClipDatabase,
) -> None:
    archive_cache.ARCHIVE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    (archive_cache.ARCHIVE_CACHE_DIR / "deleted-long-ago.mp4").write_bytes(b"x")
    server = MediaServer(db=db, port=0)

    await server.start()
    try:
        assert not list(archive_cache.ARCHIVE_CACHE_DIR.iterdir())
    finally:
        await server.stop()


async def test_bulk_delete_names_missing_clips_drive_failures_and_errors(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _add(db, "drive", tmp_path / "drive.mp4", b"v")
    await db.mark_gdrive_uploaded("drive", "file-1")
    await _add(db, "boom", tmp_path / "boom.mp4", b"v")
    gdrive = MagicMock()
    gdrive.delete_file = AsyncMock(return_value=False)
    tc = TestClient(
        TestServer(MediaServer(db=db, port=0, gdrive_client=gdrive)._build_app())
    )
    await tc.start_server()
    real_delete = db.delete_clip

    async def delete_clip(clip_id: str) -> bool:
        if clip_id == "boom":
            raise RuntimeError("database went away")
        return await real_delete(clip_id)

    try:
        with patch.object(db, "delete_clip", delete_clip):
            resp = await tc.post(
                "/api/clips/bulk-delete",
                json={"ids": ["drive", "nobody", "boom", "drive"]},
            )
        assert await resp.json() == {
            "deleted": ["drive"],
            "missing": ["nobody"],
            "failed": [{"id": "boom", "reason": "error"}],
            "drive_failed": 1,
        }
    finally:
        await tc.close()


@pytest.mark.parametrize("body", [{}, {"ids": []}, {"ids": "abc"}, []])
async def test_bulk_requests_need_a_list_of_ids(client: TestClient, body: Any) -> None:
    for url in ("/api/clips/bulk-delete", "/api/clips/export-zip"):
        resp = await client.post(url, json=body)
        assert resp.status == 400, url
