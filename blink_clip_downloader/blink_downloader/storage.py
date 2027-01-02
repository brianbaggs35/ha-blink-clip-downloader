"""Local file-system storage management."""

from __future__ import annotations

import itertools
import logging
import os
import re
import shutil
import string
from collections.abc import Iterable, Mapping
from collections.abc import Set as AbstractSet
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .folder_index import RECOUNT_SECONDS, FolderIndex
from .log_text import loggable
from .tracker import as_utc

_LOGGER = logging.getLogger(__name__)

#: Used when the configured filename_format cannot be rendered. Mirrors
#: config.py's own default for the same option.
_DEFAULT_FILENAME_FORMAT = "{camera}_{timestamp}"

_CLIP_SUFFIX = ".mp4"
_THUMB_SUFFIX = ".jpg"

_DELETE_FAILED = "Could not delete %s: %s"

#: Before the storage limit pauses downloading or deletes a clip, the folder
#: must have been walked this recently, so that room made by hand counts.
_CONFIRM_SECONDS = 300.0

_DATE_DIR_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

#: The clip ID added to the end of a file name another clip already has (cloud
#: and local-storage ids; see clip_paths.py).
CLIP_ID_SUFFIX_RE = re.compile(r"_id(?:local_)?\d+$")

#: What each filename_format token renders as (see StorageManager.resolve_path).
_TOKEN_PATTERNS = {
    "camera": r"[\w.-]+?",
    "timestamp": r"\d{8}_\d{6}",
    "date": r"\d{4}-\d{2}-\d{2}",
    "time": r"\d{6}",
    "id": r"[\w.-]+?",
}


