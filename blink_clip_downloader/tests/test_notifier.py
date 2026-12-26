"""Tests for blink_downloader.notifier."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from blink_downloader.notifier import HANotifier

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_mock_resp(status: int = 200):
    resp = AsyncMock()
    resp.status = status
    resp.__aenter__ = AsyncMock(return_value=resp)
    resp.__aexit__ = AsyncMock(return_value=False)
    return resp


def _make_mock_session(resp):
    session = MagicMock()
    session.post = MagicMock(return_value=resp)
    session.closed = False
    return session


# ---------------------------------------------------------------------------
# notify
# ---------------------------------------------------------------------------


async def test_notify_success():
    notifier = HANotifier("tok", enabled=True, title="Test")
    resp = _make_mock_resp(200)
    notifier._session = _make_mock_session(resp)

    result = await notifier.notify("Hello world")

    assert result is True
    notifier._session.post.assert_called_once()
    url = notifier._session.post.call_args[0][0]
    assert "persistent_notification" in url


async def test_notify_disabled_returns_false():
    notifier = HANotifier("tok", enabled=False, title="T")
    result = await notifier.notify("msg")
    assert result is False


def test_enabled_reports_notify_ha():
    assert HANotifier("tok", enabled=False, title="T").enabled is False


async def test_notify_no_token_returns_false():
    notifier = HANotifier("", enabled=True, title="T")
    result = await notifier.notify("msg")
    assert result is False


async def test_notify_http_error_returns_false():
    notifier = HANotifier("tok", enabled=True, title="T")
    resp = _make_mock_resp(500)
    notifier._session = _make_mock_session(resp)
    result = await notifier.notify("msg")
    assert result is False


async def test_notify_client_error_returns_false():
    notifier = HANotifier("tok", enabled=True, title="T")
    session = MagicMock()
    session.post = MagicMock(side_effect=aiohttp.ClientError("refused"))
    session.closed = False
    notifier._session = session
    result = await notifier.notify("msg")
    assert result is False


async def test_notify_survives_a_supervisor_timeout():
    """A *total* timeout is the builtin TimeoutError — an OSError, not an
    aiohttp.ClientError — so catching ClientError alone let a slow
    Supervisor raise out of notify() and abort the poll cycle that called
    it."""
    notifier = HANotifier("tok", enabled=True, title="T")
    session = MagicMock()
    session.post = MagicMock(side_effect=TimeoutError("too slow"))
    session.closed = False
    notifier._session = session
    assert await notifier.notify("msg") is False


async def test_webhook_survives_a_timeout():
    notifier = HANotifier("tok", enabled=True, title="T", webhook_url="https://x/y")
    session = MagicMock()
    session.post = MagicMock(side_effect=TimeoutError("too slow"))
    session.closed = False
    notifier._session = session
    assert await notifier.call_webhook({}) is False


async def test_notify_uses_custom_title():
    notifier = HANotifier("tok", enabled=True, title="Default")
    resp = _make_mock_resp(200)
    session = _make_mock_session(resp)
    notifier._session = session

    await notifier.notify("msg", title="Override")

    payload = session.post.call_args[1]["json"]
    assert payload["title"] == "Override"


async def test_notify_falls_back_to_default_title():
    notifier = HANotifier("tok", enabled=True, title="Default Title")
    resp = _make_mock_resp(200)
    session = _make_mock_session(resp)
    notifier._session = session

    await notifier.notify("msg")

    payload = session.post.call_args[1]["json"]
    assert payload["title"] == "Default Title"


# ---------------------------------------------------------------------------
# fire_event
# ---------------------------------------------------------------------------


async def test_fire_event_success():
    notifier = HANotifier("tok", enabled=True, title="T")
    resp = _make_mock_resp(200)
    notifier._session = _make_mock_session(resp)

    result = await notifier.fire_event("blink_clip_downloaded", {"id": "123"})

    assert result is True
    url = notifier._session.post.call_args[0][0]
    assert "blink_clip_downloaded" in url


async def test_fire_event_no_token():
    notifier = HANotifier("", enabled=True, title="T")
    result = await notifier.fire_event("event", {})
    assert result is False


# ---------------------------------------------------------------------------
# update_sensor
# ---------------------------------------------------------------------------


async def test_update_sensor_success():
    notifier = HANotifier("tok", enabled=True, title="T")
    resp = _make_mock_resp(201)
    notifier._session = _make_mock_session(resp)

    result = await notifier.update_sensor(
        "sensor.blink_status", "42", {"unit": "clips"}
    )
    assert result is True


# ---------------------------------------------------------------------------
# call_webhook
# ---------------------------------------------------------------------------


async def test_call_webhook_success():
    notifier = HANotifier(
        "tok", enabled=True, title="T", webhook_url="https://hook.test/clip"
    )
    resp = _make_mock_resp(200)
    notifier._session = _make_mock_session(resp)

    result = await notifier.call_webhook({"clip_id": "1", "camera": "Front"})
    assert result is True


async def test_call_webhook_no_url():
    notifier = HANotifier("tok", enabled=True, title="T", webhook_url="")
    result = await notifier.call_webhook({"x": 1})
    assert result is False


async def test_call_webhook_http_error():
    notifier = HANotifier(
        "tok", enabled=True, title="T", webhook_url="https://bad.host/"
    )
    session = MagicMock()
    session.post = MagicMock(side_effect=aiohttp.ClientError("refused"))
    session.closed = False
    notifier._session = session

    result = await notifier.call_webhook({})
    assert result is False


# ---------------------------------------------------------------------------
# Session management
# ---------------------------------------------------------------------------


async def test_session_reused_across_calls():
    notifier = HANotifier("tok", enabled=True, title="T")
    resp = _make_mock_resp(200)
    notifier._session = _make_mock_session(resp)

    await notifier.notify("a")
    await notifier.notify("b")
    # Both calls used the same session object
    assert notifier._session.post.call_count == 2


async def test_close_closes_session():
    notifier = HANotifier("tok", enabled=True, title="T")
    mock_session = AsyncMock()
    mock_session.closed = False
    notifier._session = mock_session

    await notifier.close()
    mock_session.close.assert_awaited_once()


# ---------------------------------------------------------------------------
# Coverage: close() with no session ever opened (line 39)
# ---------------------------------------------------------------------------


async def test_close_with_no_session_is_a_noop():
    notifier = HANotifier("tok", enabled=True, title="T")
    await notifier.close()  # must not raise


# ---------------------------------------------------------------------------
# Coverage: update_sensor with no token (line 67)
# ---------------------------------------------------------------------------


async def test_update_sensor_no_token():
    notifier = HANotifier("", enabled=True, title="T")
    result = await notifier.update_sensor("sensor.blink_status", "42", {})
    assert result is False


# ---------------------------------------------------------------------------
# Security: the Supervisor token must never be sent to the user-configured
# webhook URL, only to the HA API itself.
# ---------------------------------------------------------------------------


async def test_post_attaches_authorization_header():
    notifier = HANotifier("secret-token", enabled=True, title="T")
    resp = _make_mock_resp(200)
    notifier._session = _make_mock_session(resp)

    await notifier.notify("Hello world")

    headers = notifier._session.post.call_args.kwargs["headers"]
    assert headers == {"Authorization": "Bearer secret-token"}


async def test_call_webhook_does_not_attach_authorization_header():
    notifier = HANotifier(
        "secret-token", enabled=True, title="T", webhook_url="https://hook.test/"
    )
    resp = _make_mock_resp(200)
    notifier._session = _make_mock_session(resp)

    await notifier.call_webhook({"data": 1})

    _, kwargs = notifier._session.post.call_args
    assert "headers" not in kwargs


# ---------------------------------------------------------------------------
# Coverage: call_webhook with HTTP 400+ response (lines 86-89)
# ---------------------------------------------------------------------------


async def test_call_webhook_http_400():
    notifier = HANotifier(
        "tok", enabled=True, title="T", webhook_url="https://hook.test/"
    )
    resp = _make_mock_resp(400)
    notifier._session = _make_mock_session(resp)
    result = await notifier.call_webhook({"data": 1})
    assert result is False


async def test_call_webhook_http_500():
    notifier = HANotifier(
        "tok", enabled=True, title="T", webhook_url="https://hook.test/"
    )
    resp = _make_mock_resp(500)
    notifier._session = _make_mock_session(resp)
    result = await notifier.call_webhook({})
    assert result is False


# ---------------------------------------------------------------------------
# Coverage: _get_session creates ClientSession when _session is None (line 100)
# ---------------------------------------------------------------------------


async def test_get_session_creates_session_when_none():
    from unittest.mock import patch

    notifier = HANotifier("mytoken", enabled=True, title="T")
    mock_session = MagicMock()
    with patch(
        "blink_downloader.notifier.aiohttp.ClientSession", return_value=mock_session
    ) as MockCS:
        session = notifier._get_session()
    MockCS.assert_called_once_with()
    assert session is mock_session


# ---------------------------------------------------------------------------
# announce
# ---------------------------------------------------------------------------


async def test_announce_ignores_notify_ha_and_carries_an_id():
    """A notice someone must act on is not gated on per-clip notifications,
    and reposting it replaces the earlier copy rather than stacking."""
    notifier = HANotifier("tok", enabled=False, title="Test")
    resp = _make_mock_resp(200)
    notifier._session = _make_mock_session(resp)

    assert await notifier.announce("Body", title="Heads up", notification_id="x_1")

    url = notifier._session.post.call_args[0][0]
    assert url.endswith("/services/persistent_notification/create")
    assert notifier._session.post.call_args.kwargs["json"] == {
        "message": "Body",
        "title": "Heads up",
        "notification_id": "x_1",
    }


async def test_announce_without_a_token_returns_false():
    notifier = HANotifier("", enabled=True, title="Test")
    assert await notifier.announce("Body", title="T", notification_id="x") is False


# ---------------------------------------------------------------------------
# dismiss
# ---------------------------------------------------------------------------


async def test_dismiss_takes_down_the_notification_by_id():
    notifier = HANotifier("tok", enabled=False, title="Test")
    notifier._session = _make_mock_session(_make_mock_resp(200))

    assert await notifier.dismiss("x_1")

    url = notifier._session.post.call_args[0][0]
    assert url.endswith("/services/persistent_notification/dismiss")
    assert notifier._session.post.call_args.kwargs["json"] == {"notification_id": "x_1"}


async def test_dismiss_without_a_token_returns_false():
    notifier = HANotifier("", enabled=True, title="Test")
    assert await notifier.dismiss("x") is False


# ---------------------------------------------------------------------------
# A webhook URL usually holds a secret: only its server is logged (BCD-172).
# ---------------------------------------------------------------------------

_SECRET_URL = "https://user:hunter2@hook.test:8443/api/webhook/s3cret?token=t0ken"
_SECRETS = ("hunter2", "s3cret", "t0ken", "/api/webhook")


def _webhook_that(url: str, **post: Any) -> HANotifier:
    notifier = HANotifier("tok", enabled=True, title="T", webhook_url=url)
    session = MagicMock()
    session.post = MagicMock(**post)
    session.closed = False
    notifier._session = session
    return notifier


async def test_webhook_error_status_logs_only_the_server(caplog):
    notifier = _webhook_that(
        _SECRET_URL, return_value=_make_mock_session(_make_mock_resp(500)).post()
    )

    assert await notifier.call_webhook({}) is False
    assert caplog.messages == ["Webhook https://hook.test:8443 returned HTTP 500"]
    assert not any(secret in caplog.text for secret in _SECRETS)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (
            aiohttp.ClientError(f"Cannot connect to {_SECRET_URL}"),
            "Could not connect (ClientError)",
        ),
        (aiohttp.InvalidURL(_SECRET_URL), "The address is not a valid URL"),
        (ValueError(_SECRET_URL), "The address is not a valid URL"),
        (TimeoutError(_SECRET_URL), "Timed out waiting for an answer"),
    ],
)
async def test_webhook_failure_logs_no_exception_text(caplog, error, reason):
    notifier = _webhook_that(_SECRET_URL, side_effect=error)

    assert await notifier.call_webhook({}) is False
    assert caplog.messages == [
        f"Webhook request to https://hook.test:8443 failed: {reason}"
    ]
    assert not any(secret in caplog.text for secret in _SECRETS)


@pytest.mark.parametrize(
    ("url", "server"),
    [
        ("http://[fd00::1]/hook/s3cret", "http://[fd00::1]"),
        ("http://hook.test/s3cret", "http://hook.test"),
        ("s3cret-without-a-scheme", "(unreadable address)"),
        ("http://hook.test:s3cret/", "(unreadable address)"),
    ],
)
async def test_webhook_server_of_any_address(caplog, url, server):
    notifier = _webhook_that(url, side_effect=aiohttp.ClientError())

    assert await notifier.call_webhook({}) is False
    assert caplog.messages == [
        f"Webhook request to {server} failed: Could not connect (ClientError)"
    ]


async def test_webhook_url_aiohttp_cannot_parse_is_reported_not_raised(caplog):
    notifier = HANotifier(
        "tok", enabled=True, title="T", webhook_url="http://hook.test:s3cret/path"
    )
    try:
        assert await notifier.call_webhook({}) is False
    finally:
        await notifier.close()
    assert "s3cret" not in caplog.text
