"""Suspicious-activity alerts that survive a failed send (BCD-178)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any, Self
from unittest.mock import AsyncMock, patch

import aiohttp
import aiosmtplib
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from blink_downloader import alert_outbox
from blink_downloader.alert_outbox import AlertMessage, AlertOutbox
from blink_downloader.analyzer import AnalysisResult
from blink_downloader.database import ClipDatabase
from blink_downloader.delivery import (
    DELIVERED,
    SWITCHED_OFF,
    Delivery,
    home_assistant_status,
    request_failure,
    smtp_failure,
    webhook_status,
)
from blink_downloader.notification_channels import NotificationDispatcher
from blink_downloader.rich_alerts import AlertExtras


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class _Channels:
    """Stands in for the senders: each channel answers from its own script."""

    def __init__(self, **scripts: list[Delivery]) -> None:
        self.scripts = scripts
        self.sent: list[tuple[str, AlertMessage]] = []

    async def __call__(self, channel: str, message: AlertMessage) -> Delivery:
        self.sent.append((channel, message))
        script = self.scripts.get(channel)
        return script.pop(0) if script else DELIVERED

    def count(self, channel: str) -> int:
        return sum(1 for c, _ in self.sent if c == channel)


_DOWN = Delivery(error="Could not connect (ClientConnectorError)")
_REFUSED = Delivery(error="The server answered HTTP 404", permanent=True, status=404)


def _message(clip_id: str = "clip-1", image: bytes | None = None) -> AlertMessage:
    return AlertMessage(
        title="Suspicious Activity — Front",
        body="Camera: Front\nSummary: someone at the door",
        camera="Front",
        summary="someone at the door",
        confidence=0.9,
        risk=80.0,
        severity="critical",
        risk_override=False,
        extras=AlertExtras(
            clip_id=clip_id,
            recorded_local="Tue 22 Dec 2026, 07:59:00 AST",
            recorded_iso="2026-12-22T11:59:00+00:00",
            image=image,
            open_url="http://ha.local/clip/1",
        ),
    )


async def _rows(db: ClipDatabase) -> list[dict[str, Any]]:
    assert db._pool is not None
    rows = await db._pool.fetch("SELECT * FROM alert_deliveries ORDER BY id")
    return [dict(r) for r in rows]


# ----------------------------------------------------------------------
# Retrying
# ----------------------------------------------------------------------


async def test_a_channel_that_fails_twice_then_works_delivers_once(
    db: ClipDatabase,
) -> None:
    clock = _Clock()
    send = _Channels(discord=[_DOWN, _DOWN])
    outbox = AlertOutbox(db, send, clock=clock)

    await outbox.submit(["discord"], _message(image=b"jpeg"))
    for wait in (29, 1, 119, 1, 600, 600):
        clock.advance(wait)
        await outbox.deliver_due("discord")

    assert send.count("discord") == 3
    first, second, third = (message for _, message in send.sent)
    assert "delayed" not in first.body
    # Retries say when the clip was recorded, and keep the picture and link.
    for retried in (second, third):
        assert "This alert was delayed." in retried.body
        assert "The clip was recorded Tue 22 Dec 2026, 07:59:00 AST." in retried.summary
        assert retried.extras.image == b"jpeg"
        assert retried.extras.open_url == "http://ha.local/clip/1"
    [row] = await _rows(db)
    assert (row["status"], row["attempts"]) == ("delivered", 3)
    # A finished row keeps no alert text or picture.
    assert (row["payload"], row["image"]) == ("", None)
    assert row["last_error"] == _DOWN.error


async def test_one_failing_channel_does_not_delay_the_others(db: ClipDatabase) -> None:
    release = asyncio.Event()
    arrived = asyncio.Event()

    async def send(channel: str, _message: AlertMessage) -> Delivery:
        if channel == "email":
            await release.wait()
            return _DOWN
        arrived.set()
        return DELIVERED

    outbox = AlertOutbox(db, send)
    task = asyncio.create_task(outbox.submit(["email", "discord"], _message()))
    await asyncio.wait_for(arrived.wait(), timeout=5)
    release.set()
    await task

    assert {r["channel"]: r["status"] for r in await _rows(db)} == {
        "email": "pending",
        "discord": "delivered",
    }


async def test_permanent_failure_is_not_retried(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    clock = _Clock()
    send = _Channels(discord=[_REFUSED])
    outbox = AlertOutbox(db, send, clock=clock)

    await outbox.submit(["discord"], _message())
    clock.advance(3600)
    await outbox.deliver_due("discord")

    assert send.count("discord") == 1
    assert (await _rows(db))[0]["status"] == "failed"
    assert "will not be retried" in caplog.text


async def test_gives_up_after_the_maximum_age(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    clock = _Clock()
    send = _Channels(discord=[_DOWN] * 100)
    outbox = AlertOutbox(db, send, clock=clock)

    await outbox.submit(["discord"], _message())
    for _ in range(40):
        clock.advance(600)
        await outbox.deliver_due("discord")

    [row] = await _rows(db)
    assert row["status"] == "expired"
    assert send.count("discord") == row["attempts"] < 20
    assert "still failing after" in caplog.text


async def test_alert_saved_before_a_restart_is_sent_after_it(db: ClipDatabase) -> None:
    clock = _Clock()
    before = AlertOutbox(db, _Channels(discord=[_DOWN]), clock=clock)
    await before.submit(["discord"], _message())
    await before.submit(["email"], _message())

    await db.close()
    await db.init()
    send = _Channels()
    after = AlertOutbox(db, send, clock=clock)
    clock.advance(60)
    for channel in alert_outbox.CHANNEL_LABELS:
        await after.deliver_due(channel)

    # Discord's was waiting; email's had already arrived and is not repeated.
    assert [c for c, _ in send.sent] == ["discord"]


@pytest.mark.parametrize(("seconds", "late"), [(5, False), (300, True)])
async def test_alert_cut_off_mid_send_is_sent_after_the_restart(
    db: ClipDatabase, seconds: int, late: bool
) -> None:
    clock = _Clock()

    async def never(_channel: str, _message: AlertMessage) -> Delivery:
        await asyncio.Event().wait()
        return DELIVERED

    task = asyncio.create_task(
        AlertOutbox(db, never, clock=clock).submit(["discord"], _message())
    )
    while not await _rows(db):
        await asyncio.sleep(0.01)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task

    await db.close()
    await db.init()
    send = _Channels()
    clock.advance(seconds)
    await AlertOutbox(db, send, clock=clock).deliver_due("discord")

    [(_, message)] = send.sent
    assert ("delayed" in message.body) is late


async def test_expired_alert_is_dropped_with_a_log_line(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    clock = _Clock()
    send = _Channels(discord=[_DOWN])
    outbox = AlertOutbox(db, send, clock=clock)
    await outbox.submit(["discord"], _message())

    clock.advance(3 * 3600)
    await outbox.deliver_due("discord")

    assert send.count("discord") == 1
    assert (await _rows(db))[0]["status"] == "expired"
    assert "more than 2 hours old" in caplog.text


async def test_a_newer_alert_for_a_clip_replaces_the_waiting_one(
    db: ClipDatabase,
) -> None:
    clock = _Clock()
    send = _Channels(discord=[_DOWN, _DOWN, _DOWN])
    outbox = AlertOutbox(db, send, clock=clock)
    await outbox.submit(["discord"], _message("clip-1"))
    await outbox.submit(["discord"], _message("clip-2"))
    await outbox.submit(["discord"], _message("clip-1"))

    assert [r["clip_id"] for r in await _rows(db)] == ["clip-2", "clip-1"]


async def test_old_finished_rows_are_removed(db: ClipDatabase) -> None:
    clock = _Clock()
    outbox = AlertOutbox(db, _Channels(), clock=clock)
    await outbox.submit(["discord"], _message("old"))
    clock.advance(31 * 86400)
    await outbox.submit(["discord"], _message("new"))

    assert [r["clip_id"] for r in await _rows(db)] == ["new"]


async def test_switched_off_channel_drops_its_waiting_alert(db: ClipDatabase) -> None:
    clock = _Clock()
    announce = AsyncMock(return_value=True)
    send = _Channels(discord=[_DOWN, SWITCHED_OFF])
    outbox = AlertOutbox(db, send, announce=announce, clock=clock)
    await outbox.submit(["discord"], _message())
    clock.advance(60)
    await outbox.deliver_due("discord")

    assert (await _rows(db))[0]["status"] == "dropped"
    announce.assert_not_awaited()


# ----------------------------------------------------------------------
# When the database or a sender misbehaves
# ----------------------------------------------------------------------


async def test_alert_is_still_sent_without_a_database(
    caplog: pytest.LogCaptureFixture,
) -> None:
    send = _Channels(discord=[_DOWN])
    outbox = AlertOutbox(ClipDatabase("postgresql://unused"), send)
    await outbox.submit(["discord", "email"], _message())

    assert send.count("discord") == send.count("email") == 1
    assert "was lost" in caplog.text
    await outbox.deliver_due("discord")
    assert send.count("discord") == 1


async def test_database_errors_never_stop_an_alert(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    send = _Channels()
    outbox = AlertOutbox(db, send)
    with patch.object(db, "add_alert_delivery", AsyncMock(side_effect=OSError("db"))):
        await outbox.submit(["discord"], _message())
    assert "gets one attempt" in caplog.text

    with patch.object(
        db, "finish_alert_delivery", AsyncMock(side_effect=OSError("db"))
    ):
        await outbox.submit(["email"], _message())
    assert "Could not record" in caplog.text
    assert [c for c, _ in send.sent] == ["discord", "email"]


async def test_an_outcome_the_database_refused_is_recorded_on_the_next_sweep(
    db: ClipDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    send = _Channels(discord=[_DOWN, DELIVERED])
    outbox = AlertOutbox(db, send, clock=clock)

    away = True

    def unreliable(update: Callable[..., Awaitable[None]]) -> Any:
        async def attempt(*args: Any) -> None:
            if away:
                raise OSError("db")
            await update(*args)

        return attempt

    for name in ("reschedule_alert_delivery", "finish_alert_delivery"):
        monkeypatch.setattr(db, name, unreliable(getattr(db, name)))

    await outbox.submit(["discord"], _message())
    # Still away at the next sweep: kept, and nothing is sent twice.
    clock.advance(60)
    await outbox.deliver_due("discord")
    assert (await _rows(db))[0]["status"] == "sending"
    assert send.count("discord") == 1

    away = False
    await outbox.deliver_due("discord")
    assert await outbox.delivery_state("discord", ["clip-1"]) == "delivered"
    assert send.count("discord") == 2
    assert outbox._unsaved == {}


async def test_a_sender_that_raises_is_retried(db: ClipDatabase) -> None:
    send = AsyncMock(side_effect=RuntimeError("https://hooks.example/secret"))
    await AlertOutbox(db, send).submit(["discord"], _message())

    [row] = await _rows(db)
    assert row["status"] == "pending"
    assert row["last_error"] == "Unexpected error (RuntimeError)"


async def test_unreadable_saved_alert_is_dropped(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    now = datetime.now(UTC).isoformat()
    row_id = await db.add_alert_delivery("c", "discord", "not json", None, now)
    assert row_id is not None
    await db.reschedule_alert_delivery(row_id, 1, now, "x", now)
    send = _Channels()
    await AlertOutbox(db, send).deliver_due("discord")

    assert not send.sent
    assert (await _rows(db))[0]["status"] == "failed"
    assert "unreadable" in caplog.text


async def test_run_retries_each_channel_and_survives_errors(
    db: ClipDatabase,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(alert_outbox, "_SWEEP_SECONDS", 0.01)
    clock = _Clock()
    send = _Channels(discord=[_DOWN])
    outbox = AlertOutbox(db, send, clock=clock)
    await outbox.submit(["discord"], _message())
    clock.advance(60)

    real = db.claim_alert_delivery

    async def claim(channel: str, now: str) -> dict[str, Any] | None:
        if channel == "email":
            raise OSError("database is away")
        return await real(channel, now)

    monkeypatch.setattr(db, "claim_alert_delivery", claim)
    task = asyncio.create_task(outbox.run())
    for _ in range(200):
        if send.count("discord") == 2:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task

    assert send.count("discord") == 2
    assert "Could not retry Email alerts" in caplog.text


async def test_status_is_empty_without_a_database() -> None:
    db = ClipDatabase("postgresql://unused")
    assert await db.get_alert_delivery_status() == {}
    assert await db.claim_alert_delivery("discord", "now") is None
    assert await db.add_alert_delivery("c", "discord", "", None, "now") is None
    await db.reschedule_alert_delivery(1, 1, "now", "x", "now")
    await db.finish_alert_delivery(1, "failed", 1, "now")


async def test_status_reports_each_channel(db: ClipDatabase) -> None:
    clock = _Clock()
    send = _Channels(discord=[_DOWN, DELIVERED, _DOWN], email=[_REFUSED])
    outbox = AlertOutbox(db, send, clock=clock)
    await outbox.submit(["discord", "email"], _message("a"))
    clock.advance(60)
    await outbox.deliver_due("discord")
    delivered_at = clock.now.isoformat()
    clock.advance(60)
    await outbox.submit(["discord"], _message("b"))

    status = await db.get_alert_delivery_status()
    assert status["discord"] == {
        "pending": 1,
        "last_delivered_at": delivered_at,
        "last_error": _DOWN.error,
        "last_error_at": clock.now.isoformat(),
    }
    assert status["email"]["last_error"] == _REFUSED.error
    assert status["email"]["pending"] == 0


# ----------------------------------------------------------------------
# Telling Home Assistant
# ----------------------------------------------------------------------


async def test_a_channel_that_keeps_failing_is_announced_once(
    db: ClipDatabase,
) -> None:
    announce = AsyncMock(return_value=True)
    send = _Channels(discord=[_DOWN] * 4 + [DELIVERED, _REFUSED])
    outbox = AlertOutbox(db, send, announce=announce)

    for n in range(2):
        await outbox.submit(["discord"], _message(f"c{n}"))
    announce.assert_not_awaited()
    for n in range(2, 4):
        await outbox.submit(["discord"], _message(f"c{n}"))
    assert announce.await_count == 1
    text, _title, notification_id = announce.await_args_list[0].args
    assert "Discord alerts are failing: Could not connect" in text
    assert notification_id == "blink_alert_delivery_discord"

    # A success resets it, and a permanent failure is announced at once.
    await outbox.submit(["discord"], _message("c4"))
    await outbox.submit(["discord"], _message("c5"))
    assert announce.await_count == 2


async def test_an_announcement_that_fails_is_tried_again(db: ClipDatabase) -> None:
    announce = AsyncMock(side_effect=[False, True])
    outbox = AlertOutbox(db, _Channels(discord=[_REFUSED] * 3), announce=announce)
    for n in range(3):
        await outbox.submit(["discord"], _message(f"c{n}"))
    assert announce.await_count == 2


# ----------------------------------------------------------------------
# Which failures are worth another try
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "ok", "permanent"),
    [
        (204, True, False),
        (400, False, True),
        (401, False, True),
        (404, False, True),
        (408, False, False),
        (429, False, False),
        (500, False, False),
        (503, False, False),
    ],
)
def test_webhook_statuses(status: int, ok: bool, permanent: bool) -> None:
    outcome = webhook_status(status)
    assert (outcome.ok, outcome.permanent) == (ok, permanent)


@pytest.mark.parametrize(
    ("status", "ok", "permanent"),
    [
        (200, True, False),
        (201, True, False),
        (400, False, False),
        (401, False, True),
        (403, False, True),
        (502, False, False),
    ],
)
def test_home_assistant_statuses(status: int, ok: bool, permanent: bool) -> None:
    outcome = home_assistant_status(status)
    assert (outcome.ok, outcome.permanent) == (ok, permanent)


@pytest.mark.parametrize(
    ("exc", "permanent", "error"),
    [
        (aiohttp.InvalidURL("secret"), True, "not a valid URL"),
        (ValueError("secret"), True, "not a valid URL"),
        (TimeoutError(), False, "Timed out"),
        (aiohttp.ClientConnectionError("secret"), False, "ClientConnectionError"),
    ],
)
def test_request_failures(exc: Exception, permanent: bool, error: str) -> None:
    outcome = request_failure(exc)
    assert outcome.permanent is permanent
    assert error in outcome.error
    assert "secret" not in outcome.error


@pytest.mark.parametrize(
    ("exc", "permanent"),
    [
        (ImportError("secret"), True),
        (aiosmtplib.SMTPAuthenticationError(535, "secret"), True),
        (aiosmtplib.SMTPAuthenticationError(454, "secret"), False),
        (
            aiosmtplib.SMTPRecipientsRefused(
                [aiosmtplib.SMTPRecipientRefused(550, "secret", "a@b.c")]
            ),
            True,
        ),
        (
            aiosmtplib.SMTPRecipientsRefused(
                [aiosmtplib.SMTPRecipientRefused(451, "secret", "a@b.c")]
            ),
            False,
        ),
        (aiosmtplib.SMTPSenderRefused(553, "secret", "a@b.c"), True),
        (aiosmtplib.SMTPDataError(452, "secret"), False),
        (aiosmtplib.SMTPNotSupported("secret"), True),
        (aiosmtplib.SMTPConnectError("secret"), False),
        (aiosmtplib.SMTPServerDisconnected("secret"), False),
        (aiosmtplib.SMTPConnectTimeoutError("secret"), False),
        (ValueError("secret"), True),
        (OSError("secret"), False),
    ],
)
def test_email_failures(exc: Exception, permanent: bool) -> None:
    outcome = smtp_failure(exc)
    assert not outcome.ok
    assert outcome.permanent is permanent
    assert "secret" not in outcome.error


# ----------------------------------------------------------------------
# Through the real dispatcher
# ----------------------------------------------------------------------


def _result() -> AnalysisResult:
    return AnalysisResult(
        clip_id="clip-1",
        camera="Front",
        is_suspicious=True,
        confidence=0.9,
        summary="someone at the door",
        analyzed_at="2026-12-22T11:59:00+00:00",
        model="test",
        response_text="",
        frame_count=1,
        analysis_duration=1.0,
    )


async def test_dispatcher_retries_a_discord_outage(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    received: list[dict[str, Any]] = []
    answers = [503, 500, 204]

    async def hook(request: web.Request) -> web.Response:
        received.append(await request.json())
        return web.Response(status=answers.pop(0))

    app = web.Application()
    app.router.add_post("/hook/token", hook)
    async with TestServer(app) as server:
        dispatcher = NotificationDispatcher(
            discord_webhook_url=str(server.make_url("/hook/token")),
            discord_enabled=True,
        )
        clock = _Clock()
        outbox = AlertOutbox(db, dispatcher.deliver, clock=clock)
        dispatcher.attach_outbox(outbox)
        with caplog.at_level(logging.INFO):
            await dispatcher.dispatch(_result(), {"id": "clip-1"})
            for _ in range(5):
                clock.advance(600)
                await outbox.deliver_due("discord")
        await dispatcher.close()

    assert len(received) == 3
    assert "delayed" in received[2]["embeds"][0]["description"]
    assert (await _rows(db))[0]["status"] == "delivered"
    # Ours only: the stand-in server's access log names the path it was asked.
    assert not [
        r
        for r in caplog.records
        if r.name.startswith("blink_downloader") and "hook/token" in r.getMessage()
    ]


async def test_unparseable_webhook_is_permanent_and_stays_out_of_the_log(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    dispatcher = NotificationDispatcher(
        discord_webhook_url="not-a-url/secret-token", discord_enabled=True
    )
    dispatcher.attach_outbox(AlertOutbox(db, dispatcher.deliver))
    await dispatcher.dispatch(_result(), {"id": "clip-1"})
    await dispatcher.close()

    [row] = await _rows(db)
    assert row["status"] == "failed"
    assert "secret-token" not in row["last_error"] + caplog.text


async def test_deliver_says_when_a_channel_is_off_or_not_set_up() -> None:
    message = _message()
    off = NotificationDispatcher()
    on = NotificationDispatcher(
        mobile_app_enabled=True,
        smtp_enabled=True,
        discord_enabled=True,
        ha_notify_enabled=True,
    )
    for channel in alert_outbox.CHANNEL_LABELS:
        assert (await off.deliver(channel, message)).skipped
        outcome = await on.deliver(channel, message)
        assert outcome.permanent
        assert outcome.error.startswith("Not set up")


class _Response:
    def __init__(self, status: int) -> None:
        self.status = status

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None


class _Session:
    closed = False

    def __init__(self, *answers: int | Exception) -> None:
        self.answers = list(answers)

    def post(self, *_args: object, **_kwargs: object) -> _Response:
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Response(answer)

    async def close(self) -> None:
        return None


@pytest.mark.parametrize("channel", ["mobile", "ha"])
async def test_deliver_reports_what_home_assistant_said(channel: str) -> None:
    dispatcher = NotificationDispatcher(
        supervisor_token="t",
        mobile_app_target="mobile_app_phone",
        mobile_app_enabled=True,
        ha_notify_enabled=True,
    )
    session = _Session(200, 401, aiohttp.ClientConnectionError("x"))
    with patch.object(dispatcher, "_get_session", return_value=session):
        assert (await dispatcher.deliver(channel, _message())).ok
        assert (await dispatcher.deliver(channel, _message())).permanent
        outcome = await dispatcher.deliver(channel, _message())
    assert not outcome.ok
    assert not outcome.permanent


async def test_deliver_reports_what_the_mail_server_said() -> None:
    dispatcher = NotificationDispatcher(
        smtp_enabled=True, smtp_host="mail", smtp_recipients=["a@b.c"]
    )
    failures = [None, aiosmtplib.SMTPAuthenticationError(535, "no")]
    with patch("aiosmtplib.send", AsyncMock(side_effect=failures)):
        assert (await dispatcher.deliver("email", _message())).ok
        outcome = await dispatcher.deliver("email", _message())
    assert outcome.permanent
    assert outcome.error == "The mail server refused the login (535)"
