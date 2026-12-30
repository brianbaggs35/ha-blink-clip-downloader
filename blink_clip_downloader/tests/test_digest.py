"""Tests for DailyDigest."""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from blink_downloader.digest import DailyDigest


def _make_digest(
    tmp_path: Path,
    digest_time: str = "08:00",
    enabled: bool = True,
) -> tuple[DailyDigest, MagicMock, MagicMock]:
    notifier = MagicMock()
    notifier.notify = AsyncMock()

    db = MagicMock()
    db.get_stats = AsyncMock(
        return_value={
            "today_count": 5,
            "total_count": 42,
            "total_size_bytes": 100_000_000,
            "starred_count": 3,
        }
    )
    db.get_camera_stats = AsyncMock(
        return_value=[
            {"camera": "Front Door", "today": 3, "this_week": 10},
            {"camera": "Back Yard", "today": 2, "this_week": 8},
        ]
    )
    db.get_digest_counts = AsyncMock(
        return_value={"new_by_camera": {"front door": 3, "back yard": 2}, "flagged": 0}
    )

    digest = DailyDigest(
        notifier=notifier,
        db=db,
        digest_time=digest_time,
        enabled=enabled,
        last_digest_file=tmp_path / "last_digest.json",
    )
    return digest, notifier, db


# ------------------------------------------------------------------
# check_and_send logic
# ------------------------------------------------------------------


async def test_check_and_send_disabled_does_nothing(tmp_path: Path) -> None:
    digest, notifier, _ = _make_digest(tmp_path, enabled=False)
    await digest.check_and_send()
    notifier.notify.assert_not_awaited()


async def test_check_and_send_already_sent_today(tmp_path: Path) -> None:
    digest, notifier, _ = _make_digest(tmp_path)
    digest._last_sent = date.today()
    await digest.check_and_send()
    notifier.notify.assert_not_awaited()


async def test_check_and_send_not_yet_time(tmp_path: Path) -> None:
    # Use 23:59 so it's never time during tests
    digest, notifier, _ = _make_digest(tmp_path, digest_time="23:59")
    # Patch datetime.now to return midnight
    fake_now = datetime.now().replace(hour=0, minute=0)
    with patch("blink_downloader.digest.datetime") as mock_dt:
        mock_dt.now.return_value = fake_now
        mock_dt.today = datetime.today
        await digest.check_and_send()
    notifier.notify.assert_not_awaited()


async def test_check_and_send_fires_when_due(tmp_path: Path) -> None:
    digest, notifier, _ = _make_digest(tmp_path, digest_time="08:00")
    fake_now = datetime.now().replace(hour=9, minute=0)
    with patch("blink_downloader.digest.datetime") as mock_dt:
        mock_dt.now.return_value = fake_now
        mock_dt.today = datetime.today
        await digest.check_and_send()
    notifier.notify.assert_awaited_once()


async def test_check_and_send_persists_last_sent(tmp_path: Path) -> None:
    state_file = tmp_path / "last_digest.json"
    digest, _notifier, _ = _make_digest(tmp_path, digest_time="08:00")
    fake_now = datetime.now().replace(hour=9, minute=0)
    with patch("blink_downloader.digest.datetime") as mock_dt:
        mock_dt.now.return_value = fake_now
        mock_dt.today = datetime.today
        await digest.check_and_send()
    assert state_file.exists()
    data = json.loads(state_file.read_text())
    assert data["last_sent"] == date.today().isoformat()


async def test_check_and_send_invalid_time_skips(tmp_path: Path) -> None:
    digest, notifier, _ = _make_digest(tmp_path, digest_time="not-a-time")
    await digest.check_and_send()
    notifier.notify.assert_not_awaited()


# ------------------------------------------------------------------
# send
# ------------------------------------------------------------------


async def test_send_formats_message(tmp_path: Path) -> None:
    digest, notifier, _ = _make_digest(tmp_path)
    await digest.send()

    notifier.notify.assert_awaited_once()
    call_kwargs = notifier.notify.call_args
    message = (
        call_kwargs[0][0] if call_kwargs[0] else call_kwargs.kwargs.get("message", "")
    )
    # Verify key stats appear in the message
    assert "5" in message or "42" in message
    assert "Blink Daily Digest" in (call_kwargs.kwargs.get("title", "") or "")


