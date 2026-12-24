"""Background queue that uploads archived/backed-up clips to Google Drive.

Structural mirror of analysis_queue.py's AnalysisQueue — same DB-table-as-
queue design, same batch/rate-limit/crash-recovery shape — against
gdrive_upload_queue instead of analysis_queue. No schedule window (unlike AI
analysis, Drive backup isn't paid-per-token, so there's no reason to
restrict it to a time-of-day window).
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any

from .gdrive_client import is_temporary_error
from .gdrive_retention import DELETE_OLDEST, DriveRetention
from .problem_notices import DRIVE_FULL, DRIVE_FULL_ID, DRIVE_LIMIT, DRIVE_LIMIT_ID

if TYPE_CHECKING:
    from .database import ClipDatabase
    from .gdrive_client import GDriveClient
    from .notifier import HANotifier
    from .problem_notices import ProblemNotices

_LOGGER = logging.getLogger(__name__)

# What the queue records on itself when a full Drive stops it, so the
# Storage tab can say why uploads are paused rather than leaving a stalled
# queue looking broken.
_QUOTA_PAUSE_REASON = "Google Drive storage quota exceeded"
# A rate limit clears on its own — unlike a full Drive, it needs no human
# action, so it gets a timed hold-off rather than a pause someone has to
# come back and undo. Only has to outlast the window Drive counts over.
_RATE_LIMIT_HOLD_OFF_SECONDS = 900

# A network outage or a Drive error says nothing about the clip, so it stays
# queued and the queue waits: five minutes, then twice as long each time up to
# an hour. Judgement calls, like the reconnect delays below.
_RETRY_FIRST_DELAY_SECONDS = 300
_RETRY_MAX_DELAY_SECONDS = 3600
_UNREACHABLE_REASON = "Google Drive could not be reached"
_FAILED_NOTIFICATION_ID = "blink_downloader_gdrive_upload_failed"

# After Google rejects the saved sign-in the queue quietly tries it again, in
# case the refusal was not final: first after five minutes, then twice as
# far apart each time up to once an hour. The numbers are judgement calls, not
# anything Google documents. One notification id, so the alert and the later
# "connected again" notice replace each other (and a restart's repeat)
# instead of stacking up.
_RECONNECT_FIRST_DELAY_SECONDS = 300
_RECONNECT_MAX_DELAY_SECONDS = 3600
_RECONNECT_NOTIFICATION_ID = "blink_downloader_gdrive_reconnect"
# How often the backups are checked against the cleanup rules. Saving new
# rules checks at once.
_CLEANUP_INTERVAL_SECONDS = 3600


class _ClipNotUploadable(Exception):
    """A clip with no local source, or no reachable destination folder.

    Raised by the two resolution steps of an upload so that recording the
    failure stays in one place in ``_process_one``; the message is the error
    text stored on the queue row. Deliberately distinct from an unexpected
    exception, which is additionally logged as one.
    """


def _local_date_str(timestamp: str) -> str:
    """Best-effort local calendar date (``YYYY-MM-DD``) for a clip's stored
    (UTC) timestamp — the Drive backup folder structure
    (``<date>/<camera>/<file>``, see ``_process_one`` below) uses the date a
    person would actually call "today", not the UTC date, which can differ
    by a day right around midnight (same reasoning as database.py's
    ``_local_day_bounds``). Falls back to today's local date for a
    missing/unparseable timestamp rather than failing the upload outright —
    an approximately-right folder beats no backup at all.
    """
    if timestamp:
        try:
            dt = datetime.fromisoformat(timestamp)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.astimezone().strftime("%Y-%m-%d")
        except ValueError:
            pass
    return datetime.now().astimezone().strftime("%Y-%m-%d")


class GDriveUploadQueue:
    """Manages a queue of clips awaiting Google Drive backup.

    Runs as a background ``asyncio.Task``. Periodically checks for pending
    uploads and, if the client has a valid connection, processes them in
    batches.
    """

    def __init__(
        self,
        client: GDriveClient,
        db: ClipDatabase,
        notifier: HANotifier | None = None,
        batch_size: int = 5,
        check_interval: int = 300,
        keep_suspicious: bool = False,
    ) -> None:
        self._client = client
        self._db = db
        self._notifier = notifier
        self._problems: ProblemNotices | None = None
        self._batch_size = batch_size
        self._check_interval = check_interval
        self._running = False
        # Monotonic deadline before which no upload is attempted at all —
        # see _hold_off(). Zero means "nothing is holding us back".
        self._hold_off_until = 0.0
        self._hold_off_reason = ""
        # Temporary failures since the last upload that worked, and whether
        # the failed uploads now listed have been announced.
        self._temporary_failures = 0
        self._failure_announced = False
        # Whether the "Drive was disconnected" notification has been sent
        # for the current rejection, and when the next quiet retry of the
        # saved sign-in is due (zero failures so far means none made yet).
        self._reauth_announced = False
        self._reconnect_failures = 0
        self._reconnect_not_before = 0.0
        self.retention = DriveRetention(client, db, keep_suspicious)
        self._next_cleanup = 0.0
        self._cleanup_requested = False
        # Whether the backups' size limit is holding uploads back. None until
        # something has been checked, so a restart does not dismiss a notice
        # that may still be true.
        self._limit_reached: bool | None = None
        # Whether a size limit has been in play, so that an install which never
        # sets one is not asked to dismiss its notice.
        self._limit_in_play = False
        # Bytes in use and bytes in protected clips, counted for the batch being
        # uploaded. None when there is no size limit.
        self._budget: tuple[int, int] | None = None

    def attach_problem_notices(self, problems: ProblemNotices) -> None:
        """Report through *problems* that a full Drive has paused uploads."""
        self._problems = problems

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Run the upload queue loop (blocks until stopped)."""
        self._running = True
        _LOGGER.info(
            "Google Drive upload queue started (check every %ds)", self._check_interval
        )

        while self._running:
            try:
                await self._run_cycle()
            except asyncio.CancelledError:
                _LOGGER.info("Google Drive upload queue stopped")
                raise
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("Google Drive upload queue error: %s", exc)
            if not await self._wait_for_next_cycle():
                return

        _LOGGER.info("Google Drive upload queue stopped")

    async def _run_cycle(self) -> None:
        """One pass: the connection, the cleanup rules, then pending uploads."""
        await self._watch_connection()
        await self._report_drive_full()
        await self._clean_up_if_due()
        # A cheap local DB query, checked before touching the client at all —
        # same ordering AnalysisQueue.start() uses for get_queue_counts() vs.
        # health_check(), so an idle cycle with nothing queued never has to
        # reach out to Drive just to immediately find no work.
        counts = await self._db.get_gdrive_queue_counts()
        if not counts.get("failed"):
            self._failure_announced = False
        if (
            counts.get("pending")
            and self._client.connected
            and not self._client.uploads_paused
            and not self.holding_off
        ):
            await self._process_pending()
        if not counts.get("pending"):
            self._limit_reached = False
        await self._report_limit()

    async def _wait_for_next_cycle(self) -> bool:
        """Wait out the interval, or until a cleanup is asked for.

        False once the queue has been told to stop.
        """
        for _ in range(self._check_interval):
            if not self._running:
                return False
            if self._cleanup_requested:
                break
            await asyncio.sleep(1)
        return True

    def stop(self) -> None:
        self._running = False

    def request_cleanup(self) -> None:
        """Apply the cleanup rules now rather than at the next hourly check."""
        self._next_cleanup = 0.0
        self._cleanup_requested = True
        self._limit_in_play = True
        # Whether the new rules hold anything back is for the next batch to
        # say; until then the notice stays as it is.
        self._limit_reached = None

    # ------------------------------------------------------------------
    # Enqueue
    # ------------------------------------------------------------------

    async def enqueue(
        self, clip: dict[str, Any], folder_id: str = "", again: bool = False
    ) -> bool:
        """Add a clip to the Google Drive upload queue.

        *folder_id* is empty for the automatic archived/all_clips path (use
        the client's default connected folder) and set for a manual, one-off
        upload (e.g. Library's "Upload to Drive" bulk action) targeting a
        different folder. *again* also queues a clip whose backup the cleanup
        rules deleted, which only a person asking for that clip should do.

        Returns whether this call actually (re)queued the clip — ``False``
        for a missing clip_id or one already pending/processing/completed,
        so callers (e.g. the Storage tab's "Back Up Existing Clips Now")
        can report an accurate count instead of assuming every call queued
        something new.
        """
        clip_id = str(clip.get("id") or "")
        camera = str(clip.get("camera") or "")
        clip_path = str(clip.get("path") or clip.get("file_path") or "")
        if not clip_id:
            return False
        queued = await self._db.enqueue_for_gdrive_upload(
            clip_id, camera, clip_path, folder_id, again
        )
        if queued:
            _LOGGER.debug("Enqueued clip %s for Google Drive upload", clip_id)
        return queued

    # ------------------------------------------------------------------
    # Processing
    # ------------------------------------------------------------------

    async def _process_pending(self) -> None:
        pending = await self._db.get_pending_gdrive_uploads(limit=self._batch_size)
        if not pending:
            return

        rules = self._client.cleanup_rules
        self._budget = None
        if rules.max_bytes:
            backups = await self.retention.read_backups()
            if backups is None:
                # What is already there cannot be counted, so nothing more
                # goes up until it can.
                return
            self._budget = (backups.total_bytes, backups.protected_bytes)

        _LOGGER.info(
            "Processing %d pending clip(s) for Google Drive upload", len(pending)
        )

        limited = False
        for i, item in enumerate(pending):
            if not self._running:
                break
            if not await self._has_room(item):
                limited = True
                break
            await self._process_one(item)
            if await self._hold_off_for_drive_state():
                # Every remaining clip in this batch would hit the exact same
                # rate limit or full-quota error immediately, so stop here —
                # and the hold-off is what keeps the *next* cycle from
                # picking straight up where this one left off.
                _LOGGER.info(
                    "Holding off (%s) — %d clip(s) remain pending",
                    self._hold_off_reason or "Drive error",
                    len(pending) - (i + 1),
                )
                break

        if limited:
            await self._upload_sent_elsewhere()
        self._limit_reached = limited
        if rules.max_bytes and rules.limit_action == DELETE_OLDEST:
            await self.retention.run()

    async def _upload_sent_elsewhere(self) -> None:
        """Upload the clips sent by hand to another folder.

        They are not backups, so the size limit does not hold them.
        """
        for item in await self._db.get_pending_gdrive_uploads(
            limit=self._batch_size, outside_folder=self._client.folder_id
        ):
            await self._process_one(item)
            if await self._hold_off_for_drive_state():
                break

    async def _has_room(self, item: dict[str, Any]) -> bool:
        """Whether the size limit allows this upload, counting it if so."""
        if self._budget is None:
            return True
        if item.get("folder_id") not in (None, "", self._client.folder_id):
            return True
        clip = await self._db.get_clip(item["clip_id"])
        size = int((clip or {}).get("size_bytes") or 0)
        used, protected = self._budget
        rules = self._client.cleanup_rules
        # Deleting the oldest makes room out of anything but what protected
        # clips have taken, so only those count against a new upload then.
        taken = protected if rules.limit_action == DELETE_OLDEST else used
        if taken + size > rules.max_bytes:
            return False
        self._budget = (used + size, protected)
        return True

    async def _clean_up_if_due(self) -> None:
        self._cleanup_requested = False
        if (
            not self._client.cleanup_rules.deletes
            or not self._client.connected
            or time.monotonic() < self._next_cleanup
        ):
            return
        self._next_cleanup = time.monotonic() + _CLEANUP_INTERVAL_SECONDS
        await self.retention.run()

    async def _report_limit(self) -> None:
        """Raise or take down the notice about the backups' size limit."""
        client = self._client
        if client.cleanup_rules.max_bytes:
            self._limit_in_play = True
        if not client.cleanup_rules.max_bytes or not (
            client.connected or client.needs_reauthorization
        ):
            self._limit_reached = False
        if (
            self._problems is None
            or self._limit_reached is None
            or not self._limit_in_play
        ):
            return
        if self._limit_reached:
            await self._problems.report(DRIVE_LIMIT)
        else:
            await self._problems.resolve(DRIVE_LIMIT_ID)

    async def _process_one(self, item: dict[str, Any]) -> None:
        clip_id = item["clip_id"]
        await self._db.update_gdrive_queue_status(clip_id, "processing")

        # Re-fetch the clip rather than trusting the queue row's denormalized
        # clip_path: a clip enqueued while still a regular file can be
        # archived by archiver.py while its upload is backlogged, which
        # deletes the original file out from under a stale path.
        clip = await self._db.get_clip(clip_id)
        if not clip:
            # Deleted entirely since being queued — ON DELETE CASCADE means
            # this queue row is on its way out too; defensive, not expected.
            await self._db.update_gdrive_queue_status(
                clip_id, "failed", error="Clip no longer exists"
            )
            return

        temp_path: Path | None = None
        self._client.begin_attempt()
        try:
            upload_path, temp_path = await self._resolve_upload_source(clip)
            dest_folder_id = await self._resolve_destination_folder(item, clip)

            # Derived from the clip's own recorded file_path, not
            # upload_path.name — for an archived clip, upload_path is a
            # NamedTemporaryFile's random OS-assigned path (see
            # _extract_archived_clip), so upload_path.name would upload
            # every archived clip as something like "tmpXXXXXX.mp4"
            # instead of its real filename. file_path still holds the
            # original name for both archived and non-archived clips. The
            # camera prefix some clip filenames carry is dropped — the
            # camera is already its own folder level above.
            remote_name = Path(str(clip.get("file_path", ""))).name or upload_path.name
            file_id = await self._client.upload_file(
                upload_path, remote_name, folder_id=dest_folder_id
            )

            if not file_id:
                await self._record_failed_upload(clip_id)
                return

            await self._db.mark_gdrive_uploaded(clip_id, file_id)
            await self._db.update_gdrive_queue_status(clip_id, "completed")
            self._temporary_failures = 0
            _LOGGER.info(
                "Uploaded clip %s to Google Drive (file_id=%s)", clip_id, file_id
            )
        except _ClipNotUploadable as exc:
            await self._record_failed_upload(clip_id, str(exc))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Failed to upload clip %s to Google Drive: %s", clip_id, exc
            )
            if is_temporary_error(exc):
                await self._keep_for_later(clip_id, str(exc)[:500])
            else:
                await self._mark_failed(clip_id, str(exc)[:500])
        finally:
            # Scratch file only — always remove it regardless of outcome
            # above, and a cleanup failure here must not mask (or re-raise
            # over) a status that's already been recorded.
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError as exc:
                    _LOGGER.warning("Could not remove temp file %s: %s", temp_path, exc)

    async def _resolve_upload_source(
        self, clip: dict[str, Any]
    ) -> tuple[Path, Path | None]:
        """Resolve the local file to upload, plus any scratch copy of it.

        The second element is the temp file the caller has to delete
        afterwards — set only when the clip had to be decompressed out of
        its archive first, and ``None`` when the original file was uploaded
        where it already lay.
        """
        if clip.get("archived"):
            # In a thread: this decompresses a whole clip out of its
            # monthly ZIP and writes it to scratch, which is the same
            # multi-megabyte blocking work archiver.py hands off for
            # the same reason.
            temp_path = await asyncio.to_thread(self._extract_archived_clip, clip)
            if temp_path is None:
                raise _ClipNotUploadable("Could not extract clip from archive")
            return temp_path, temp_path

        upload_path = Path(str(clip.get("file_path", "")))
        if not upload_path.exists():
            raise _ClipNotUploadable("Source file no longer exists")
        return upload_path, None

    async def _resolve_destination_folder(
        self, item: dict[str, Any], clip: dict[str, Any]
    ) -> str | None:
        """Resolve — creating as needed — the folder this clip belongs in.

        Returns ``None`` when no root folder is configured at all, which
        uploads to the account root exactly as it did before the folder
        structure existed.
        """
        # Organize backups as <date>/<camera>/<file> instead of dumping
        # everything flat into one folder — otherwise unnavigable once
        # a library has more than a handful of clips in Drive. Root is
        # a manual one-off target if this was queued via Library's
        # "Upload to Drive" bulk action (item["folder_id"]), else the
        # connected default backup folder — same precedence upload_file
        # itself already uses, just resolved a level earlier so the
        # date/camera subfolders land under the *right* root either way.
        root_folder = item.get("folder_id") or self._client.folder_id
        if not root_folder:
            return None

        camera = str(clip.get("camera") or "unknown")
        date_str = _local_date_str(str(clip.get("timestamp", "")))
        dest_folder_id = await self._client.get_or_create_folder_path(
            [date_str, camera], root_id=root_folder
        )
        if dest_folder_id is None:
            raise _ClipNotUploadable("Could not create Google Drive folder structure")
        return dest_folder_id

    async def _record_failed_upload(self, clip_id: str, reason: str = "") -> None:
        """Record an upload that did not happen, as pending or as failed.

        A full Drive, a rate limit, a lost sign-in or a network outage says
        nothing about this clip — it will upload perfectly once that has
        passed. Recording it as *failed* was what buried the Storage tab under
        hundreds of identical rows, none of which was ever tried again. It
        goes back to pending instead, while _hold_off_for_drive_state stops
        the queue from immediately doing the same thing again. Only a failure
        that trying again cannot mend is recorded as one.
        """
        client = self._client
        if client.quota_exceeded or client.rate_limited or not client.connected:
            await self._db.update_gdrive_queue_status(clip_id, "pending")
        elif client.temporary_failure:
            await self._keep_for_later(clip_id, client.upload_error)
        else:
            detail = ": ".join(filter(None, (reason, client.upload_error)))
            await self._mark_failed(clip_id, detail or "Upload failed")

    async def _keep_for_later(self, clip_id: str, error: str) -> None:
        """Leave a clip queued after a temporary failure, and wait a while.

        It moves behind the other waiting clips, so one that keeps failing
        this way cannot hold the rest of the queue up for good.
        """
        await self._db.defer_gdrive_upload(clip_id, error)
        delay = min(
            _RETRY_FIRST_DELAY_SECONDS * 2**self._temporary_failures,
            _RETRY_MAX_DELAY_SECONDS,
        )
        self._temporary_failures += 1
        self._hold_off(_UNREACHABLE_REASON, delay)

    async def _mark_failed(self, clip_id: str, error: str) -> None:
        """Record a clip that cannot be uploaded, and say so once.

        Once for as long as any failed upload is listed: the Storage tab
        holds the rest, and a notification per clip would bury it.
        """
        await self._db.update_gdrive_queue_status(clip_id, "failed", error=error)
        if self._failure_announced or not self._notifier:
            return
        self._failure_announced = True
        await self._notifier.announce(
            "A clip could not be uploaded to Google Drive, so it is not backed "
            f"up there. Reason: {error}. Open the add-on's Storage tab to see "
            "every failed upload, then retry or clear them.",
            title="Blink Downloader: Google Drive Upload Failed",
            notification_id=_FAILED_NOTIFICATION_ID,
        )

    def _extract_archived_clip(self, clip: dict[str, Any]) -> Path | None:
        """Extract this clip's member from its monthly ZIP to a scratch temp file."""
        archive_path = Path(str(clip.get("archive_path", "")))
        if not archive_path.exists():
            _LOGGER.warning(
                "Archive %s for clip %s is missing", archive_path, clip.get("id")
            )
            return None

        # Matches archiver.py's own arcname construction exactly.
        original_name = Path(str(clip.get("file_path", ""))).name
        arcname = f"{clip.get('camera', 'unknown')}/{original_name}"
        file_path = Path(str(clip.get("file_path", "")))
        # A list, not a set: file_path.parents already yields nearest-parent
        # first, and preserving that order (via dict.fromkeys for dedup)
        # keeps the fallback match below deterministic. A set here would let
        # Python's per-process hash-randomized iteration order pick a
        # different candidate on different runs whenever more than one
        # fallback arcname happens to exist in the ZIP.
        fallback_arcnames = list(
            dict.fromkeys(
                f"{parent.name}/{original_name}"
                for parent in file_path.parents
                if parent.name and parent.name != clip.get("camera", "unknown")
            )
        )

        try:
            with zipfile.ZipFile(archive_path) as zf:
                member_name = arcname
                # Fast path: the overwhelming majority of extractions hit the
                # camera's current name on the first try, so check that one
                # member directly (an O(1) dict lookup) rather than building
                # a set from the archive's full namelist() on every call.
                # Only a rename that predates this arcname makes the direct
                # lookup miss, and that's when the slower full-enumeration
                # fallback below is actually needed.
                try:
                    zf.getinfo(member_name)
                except KeyError:
                    # No need to re-check member_name against the full list
                    # first: getinfo() raises only for a name missing from
                    # the very index namelist() reports, so reaching here
                    # already means it isn't there.
                    member_names = set(zf.namelist())
                    member_name = next(
                        (
                            candidate
                            for candidate in fallback_arcnames
                            if candidate in member_names
                        ),
                        member_name,
                    )
                    if member_name not in member_names:
                        basename_matches = [
                            candidate
                            for candidate in member_names
                            if Path(candidate).name == original_name
                        ]
                        if len(basename_matches) == 1:
                            member_name = basename_matches[0]
                with (
                    zf.open(member_name) as member,
                    NamedTemporaryFile(
                        suffix=Path(original_name).suffix or ".mp4", delete=False
                    ) as tmp,
                ):
                    # Streamed, not member.read() into one bytes object:
                    # that held a whole decompressed clip in memory on top
                    # of the copy being written, which on a Pi-class box is
                    # a needless spike for no gain.
                    shutil.copyfileobj(member, tmp)
                    return Path(tmp.name)
        except (zipfile.BadZipFile, KeyError, OSError) as exc:
            _LOGGER.warning(
                "Could not extract %s from %s: %s", arcname, archive_path, exc
            )
            return None

    # ------------------------------------------------------------------
    # Rejected sign-in
    # ------------------------------------------------------------------

    async def _watch_connection(self) -> None:
        """Say so when Google rejects the saved sign-in, and keep retrying it.

        Checked once per cycle rather than hooked into the client: the
        rejection is found by whichever call needed a token first (an
        upload, the folder browser, the storage figure), and this loop is
        what already owns notifying about Drive. Reconnecting needs no one
        when Google accepts the saved sign-in again; when it never does, the
        notification is how a person finds out Drive backups have stopped.
        """
        if self._client.needs_reauthorization:
            if not self._reauth_announced:
                self._reauth_announced = True
                self._reconnect_failures = 0
                self._reconnect_not_before = (
                    time.monotonic() + _RECONNECT_FIRST_DELAY_SECONDS
                )
                await self._notify_disconnected()
            elif await self._retry_reconnect():
                await self._notify_reconnected()
        elif self._reauth_announced:
            # Connected again by signing in on the Storage tab.
            await self._notify_reconnected()

    async def _retry_reconnect(self) -> bool:
        """Try the saved sign-in again if its turn has come. True if it worked."""
        if time.monotonic() < self._reconnect_not_before:
            return False
        if await self._client.reconnect():
            return True
        self._reconnect_failures += 1
        delay = min(
            _RECONNECT_FIRST_DELAY_SECONDS * 2**self._reconnect_failures,
            _RECONNECT_MAX_DELAY_SECONDS,
        )
        self._reconnect_not_before = time.monotonic() + delay
        return False

    async def _notify_disconnected(self) -> None:
        _LOGGER.warning("Google Drive disconnected: Google rejected the saved sign-in")
        if not self._notifier:
            return
        await self._notifier.announce(
            "Google no longer accepts this add-on's saved Google Drive sign-in, "
            "so backups to Drive have stopped. Clips waiting to upload are kept. "
            "The add-on will keep trying the saved sign-in and carry on by "
            "itself if Google accepts it again. If it does not, open the "
            "add-on's Storage tab and press Reconnect Google Drive; your "
            "backup folder is remembered.",
            title="Blink Downloader: Google Drive Disconnected",
            notification_id=_RECONNECT_NOTIFICATION_ID,
        )

    async def _notify_reconnected(self) -> None:
        self._reauth_announced = False
        self._reconnect_failures = 0
        _LOGGER.info("Google Drive is connected again")
        if not self._notifier:
            return
        await self._notifier.announce(
            "Google Drive is connected again. Backups have resumed.",
            title="Blink Downloader: Google Drive Reconnected",
            notification_id=_RECONNECT_NOTIFICATION_ID,
        )

    # ------------------------------------------------------------------
    # Hold-off
    # ------------------------------------------------------------------

    @property
    def holding_off(self) -> bool:
        """Whether a Drive-side condition is currently stopping uploads."""
        return time.monotonic() < self._hold_off_until

    @property
    def hold_off_seconds(self) -> int:
        """Seconds left before uploads resume, or 0 when nothing is holding
        them back — so the Storage tab can say when it will try again
        rather than leaving a stalled queue looking broken."""
        remaining = self._hold_off_until - time.monotonic()
        return max(0, int(remaining))

    async def _hold_off_for_drive_state(self) -> bool:
        """Stop uploading if Drive has just told us to. Returns whether it did.

        Deliberately checked after *every* clip, including one that
        uploaded successfully: the folder lookups on the way to an upload
        share the same session and the same limits, so a clip can go up
        having already been told to slow down.

        The two conditions are treated differently on purpose. A rate limit
        clears on its own, so it gets a timed hold-off. A full Drive does
        not clear on its own — it clears when a person deletes something or
        buys more space — so there is no point in any amount of retrying,
        and the queue pauses itself outright and says so.
        """
        if self._client.quota_exceeded:
            await self._pause_for_quota()
            return True
        if self._client.rate_limited:
            self._hold_off("Google Drive rate limit", _RATE_LIMIT_HOLD_OFF_SECONDS)
        return self.holding_off or not self._client.connected

    async def _pause_for_quota(self) -> None:
        """Pause uploads because Drive is full, and say so once.

        Nothing here is retryable: every attempt costs a round trip to be
        told the same thing, which is how the Storage tab ended up buried
        under hundreds of identical "quota exceeded" rows. Resuming is the
        user's to do, from the Storage tab, once they have made room —
        which is also the signal that it is worth trying again at all.
        """
        if self._client.uploads_paused:
            return
        try:
            self._client.set_uploads_paused(True, _QUOTA_PAUSE_REASON)
        except OSError as exc:
            # set_uploads_paused updates in memory before persisting, so
            # uploads are already stopped for this session; only the
            # survives-a-restart part is lost.
            _LOGGER.warning("Could not persist the Drive upload pause: %s", exc)
        _LOGGER.warning("%s — pausing Drive uploads until resumed", _QUOTA_PAUSE_REASON)
        await self._report_drive_full()

    async def _report_drive_full(self) -> None:
        """Raise the full-Drive notice while that pause is on, else take it down.

        Read from the pause the client saves, so the notice comes back after a
        restart and goes once uploads are resumed, or once Drive is
        disconnected. It does not depend on ``notify_ha``.
        """
        if self._problems is None:
            return
        client = self._client
        if (
            client.uploads_paused
            and client.pause_reason == _QUOTA_PAUSE_REASON
            and (client.connected or client.needs_reauthorization)
        ):
            await self._problems.report(DRIVE_FULL)
        else:
            await self._problems.resolve(DRIVE_FULL_ID)

    def _hold_off(self, reason: str, seconds: int) -> None:
        """Stop attempting uploads for *seconds*, and log why once.

        Plain ``def``: nothing here awaits (a hold-off is bookkeeping and a
        log line), and an ``async`` that never awaits is just a coroutine
        its callers have to remember to await.

        Extending an already-running hold-off deliberately does not log
        again — a rate limit that is still in force a cycle later is not
        news, and a line per cycle for as long as it lasts is its own kind
        of noise. Nothing here notifies: a hold-off resolves itself, so
        there is nothing for a person to do about it.
        """
        already_holding = self.holding_off and self._hold_off_reason == reason
        self._hold_off_until = time.monotonic() + seconds
        self._hold_off_reason = reason
        if not already_holding:
            _LOGGER.warning("%s — holding off Drive uploads for %ds", reason, seconds)

    def resume(self) -> None:
        """Clear any hold-off so the next cycle tries again immediately.

        What Retry (and Resume Uploads) on the Storage tab is for: someone
        who has just fixed the problem should not sit out the rest of a
        window that is no longer true. Note this only clears the queue's own
        timed hold-off — an outright pause is the client's state, cleared by
        the same endpoint that calls this.
        """
        self._hold_off_until = 0.0
        self._hold_off_reason = ""
        self._temporary_failures = 0

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    async def prune_empty_backup_folders(self, clips: list[dict[str, Any]]) -> int:
        """Trash the ``<date>/<camera>`` folders *clips* were backed up into,
        for any that nothing is left in. Returns how many were trashed.

        This queue decides where a backup lands (see ``_process_one``), so
        it is also the thing that knows where to tidy up afterwards. Without
        it, deleting a month's archive trashed every clip inside it and left
        the whole empty date-folder scaffolding standing in Drive — which
        looks a great deal like nothing was deleted at all.

        Folders are resolved by *looking up* the same path the upload used,
        never creating, and only trashed once Drive itself confirms they are
        empty — so a folder holding anything the user put there survives,
        and so does one still holding a clip whose own delete failed.
        """
        if not self._client.connected:
            return 0
        # One entry per folder, not per clip: an archive holds hundreds of
        # clips but only ever a handful of date/camera folders, and each
        # check is its own Drive round trip.
        camera_folders = {
            (
                _local_date_str(str(clip.get("timestamp", ""))),
                str(clip.get("camera") or "unknown"),
            )
            for clip in clips
        }
        trashed = 0
        for date_str, camera in sorted(camera_folders):
            trashed += await self._trash_if_empty([date_str, camera])
        # Only after every camera folder under it has had its turn, or the
        # date folder would still look occupied by a sibling about to go.
        for date_str in sorted({date for date, _camera in camera_folders}):
            trashed += await self._trash_if_empty([date_str])
        if trashed:
            _LOGGER.info("Trashed %d now-empty Google Drive backup folder(s)", trashed)
        return trashed

    async def _trash_if_empty(self, path_parts: list[str]) -> int:
        """Trash one backup folder if it resolves and is empty. 1 if it went."""
        folder_id = await self._client.find_folder_path(path_parts)
        if not folder_id:
            return 0
        if not await self._client.folder_is_empty(folder_id):
            return 0
        if not await self._client.delete_file(folder_id):
            return 0
        # The path memo would otherwise send the next upload for this date
        # and camera straight into a folder sitting in the trash.
        self._client.forget_folder(folder_id)
        return 1

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    async def get_queue_status(self) -> dict[str, Any]:
        counts = await self._db.get_gdrive_queue_counts()
        return {
            "connected": self._client.connected,
            "uploads_paused": self._client.uploads_paused,
            "pause_reason": self._client.pause_reason,
            "hold_off_reason": self._hold_off_reason if self.holding_off else "",
            "hold_off_seconds": self.hold_off_seconds,
            "limit_reached": bool(self._limit_reached),
            **counts,
        }
