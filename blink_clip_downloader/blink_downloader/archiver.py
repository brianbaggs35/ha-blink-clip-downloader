"""ZIP archiver — groups old clips into monthly ZIPs and removes expired ones."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import zipfile
import zlib
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import archive_cache
from .database import ClipDatabase
from .log_text import loggable
from .tracker import as_utc
from .zip_journal import (
    JOURNAL_SUFFIX,
    PART_SUFFIX,
    append_member,
    is_readable,
    journal_path,
    roll_back_unfinished,
)

_LOGGER = logging.getLogger(__name__)

# _archive_month yields to the event loop after this many clips, so a large
# manually-triggered sweep ("Run Archiving Now" on the Storage tab) of a
# months-old backlog can't block Live View/Library/everything else for the
# whole duration of one click — the automatic per-poll-cycle run benefits
# too, it just rarely has enough backlog to notice.
_YIELD_EVERY_N_CLIPS = 20

# The ZIPs _writable_zip names, with the month their clips were recorded in.
_ARCHIVE_NAME_RE = re.compile(r"blink_archive_(\d{4}-\d{2})(?:_\d+)?\.zip")
# Those, and the one for clips with no recorded time.
_OWN_ZIP_RE = re.compile(r"blink_archive_(?:\d{4}-\d{2}|unknown)(?:_\d+)?\.zip")


def find_archive_member(
    archive_path: Path | str, camera: str, file_path: Path | str
) -> str | None:
    """The name of a clip's member inside its monthly ZIP, or ``None``.

    ``_archive_month`` writes ``f"{camera}/{file name}"``. A camera rename
    changes the database name but cannot rewrite an existing ZIP, so the
    source path's own camera folder is tried next, then a file name that is
    unique in the archive.
    """
    try:
        with zipfile.ZipFile(archive_path) as zf:
            names = zf.namelist()
    except (zipfile.BadZipFile, OSError):
        return None
    filename = Path(str(file_path)).name
    exact = f"{camera or 'unknown'}/{filename}"
    if exact in names:
        return exact
    for parent in Path(str(file_path)).parents:
        candidate = f"{parent.name}/{filename}"
        if parent.name and candidate in names:
            return candidate
    same_name = [name for name in names if Path(name).name == filename]
    return same_name[0] if len(same_name) == 1 else None


def _member_name(clip: dict[str, Any], src: Path) -> str:
    """The name *clip*'s video is stored under in its monthly ZIP."""
    return f"{clip.get('camera', 'unknown')}/{src.name}"


def _crc32(path: Path) -> int:
    crc = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            crc = zlib.crc32(chunk, crc)
    return crc


def _name_taken(zip_path: Path, arcname: str, src: Path) -> bool:
    """Whether *zip_path* holds a different video under *arcname*.

    Writing *src* there would hide it: every reader of a ZIP gets the last
    entry of a name. A copy of *src* itself, left by a run that could not
    record it, does not count. A ZIP or a file that cannot be read is left for
    the write to report.
    """
    if not zip_path.exists():
        return False
    try:
        with zipfile.ZipFile(zip_path) as zf:
            held = zf.getinfo(arcname)
        return (held.file_size, held.CRC) != (src.stat().st_size, _crc32(src))
    except (KeyError, zipfile.BadZipFile, OSError):
        return False