class StorageManager:
    """Manages the download directory: path resolution, quotas, and retention."""

    def __init__(
        self,
        base_path: Path,
        max_storage_gb: float,
        retention_days: int,
        organize_by_camera: bool,
        organize_by_date: bool,
        filename_format: str,
    ) -> None:
        self._base = base_path
        # What is in the folder, walked at most hourly (see folder_index.py).
        self._index = FolderIndex(base_path)
        # 0 means unlimited
        self._max_bytes = int(max_storage_gb * 1024**3) if max_storage_gb > 0 else 0
        self._retention_days = retention_days
        self._organize_by_camera = organize_by_camera
        self._organize_by_date = organize_by_date
        self._filename_format = filename_format
        # Set once the configured format has been seen to fail, so the
        # warning below is logged per add-on run rather than per clip.
        self._format_warned = False
        # How a file name this add-on wrote can be told from anyone else's.
        # The default is included too: resolve_path falls back to it.
        self._name_patterns = [
            pattern
            for fmt in dict.fromkeys((filename_format, _DEFAULT_FILENAME_FORMAT))
            if (pattern := _name_pattern(fmt)) is not None
        ]

    # ------------------------------------------------------------------
    # Directory management
    # ------------------------------------------------------------------

    def ensure_directory(self) -> None:
        """Create the base download directory if it doesn't exist."""
        self._base.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Path resolution
    # ------------------------------------------------------------------

    def resolve_path(
        self,
        camera_name: str,
        timestamp: datetime,
        clip_id: str,
        extension: str = ".mp4",
    ) -> Path:
        """Return the destination :class:`Path` for a given clip."""
        safe_cam = _safe_name(camera_name)
        safe_id = _safe_name(clip_id)
        date_str = timestamp.strftime("%Y-%m-%d")
        time_str = timestamp.strftime("%H%M%S")
        ts_str = timestamp.strftime("%Y%m%d_%H%M%S")

        tokens = {
            "camera": safe_cam,
            "timestamp": ts_str,
            "date": date_str,
            "time": time_str,
            "id": safe_id,
        }
        try:
            rendered = self._filename_format.format(**tokens)
        except (KeyError, IndexError, ValueError, AttributeError) as exc:
            # filename_format is free text in the add-on options, so a typo
            # ("{cam}" for "{camera}") raises here for *every* clip — which
            # previously failed each download with nothing but a log line,
            # permanently, until someone noticed. Falling back to the
            # default keeps clips arriving while making the mistake obvious.
            if not self._format_warned:
                self._format_warned = True
                _LOGGER.warning(
                    "filename_format %r is not usable (%s: %s) — falling back "
                    "to %r. Valid tokens: {camera}, {timestamp}, {date}, "
                    "{time}, {id}.",
                    self._filename_format,
                    type(exc).__name__,
                    exc,
                    _DEFAULT_FILENAME_FORMAT,
                )
            rendered = _DEFAULT_FILENAME_FORMAT.format(**tokens)

        # Sanitized as a whole, not just per token: filename_format is a
        # *filename* template, and a separator or ".." in it would otherwise
        # place clips outside the configured download directory, where
        # retention, the quota check and the library scan would all miss
        # them. _safe_name collapses both to an underscore.
        filename = _safe_name(rendered) + extension

        parts: list[Path | str] = [self._base]
        if self._organize_by_camera:
            parts.append(safe_cam)
        if self._organize_by_date:
            parts.append(date_str)
        parts.append(filename)

        return Path(*parts)

    def wrote(self, path: Path, cameras: Iterable[str]) -> bool:
        """Whether *path* is laid out the way this add-on writes clips.

        For a file with no download record; *cameras* are as in
        :meth:`apply_retention_policy_paths`.
        """
        if not path.is_relative_to(self._base):
            return False
        return self._match_layout(path, {_safe_name(c) for c in cameras})[0]

    # ------------------------------------------------------------------
    # Quota
    # ------------------------------------------------------------------

    @property
    def quota_bytes(self) -> int:
        """The configured limit in bytes, 0 when there is none."""
        return self._max_bytes

    def used_bytes(self, max_age: float = RECOUNT_SECONDS) -> int:
        """Return total bytes consumed under the base directory.

        This is a running total (see :class:`~.folder_index.FolderIndex`); the
        folder itself is walked only when the last walk is over *max_age*
        seconds old.
        """
        return self._index.total(max_age)

    def bytes_in(self, folder: Path) -> int:
        """Return total bytes consumed under *folder*, inside the base one."""
        return self._index.bytes_in(folder)

    def note_changed(self, *paths: Path) -> None:
        """Say that files were written or deleted, to keep the total right."""
        self._index.note(*paths)

    def forget_total(self) -> None:
        """Walk the folder again before the next use of the total."""
        self._index.forget()

    def is_over_quota(self) -> bool:
        """Return True if the quota is set and has been exceeded."""
        if self._max_bytes == 0 or self.used_bytes() < self._max_bytes:
            return False
        return self.used_bytes(_CONFIRM_SECONDS) >= self._max_bytes

    def is_below_quota_share(self, share: float) -> bool:
        """Return True if less than *share* of the quota is in use, or there is none."""
        if self._max_bytes == 0:
            return True
        return self.used_bytes() < self._max_bytes * share

    # ------------------------------------------------------------------
    # Retention
    # ------------------------------------------------------------------

    def apply_retention_policy_paths(
        self,
        recorded: Mapping[str, str] | None = None,
        cameras: Iterable[str] = (),
        keep: AbstractSet[str] = frozenset(),
        archived: AbstractSet[str] = frozenset(),
    ) -> list[Path]:
        """Delete this add-on's clips (and thumbnails) older than *retention_days*.

        ``download_path`` may be a folder other things are kept in, so a file
        is only ever deleted if this add-on wrote it: its clip is in
        *recorded* (``file_path`` to recording time, the clips the add-on
        downloaded), or its path is one :meth:`resolve_path` would have
        produced, which covers clips with no record (no library database, or
        left over from an earlier install). *cameras* are the camera names
        known to this account, needed to recognise such a clip when it has no
        camera folder. A thumbnail goes with its clip. Age is the clip's
        recording time, or the file's mtime if that cannot be read. The
        clips in *keep* (``file_path``, see clip_protection.py) and their
        thumbnails stay whatever their age. So does the thumbnail of a clip in
        *archived*: its record, and the video in the ZIP, are still there.

        Returns the deleted clip (``.mp4``) paths so the caller can remove
        the matching rows from the ClipDatabase — this class has no DB
        reference of its own, so callers that run with ``enable_library_db``
        must reconcile the two themselves or the DB accumulates orphaned
        rows for files that no longer exist on disk.
        """
        if self._retention_days == 0 or not self._base.exists():
            return []

        cutoff = datetime.now(UTC) - timedelta(days=self._retention_days)
        recorded = recorded or {}
        known = {_safe_name(camera) for camera in cameras}
        files = [Path(path) for path in self._index.sizes()]
        # Clips first, then thumbnails.
        deleted = [
            f
            for suffix in (_CLIP_SUFFIX, _THUMB_SUFFIX)
            for f in files
            if f.suffix == suffix
            and not (suffix == _THUMB_SUFFIX and _clip_of(f) in archived)
            and self._delete_if_expired(f, cutoff, recorded, known, keep)
        ]

        # Folders these deletes emptied, and those of expired clips that are
        # already gone (the archiver removes a clip and leaves its folder).
        # Never any other empty folder: it may not be the add-on's.
        gone = [
            path
            for path, when in recorded.items()
            if (taken := _parse_time(when)) is not None and taken < cutoff
        ]
        self._remove_emptied_dirs([*deleted, *map(Path, gone)])

        if deleted:
            _LOGGER.info("Retention policy removed %d file(s)", len(deleted))
        return [f for f in deleted if f.suffix == _CLIP_SUFFIX]

    def _delete_if_expired(
        self,
        f: Path,
        cutoff: datetime,
        recorded: Mapping[str, str],
        known: set[str],
        keep: AbstractSet[str],
    ) -> bool:
        """Delete *f* if it is the add-on's, predates *cutoff* and is not in *keep*.

        Returns whether it was deleted.
        """
        clip_path = f.with_suffix(_CLIP_SUFFIX)
        if str(clip_path) in keep:
            return False
        when = recorded.get(str(clip_path))
        if when is None:
            ours, taken = self._match_layout(clip_path, known)
            if not ours:
                return False
        else:
            taken = _parse_time(when)
        try:
            if taken is None:
                taken = datetime.fromtimestamp(f.stat().st_mtime, tz=UTC)
            if taken < cutoff:
                f.unlink()
                self.note_changed(f)
                return True
        except FileNotFoundError:
            # Removed since the folder was last walked.
            self.note_changed(f)
        except OSError as exc:
            _LOGGER.warning(_DELETE_FAILED, f, exc)
        return False

    # ------------------------------------------------------------------
    # Making room at the storage limit
    # ------------------------------------------------------------------

    def delete_oldest_until_under_quota(
        self, candidates: Mapping[str, str]
    ) -> list[Path]:
        """Delete clips, oldest first, until usage is under the limit.

        *candidates* (``file_path`` to recording time) are the clips that may
        be deleted; a thumbnail goes with its clip. Nothing is deleted if
        removing every one of them would still leave the folder at the limit:
        that footage would be gone and downloading would stay paused all the
        same. Returns the deleted clip paths.
        """
        if self._max_bytes == 0:
            return []
        used = self.used_bytes(_CONFIRM_SECONDS)
        if used < self._max_bytes:
            return []

        clips = self._deletable_clips(candidates)
        if used - sum(size for _, _, size in clips) >= self._max_bytes:
            return []

        deleted: list[Path] = []
        for _, path, size in sorted(clips):
            if used < self._max_bytes:
                break
            if not path.exists():
                # Removed by hand: there is nothing to delete, and its record
                # is not this cleanup's to drop.
                used -= size
            elif _delete_clip(path):
                used -= size
                deleted.append(path)
            self.note_changed(path, path.with_suffix(_THUMB_SUFFIX))
        self._remove_emptied_dirs(deleted)
        return deleted

    def _deletable_clips(
        self, candidates: Mapping[str, str]
    ) -> list[tuple[datetime, Path, int]]:
        """Recording time, path and size of the *candidates* that are here.

        The time is the file's mtime where the record's cannot be read; the
        size includes the thumbnail.
        """
        sizes = self._index.sizes()
        clips = []
        for file_path, when in candidates.items():
            path = Path(file_path)
            if not path.is_relative_to(self._base):
                continue
            size = sizes.get(str(path))
            if size is None:
                continue
            taken = _parse_time(when) or _modified(path)
            if taken is None:
                continue
            size += sizes.get(str(path.with_suffix(_THUMB_SUFFIX)), 0)
            clips.append((taken, path, size))
        return clips

    def _match_layout(
        self, clip_path: Path, known: set[str]
    ) -> tuple[bool, datetime | None]:
        """Whether *clip_path* is laid out the way this add-on writes clips.

        Returns that and the recording time its name carries (``None`` if the
        digits are not a real date). A matching name is not enough: phones
        and cameras name files ``IMG_20240101_120000`` too, so the camera in
        the name or the folder must be one this add-on knows, or the two must
        agree. A date folder must agree with the name.
        """
        folders = list(clip_path.relative_to(self._base).parent.parts)
        date_dir = None
        if folders and _DATE_DIR_RE.fullmatch(folders[-1]):
            date_dir = folders.pop()
        if len(folders) > 1:
            return False, None
        camera_dir = folders[0] if folders else None

        # The name as it is, then without a clip ID added to keep it unique.
        stems = dict.fromkeys(
            (clip_path.stem, CLIP_ID_SUFFIX_RE.sub("", clip_path.stem))
        )
        for pattern, stem in itertools.product(self._name_patterns, stems):
            match = pattern.fullmatch(stem)
            if match is None:
                continue
            found = match.groupdict()
            stamp = found.get("timestamp") or f"{found['date']}_{found['time']}"
            digits = stamp.replace("-", "")
            day = f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
            if date_dir in (None, day) and _camera_agrees(
                found.get("camera"), camera_dir, known
            ):
                return True, _local_time(digits)
        return False, None

    def _remove_emptied_dirs(self, files: Iterable[Path]) -> None:
        """Remove the folders below the base that *files* have left empty."""
        for folder in {f.parent for f in files}:
            while self._base in folder.parents:
                try:
                    folder.rmdir()
                except OSError:
                    # Not empty, already gone or in use: leave it alone.
                    break
                folder = folder.parent

    # ------------------------------------------------------------------
    # Thumbnails
    # ------------------------------------------------------------------

    def missing_thumbnails(self, paths: Iterable[str], limit: int) -> list[Path]:
        """Up to *limit* of the clips in *paths* that have no thumbnail.

        Only the ones that seem to lack it are looked at on disk; a path
        outside the download folder, or in a linked folder, is not indexed, so
        it always is.
        """
        sizes = self._index.sizes()
        linked = self._index.linked_folders()
        inside = os.path.join(str(self._base), "")
        missing: list[Path] = []
        for path_str in paths:
            if len(missing) >= limit:
                break
            # On strings: this runs over every clip in the library each poll.
            if (
                path_str.startswith(inside)
                and not path_str.startswith(linked)
                and (
                    path_str not in sizes
                    or os.path.splitext(path_str)[0] + _THUMB_SUFFIX in sizes
                )
            ):
                continue
            video = Path(path_str)
            thumbnail = video.with_suffix(_THUMB_SUFFIX)
            if thumbnail.exists() or not video.exists():
                self.note_changed(video, thumbnail)
                continue
            missing.append(video)
        return missing

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    def disk_stats(self) -> dict:
        """Return a dict with storage metrics for use in HA sensors."""
        used = self.used_bytes()
        total_disk = free_disk = 0
        # The folder itself, not its parent: it can be a network share mounted
        # there. The parent only stands in until the folder exists.
        for path in (self._base, self._base.parent):
            try:
                total_disk, _, free_disk = shutil.disk_usage(str(path))
                break
            except OSError:
                continue

        return {
            "used_bytes": used,
            "used_mb": round(used / 1024**2, 1),
            "free_bytes": free_disk,
            "free_gb": round(free_disk / 1024**3, 2),
            "total_bytes": total_disk,
            "total_gb": round(total_disk / 1024**3, 2),
            "quota_bytes": self._max_bytes,
            "quota_gb": round(self._max_bytes / 1024**3, 2) if self._max_bytes else 0,
        }


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------


