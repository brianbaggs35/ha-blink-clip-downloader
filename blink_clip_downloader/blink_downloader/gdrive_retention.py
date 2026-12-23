"""How long the add-on keeps its Google Drive backups, and how much they may use.

Both rules are off until someone turns them on in the Storage tab. They apply
only to the clips the add-on uploaded into the connected backup folder, found
by where the upload queue puts them: ``<backup folder>/<YYYY-MM-DD>/<camera>/``.
Anything anywhere else in Drive is left alone, and a starred clip's backup is
never deleted.

The files are read from Drive itself rather than from the library, because the
local retention rules delete a clip's row (and with it the Drive file id) long
before a backup is meant to go. The ``drive.file`` scope means the listing only
ever holds files this add-on's own Google client created or opened.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .database import ClipDatabase
    from .gdrive_client import GDriveClient

_LOGGER = logging.getLogger(__name__)

# What to do once the backups reach the size limit. Stopping deletes nothing,
# so it is what an unset or unreadable value means.
STOP_UPLOADING = "stop"
DELETE_OLDEST = "delete_oldest"
LIMIT_ACTIONS = (STOP_UPLOADING, DELETE_OLDEST)

MAX_RETENTION_DAYS = 3650
MAX_SIZE_GB = 100_000.0

_FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
_DATE_FOLDER = re.compile(r"\d{4}-\d{2}-\d{2}")

# One run trashes at most this many, so a first run over a large backlog does
# not spend an hour in one request loop; the next run carries on.
MAX_DELETES_PER_RUN = 200
# Drive refusing this many in a row means something is wrong with the
# connection or the account, not with those files.
_MAX_FAILURES_IN_A_ROW = 3


@dataclass(frozen=True)
class CleanupRules:
    """The two limits a person can set. Zero means no limit."""

    retention_days: int = 0
    max_size_gb: float = 0.0
    limit_action: str = STOP_UPLOADING

    @property
    def max_bytes(self) -> int:
        return int(self.max_size_gb * 1024**3)

    @property
    def deletes(self) -> bool:
        """Whether these rules can ever delete a backup."""
        return self.retention_days > 0 or (
            self.max_bytes > 0 and self.limit_action == DELETE_OLDEST
        )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> CleanupRules:
        """Read rules a person has just entered.

        Raises ValueError for anything that is not clearly a limit, so a typo
        is reported rather than read as a different rule.
        """
        days = data.get("retention_days", 0)
        size = data.get("max_size_gb", 0)
        action = data.get("limit_action", STOP_UPLOADING)
        if type(days) is not int or not 0 <= days <= MAX_RETENTION_DAYS:
            raise ValueError(
                f"retention_days must be a whole number from 0 to {MAX_RETENTION_DAYS}"
            )
        if (
            type(size) not in (int, float)
            or not math.isfinite(size)
            or not 0 <= size <= MAX_SIZE_GB
        ):
            raise ValueError(f"max_size_gb must be from 0 to {MAX_SIZE_GB:.0f}")
        if action not in LIMIT_ACTIONS:
            raise ValueError(f"limit_action must be one of {', '.join(LIMIT_ACTIONS)}")
        return cls(days, float(size), action)


@dataclass(frozen=True)
class BackupFile:
    """One clip the add-on uploaded into the backup folder."""

    file_id: str
    size: int
    uploaded_at: datetime
    date_folder: str
    camera: str


@dataclass(frozen=True)
class Backups:
    """What is in the backup folder, and which of it must stay."""

    files: list[BackupFile]
    protected_ids: frozenset[str]

    @property
    def total_bytes(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def protected(self) -> list[BackupFile]:
        return [f for f in self.files if f.file_id in self.protected_ids]

    @property
    def protected_bytes(self) -> int:
        return sum(f.size for f in self.protected)

    def summary(self) -> dict[str, int]:
        return {
            "files": len(self.files),
            "bytes": self.total_bytes,
            "protected_files": len(self.protected),
            "protected_bytes": self.protected_bytes,
        }


def plan_cleanup(
    backups: Backups, rules: CleanupRules, now: datetime
) -> list[BackupFile]:
    """Which backups *rules* would delete right now, oldest recording first."""
    removable = sorted(
        (f for f in backups.files if f.file_id not in backups.protected_ids),
        key=lambda f: (f.date_folder, f.uploaded_at, f.file_id),
    )
    doomed: list[BackupFile] = []
    if rules.retention_days > 0:
        cutoff = now - timedelta(days=rules.retention_days)
        doomed = [f for f in removable if f.uploaded_at < cutoff]

    limit = rules.max_bytes
    # Protected clips that fill the limit by themselves cannot be met by
    # deleting everything else, so nothing is deleted for size then.
    if (
        limit <= 0
        or rules.limit_action != DELETE_OLDEST
        or backups.protected_bytes >= limit
    ):
        return doomed
    gone = {f.file_id for f in doomed}
    total = backups.total_bytes - sum(f.size for f in doomed)
    for backup in removable:
        if total <= limit:
            break
        if backup.file_id not in gone:
            doomed.append(backup)
            total -= backup.size
    return doomed


def _parse_upload_time(value: str) -> datetime | None:
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _children(
    items: list[dict[str, Any]], parents: Mapping[str, str]
) -> dict[str, dict[str, Any]]:
    """The *items* directly inside one of *parents*, keyed by id."""
    found = {}
    for item in items:
        parent = next((p for p in item.get("parents", []) if p in parents), None)
        if parent is not None:
            found[str(item["id"])] = {**item, "parent": parent}
    return found


def backup_files(
    folders: list[dict[str, Any]], files: list[dict[str, Any]], root_id: str
) -> list[BackupFile]:
    """Pick out of a Drive listing the clips that sit where the queue puts them."""
    dates = {
        folder_id: str(folder["name"])
        for folder_id, folder in _children(folders, {root_id: ""}).items()
        if _DATE_FOLDER.fullmatch(str(folder.get("name", "")))
    }
    cameras = {
        folder_id: (dates[folder["parent"]], str(folder.get("name", "")))
        for folder_id, folder in _children(folders, dates).items()
    }
    backups = []
    for file_id, item in _children(files, dict.fromkeys(cameras, "")).items():
        uploaded_at = _parse_upload_time(str(item.get("createdTime", "")))
        # A file whose age cannot be read is left out: never deleted, and not
        # counted against a limit that deleting it could not help with.
        if uploaded_at is None:
            continue
        date_folder, camera = cameras[item["parent"]]
        backups.append(
            BackupFile(
                file_id,
                int(item.get("size") or 0),
                uploaded_at,
                date_folder,
                camera,
            )
        )
    return backups


class DriveRetention:
    """Reads the backup folder and applies the cleanup rules to it."""

    def __init__(self, client: GDriveClient, db: ClipDatabase) -> None:
        self._client = client
        self._db = db
        # One run at a time: the queue's schedule and a person saving new
        # rules must not both be deleting from the same listing.
        self._lock = asyncio.Lock()
        self.last_cleanup: dict[str, Any] | None = None

    async def read_backups(self) -> Backups | None:
        """What is in the backup folder, or None when that cannot be known.

        None for any failure, the database's included: without the list of
        starred clips nothing may be deleted.
        """
        root_id = self._client.folder_id
        if not self._client.connected or not root_id:
            return None
        folders = await self._client.list_files(
            f"mimeType='{_FOLDER_MIME_TYPE}' and trashed=false", "id,name,parents"
        )
        if folders is None:
            return None
        files = await self._client.list_files(
            f"mimeType!='{_FOLDER_MIME_TYPE}' and trashed=false",
            "id,size,createdTime,parents",
        )
        if files is None:
            return None
        protected = await self._db.get_protected_gdrive_file_ids()
        if protected is None:
            return None
        return Backups(backup_files(folders, files, root_id), frozenset(protected))

    async def preview(self, rules: CleanupRules) -> dict[str, int] | None:
        """How many backups *rules* would delete now, without deleting any."""
        backups = await self.read_backups()
        if backups is None:
            return None
        doomed = plan_cleanup(backups, rules, datetime.now(UTC))
        return {
            "delete_files": len(doomed),
            "delete_bytes": sum(f.size for f in doomed),
        }

    async def run(self) -> int:
        """Apply the saved rules. Returns how many backups were trashed."""
        async with self._lock:
            rules = self._client.cleanup_rules
            if not rules.deletes:
                return 0
            backups = await self.read_backups()
            if backups is None:
                return 0
            doomed = plan_cleanup(backups, rules, datetime.now(UTC))
            deleted = await self._trash(doomed[:MAX_DELETES_PER_RUN], rules)
        if deleted:
            freed = sum(f.size for f in deleted)
            self.last_cleanup = {
                "at": datetime.now(UTC).isoformat(),
                "files": len(deleted),
                "bytes": freed,
            }
            _LOGGER.info(
                "Moved %d Google Drive backup(s) (%.1f MB) to the trash under "
                "the cleanup rules; %d more to go",
                len(deleted),
                freed / 1024**2,
                len(doomed) - len(deleted),
            )
        return len(deleted)

    async def _trash(
        self, doomed: list[BackupFile], rules: CleanupRules
    ) -> list[BackupFile]:
        deleted: list[BackupFile] = []
        failures = 0
        for backup in doomed:
            # Rules changed while this was running: stop acting on the old ones.
            if self._client.cleanup_rules != rules:
                break
            # A run can take minutes, and a clip can be starred during it.
            protected = await self._db.get_protected_gdrive_file_ids()
            if protected is None:
                break
            if backup.file_id in protected:
                continue
            if await self._client.delete_file(backup.file_id):
                failures = 0
                deleted.append(backup)
                await self._db.expire_gdrive_backup(backup.file_id)
                continue
            failures += 1
            if failures >= _MAX_FAILURES_IN_A_ROW or self._client.rate_limited:
                break
        return deleted
