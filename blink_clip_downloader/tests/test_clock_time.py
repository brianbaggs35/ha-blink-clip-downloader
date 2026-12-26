"""The time-of-day options: one reading for the window, schedule and digest."""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from blink_downloader.analysis_queue import AnalysisQueue
from blink_downloader.clock_time import parse_hhmm
from blink_downloader.config import AppConfig, _parse_config
from blink_downloader.digest import DailyDigest
from blink_downloader.downloader import BlinkDownloader

_OPTIONS = (
    "time_window_start",
    "time_window_end",
    "digest_time",
    "ai_schedule_start",
    "ai_schedule_end",
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("07:00", time(7, 0)),
        ("7:00", time(7, 0)),
        ("7:5", time(7, 5)),
        (" 22:30 ", time(22, 30)),
        ("00:00", time(0, 0)),
        ("23:59", time(23, 59)),
        ("08:00:00", time(8, 0)),
    ],
)
def test_reads_a_time(text: str, expected: time) -> None:
    assert parse_hhmm(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "  ",
        "25:99",
        "24:00",
        "12:60",
        "7pm",
        "7",
        "0700",
        "7.00",
        "-1:00",
        "1:2:x",
        "٠٧:٠٠",
    ],
)
def test_refuses_what_is_not_a_time(text: str) -> None:
    assert parse_hhmm(text) is None


def _config(**options: Any) -> AppConfig:
    return _parse_config({"username": "user@example.com", "password": "pw", **options})


@pytest.mark.parametrize("option", _OPTIONS)
def test_a_saved_one_digit_hour_is_padded(option: str) -> None:
    assert getattr(_config(**{option: " 7:00 "}), option) == "07:00"


@pytest.mark.parametrize("option", _OPTIONS)
def test_an_invalid_value_is_named_and_read_as_unset(
    option: str, caplog: pytest.LogCaptureFixture
) -> None:
    unset = getattr(_config(), option)
    with caplog.at_level(logging.WARNING, logger="blink_downloader.config"):
        config = _config(**{option: "25:99\nforged line"})

    assert getattr(config, option) == unset
    assert f"Invalid {option}='25:99forged line'" in caplog.text


@pytest.mark.parametrize("option", _OPTIONS)
def test_an_empty_value_is_unset_without_a_warning(
    option: str, caplog: pytest.LogCaptureFixture
) -> None:
    unset = getattr(_config(), option)
    with caplog.at_level(logging.WARNING, logger="blink_downloader.config"):
        assert getattr(_config(**{option: ""}), option) == unset
        assert getattr(_config(**{option: None}), option) == unset

    assert option not in caplog.text


def _kept_minutes(start: str, end: str) -> list[str]:
    """Which minutes of a local day a window from *start* to *end* keeps."""
    downloader = BlinkDownloader.__new__(BlinkDownloader)
    downloader._config = AppConfig(
        username="u", password="p", time_window_start=start, time_window_end=end
    )
    midnight = datetime(2026, 6, 15)  # local wall clock
    kept = []
    for minute in range(24 * 60):
        local = midnight + timedelta(minutes=minute, seconds=30)
        if downloader._in_time_window({"created_at": local.astimezone().isoformat()}):
            kept.append(f"{local:%H:%M}")
    return kept


@pytest.mark.parametrize(
    ("start", "end", "first", "last", "count"),
    [
        ("7:00", "9:00", "07:00", "09:00", 121),
        ("7:00", "22:00", "07:00", "22:00", 901),
        ("7:00", "", "07:00", "23:59", 17 * 60),
        ("", "9:00", "00:00", "09:00", 541),
    ],
)
def test_a_window_is_the_same_with_or_without_the_leading_zero(
    start: str, end: str, first: str, last: str, count: int
) -> None:
    kept = _kept_minutes(start, end)

    assert (kept[0], kept[-1], len(kept)) == (first, last, count)
    assert kept == _kept_minutes(
        start.rjust(len(start) and 5, "0"), end.rjust(len(end) and 5, "0")
    )


def test_a_window_across_midnight() -> None:
    kept = _kept_minutes("22:00", "6:00")

    assert len(kept) == 2 * 60 + 6 * 60 + 1
    assert {"22:00", "23:59", "00:00", "06:00"} <= set(kept)
    assert not {"06:01", "12:00", "21:59"} & set(kept)


def test_the_schedule_reads_a_one_digit_hour() -> None:
    assert AnalysisQueue._parse_time("7:00") == time(7, 0)


async def test_the_digest_waits_for_a_one_digit_hour(tmp_path: Any) -> None:
    notifier = MagicMock()
    digest = DailyDigest(
        notifier=notifier,
        db=MagicMock(),
        digest_time="7:00",
        enabled=True,
        last_digest_file=tmp_path / "last_digest.json",
    )
    digest.send = AsyncMock()
    with patch("blink_downloader.digest.datetime") as clock:
        clock.now.return_value = datetime(2026, 6, 15, 6, 59)
        await digest.check_and_send()
        digest.send.assert_not_awaited()

        clock.now.return_value = datetime(2026, 6, 15, 7, 0)
        await digest.check_and_send()
        digest.send.assert_awaited_once()
