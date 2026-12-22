"""Re-import pre-existing clip files into the library database.

The add-on's clip library database lives under ``/data``, which Home
Assistant wipes when the add-on is uninstalled. ``download_path`` (typically
under ``/share``) is not wiped, so a reinstall can leave behind ``.mp4``
files that are no longer tracked anywhere. On startup, scan for any such
files and add them to the database so they reappear in the web UI.

``download_path`` may also hold videos that are nothing to do with this
add-on, and a clip in the library can be archived into a ZIP, so only files
laid out the way the add-on writes clips are taken for its own.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .database import ClipDatabase
from .downloader import probe_clip_duration

_LOGGER = logging.getLogger(__name__)

_TIMESTAMP_RE = re.compile(r"(\d{8}_\d{6})")
_DATE_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ARCHIVE_DIR = "archives"

#: Every clip this scan creates has an id starting with this. Such a record
#: was rebuilt from a file name alone, so a backup restore treats it as a
#: stand-in for the real record rather than a clip with history of its own.
IMPORTED_CLIP_ID_PREFIX = "import-"


async def import_existing_clips(
    db: ClipDatabase,
    download_path: Path,
    is_own: Callable[[Path], bool] | None = None,
) -> int:
    """Add any untracked ``.mp4`` files under *download_path* to *db*.

    With *is_own* (see :meth:`StorageManager.wrote`), a file it refuses is
    left out. Returns the number of clips added.
    """
    # First, so the clips imported below are never looked at again.
    await correct_imported_times(db)

    if not download_path.exists():
        return 0

    known = await db.get_all_file_paths()
    added = 0
    refused = 0

    # rglob()/stat() are blocking syscalls; a large library means an
    # unbounded number of them, so yield periodically to keep this from
    # starving the event loop (and anything else on it, like the media
    # server) for the whole scan.
    #
    # The walk itself runs in a thread rather than inline: sorted() consumes
    # the whole generator before the loop below reaches its first yield
    # point, so on a large library every directory read happened in one
    # uninterrupted block — during startup, which is exactly when the web
    # server is meant to be answering ingress requests.
    paths = await asyncio.to_thread(lambda: sorted(download_path.rglob("*.mp4")))
    for i, file_path in enumerate(paths):
        if i % 25 == 0:
            await asyncio.sleep(0)

        if not file_path.is_file():
            continue
        if _ARCHIVE_DIR in file_path.relative_to(download_path).parts[:-1]:
            continue

        path_str = str(file_path)
        if path_str in known:
            continue
        if is_own is not None and not is_own(file_path):
            refused += 1
            continue

        record = _build_clip_record(download_path, file_path)
        # A reconciled file has no API response to draw from — only the
        # file itself — so duration always comes from probe_clip_duration
        # (see downloader.py) here, unlike the normal download path where
        # it's only a fallback.
        record["duration"] = await probe_clip_duration(file_path)
        await db.add_clip(record)
        known.add(path_str)
        added += 1

    if added:
        _LOGGER.info(
            "Imported %d pre-existing clip(s) from %s into the library",
            added,
            download_path,
        )
    if refused:
        _LOGGER.info(
            "Not importing %d .mp4 file(s) under %s that are not laid out the "
            "way this add-on writes clips",
            refused,
            download_path,
        )
    return added


async def unrecognised_imports(
    db: ClipDatabase, is_own: Callable[[Path], bool]
) -> set[str]:
    """Files of clips an earlier scan imported that are not the add-on's.

    Releases up to 6.2.5 imported every ``.mp4``. These are still listed, but
    nothing may move them or write beside them.
    """
    recorded = {
        str(clip["file_path"])
        for clip in await db.get_recorded_clip_times(IMPORTED_CLIP_ID_PREFIX)
    }
    imported = await db.get_all_file_paths() - recorded
    return await asyncio.to_thread(
        lambda: {path for path in imported if not is_own(Path(path))}
    )


#: Names dated before this day were written in UTC, by releases before 5.4.1.
_LOCAL_NAMES_SINCE = datetime(2026, 8, 12)
#: How far this machine's clock may lag Blink's when comparing a file's mtime.
_CLOCK_SLACK = timedelta(minutes=5)

#: Exists once the times of already imported clips have been checked.
TIME_FIX_FILE = Path("/data/imported_clip_times_checked")


async def correct_imported_times(db: ClipDatabase) -> int:
    """Once per install, fix the times of clips an earlier scan imported.

    Releases up to 6.2.5 read every file name as UTC, though the name carries
    local time. Only rows the scan made, still holding exactly that reading,
    are changed. It runs once so a later change of time zone cannot move a
    clip that was already right. Returns how many clips were corrected.
    """
    if TIME_FIX_FILE.exists():
        return 0
    corrected = 0
    for clip in await db.get_clips_by_id_prefix(IMPORTED_CLIP_ID_PREFIX):
        file_path = Path(str(clip["file_path"]))
        name_time = _name_time(file_path.stem)
        if (
            name_time is None
            or clip["timestamp"] != name_time.replace(tzinfo=UTC).isoformat()
        ):
            continue
        timestamp = _local_instant(name_time, file_path).isoformat()
        if timestamp != clip["timestamp"]:
            await db.set_clip_timestamp(str(clip["id"]), timestamp)
            corrected += 1
    try:
        TIME_FIX_FILE.touch()
    except OSError as exc:
        _LOGGER.warning("Could not record that clip times were checked: %s", exc)
    if corrected:
        _LOGGER.info(
            "Corrected the time of %d clip(s) imported from file names", corrected
        )
    return corrected


def clip_media_present(clip: Mapping[str, Any]) -> bool:
    """Whether the video behind a library row is on this install.

    A clip compressed into a monthly ZIP lives in its ``archive_path``; any
    other clip is the file at ``file_path``. An empty location is not "the
    current directory", which ``Path("")`` would otherwise read as.
    """
    location = clip["archive_path"] if clip.get("archived") else clip["file_path"]
    return bool(location) and Path(str(location)).exists()


async def reconcile_restored_media(db: ClipDatabase) -> int:
    """Treat restored clips as ordinary again once their video is back.

    A backup restore keeps a clip whose video is not on this install, flagged
    ``media_missing`` so the archiver leaves it alone. If the videos are
    copied back afterwards, this clears the flag, and the clip is archived
    and pruned like any other from then on. Returns how many were cleared.
    """
    flagged = await db.get_media_missing_clips()
    found = await asyncio.to_thread(
        lambda: [str(clip["id"]) for clip in flagged if clip_media_present(clip)]
    )
    return await db.clear_media_missing(found)


def _build_clip_record(download_path: Path, file_path: Path) -> dict:
    """Best-effort reconstruction of clip metadata from a file's path."""
    rel_dirs = file_path.relative_to(download_path).parts[:-1]
    camera_dirs = [p for p in rel_dirs if not _DATE_DIR_RE.match(p)]
    if camera_dirs:
        camera = camera_dirs[0].replace("_", " ").strip() or "unknown"
    else:
        camera = _camera_from_filename(file_path.stem)

    timestamp = _timestamp_from_filename(file_path.stem, file_path)
    if timestamp is None:
        timestamp = datetime.fromtimestamp(file_path.stat().st_mtime, tz=UTC)

    try:
        size = file_path.stat().st_size
    except OSError:
        size = 0

    clip_id = (
        IMPORTED_CLIP_ID_PREFIX
        + hashlib.sha1(str(file_path).encode(), usedforsecurity=False).hexdigest()[:16]
    )

    return {
        "id": clip_id,
        "camera": camera,
        "path": str(file_path),
        "timestamp": timestamp.isoformat(),
        "size_bytes": size,
        "duration": 0,
        "source": "",
        "network_id": 0,
    }


