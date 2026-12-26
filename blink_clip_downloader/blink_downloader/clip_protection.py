"""Which clips cleanup must leave alone, and making room at the storage limit.

Retention, ``storage_full_action: delete_oldest`` and the archive age limit
all remove footage for good, so each asks here first. A clip is kept if it is
starred, if it counts as suspicious and ``retention_keep_suspicious`` is on, or
if it still waits for its Google Drive upload.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .clip_paths import IMPORTED_CLIP_ID_PREFIX
from .config import DELETE_OLDEST, STOP
from .database import ClipDatabase
from .storage import StorageManager

_LOGGER = logging.getLogger(__name__)


@dataclass
class Usage:
    """How many clips, and how much space they take."""

    count: int = 0
    bytes: int = 0

    def add(self, size: int) -> None:
        self.count += 1
        self.bytes += size


class ClipProtection:
    """Decides what cleanup may delete, and deletes to make room if asked to.

    *upload_waiting* says whether a queued Google Drive upload can still
    happen, *held_paths* gives the clips downloaded but not handed over yet
    (which making room leaves alone), and *cameras* the camera names Blink
    lists now.
    """

    def __init__(
        self,
        db: ClipDatabase,
        storage: StorageManager,
        *,
        keep_suspicious: bool,
        delete_oldest: bool,
        library: bool,
        upload_waiting: Callable[[], bool],
        held_paths: Callable[[], Iterable[str]],
        cameras: Callable[[], Iterable[str]],
    ) -> None:
        self._db = db
        self._storage = storage
        self._keep_suspicious = keep_suspicious
        self._delete_oldest = delete_oldest
        self._library = library
        self._upload_waiting = upload_waiting
        self._held_paths = held_paths
        self._cameras = cameras
        # Concurrent downloads must not each delete clips for the same excess.
        self._lock = asyncio.Lock()

    @property
    def deletes_oldest(self) -> bool:
        """Whether reaching the limit deletes clips rather than only pausing.

        Only with the clip library: without it nothing says which clips are
        starred.
        """
        return self._delete_oldest and self._library

    @property
    def has_library(self) -> bool:
        """Whether there is a clip library to say what is protected."""
        return self._library

    @property
    def keeps_suspicious(self) -> bool:
        return self._keep_suspicious

    async def protected_paths(self) -> set[str]:
        """The files of every clip cleanup must not delete."""
        return self._protected(await self._clips())

    async def archived_clips(self) -> list[dict[str, Any]]:
        """Every archived clip, with ``keep`` set on those whose month's ZIP
        the archive age limit must not delete.

        That is a protected clip, or one restored from a backup without its
        ZIP (``media_missing``), whose record waits for the file to come back.
        """
        if not self._library:
            return []
        uploads = self._upload_waiting()
        clips = await self._db.get_archived_cleanup_clips()
        for clip in clips:
            clip["keep"] = clip["media_missing"] or bool(self._reasons(clip, uploads))
        return clips

    async def is_full(self) -> bool:
        """Whether the storage limit stops a download now.

        With ``delete_oldest`` this first deletes the oldest unprotected
        clips until the folder is under the limit.
        """
        full = await asyncio.to_thread(self._storage.is_over_quota)
        if not full or not self.deletes_oldest:
            return full
        async with self._lock:
            try:
                await self._make_room()
            except Exception:
                # A download must not count this as its own failure: it is
                # simply still full, and the next check tries again.
                _LOGGER.exception("Could not delete old clips to make room")
            return await asyncio.to_thread(self._storage.is_over_quota)

    async def summary(self) -> dict[str, Any]:
        """What is protected now and how much space it takes, for the web UI.

        A clip protected for two reasons is counted under both and once in
        ``protected``.
        """
        protected, starred, suspicious, pending = Usage(), Usage(), Usage(), Usage()
        by_reason = {
            "starred": starred,
            "suspicious": suspicious,
            "pending_upload": pending,
        }
        uploads = self._upload_waiting()
        for clip in await self._clips():
            reasons = self._reasons(clip, uploads)
            if not reasons or clip["media_missing"]:
                continue
            size = int(clip["size_bytes"] or 0)
            protected.add(size)
            for reason in reasons:
                by_reason[reason].add(size)
        return {
            "available": self._library,
            "keep_suspicious": self._keep_suspicious,
            "full_action": DELETE_OLDEST if self._delete_oldest else STOP,
            "quota_bytes": self._storage.quota_bytes,
            "used_bytes": await asyncio.to_thread(self._storage.used_bytes),
            "protected": asdict(protected),
            **{reason: asdict(usage) for reason, usage in by_reason.items()},
        }

    async def _clips(self) -> list[dict[str, Any]]:
        return await self._db.get_cleanup_clips() if self._library else []

    def _reasons(self, clip: dict[str, Any], uploads: bool) -> list[str]:
        """Why *clip* is kept, empty if cleanup may delete it."""
        reasons = []
        if clip["starred"]:
            reasons.append("starred")
        if self._keep_suspicious and clip["suspicious"]:
            reasons.append("suspicious")
        if uploads and clip["upload_pending"]:
            reasons.append("pending_upload")
        return reasons

    def _protected(self, clips: list[dict[str, Any]]) -> set[str]:
        # By file, not by record: two records can share one video (a cloud
        # clip and its Sync Module copy), and either one protects it.
        uploads = self._upload_waiting()
        return {str(c["file_path"]) for c in clips if self._reasons(c, uploads)}

    async def _make_room(self) -> None:
        clips = await self._clips()
        # Also the clips just downloaded: they are not announced or queued
        # for analysis yet.
        keep = self._protected(clips) | set(self._held_paths())
        cameras = {
            str(c["camera"])
            for c in clips
            if not str(c["id"]).startswith(IMPORTED_CLIP_ID_PREFIX)
        }
        cameras.update(self._cameras())

        def delete() -> list[Path]:
            candidates: dict[str, str] = {}
            for clip in clips:
                path = str(clip["file_path"])
                if path in keep or clip["media_missing"]:
                    continue
                # A library-scan record alone does not show that the add-on
                # wrote the file, so its name has to.
                if str(clip["id"]).startswith(
                    IMPORTED_CLIP_ID_PREFIX
                ) and not self._storage.wrote(Path(path), cameras):
                    continue
                candidates[path] = str(clip["timestamp"])
            return self._storage.delete_oldest_until_under_quota(candidates)

        deleted = await asyncio.to_thread(delete)
        if not deleted:
            return
        _LOGGER.info(
            "Deleted %d of the oldest unprotected clip(s) to stay under the "
            "storage limit",
            len(deleted),
        )
        for path in deleted:
            await self._db.delete_clip_by_path(str(path))
