"""Tests for zip_journal: adding to a ZIP without ever damaging it."""

from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from blink_downloader import zip_journal
from blink_downloader.archiver import ClipArchiver
from blink_downloader.database import ClipDatabase
from blink_downloader.zip_journal import (
    append_member,
    is_readable,
    journal_path,
    roll_back_unfinished,
)

# Run in a child process, which dies by SIGKILL at the named point of
# append_member: nothing gets to clean up, as in a power cut.
_KILLED_APPEND = """
import os, shutil, signal, sys, zipfile
from pathlib import Path
from blink_downloader import zip_journal

point, zip_path, src = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])

def die(*_args, **_kwargs):
    os.kill(os.getpid(), signal.SIGKILL)

def copy_some_then_die(source, dest, length=0):
    dest.write(source.read(1 << 20))
    dest._fileobj.flush()
    die()

def write_some_journal_then_die(fd):
    os.ftruncate(fd, 30)
    die()

if point == "mid_file":
    shutil.copyfileobj = copy_some_then_die
elif point == "index_not_written":
    zipfile.ZipFile._write_end_record = die
elif point == "before_commit":
    zip_journal._discard = die
elif point == "mid_journal":
    os.fsync = write_some_journal_then_die
elif point == "before_rename":
    Path.replace = die
zip_journal.append_member(zip_path, src, "Cam/big.mp4")
"""


def killed_append(point: str, zip_path: Path, src: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _KILLED_APPEND, point, str(zip_path), str(src)],
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True,
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result.stderr.decode()


def make_zip(path: Path, count: int = 3) -> dict[str, bytes]:
    members = {f"Cam/c{i}.mp4": os.urandom(2000) for i in range(count)}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return members


