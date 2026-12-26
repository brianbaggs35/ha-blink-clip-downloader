"""Tests for blink_downloader.folder_index."""

from __future__ import annotations

import os
import time
from pathlib import Path
from unittest.mock import patch

from blink_downloader import folder_index
from blink_downloader.folder_index import FolderIndex


def _write(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def _age(index: FolderIndex, seconds: float) -> None:
    index._walked_at = time.monotonic() - seconds


def test_the_folder_is_walked_once_and_then_after_an_hour(tmp_path):
    _write(tmp_path / "Front" / "a.mp4", 10)
    index = FolderIndex(tmp_path)

    with patch.object(folder_index, "_walk", wraps=folder_index._walk) as walk:
        assert index.total() == 10
        _write(tmp_path / "b.mp4", 5)
        assert index.total() == 10
        _age(index, 3601)
        assert index.total() == 15

    assert walk.call_count == 2


def test_noted_files_are_added_replaced_and_removed(tmp_path):
    index = FolderIndex(tmp_path)
    assert index.total() == 0

    clip = _write(tmp_path / "a.mp4", 10)
    index.note(clip)
    index.note(clip)  # twice counts once
    assert index.total() == 10

    _write(clip, 25)
    index.note(clip)
    assert index.total() == 25

    clip.unlink()
    index.note(clip)
    index.note(clip)
    assert index.total() == 0


def test_only_files_below_the_folder_are_counted(tmp_path):
    base = tmp_path / "clips"
    base.mkdir()
    index = FolderIndex(base)
    index.total()

    index.note(_write(tmp_path / "outside.mp4", 10))
    index.note(base)  # a folder is not a file
    assert index.total() == 0


def test_bytes_in_a_folder_below(tmp_path):
    _write(tmp_path / "archives" / "a.zip", 30)
    _write(tmp_path / "archives_not" / "b.zip", 7)
    index = FolderIndex(tmp_path)

    assert index.bytes_in(tmp_path / "archives") == 30
    assert index.total() == 37
    assert index.sizes() == {
        str(tmp_path / "archives" / "a.zip"): 30,
        str(tmp_path / "archives_not" / "b.zip"): 7,
    }


def test_a_linked_file_counts_and_a_linked_folder_is_not_entered(tmp_path):
    base = tmp_path / "clips"
    base.mkdir()
    elsewhere = _write(tmp_path / "other" / "big.mp4", 50)
    (base / "file.mp4").symlink_to(elsewhere)
    (base / "folder").symlink_to(elsewhere.parent, target_is_directory=True)
    index = FolderIndex(base)

    assert index.total() == 50
    assert index.linked_folders() == (f"{base / 'folder'}/",)


def test_forgetting_walks_again(tmp_path):
    index = FolderIndex(tmp_path)
    assert index.total() == 0
    _write(tmp_path / "a.mp4", 10)

    index.forget()

    assert index.total() == 10


def test_a_file_written_during_a_walk_is_not_lost(tmp_path):
    index = FolderIndex(tmp_path)
    real_walk = folder_index._walk

    def walk_then_write(base: Path):
        found = real_walk(base)
        index.note(_write(tmp_path / "late.mp4", 10))
        return found

    with patch.object(folder_index, "_walk", side_effect=walk_then_write):
        assert index.total() == 10


def test_a_walk_that_was_forgotten_while_running_is_repeated(tmp_path):
    index = FolderIndex(tmp_path)
    real_walk = folder_index._walk
    calls: list[int] = []

    def walk(base: Path):
        calls.append(1)
        if len(calls) == 1:
            index.forget()
        return real_walk(base)

    with patch.object(folder_index, "_walk", side_effect=walk):
        index.total()
        index.total()
        index.total()

    assert len(calls) == 2


def test_a_folder_that_cannot_be_listed_is_tried_again(tmp_path):
    base = tmp_path / "share"
    index = FolderIndex(base)
    assert index.total() == 0  # not mounted yet

    _write(base / "a.mp4", 10)

    assert index.total() == 10


def test_a_folder_below_that_cannot_be_listed_does_not_force_a_walk(tmp_path):
    _write(tmp_path / "locked" / "a.mp4", 10)
    index = FolderIndex(tmp_path)
    real_scandir = os.scandir

    def scandir(path):
        if str(path).endswith("locked"):
            raise PermissionError(13, "denied", str(path))
        return real_scandir(path)

    with patch.object(os, "scandir", side_effect=scandir):
        assert index.total() == 0
    assert index._walked_at is not None