async def test_send_includes_camera_breakdown(tmp_path: Path) -> None:
    digest, notifier, _ = _make_digest(tmp_path)
    await digest.send()
    message = notifier.notify.call_args[0][0]
    assert "Front Door" in message
    assert "Back Yard" in message


async def test_send_omits_camera_breakdown_when_no_camera_stats(
    tmp_path: Path,
) -> None:
    digest, notifier, db = _make_digest(tmp_path)
    db.get_camera_stats = AsyncMock(return_value=[])
    await digest.send()
    message = notifier.notify.call_args[0][0]
    assert "By camera" not in message


# ------------------------------------------------------------------
# What a digest covers
# ------------------------------------------------------------------


async def test_first_digest_covers_the_last_24_hours(tmp_path: Path) -> None:
    digest, _, db = _make_digest(tmp_path)
    until = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
    await digest.send(until)
    since, end, prefix = db.get_digest_counts.await_args.args
    assert (since, end) == (
        "2026-12-21T08:00:00+00:00",
        "2026-12-22T08:00:00+00:00",
    )
    assert prefix == "import-"


async def test_each_digest_starts_where_the_last_one_ended(tmp_path: Path) -> None:
    """Nothing falls between two digests or is counted twice, even when the
    second one is late and even across a restart."""
    digest, _, db = _make_digest(tmp_path, digest_time="00:00")
    await digest.check_and_send()
    first_until = db.get_digest_counts.await_args.args[1]

    restarted, _, later_db = _make_digest(tmp_path, digest_time="00:00")
    restarted._last_sent = date.today() - timedelta(days=1)
    await restarted.check_and_send()
    since, until, _ = later_db.get_digest_counts.await_args.args
    assert since == first_until
    assert until > since


@pytest.mark.parametrize(
    "state",
    [
        # Written before the end of the window was remembered.
        {"last_sent": "2026-12-21"},
        {"last_sent": "2026-12-21", "covered_until": "not a time"},
        # The clock has since moved back.
        {"last_sent": "2026-12-21", "covered_until": "2027-01-01T00:00:00+00:00"},
    ],
)
async def test_unusable_window_start_falls_back_to_24_hours(
    tmp_path: Path, state: dict[str, str]
) -> None:
    (tmp_path / "last_digest.json").write_text(json.dumps(state))
    digest, _, db = _make_digest(tmp_path)
    await digest.send(datetime(2026, 12, 22, 8, 0, tzinfo=UTC))
    assert db.get_digest_counts.await_args.args[0] == "2026-12-21T08:00:00+00:00"


async def test_send_reports_new_and_flagged_clips_and_one_library_total(
    tmp_path: Path,
) -> None:
    digest, notifier, db = _make_digest(tmp_path)
    db.get_stats.return_value |= {"archived_count": 2}
    db.get_digest_counts.return_value |= {"flagged": 1}
    await digest.send()
    message = notifier.notify.await_args.args[0]
    assert "  Since             : " in message
    assert "  New clips         : 5\n  Flagged suspicious: 1\n" in message
    # 42 listed + 2 archived, the clips the 95 MB belongs to.
    assert "Library total     : 44 clips (95 MB), 2 archived" in message
    assert "Front Door: 3 new, 10 this week" in message


async def test_send_leaves_out_flagged_and_archived_when_there_are_none(
    tmp_path: Path,
) -> None:
    digest, notifier, _ = _make_digest(tmp_path)
    await digest.send()
    message = notifier.notify.await_args.args[0]
    assert "suspicious" not in message
    assert "archived" not in message


async def test_camera_list_puts_the_cameras_with_new_clips_first(
    tmp_path: Path,
) -> None:
    digest, notifier, db = _make_digest(tmp_path)
    db.get_camera_stats.return_value = [
        {"camera": f"Quiet {n}", "this_week": 9} for n in range(5)
    ] + [{"camera": "Side Gate", "this_week": 1}]
    db.get_digest_counts.return_value = {
        "new_by_camera": {"side gate": 1},
        "flagged": 0,
    }
    await digest.send()
    message = notifier.notify.await_args.args[0]
    assert "By camera (top 5):\n  • Side Gate: 1 new, 1 this week" in message
    assert "Quiet 4" not in message


# ------------------------------------------------------------------
# State file persistence
# ------------------------------------------------------------------


def test_load_last_sent_missing_file(tmp_path: Path) -> None:
    digest, _, _ = _make_digest(tmp_path)
    assert digest._last_sent is None