def extract_archive_member(archive_path: Path | str, member: str, dest: Path) -> None:
    """Write *member* of *archive_path* to *dest*, through a temporary file so a
    half-written clip is never left where a player could find it."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        with (
            zipfile.ZipFile(archive_path) as zf,
            zf.open(member) as src,
            tmp.open("wb") as out,
        ):
            while chunk := src.read(1024 * 1024):
                out.write(chunk)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


class ClipArchiver:
    """Groups clips by calendar month into ZIP archives, stored uncompressed.

    Archived clips are removed from the download folder; their metadata stays in
    the database with ``archived=1`` and the path to the ZIP.

    A ZIP that no longer opens is left where it is, with the records of its
    clips, so it can be repaired; *on_damaged* is told about it and new clips
    for that month go into a numbered ZIP beside it.

    A ZIP goes when the last record of a clip in it is deleted. One found with
    no records at all may still hold videos, so it is neither added to nor
    deleted until the user asks.

    *leave_alone* gives the paths of library clips whose files are not the
    add-on's, which stay where they are. *on_change* is told of every file
    written or deleted, to keep the storage total right.
    """

    def __init__(
        self,
        db: ClipDatabase,
        archive_dir: Path,
        archive_after_days: int,
        enabled: bool,
        on_damaged: Callable[[Path], Awaitable[bool]] | None = None,
        leave_alone: Callable[[], Awaitable[set[str]]] | None = None,
        on_change: Callable[..., None] | None = None,
    ) -> None:
        self._db = db
        self._on_change = on_change
        # Held while a clip is written and recorded, and while a ZIP is judged
        # to have no records, so one gaining a clip is never taken for empty.
        # Not _lock, which a run keeps for every month.
        self._zip_lock = asyncio.Lock()
        # The name of the ZIP being deleted whole, which no clip is added to,
        # and the lock that lets only one be deleted at a time.
        self._retiring = ""
        self._retire_lock = asyncio.Lock()
        # ZIPs given a clip that the database then failed to record. What they
        # hold is known, so they are not passed over for having no records.
        self._unrecorded_writes: set[str] = set()
        self._leave_alone = leave_alone
        self._on_damaged = on_damaged
        # Damaged ZIPs already logged, and those on_damaged has passed on.
        self._logged_damaged: set[Path] = set()
        self._reported_damaged: set[Path] = set()
        self._archive_dir = archive_dir
        self._archive_after = archive_after_days
        self._enabled = enabled
        # run() is now called both from the poll loop and, directly, from
        # the Storage tab's "Run Archiving Now" button — two separate
        # asyncio tasks that could otherwise interleave at run()'s several
        # await points (get_clips_to_archive/mark_archived/delete_clip),
        # risking duplicate ZIP entries from processing the same clip twice.
        self._lock = asyncio.Lock()
        self._unarchived: frozenset[str] = frozenset()

    @property
    def unarchived_paths(self) -> frozenset[str]:
        """The files of the clips the last run had to archive and did not.

        Retention must leave these alone, or a clip that cannot be added to
        its ZIP would be deleted without ever having been archived.
        """
        return self._unarchived

    async def run(self) -> list[dict[str, Any]]:
        """Archive clips older than *archive_after_days*. Returns the archived clips."""
        if not self._enabled:
            return []

        async with self._lock:
            await asyncio.to_thread(self._finish_interrupted_writes)
            clips = await self._db.get_clips_to_archive(self._archive_after)
            if clips and self._leave_alone is not None:
                # A file that has gone still goes on to have its record removed.
                kept = await self._leave_alone()
                clips = [
                    clip
                    for clip in clips
                    if str(clip.get("file_path")) not in kept
                    or not Path(str(clip.get("file_path"))).exists()
                ]
            if not clips:
                self._unarchived = frozenset()
                return []

            _LOGGER.info(
                "Archiving %d clip(s) older than %d days",
                len(clips),
                self._archive_after,
            )
            self._archive_dir.mkdir(parents=True, exist_ok=True)

            # Group by "YYYY-MM" for one ZIP per month.
            by_month: dict[str, list[dict]] = defaultdict(list)
            for clip in clips:
                month = str(clip.get("timestamp", ""))[:7] or "unknown"
                by_month[month].append(clip)

            archived: list[dict[str, Any]] = []
            try:
                for month, month_clips in by_month.items():
                    archived.extend(await self._archive_month(month, month_clips))
            finally:
                done = {str(clip["id"]) for clip in archived}
                self._unarchived = frozenset(
                    str(clip.get("file_path"))
                    for clip in clips
                    if str(clip["id"]) not in done
                )

            _LOGGER.info("Archive run complete: %d file(s) archived", len(archived))
            return archived

    async def prune_orphaned_archives(self) -> int:
        """Remove clip rows left orphaned by since-fixed archiving bugs.

        Two distinct ways a row can end up unrecoverable, both handled the
        same way here:

        - A clip whose source file was already gone by the time
          ``_archive_month`` reached it used to get marked
          ``archived=True`` with an ``archive_path`` pointing at a ZIP
          that was never actually created (see the comment in
          ``_archive_month`` below).
        - Appending to a corrupted ZIP used to silently "succeed" while
          discarding every entry already inside it (see
          ``zip_journal.append_member``) -- the ZIP file stays present at
          its normal path, so a plain existence check misses this, but
          the specific member a row claims to be at is simply gone.

        Both are invisible until something later tries to read that exact
        clip and fails, most visibly as "Archive ... is missing" Google
        Drive upload failures. Run once at startup (see app.py) regardless
        of whether archiving is currently enabled, which is also when a ZIP
        that a power cut left half-written is put right.

        A row is removed only when its ZIP is gone, or opens and does not
        hold the clip. A ZIP that will not open may still be repaired, so
        its rows are kept and it is reported instead. Returns the number of
        rows removed.
        """
        async with self._lock:
            await asyncio.to_thread(self._finish_interrupted_writes)
            records = await self._db.get_archived_clip_records()
            removed = 0
            member_cache: dict[str, set[str] | None] = {}
            for record in records:
                # Off the loop: this opens and reads the central directory of
                # every distinct monthly ZIP, and it runs during startup --
                # exactly when HA ingress is waiting for the web server.
                if await asyncio.to_thread(
                    self._archive_member_exists, record, member_cache
                ):
                    continue
                try:
                    if await self._db.delete_clip(str(record["id"])):
                        removed += 1
                        archive_cache.remove_copy(record)
                except Exception as exc:  # noqa: BLE001
                    _LOGGER.warning(
                        "Could not remove orphaned archived clip %s: %s",
                        record.get("id"),
                        exc,
                    )
        if removed:
            _LOGGER.warning(
                "Removed %d archived clip record(s) whose ZIP archive no "
                "longer contains their data — it was unrecoverable",
                removed,
            )
        for archive_path, members in member_cache.items():
            if members is None:
                await self._report_damaged(Path(archive_path))
        return removed

    async def remove_if_emptied(self, archive_path: str) -> None:
        """Delete a monthly ZIP once no record points into it.

        Call it after deleting an archived clip's record. A failure leaves the
        ZIP to be listed by ``unrecorded_archives``.
        """
        zip_path = Path(archive_path)
        try:
            async with self._zip_lock:
                if not self._is_own_zip(zip_path):
                    return
                if zip_path.name in await self._recorded_names():
                    return
                await asyncio.to_thread(zip_path.unlink)
                self._changed(zip_path)
        except FileNotFoundError:
            return
        except Exception as exc:  # noqa: BLE001 -- the clip is already deleted
            _LOGGER.warning(
                "Could not remove the emptied archive %s: %s",
                loggable(zip_path),
                loggable(exc),
            )
            return
        _LOGGER.info("Deleted %s: its last clip was deleted", loggable(zip_path.name))

    @contextlib.asynccontextmanager
    async def retiring(self, archive_path: str) -> AsyncIterator[None]:
        """No clip is added to the ZIP at *archive_path* inside this block, so
        the whole of it can be deleted. Archiving carries on: a clip for its
        month goes into a numbered ZIP beside it."""
        async with self._retire_lock:
            # A write under way is finished and recorded first.
            async with self._zip_lock:
                self._retiring = Path(archive_path).name
            try:
                yield
            finally:
                self._retiring = ""

    async def unrecorded_archives(self) -> list[dict[str, Any]]:
        """``{archive_path, size}`` of each monthly ZIP no clip record points at."""
        async with self._zip_lock:
            return await self._left_over_zips()

    async def remove_unrecorded_archive(self, archive_path: str) -> bool:
        """Delete one of ``unrecorded_archives``; False if *archive_path* is
        not one of them. Raises ``OSError`` if it cannot be deleted."""
        async with self._zip_lock:
            for found in await self._left_over_zips():
                if found["archive_path"] == archive_path:
                    # The listed path, not the caller's text.
                    Path(found["archive_path"]).unlink(missing_ok=True)
                    self._changed(Path(found["archive_path"]))
                    return True
        return False

    def _changed(self, *paths: Path) -> None:
        if self._on_change is not None:
            self._on_change(*paths)

    def _is_own_zip(self, zip_path: Path) -> bool:
        """Whether *zip_path* is in the archive folder under a name given here."""
        return (
            zip_path.parent == self._archive_dir
            and _OWN_ZIP_RE.fullmatch(zip_path.name) is not None
        )

    async def _recorded_names(self) -> set[str]:
        """The file names of the ZIPs that clip records point at. Names, not
        paths, so a folder spelled another way cannot make a ZIP look unused."""
        groups = await self._db.get_archive_groups()
        return {Path(str(group["archive_path"])).name for group in groups}

    async def _left_over_zips(self) -> list[dict[str, Any]]:
        # With the library off there are no records to judge a ZIP by.
        if not self._db.is_open:
            return []
        recorded = await self._recorded_names()
        return await asyncio.to_thread(self._zips_not_named, recorded)

    def _zips_not_named(self, recorded: set[str]) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for zip_path in sorted(self._archive_dir.glob("*.zip"), reverse=True):
            if not self._is_own_zip(zip_path) or zip_path.name in recorded:
                continue
            try:
                size = zip_path.stat().st_size
            except OSError:
                continue
            found.append({"archive_path": str(zip_path), "size": size})
        return found

    async def remove_expired_archives(
        self,
        max_age_days: int,
        archived_clips: Callable[[], Awaitable[list[dict[str, Any]]]],
    ) -> int:
        """Delete each monthly ZIP whose whole month is older than
        *max_age_days*, with the records of its clips. 0 keeps every archive.

        *archived_clips* gives every archived clip with ``keep`` set on those
        that must stay (see ``ClipProtection.archived_clips``); one of them
        keeps its whole ZIP. A ZIP is only deleted if it is in the archive
        folder under a name this class gives, and the library has clips in it.
        Returns the number of clip records removed.
        """
        if max_age_days <= 0:
            return 0
        removed = 0
        async with self._lock:
            # A journal left beside a deleted ZIP must not outlive it.
            await asyncio.to_thread(self._finish_interrupted_writes)
            expired, _held = await self._past_age_limit(max_age_days, archived_clips)
            for archive_path, clips in expired:
                removed += await self._delete_archive(archive_path, clips)
        return removed

    async def preview_expired_archives(
        self,
        max_age_days: int,
        archived_clips: Callable[[], Awaitable[list[dict[str, Any]]]],
    ) -> dict[str, int]:
        """What ``remove_expired_archives`` would delete now, changing nothing.

        ``kept_archives`` counts the months past the limit that stay because
        one of their clips must.
        """
        expired: list[tuple[str, list[dict[str, Any]]]] = []
        held = 0
        if max_age_days > 0:
            expired, held = await self._past_age_limit(max_age_days, archived_clips)
        size = await asyncio.to_thread(_total_size, [path for path, _ in expired])
        return {
            "archives": len(expired),
            "clips": sum(len(clips) for _, clips in expired),
            "bytes": size,
            "kept_archives": held,
        }

    async def _past_age_limit(
        self,
        max_age_days: int,
        archived_clips: Callable[[], Awaitable[list[dict[str, Any]]]],
    ) -> tuple[list[tuple[str, list[dict[str, Any]]]], int]:
        """The ZIPs the age limit deletes, with their clips, and how many more
        are old enough but hold a clip that must stay."""
        cutoff = datetime.now(UTC) - timedelta(days=max_age_days)
        by_archive: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for clip in await archived_clips():
            by_archive[str(clip.get("archive_path") or "")].append(clip)
        expired = []
        held = 0
        for archive_path, clips in by_archive.items():
            if not self._is_old(Path(archive_path), clips, cutoff):
                continue
            if any(clip["keep"] for clip in clips):
                held += 1
            else:
                expired.append((archive_path, clips))
        return expired, held

    def _is_old(
        self, zip_path: Path, clips: list[dict[str, Any]], cutoff: datetime
    ) -> bool:
        """Whether *zip_path*, which holds *clips*, is past the age limit."""
        named = _ARCHIVE_NAME_RE.fullmatch(zip_path.name)
        # The month in the name has to be over too: the ZIP may hold clips
        # the library has no record of.
        if (
            zip_path.parent != self._archive_dir
            or named is None
            or named[1] >= cutoff.strftime("%Y-%m")
        ):
            return False
        return all(_recorded_before(clip, cutoff) for clip in clips)

    async def _delete_archive(
        self, archive_path: str, clips: list[dict[str, Any]]
    ) -> int:
        """Delete one expired ZIP, the thumbnails and playback copies of its
        clips, then their records. Returns the number of records removed.

        The file goes first: stopped part way, a record without its ZIP is
        cleared by the next pass, while a ZIP without records would stay.
        """
        try:
            Path(archive_path).unlink(missing_ok=True)
        except OSError as exc:
            _LOGGER.warning("Could not delete %s: %s", archive_path, exc)
            return 0
        self._changed(Path(archive_path))
        for clip in clips:
            self._delete_thumbnail(Path(str(clip.get("file_path") or "")))
            archive_cache.remove_copy(clip)
        try:
            removed = await self._db.delete_clips_by_archive_path(archive_path)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Deleted %s but could not remove its clip records; will retry: %s",
                archive_path,
                exc,
            )
            return 0
        _LOGGER.info(
            "Deleted %s and its %d clip(s): older than the archive age limit",
            Path(archive_path).name,
            removed,
        )
        return removed

    def _delete_thumbnail(self, video: Path) -> None:
        """Delete the thumbnail left behind by an archived clip's video."""
        # Only inside the download folder, and only once the video has gone:
        # until then the thumbnail belongs to it.
        if (
            ".." in video.parts
            or not video.is_relative_to(self._archive_dir.parent)
            or video.exists()
        ):
            return
        try:
            video.with_suffix(".jpg").unlink(missing_ok=True)
            self._changed(video.with_suffix(".jpg"))
        except OSError as exc:
            _LOGGER.warning("Could not delete the thumbnail of %s: %s", video, exc)

    @staticmethod
    def _archive_member_exists(
        record: dict[str, Any], member_cache: dict[str, set[str] | None]
    ) -> bool:
        """Whether *record*'s clip has to be kept: its ZIP holds it, or cannot
        be opened to tell.

        Checking that the ZIP file merely exists isn't enough — appending
        to a corrupted ZIP can silently discard every entry already inside
        it while leaving a valid-looking ZIP at the same path, so this
        opens the archive and checks for the exact member name instead.
        Each unique archive is only opened once per pruning pass
        (*member_cache*, where ``None`` means it would not open), since a
        large library can have many rows pointing at the same monthly ZIP.
        """
        archive_path = str(record.get("archive_path") or "")
        if not archive_path or not Path(archive_path).exists():
            return False
        if archive_path not in member_cache:
            try:
                with zipfile.ZipFile(archive_path) as zf:
                    member_cache[archive_path] = set(zf.namelist())
            except Exception:  # noqa: BLE001 -- a damaged file fails in many ways
                member_cache[archive_path] = None
        members = member_cache[archive_path]
        if members is None:
            return True
        camera = str(record.get("camera") or "unknown")
        filename = Path(str(record.get("file_path") or "")).name
        arcname = f"{camera}/{filename}"
        if arcname in members:
            return True
        # A camera rename updates the database display name but cannot rewrite
        # an existing monthly ZIP. The source path retains the old camera
        # directory, so use it as a compatibility fallback.
        file_path = Path(str(record.get("file_path") or ""))
        return (
            any(
                parent.name != camera and f"{parent.name}/{filename}" in members
                for parent in file_path.parents
                if parent.name
            )
            or sum(1 for member in members if Path(member).name == filename) >= 1
            # Keep ambiguous matches; pruning must never delete valid data.
        )

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _finish_interrupted_writes(self) -> None:
        """Undo whatever a stopped run left half-written. Runs in a worker
        thread, and only under ``_lock``."""
        if not self._archive_dir.is_dir():
            return
        for journal in self._archive_dir.glob(f"*.zip{JOURNAL_SUFFIX}"):
            zip_path = journal.with_name(journal.name.removesuffix(JOURNAL_SUFFIX))
            try:
                roll_back_unfinished(zip_path)
                self._changed(zip_path, journal)
            except OSError as exc:
                _LOGGER.warning(
                    "Could not undo an unfinished write to %s: %s", zip_path, exc
                )
        for part in self._archive_dir.glob(f"*.zip{PART_SUFFIX}"):
            try:
                part.unlink()
                self._changed(part)
            except OSError as exc:
                _LOGGER.warning("Could not remove %s: %s", part, exc)

    async def _writable_zip(
        self, month: str, member: tuple[str, Path] | None = None
    ) -> Path:
        """The month's ZIP, or the next numbered one beside it while it is
        damaged, still waiting to be rolled back, without any records, being
        deleted, or holding another video under the name *member* (the entry
        name and the file) is to be stored as."""
        recorded = await self._recorded_names()
        number = 1
        while True:
            suffix = f"_{number}" if number > 1 else ""
            zip_path = self._archive_dir / f"blink_archive_{month}{suffix}.zip"
            usable = zip_path.name != self._retiring
            if usable and not journal_path(zip_path).exists():
                if not zip_path.exists():
                    return zip_path
                if not await asyncio.to_thread(is_readable, zip_path):
                    await self._report_damaged(zip_path)
                elif zip_path.name in recorded | self._unrecorded_writes and (
                    member is None
                    or not await asyncio.to_thread(_name_taken, zip_path, *member)
                ):
                    return zip_path
            number += 1

    async def _report_damaged(self, zip_path: Path) -> None:
        """Log a ZIP that will not open, and pass it to ``on_damaged`` until
        that succeeds once."""
        if zip_path not in self._logged_damaged:
            self._logged_damaged.add(zip_path)
            _LOGGER.warning(
                "%s is damaged and cannot be opened. The file and the records "
                "of its clips are kept; new clips go into another ZIP",
                zip_path,
            )
        if self._on_damaged is None or zip_path in self._reported_damaged:
            return
        try:
            if await self._on_damaged(zip_path):
                self._reported_damaged.add(zip_path)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Could not report damaged archive %s: %s", zip_path, exc)

    async def _archive_month(
        self, month: str, clips: list[dict]
    ) -> list[dict[str, Any]]:
        async with self._zip_lock:
            zip_path = await self._writable_zip(month)
        archived: list[dict[str, Any]] = []

        for i, clip in enumerate(clips):
            # A manually-triggered sweep can face a months-old backlog with
            # no yield point otherwise — see _YIELD_EVERY_N_CLIPS.
            if i and i % _YIELD_EVERY_N_CLIPS == 0:
                await asyncio.sleep(0)

            src = Path(str(clip.get("file_path", "")))
            if not src.exists():
                await self._remove_missing_clip(clip)
                continue
            # Taken again for every clip: the Storage tab waits for it, and a
            # month of videos can take many minutes. A ZIP deleted in between
            # had no clip left in it, and is started again.
            async with self._zip_lock:
                if zip_path.name == self._retiring:
                    zip_path = await self._writable_zip(month)
                target = zip_path
                member = (_member_name(clip, src), src)
                # A filename_format with no date names clips of different days
                # alike; one of them then goes into the month's next ZIP.
                if await asyncio.to_thread(_name_taken, target, *member):
                    target = await self._writable_zip(month, member)
                recorded = await self._write_clip(target, clip, src)
            if not recorded:
                continue

            try:
                src.unlink()
                self._changed(src)
            except OSError as exc:
                _LOGGER.warning(
                    "Marked %s archived but could not delete the source file: %s",
                    src,
                    exc,
                )
                continue

            archived.append(clip)
            _LOGGER.debug("Archived %s → %s", src.name, target.name)

        return archived

    async def _remove_missing_clip(self, clip: dict[str, Any]) -> None:
        """Remove the record of a clip whose file went before it was archived.

        Never mark one archived instead: its ZIP may never be created, which
        used to surface later as "Archive ... is missing" upload failures.
        ``prune_orphaned_archives`` clears what that left behind.
        """
        try:
            await self._db.delete_clip(str(clip["id"]))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Could not remove already-missing clip %s: %s", clip.get("id"), exc
            )

    async def _write_clip(
        self, zip_path: Path, clip: dict[str, Any], src: Path
    ) -> bool:
        """Add *clip* to *zip_path* and record it there; whether both worked.

        Only under ``_zip_lock``. A failure leaves the source file for the next
        run, and is not raised, so it costs no other clip of this one.
        """
        arcname = _member_name(clip, src)
        try:
            # One clip per write, each finished and on disk before its
            # source is deleted; a stop part way through is rolled back
            # (see zip_journal), so it can cost no earlier clip.
            #
            # In a thread: copying and syncing a multi-megabyte video is
            # real, uninterruptible IO work that would hold the event loop.
            await asyncio.to_thread(append_member, zip_path, src, arcname)
        except (zipfile.BadZipFile, OSError) as exc:
            _LOGGER.warning("Could not archive %s: %s", src, exc)
            return False
        finally:
            self._changed(zip_path)

        try:
            await self._db.mark_archived(str(clip["id"]), str(zip_path))
        except Exception as exc:  # noqa: BLE001
            # The next run adds the clip once more, to the same ZIP.
            self._unrecorded_writes.add(zip_path.name)
            _LOGGER.warning(
                "Archived %s into %s but failed to record it in the "
                "database; will retry next run: %s",
                src,
                zip_path.name,
                exc,
            )
            return False
        return True


def _total_size(paths: list[str]) -> int:
    """The bytes the files at *paths* take; one that has gone takes none."""
    total = 0
    for path in paths:
        try:
            total += Path(path).stat().st_size
        except OSError:
            continue
    return total


def _recorded_before(clip: dict[str, Any], cutoff: datetime) -> bool:
    """Whether *clip* was recorded before *cutoff*; False if its time cannot
    be read, since its age is then unknown."""
    try:
        taken = datetime.fromisoformat(str(clip.get("timestamp") or ""))
    except ValueError:
        return False
    return as_utc(taken) < cutoff
