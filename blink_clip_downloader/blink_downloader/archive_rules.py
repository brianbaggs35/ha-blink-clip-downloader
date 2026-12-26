"""The archive age limit, set on the Storage tab.

Kept in :data:`SETTINGS_FILE` rather than in the add-on options, and read each
time it is needed, so a change takes effect without a restart. It deletes
footage, so anything that cannot be read as a limit means "keep for ever".

Stdlib only, apart from :mod:`.atomic_write` (stdlib only itself).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .atomic_write import write_atomic

_LOGGER = logging.getLogger(__name__)

SETTINGS_FILE = Path("/data/archive_settings.json")

MAX_RETENTION_DAYS = 3650


def parse_retention_days(value: Any) -> int:
    """*value* as a number of days, 0 for no limit.

    Raises ValueError for anything else, a true/false or a fraction included.
    """
    if type(value) is not int or not 0 <= value <= MAX_RETENTION_DAYS:
        raise ValueError(
            f"retention_days must be a whole number from 0 to {MAX_RETENTION_DAYS}"
        )
    return value


def load_retention_days() -> int:
    """The saved age limit in days; 0 (keep for ever) if there is none."""
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return parse_retention_days(data["retention_days"])
    except FileNotFoundError:
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _LOGGER.warning(
            "Could not read %s (%s): no archive is deleted for its age. Set the "
            "archive age limit again on the Storage tab.",
            SETTINGS_FILE,
            exc,
        )
        return 0


def save_retention_days(days: int) -> None:
    """Save the age limit. Raises OSError if it cannot be written."""
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(SETTINGS_FILE, json.dumps({"retention_days": days}))