def _clip_of(thumbnail: Path) -> str:
    """The ``file_path`` of the clip *thumbnail* belongs to."""
    return str(thumbnail.with_suffix(_CLIP_SUFFIX))


def remove_thumbnails(
    removed: Iterable[Mapping[str, object]], remaining_files: Iterable[str]
) -> None:
    """Delete the thumbnails of the *removed* clip records.

    A thumbnail is kept while something else still needs it: one of
    *remaining_files* (the video paths still in the library), or a video
    still on disk, which a download may not have recorded yet. A failure is
    logged, never raised.
    """
    kept = {_thumbnail_of(Path(file_path)) for file_path in remaining_files}
    for clip in removed:
        video = Path(str(clip.get("file_path") or ""))
        thumbnail = _thumbnail_of(video)
        if thumbnail is None or thumbnail in kept or video.exists():
            continue
        try:
            thumbnail.unlink(missing_ok=True)
        except OSError as exc:
            _LOGGER.warning(_DELETE_FAILED, loggable(thumbnail), loggable(exc))


def _thumbnail_of(video: Path) -> Path | None:
    """Where the thumbnail of *video* is kept."""
    return video.with_suffix(".jpg") if video.name else None


def _delete_clip(path: Path) -> bool:
    """Delete a clip and its thumbnail; False if the clip is still there."""
    try:
        path.unlink()
        path.with_suffix(".jpg").unlink(missing_ok=True)
    except OSError as exc:
        _LOGGER.warning(_DELETE_FAILED, path, exc)
        return not path.exists()
    return True


