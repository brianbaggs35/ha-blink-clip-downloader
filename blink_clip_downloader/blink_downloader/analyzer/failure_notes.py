"""Collecting why an analysis failed, for the failed-analysis details.

Every provider's ``_call_model`` handles its own errors: it logs the specific
cause (a wrong key, an unknown model, a rate limit, a refused request) and
returns ``""``. The caller then only knows "no response", so the clip's stored
error used to read "returned an empty response -- see the warning logged
above" and the person had to go find the log. :func:`collect_failure_notes`
gathers those very log lines while one analysis runs so the stored error can
carry them. Frame extraction is the same story one step earlier: ffmpeg's own
reason is logged and ``[]`` returned, and :class:`NoFramesError` carries it.

Records are only collected from the context that opened the collector (a
``ContextVar``, which ``asyncio`` tasks and ``to_thread`` copy), so another
request logging through the same analyzer at the same moment, such as a
Security Assistant question, cannot leak into this clip's error. Stdlib only.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

#: Logger the provider modules log through (``blink_downloader.analyzer.*``).
_ANALYZER_LOGGER = "blink_downloader.analyzer"

#: Logger frame extraction reports ffmpeg's failures through.
FFMPEG_LOGGER = "blink_downloader.ffmpeg_output"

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


class NoFramesError(RuntimeError):
    """Not one frame could be read from a clip, so nobody looked at it and
    there is no verdict to give."""


@contextmanager
def collect_failure_notes(logger_name: str = _ANALYZER_LOGGER) -> Iterator[list[str]]:
    """Yield a list that fills with the warnings/errors logged inside the block."""
    notes: list[str] = []
    handler = _NoteHandler(notes)
    logger = logging.getLogger(logger_name)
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


def describe_no_frames(clip_path: str, notes: list[str]) -> str:
    """The error for a clip no frame came out of, with the likeliest reason."""
    try:
        size = os.stat(clip_path).st_size
    except OSError:
        reason = "the video file is missing or cannot be read"
    else:
        if not size:
            reason = "the video file is empty"
        else:
            reason = (
                "ffmpeg could not get a picture from the video file, which may "
                "be damaged or incomplete"
            )
            if notes:
                reason += ". What it reported: " + " | ".join(notes)
    return f"No frames could be extracted, so the clip was not analyzed: {reason}"