def contents(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as zf:
        assert zf.testzip() is None
        return {name: zf.read(name) for name in zf.namelist()}


@pytest.fixture
def big(tmp_path: Path) -> Path:
    src = tmp_path / "big.mp4"
    src.write_bytes(os.urandom(3 << 20))
    return src


def test_append_creates_then_extends_and_leaves_only_the_zip(
    tmp_path: Path, big: Path
) -> None:
    zip_path = tmp_path / "archives" / "a.zip"
    zip_path.parent.mkdir()

    append_member(zip_path, big, "Cam/one.mp4")
    append_member(zip_path, big, "Cam/two.mp4")

    data = big.read_bytes()
    assert contents(zip_path) == {"Cam/one.mp4": data, "Cam/two.mp4": data}
    assert [p.name for p in zip_path.parent.iterdir()] == ["a.zip"]


@pytest.mark.parametrize(
    "point", ["mid_file", "index_not_written", "before_commit", "mid_journal"]
)
def test_a_kill_at_any_point_of_an_append_loses_nothing(
    tmp_path: Path, big: Path, point: str
) -> None:
    zip_path = tmp_path / "a.zip"
    members = make_zip(zip_path)

    killed_append(point, zip_path, big)
    if point in ("mid_file", "index_not_written"):
        # The control: this is the damage the journal is there to undo.
        assert not is_readable(zip_path)
    roll_back_unfinished(zip_path)

    assert contents(zip_path) == members
    assert not journal_path(zip_path).exists()
    append_member(zip_path, big, "Cam/big.mp4")
    assert contents(zip_path) == {**members, "Cam/big.mp4": big.read_bytes()}


def test_the_next_append_rolls_back_by_itself(tmp_path: Path, big: Path) -> None:
    zip_path = tmp_path / "a.zip"
    members = make_zip(zip_path)
    killed_append("mid_file", zip_path, big)

    append_member(zip_path, big, "Cam/again.mp4")

    assert contents(zip_path) == {**members, "Cam/again.mp4": big.read_bytes()}


def test_a_kill_while_making_a_new_zip_leaves_no_zip(tmp_path: Path, big: Path) -> None:
    zip_path = tmp_path / "a.zip"

    killed_append("before_rename", zip_path, big)

    assert not zip_path.exists()
    append_member(zip_path, big, "Cam/big.mp4")
    assert list(contents(zip_path)) == ["Cam/big.mp4"]


def test_a_failed_write_puts_the_zip_back(tmp_path: Path, big: Path) -> None:
    """A full disk, say. zipfile would otherwise list the half-written file."""
    zip_path = tmp_path / "a.zip"
    members = make_zip(zip_path)
    before = zip_path.read_bytes()

    with (
        patch("shutil.copyfileobj", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full"),
    ):
        append_member(zip_path, big, "Cam/big.mp4")

    assert zip_path.read_bytes() == before
    assert contents(zip_path) == members
    assert not journal_path(zip_path).exists()


def test_a_failed_first_write_leaves_nothing(tmp_path: Path, big: Path) -> None:
    zip_path = tmp_path / "a.zip"

    with (
        patch("shutil.copyfileobj", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full"),
    ):
        append_member(zip_path, big, "Cam/big.mp4")

    assert [p.name for p in tmp_path.iterdir()] == ["big.mp4"]


def test_a_damaged_zip_is_never_written_into(tmp_path: Path, big: Path) -> None:
    zip_path = tmp_path / "a.zip"
    zip_path.write_bytes(b"not a zip")

    with pytest.raises(zipfile.BadZipFile):
        append_member(zip_path, big, "Cam/big.mp4")

    assert zip_path.read_bytes() == b"not a zip"
    assert not journal_path(zip_path).exists()


@pytest.mark.parametrize("keep", [0, 4, 100])
def test_an_incomplete_journal_leaves_the_zip_alone(tmp_path: Path, keep: int) -> None:
    zip_path = tmp_path / "a.zip"
    make_zip(zip_path)
    zip_journal._save_index(zip_path)
    journal = journal_path(zip_path)
    journal.write_bytes(journal.read_bytes()[:keep])
    before = zip_path.read_bytes()

    roll_back_unfinished(zip_path)

    assert zip_path.read_bytes() == before
    assert not journal.exists()


@pytest.mark.parametrize("replacement", [b"short", os.urandom(20_000)])
def test_a_journal_for_a_file_since_replaced_is_dropped(
    tmp_path: Path, replacement: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    zip_path = tmp_path / "a.zip"
    make_zip(zip_path)
    zip_journal._save_index(zip_path)
    zip_path.write_bytes(replacement)

    roll_back_unfinished(zip_path)

    assert zip_path.read_bytes() == replacement
    assert not journal_path(zip_path).exists()
    assert "was replaced" in caplog.text


def test_a_journal_whose_zip_is_gone_is_dropped(tmp_path: Path) -> None:
    zip_path = tmp_path / "a.zip"
    make_zip(zip_path)
    zip_journal._save_index(zip_path)
    zip_path.unlink()

    roll_back_unfinished(zip_path)

    assert list(tmp_path.iterdir()) == []


def test_is_readable(tmp_path: Path) -> None:
    zip_path = tmp_path / "a.zip"
    assert not is_readable(zip_path)
    make_zip(zip_path)
    assert is_readable(zip_path)


def test_directory_sync_is_optional(tmp_path: Path) -> None:
    """Some network filesystems refuse to sync a directory."""
    with patch("os.open", side_effect=OSError("not supported")):
        zip_journal._sync_directory(tmp_path)


def test_a_journal_of_another_format_is_ignored(tmp_path: Path) -> None:
    """Whole and correctly signed, but not one this code writes."""
    journal = tmp_path / "a.zip.journal"
    body = b"x" * 80
    journal.write_bytes(body + hashlib.sha256(body).digest())

    assert zip_journal._read_journal(journal) is None


async def test_a_kill_during_an_archive_run_loses_no_clip_or_record(
    db: ClipDatabase, tmp_path: Path, big: Path
) -> None:
    """The whole scenario: three archived clips, a kill while a fourth is
    being added, then a start-up's cleanup and the next archive run."""
    archiver = ClipArchiver(db, tmp_path / "archives", 30, enabled=True)
    for i in range(4):
        src = tmp_path / f"c{i}.mp4"
        src.write_bytes(big.read_bytes() if i == 3 else os.urandom(2000))
        await db.add_clip(
            {
                "id": f"c{i}",
                "camera": "Cam",
                "path": str(src),
                "timestamp": f"2024-06-0{i + 1}T00:00:00+00:00",
            }
        )
        if i == 2:
            assert len(await archiver.run()) == 3
    zip_path = tmp_path / "archives" / "blink_archive_2024-06.zip"

    killed_append("mid_file", zip_path, tmp_path / "c3.mp4")
    assert await archiver.prune_orphaned_archives() == 0
    assert [c["id"] for c in await archiver.run()] == ["c3"]

    assert sorted(contents(zip_path)) == [f"Cam/c{i}.mp4" for i in range(4)]
    assert contents(zip_path)["Cam/c3.mp4"] == big.read_bytes()
    assert len(await db.get_archived_clip_records()) == 4
