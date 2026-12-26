"""Reading the time-of-day options (``HH:MM``, 24-hour, local time).

One reader for the download window, the AI analysis schedule and the daily
digest, so that ``7:00`` and ``07:00`` mean the same thing to all three.
Stdlib only.
"""

from __future__ import annotations

import re
from datetime import time

#: Hours and minutes of one or two digits. Seconds are accepted and dropped,
#: because the schedule and the digest have always read past them.
_HHMM = re.compile(r"(\d{1,2}):(\d{1,2})(?::\d{1,2})?", re.ASCII)


def parse_hhmm(value: str) -> time | None:
    """The time of day *value* names, or ``None`` if it is not one."""
    match = _HHMM.fullmatch(value.strip())
    if match is None:
        return None
    hour, minute = int(match[1]), int(match[2])
    if hour > 23 or minute > 59:
        return None
    return time(hour, minute)
