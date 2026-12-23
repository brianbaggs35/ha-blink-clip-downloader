"""The two limits a person can set on the add-on's Google Drive backups.

Its own module so that the Drive client, which saves them, does not import
``gdrive_retention``, which uses the client.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

# What to do once the backups reach the size limit. Stopping deletes nothing,
# so it is what an unset or unreadable value means.
STOP_UPLOADING = "stop"
DELETE_OLDEST = "delete_oldest"
LIMIT_ACTIONS = (STOP_UPLOADING, DELETE_OLDEST)

MAX_RETENTION_DAYS = 3650
MAX_SIZE_GB = 100_000.0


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