def _modified(path: Path) -> datetime | None:
    """When the file at *path* was last written, ``None`` if it is not there."""
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    except OSError:
        return None


def _safe_name(name: str) -> str:
    """Convert *name* to a filesystem-safe string (spaces become underscores).

    A result made up entirely of dots (e.g. ``"."`` or ``".."``) is rejected
    and replaced with ``"unknown"`` — sanitization otherwise leaves those
    characters untouched, and passing ``".."`` through as a path component
    (see :meth:`StorageManager.resolve_path`) would let a malicious or
    malformed camera/clip name escape the configured base directory.
    """
    result = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in name).strip(
        "_"
    )
    if not result or set(result) <= {"."}:
        return "unknown"
    return result


def _name_pattern(filename_format: str) -> re.Pattern[str] | None:
    """A regex for the file names *filename_format* renders to.

    ``None`` if such a name could not be told from any other file: the format
    cannot be rendered, or it carries no full date and time.
    """
    try:
        parsed = list(string.Formatter().parse(filename_format))
    except ValueError:
        return None
    parts: list[str] = []
    seen: set[str] = set()
    for index, (literal, field, spec, conversion) in enumerate(parsed):
        parts.append(_literal_pattern(literal, index == 0, field is None))
        if field is None:
            continue
        if field not in _TOKEN_PATTERNS or spec or conversion:
            return None
        if field in seen:
            parts.append(f"(?P={field})")
        else:
            parts.append(f"(?P<{field}>{_TOKEN_PATTERNS[field]})")
            seen.add(field)
    if "timestamp" not in seen and not {"date", "time"} <= seen:
        return None
    return re.compile("".join(parts))


def _literal_pattern(literal: str, at_start: bool, at_end: bool) -> str:
    """The regex for the text between two tokens of a filename_format.

    resolve_path sanitizes the whole rendered name, literals included, and
    strips underscores from both ends of it.
    """
    literal = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in literal)
    if at_start:
        literal = literal.lstrip("_")
    if at_end:
        literal = literal.rstrip("_")
    return re.escape(literal)


def _camera_agrees(in_name: str | None, folder: str | None, known: set[str]) -> bool:
    """Whether a clip's name and folder point at one of the add-on's cameras."""
    if in_name is not None and folder is not None:
        return in_name == folder
    return (in_name or folder) in known


def _local_time(digits: str) -> datetime | None:
    """The time a ``YYYYMMDD_HHMMSS`` file name stands for, if it is a real one.

    resolve_path names a clip in local time.
    """
    try:
        return datetime.strptime(digits, "%Y%m%d_%H%M%S").astimezone()
    except ValueError:
        return None


def _parse_time(value: str) -> datetime | None:
    """A recorded clip timestamp, or ``None`` if it cannot be read."""
    try:
        return as_utc(datetime.fromisoformat(value))
    except ValueError:
        return None
