"""Settings and other whole-file writes must never leave a file half written."""

from __future__ import annotations

import ast
import errno
import os
import stat
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from blink_downloader import downloader as downloader_module
from blink_downloader.atomic_write import write_atomic
from blink_downloader.config import AppConfig

PACKAGE = Path(downloader_module.__file__).parent

#: Writers that do not go through ``write_atomic``, by file and function, with
#: why that is safe. A new one needs a reason here, or the helper.
ALLOWED: dict[tuple[str, str], str] = {
    ("atomic_write.py", "write_atomic"): "the helper itself",
    ("archiver.py", "extract_archive_member"): "unzips to a temporary file, renamed",
    ("backup/archive.py", "__init__"): "a new backup's records, in a temporary folder",
    ("backup/archive.py", "write_archive"): "builds a new backup in a temporary folder",
    ("backup/export.py", "_write_into"): "stages a backup in a temporary folder",
    ("clip_export.py", "write_export_zip"): "a new ZIP in a temporary file",
    ("evidence_export.py", "_copy_and_hash"): "a scratch copy in a temporary folder",
    ("evidence_export.py", "write_evidence_zip"): "a new ZIP in a temporary file",
    ("downloader.py", "_stream_attempt"): "streams a clip to a temporary file",
    # Secrets have writers of their own, so that CodeQL's clear-text-storage
    # query does not follow every secret into the one shared helper.
    ("gdrive_client.py", "_write_private"): "a 0600 temporary file, renamed",
    ("media_server/access_control.py", "_save"): "a 0600 temporary file, renamed",
    ("live_view.py", "_append"): "a playlist in a throwaway temporary folder",
    ("vision/opencv_faces.py", "_download"): "streams a model to a .part file",
    ("zip_journal.py", "_write_new"): "writes a .part file, then renames it",
    ("zip_journal.py", "_save_index"): "the journal that makes appends safe",
}


def _is_write(call: ast.Call) -> bool:
    """Whether *call* replaces a file's contents: ``write_text``,
    ``write_bytes``, or any kind of ``open`` in a ``w`` or ``x`` mode."""
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    if name in ("write_text", "write_bytes"):
        return True
    if name not in ("open", "fdopen", "ZipFile"):
        return False
    modes = [*call.args, *(k.value for k in call.keywords if k.arg == "mode")]
    return any(
        isinstance(mode, ast.Constant)
        and isinstance(mode.value, str)
        and set(mode.value) <= set("rwxab+t")
        and set(mode.value) & set("wx")
        for mode in modes
    )


def _writes(tree: ast.AST, function: str = "") -> Iterator[tuple[str, int]]:
    for node in ast.iter_child_nodes(tree):
        inner = function
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inner = node.name
        if isinstance(node, ast.Call) and _is_write(node):
            yield inner, node.lineno
        yield from _writes(node, inner)


def test_every_whole_file_write_in_the_package_is_atomic() -> None:
    found: dict[tuple[str, str], list[int]] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        for function, line in _writes(ast.parse(path.read_text())):
            key = (path.relative_to(PACKAGE).as_posix(), function)
            found.setdefault(key, []).append(line)

    unexplained = {key: lines for key, lines in found.items() if key not in ALLOWED}
    assert not unexplained, (
        f"use atomic_write.write_atomic for these writes: {unexplained}"
    )


@pytest.mark.parametrize(
    "source",
    [
        "path.write_text(text)",
        "path.write_bytes(data)",
        "open(path, 'w')",
        "path.open('wb')",
        "os.fdopen(fd, mode='x')",
    ],
)
def test_the_walk_notices_a_direct_write(source: str) -> None:
    assert list(_writes(ast.parse(f"def save():\n    {source}"))) == [("save", 2)]


def _leftovers(folder: Path) -> list[Path]:
    return list(folder.glob(".*.tmp"))


def test_writes_text_as_utf8_and_bytes_as_given(tmp_path: Path) -> None:
    write_atomic(tmp_path / "a.json", "Café")
    write_atomic(tmp_path / "b.jpg", b"\xff\xd8")

    assert (tmp_path / "a.json").read_bytes() == "Café".encode()
    assert (tmp_path / "b.jpg").read_bytes() == b"\xff\xd8"
    assert _leftovers(tmp_path) == []


@pytest.mark.parametrize("step", ["fsync", "replace", "fchmod"])
def test_a_failure_part_way_keeps_the_old_file(tmp_path: Path, step: str) -> None:
    target = tmp_path / "settings.json"
    target.write_text("old")
    error = OSError(errno.ENOSPC, "No space left on device")

    with (
        patch(f"os.{step}", side_effect=error),
        pytest.raises(OSError, match="No space left"),
    ):
        write_atomic(target, "new")

    assert target.read_text() == "old"
    assert _leftovers(tmp_path) == []


def test_an_interrupted_write_keeps_the_old_file(tmp_path: Path) -> None:
    target = tmp_path / "settings.json"
    target.write_text("old")

    with (
        patch("os.fsync", side_effect=KeyboardInterrupt),
        pytest.raises(KeyboardInterrupt),
    ):
        write_atomic(target, "new")

    assert target.read_text() == "old"
    assert _leftovers(tmp_path) == []


def test_a_missing_folder_is_an_os_error(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        write_atomic(tmp_path / "missing" / "settings.json", "new")


def test_an_existing_file_keeps_its_permissions(tmp_path: Path) -> None:
    target = tmp_path / "settings.json"
    target.write_text("old")
    target.chmod(0o640)

    write_atomic(target, "new")

    assert stat.S_IMODE(target.stat().st_mode) == 0o640


def test_a_new_file_gets_the_usual_permissions(tmp_path: Path) -> None:
    mask = os.umask(0o022)
    try:
        write_atomic(tmp_path / "settings.json", "new")
    finally:
        os.umask(mask)

    assert stat.S_IMODE((tmp_path / "settings.json").stat().st_mode) == 0o644


def test_a_mode_is_set_whatever_the_file_had(tmp_path: Path) -> None:
    target = tmp_path / "secret.json"
    target.write_text("old")
    target.chmod(0o666)

    write_atomic(target, "new", mode=0o600)

    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_a_very_long_name_can_still_be_saved(tmp_path: Path) -> None:
    target = tmp_path / f"{'a' * 250}.jpg"

    write_atomic(target, b"picture")

    assert target.read_bytes() == b"picture"


def test_the_saved_blink_sign_in_is_readable_by_the_add_on_only(
    base_config: AppConfig,
) -> None:
    downloader = downloader_module.BlinkDownloader(
        base_config, MagicMock(), MagicMock()
    )
    downloader._blink = MagicMock()
    downloader._blink.auth.login_attributes = {"token": "secret"}

    downloader._persist_auth()

    saved = downloader_module.AUTH_FILE
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert "secret" in saved.read_text()
