"""ZIP archiver — compresses old clips into dated archives to reclaim space."""

from __future__ import annotations

import asyncio
import logging
import zipfile
from collections import defaultdict
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from . import archive_cache
from .database import ClipDatabase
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
    """Groups clips by calendar month and compresses them into ZIP archives.

    Archived clips are removed from the download folder; their metadata stays in
    the database with ``archived=1`` and the path to the ZIP.

    A ZIP that no longer opens is left where it is, with the records of its
    clips, so it can be repaired; *on_damaged* is told about it and new clips
    for that month go into a numbered ZIP beside it.

    *leave_alone* gives the paths of library clips whose files are not the
    add-on's, which stay where they are.
    """

    def __init__(
        self,
        db: ClipDatabase,
        archive_dir: Path,
        archive_after_days: int,
        enabled: bool,
        on_damaged: Callable[[Path], Awaitable[bool]] | None = None,
        leave_alone: Callable[[], Awaitable[set[str]]] | None = None,
    ) -> None:
        self._db = db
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
            for month, month_clips in by_month.items():
                archived.extend(await self._archive_month(month, month_clips))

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
            except OSError as exc:
                _LOGGER.warning(
                    "Could not undo an unfinished write to %s: %s", zip_path, exc
                )
        for part in self._archive_dir.glob(f"*.zip{PART_SUFFIX}"):
            try:
                part.unlink()
            except OSError as exc:
                _LOGGER.warning("Could not remove %s: %s", part, exc)

    async def _writable_zip(self, month: str) -> Path:
        """The month's ZIP, or the next numbered one beside it while it is
        damaged or still waiting to be rolled back."""
        number = 1
        while True:
            suffix = f"_{number}" if number > 1 else ""
            zip_path = self._archive_dir / f"blink_archive_{month}{suffix}.zip"
            if not journal_path(zip_path).exists():
                if not zip_path.exists() or await asyncio.to_thread(
                    is_readable, zip_path
                ):
                    return zip_path
                await self._report_damaged(zip_path)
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
        zip_path = await self._writable_zip(month)
        archived: list[dict[str, Any]] = []

        for i, clip in enumerate(clips):
            # A manually-triggered sweep can face a months-old backlog with
            # no yield point otherwise — see _YIELD_EVERY_N_CLIPS.
            if i and i % _YIELD_EVERY_N_CLIPS == 0:
                await asyncio.sleep(0)

            src = Path(str(clip.get("file_path", "")))
            if not src.exists():
                # File already gone before we ever got to compress it —
                # there's nothing left to write into the ZIP. Marking this
                # clip archived with zip_path here (the old behavior) was a
                # data-integrity bug: zip_path is only ever actually created
                # a few lines below, inside the branch that requires a real
                # source file, so a month whose clips *all* hit this branch
                # left every one of them pointing at a ZIP that was never
                # created — surfacing later as "Archive ... is missing"
                # Google Drive upload failures (see
                # GDriveUploadQueue._extract_archived_clip). The clip's data
                # is unrecoverable at this point, so remove the row entirely
                # rather than keep a phantom archive reference around —
                # matches how retention/gdrive_queue.py already treat a
                # confirmed-gone source file elsewhere in this codebase
                # (delete the record, don't invent a fake success state).
                # See ClipArchiver.prune_orphaned_archives() for the
                # one-time cleanup of rows this bug already produced.
                try:
                    await self._db.delete_clip(str(clip["id"]))
                except Exception as exc:  # noqa: BLE001
                    _LOGGER.warning(
                        "Could not remove already-missing clip %s: %s",
                        clip.get("id"),
                        exc,
                    )
                continue

            arcname = f"{clip.get('camera', 'unknown')}/{src.name}"
            try:
                # One clip per write, each finished and on disk before its
                # source is deleted; a stop part way through is rolled back
                # (see zip_journal), so it can cost no earlier clip.
                #
                # In a thread: deflating a multi-megabyte video is real,
                # uninterruptible CPU+IO work, and doing it inline held the
                # loop for the whole of it — the per-clip yield below only
                # ever got a turn *between* files, which is precisely the
                # blocking _YIELD_EVERY_N_CLIPS exists to avoid. The
                # archiver's own lock means no other task can be writing
                # this ZIP concurrently.
                await asyncio.to_thread(append_member, zip_path, src, arcname)
            except (zipfile.BadZipFile, OSError) as exc:
                _LOGGER.warning("Could not archive %s: %s", src, exc)
                continue

            try:
                # A DB failure here (e.g. a dropped connection) must not
                # propagate: the clip is already written into the ZIP, and
                # letting this raise would abort every remaining clip/month
                # in this run. Leave the source file in place (not marked
                # archived) so the next run retries it — it'll be re-written
                # into the ZIP as a duplicate entry, but that's preferable to
                # losing the rest of this batch.
                await self._db.mark_archived(str(clip["id"]), str(zip_path))
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "Archived %s into %s but failed to record it in the "
                    "database; will retry next run: %s",
                    src,
                    zip_path.name,
                    exc,
                )
                continue

            try:
                src.unlink()
            except OSError as exc:
                _LOGGER.warning(
                    "Marked %s archived but could not delete the source file: %s",
                    src,
                    exc,
                )
                continue

            archived.append(clip)
            _LOGGER.debug("Archived %s → %s", src.name, zip_path.name)

        return archived
