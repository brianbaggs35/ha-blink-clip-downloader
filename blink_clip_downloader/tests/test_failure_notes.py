"""Tests for collecting a provider's logged failure reasons (BCD-72)."""

from __future__ import annotations

import asyncio
import logging

from blink_downloader.analyzer.failure_notes import (
    MAX_NOTE_CHARS,
    MAX_NOTES,
    collect_failure_notes,
    describe_empty_response,
)

_PROVIDER_LOGGER = logging.getLogger("blink_downloader.analyzer.openai_provider")


def test_collects_warnings_and_errors_logged_inside_the_block() -> None:
    with collect_failure_notes() as notes:
        _PROVIDER_LOGGER.error("OpenAI: invalid API key (%s)", "AuthenticationError")
        _PROVIDER_LOGGER.warning("OpenAI: retry\nwith a second line")
    assert notes == [
        "OpenAI: invalid API key (AuthenticationError)",
        "OpenAI: retry with a second line",
    ]


def test_ignores_info_and_debug_and_other_packages() -> None:
    with collect_failure_notes() as notes:
        _PROVIDER_LOGGER.setLevel(logging.DEBUG)
        try:
            _PROVIDER_LOGGER.info("chatty")
            _PROVIDER_LOGGER.debug("chattier")
        finally:
            _PROVIDER_LOGGER.setLevel(logging.NOTSET)
        logging.getLogger("blink_downloader.media_server").warning("not analysis")
    assert notes == []


def test_stops_listening_after_the_block() -> None:
    with collect_failure_notes() as notes:
        pass
    _PROVIDER_LOGGER.warning("later")
    assert notes == []
    assert not [
        h
        for h in logging.getLogger("blink_downloader.analyzer").handlers
        if type(h).__name__ == "_NoteHandler"
    ]


def test_keeps_a_bounded_number_of_distinct_bounded_notes() -> None:
    with collect_failure_notes() as notes:
        _PROVIDER_LOGGER.warning("same")
        _PROVIDER_LOGGER.warning("same")
        _PROVIDER_LOGGER.warning("x" * (MAX_NOTE_CHARS + 500))
        for i in range(MAX_NOTES + 3):
            _PROVIDER_LOGGER.warning("distinct %d", i)
    assert len(notes) == MAX_NOTES
    assert notes[0] == "same"
    assert len(notes[1]) == MAX_NOTE_CHARS


def test_a_record_that_cannot_be_formatted_is_skipped() -> None:
    bad = logging.LogRecord(
        "blink_downloader.analyzer.x",
        logging.WARNING,
        __file__,
        1,
        "needs %s and %s",
        ("only one",),
        None,
    )
    with collect_failure_notes() as notes:
        # Straight to our handler: other handlers (pytest's) would raise on it.
        handler = next(
            h
            for h in logging.getLogger("blink_downloader.analyzer").handlers
            if type(h).__name__ == "_NoteHandler"
        )
        handler.emit(bad)
        _PROVIDER_LOGGER.warning("fine")
    assert notes == ["fine"]


def test_blank_messages_are_not_kept() -> None:
    with collect_failure_notes() as notes:
        _PROVIDER_LOGGER.warning("   ")
    assert notes == []


async def test_another_task_logging_at_the_same_time_does_not_leak_in() -> None:
    other_logged = asyncio.Event()
    release = asyncio.Event()

    async def unrelated() -> None:
        # Created before the collector opens, so it runs in its own context.
        await release.wait()
        _PROVIDER_LOGGER.warning("from an unrelated request")
        other_logged.set()

    task = asyncio.create_task(unrelated())
    with collect_failure_notes() as notes:
        release.set()
        await other_logged.wait()
        _PROVIDER_LOGGER.warning("from this analysis")
    await task
    assert notes == ["from this analysis"]


def test_the_message_names_what_the_provider_reported() -> None:
    text = describe_empty_response("OpenAI", ["invalid API key", "HTTP 401"])
    assert text == (
        "OpenAI returned an empty response. What it reported: "
        "invalid API key | HTTP 401"
    )


def test_the_message_still_points_at_the_log_when_nothing_was_reported() -> None:
    text = describe_empty_response("Ollama", [])
    assert text.startswith("Ollama returned an empty response")
    assert "warning logged above" in text
