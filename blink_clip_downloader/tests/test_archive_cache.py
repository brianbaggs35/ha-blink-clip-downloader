"""The copies of archived clips made so a player can seek in them (BCD-172)."""

from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import patch

import pytest

from blink_downloader import archive_cache


def _copy(name: str) -> Path:
    archive_cache.ARCHIVE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = archive_cache.ARCHIVE_CACHE_DIR / name
    path.write_bytes(b"footage")
    return path


def test_a_copy_is_named_after_the_clip_and_its_video() -> None:
    assert archive_cache.copy_path("c1", ".mov").name == "c1.mov"
    assert archive_cache.copy_path("c1", "").name == "c1.mp4"


def test_removing_a_clips_copy_leaves_the_others() -> None:
    mine, other = _copy("c1.mp4"), _copy("c2.mp4")

    archive_cache.remove_copy({"id": "c1", "file_path": "/share/clips/c1.mp4"})

    assert not mine.exists()
    assert other.exists()


def test_removing_a_copy_that_was_never_made_is_fine() -> None:
    archive_cache.remove_copy({"id": "c1", "file_path": None})


def test_clearing_removes_every_copy() -> None:
    _copy("c1.mp4")
    _copy("c2.mp4")

    archive_cache.clear()

    assert not list(archive_cache.ARCHIVE_CACHE_DIR.iterdir())


def test_clearing_before_any_copy_was_made_is_fine() -> None:
    archive_cache.clear()
    assert not archive_cache.ARCHIVE_CACHE_DIR.exists()


def test_a_copy_that_cannot_be_deleted_is_logged_not_raised(
    caplog: pytest.LogCaptureFixture,
) -> None:
    _copy("c1.mp4")
    with (
        caplog.at_level(logging.WARNING),
        patch.object(Path, "unlink", side_effect=OSError("read-only")),
    ):
        archive_cache.clear()

    assert "Could not delete" in caplog.text