def _timestamp_from_filename(
    stem: str, file_path: Path | None = None
) -> datetime | None:
    """The UTC instant a clip's file name stands for, if it carries one."""
    name_time = _name_time(stem)
    return None if name_time is None else _local_instant(name_time, file_path)


def _name_time(stem: str) -> datetime | None:
    """The wall-clock time written in a file name, with no time zone."""
    match = _TIMESTAMP_RE.search(stem)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y%m%d_%H%M%S")
    except ValueError:
        return None


def _local_instant(name_time: datetime, file_path: Path | None) -> datetime:
    """*name_time* from a file name as a UTC instant.

    The downloader names clips in local time (releases before 5.4.1 used
    UTC). In the hour the clocks repeat, a name stands for two instants: a
    file written before the second one can only be the first.
    """
    if name_time < _LOCAL_NAMES_SINCE:
        return name_time.replace(tzinfo=UTC)
    earlier = name_time.astimezone(UTC)
    later = name_time.replace(fold=1).astimezone(UTC)
    if later > earlier and file_path is not None:
        try:
            written = datetime.fromtimestamp(file_path.stat().st_mtime, tz=UTC)
        except OSError:
            return earlier
        if written >= later - _CLOCK_SLACK:
            return later
    return earlier


def _camera_from_filename(stem: str) -> str:
    """Strip a trailing ``_YYYYMMDD_HHMMSS`` timestamp to recover the camera name."""
    name = _TIMESTAMP_RE.sub("", stem).strip("_- ").replace("_", " ").strip()
    return name or "unknown"
