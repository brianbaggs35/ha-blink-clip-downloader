"""Collecting why a provider call failed, for the failed-analysis details.

Every provider's ``_call_model`` handles its own errors: it logs the specific
cause (a wrong key, an unknown model, a rate limit, a refused request) and
returns ``""``. The caller then only knows "no response", so the clip's stored
error used to read "returned an empty response -- see the warning logged
above" and the person had to go find the log. :func:`collect_failure_notes`
gathers those very log lines while one analysis runs so the stored error can
carry them.

Records are only collected from the context that opened the collector (a
``ContextVar``, which ``asyncio`` tasks and ``to_thread`` copy), so another
request logging through the same analyzer at the same moment, such as a
Security Assistant question, cannot leak into this clip's error. Stdlib only.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

#: Logger the provider modules log through (``blink_downloader.analyzer.*``).
_ANALYZER_LOGGER = "blink_downloader.analyzer"

#: Most lines kept and the longest one kept, so a noisy provider cannot make
#: the stored error unbounded.
MAX_NOTES = 5
MAX_NOTE_CHARS = 800

_current: ContextVar[list[str] | None] = ContextVar("failure_notes", default=None)


class _NoteHandler(logging.Handler):
    """Appends WARNING+ records emitted inside the collector's context."""

    def __init__(self, notes: list[str]) -> None:
        super().__init__(level=logging.WARNING)
        self._notes = notes

    def emit(self, record: logging.LogRecord) -> None:
        if _current.get() is not self._notes or len(self._notes) >= MAX_NOTES:
            return
        try:
            text = " ".join(record.getMessage().split())
        except Exception:  # noqa: BLE001  # a bad %-format must not break analysis
            return
        if text and text not in self._notes:
            self._notes.append(text[:MAX_NOTE_CHARS])


@contextmanager
def collect_failure_notes() -> Iterator[list[str]]:
    """Yield a list that fills with the warnings/errors logged inside the block."""
    notes: list[str] = []
    handler = _NoteHandler(notes)
    logger = logging.getLogger(_ANALYZER_LOGGER)
    token = _current.set(notes)
    logger.addHandler(handler)
    try:
        yield notes
    finally:
        logger.removeHandler(handler)
        _current.reset(token)


def describe_empty_response(provider: str, notes: list[str]) -> str:
    """The error for a provider call that produced nothing, with its causes."""
    if not notes:
        return (
            f"{provider} returned an empty response — see the "
            "warning logged above for the specific cause"
        )
    return f"{provider} returned an empty response. What it reported: " + " | ".join(
        notes
    )