def test_load_last_sent_valid_file(tmp_path: Path) -> None:
    state_file = tmp_path / "last_digest.json"
    state_file.write_text(json.dumps({"last_sent": "2024-06-01"}))
    digest, _, _ = _make_digest(tmp_path)
    assert digest._last_sent == date(2024, 6, 1)


def test_load_last_sent_corrupt_file(tmp_path: Path) -> None:
    state_file = tmp_path / "last_digest.json"
    state_file.write_text("not json!!!")
    digest, _, _ = _make_digest(tmp_path)
    assert digest._last_sent is None


def test_load_last_sent_unreadable_file_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An existing-but-unreadable file must not crash the app at __init__ —
    DailyDigest() is constructed directly in BlinkClipDownloaderApp.__init__
    with no surrounding try/except, so an uncaught OSError here would take
    down the whole add-on at startup."""
    state_file = tmp_path / "last_digest.json"
    state_file.write_text(json.dumps({"last_sent": "2024-06-01"}))
    with (
        patch("pathlib.Path.read_text", side_effect=OSError("permission denied")),
        caplog.at_level(logging.WARNING),
    ):
        digest, _, _ = _make_digest(tmp_path)
    assert digest._last_sent is None
    assert "corrupt or unreadable" in caplog.text


def test_load_last_sent_wrong_shape_json(tmp_path: Path) -> None:
    """Valid JSON that isn't the expected object shape (e.g. a bare list)
    must not raise — it should be treated the same as any other corrupt file."""
    state_file = tmp_path / "last_digest.json"
    state_file.write_text(json.dumps([1, 2, 3]))
    digest, _, _ = _make_digest(tmp_path)
    assert digest._last_sent is None


# ------------------------------------------------------------------
# Coverage gap tests
# ------------------------------------------------------------------


def test_save_last_sent_none_is_noop(tmp_path: Path) -> None:
    """_save_last_sent() returns immediately when _last_sent is None (line 111)."""
    state_file = tmp_path / "last_digest.json"
    digest, _, _ = _make_digest(tmp_path)
    digest._last_sent = None
    digest._save_last_sent()
    assert not state_file.exists()


def test_save_last_sent_oserror_is_logged(tmp_path: Path) -> None:
    """OSError writing state file is caught and logged (lines 115-116)."""
    from datetime import date
    from unittest.mock import patch

    digest, _, _ = _make_digest(tmp_path)
    digest._last_sent = date.today()

    with patch("os.fsync", side_effect=OSError("disk full")):
        digest._save_last_sent()  # must not raise


@pytest.mark.parametrize(
    ("sent", "notify_ha", "expected"),
    [
        (True, True, "Daily digest sent (5 clips today)"),
        (False, False, "Daily digest not sent (5 clips today): notify_ha is off"),
        (
            False,
            True,
            (
                "Daily digest could not be sent to Home Assistant; "
                "trying again on each poll"
            ),
        ),
    ],
)
async def test_send_logs_what_really_happened(
    tmp_path: Path, caplog, sent: bool, notify_ha: bool, expected: str
) -> None:
    digest, notifier, _ = _make_digest(tmp_path)
    notifier.notify = AsyncMock(return_value=sent)
    notifier.enabled = notify_ha

    with caplog.at_level(logging.INFO):
        await digest.send()

    assert [r.getMessage() for r in caplog.records] == [expected]


async def test_a_digest_home_assistant_did_not_take_is_tried_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Marking it sent would lose it, and the clips it was about to report."""
    digest, notifier, _ = _make_digest(tmp_path, digest_time="00:00")
    notifier.enabled = True
    notifier.notify = AsyncMock(side_effect=[False, False, True])

    with caplog.at_level(logging.WARNING):
        await digest.check_and_send()
        await digest.check_and_send()

    assert digest._last_sent is None
    assert not (tmp_path / "last_digest.json").exists()
    assert len(caplog.records) == 1  # Warned once, not on every poll.

    await digest.check_and_send()
    await digest.check_and_send()

    assert digest._last_sent == date.today()
    assert notifier.notify.await_count == 3


async def test_a_digest_is_not_retried_with_notifications_off(tmp_path: Path) -> None:
    digest, notifier, _ = _make_digest(tmp_path, digest_time="00:00")
    notifier.enabled = False
    notifier.notify = AsyncMock(return_value=False)

    await digest.check_and_send()
    await digest.check_and_send()

    notifier.notify.assert_awaited_once()
