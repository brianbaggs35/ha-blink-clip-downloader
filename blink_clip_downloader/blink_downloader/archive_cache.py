"""Clips taken out of a monthly ZIP so a player can seek in them (BCD-61).

Each file here is a copy of footage, so whatever deletes a clip's record has
to delete its copy too (BCD-172).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .log_text import loggable

_LOGGER = logging.getLogger(__name__)

# The whole folder is recreated by opening a clip again.
ARCHIVE_CACHE_DIR = Path("/data/archive_cache")


def copy_path(clip_id: object, suffix: str) -> Path:
    """Where the copy of an archived clip is kept."""
    return ARCHIVE_CACHE_DIR / f"{clip_id}{suffix or '.mp4'}"


def remove_copy(clip: Mapping[str, Any]) -> None:
    """Delete the copy made to play *clip*, if there is one."""
    suffix = Path(str(clip.get("file_path") or "")).suffix
    _unlink(copy_path(clip["id"], suffix))


def clear() -> None:
    """Delete every copy, including any left by a clip deleted earlier."""
    if not ARCHIVE_CACHE_DIR.is_dir():
        return
    for path in ARCHIVE_CACHE_DIR.iterdir():
        _unlink(path)


def _unlink(path: Path) -> None:
    """Delete *path*; a failure is logged, never raised."""
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        _LOGGER.warning("Could not delete %s: %s", loggable(path), loggable(exc))
