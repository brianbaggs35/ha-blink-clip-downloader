"""Sign-in failures: what may clear the saved session and what may not (BCD-149).

The real downloader and the real blinkpy run here; only Blink's side of HTTP is
faked, by a local server every Blink request is sent to.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from yarl import URL

from blink_downloader import downloader as downloader_module
from blink_downloader import sign_in
from blink_downloader.downloader import (
    AuthenticationError,
    BlinkDownloader,
    TwoFARequired,
)
from blink_downloader.sign_in import BlinkUnavailable

_SIGNIN_PAGE = (
    '<script id="oauth-args" type="application/json">{"csrf-token": "c"}</script>'
)


class FakeBlink:
    """Just enough of Blink's cloud to sign in to an account with no cameras."""

    def __init__(self) -> None:
        # Each of these makes one step answer with that status instead.
        self.everything: int | None = None
        self.refresh: int | None = None
        self.signin: int | None = None
        self.homescreen: int | None = None
        self.networks: int | None = None
        self.unreachable = False
        self.hang = False
        self.password_sign_ins = 0
        self.issued = 0

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self._outage])
        app.router.add_post("/oauth/token", self._token)
        app.router.add_get("/oauth/v2/authorize", self._authorize)
        app.router.add_get("/oauth/v2/signin", self._signin_page)
        app.router.add_post("/oauth/v2/signin", self._signin)
        app.router.add_get("/api/v1/users/tier_info", self._tier)
        app.router.add_get("/api/v3/accounts/42/homescreen", self._homescreen)
        app.router.add_get("/networks", self._networks)
        app.router.add_get("/api/v1/camera/usage", self._usage)
        return app

    @web.middleware
    async def _outage(self, request: web.Request, handler: Any) -> web.StreamResponse:
        if self.hang:
            await asyncio.sleep(30)
        if self.everything:
            return web.Response(status=self.everything, text="unavailable")
        return await handler(request)

    async def _token(self, request: web.Request) -> web.Response:
        form = await request.post()
        if form["grant_type"] == "refresh_token" and self.refresh:
            return web.json_response({"error": "invalid_grant"}, status=self.refresh)
        self.issued += 1
        return web.json_response(
            {
                "access_token": f"access-{self.issued}",
                "refresh_token": f"refresh-{self.issued}",
                "expires_in": 3600,
            }
        )

    async def _authorize(self, request: web.Request) -> web.Response:  # NOSONAR
        if "client_id" in request.query:
            return web.Response(text="ok")
        raise web.HTTPFound("https://blink.com/end?code=abc")

    async def _signin_page(self, _request: web.Request) -> web.Response:  # NOSONAR
        return web.Response(text=_SIGNIN_PAGE, content_type="text/html")

    async def _signin(self, _request: web.Request) -> web.Response:
        self.password_sign_ins += 1
        if self.signin:
            return web.json_response({"error": "unauthorized"}, status=self.signin)
        raise web.HTTPFound("/done")

    async def _tier(self, _request: web.Request) -> web.Response:  # NOSONAR
        return web.json_response({"tier": "u001", "account_id": 42})

    async def _homescreen(self, _request: web.Request) -> web.Response:  # NOSONAR
        if self.homescreen:
            return web.Response(status=self.homescreen, text="unavailable")
        return web.json_response({"owls": [], "doorbells": [], "sync_modules": []})

    async def _networks(self, _request: web.Request) -> web.Response:  # NOSONAR
        if self.networks:
            return web.json_response({"code": 101}, status=self.networks)
        return web.json_response({"summary": {}})

    async def _usage(self, _request: web.Request) -> web.Response:  # NOSONAR
        return web.json_response({"networks": []})


@pytest.fixture
async def blink(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FakeBlink]:
    """A fake Blink cloud that every request to a Blink host is sent to."""
    fake = FakeBlink()
    server = TestServer(fake.app())
    await server.start_server()
    original = aiohttp.ClientSession._request

    async def to_fake(session, method, url, **kwargs):
        target = URL(url)
        if (target.host or "").endswith((".blink.com", ".immedia-semi.com")):
            target = server.make_url(target.raw_path_qs)
            if fake.unreachable:
                # Nothing listens on port 1: a real connection failure.
                target = target.with_port(1)
            if fake.hang:
                kwargs["timeout"] = aiohttp.ClientTimeout(total=0.05)
        return await original(session, method, target, **kwargs)

    monkeypatch.setattr(aiohttp.ClientSession, "_request", to_fake)
    # blinkpy spaces repeated calls out by five seconds.
    monkeypatch.setattr("blinkpy.helpers.util.sleep", AsyncMock())
    yield fake
    await server.close()


@pytest.fixture
async def dl(base_config, blink: FakeBlink) -> AsyncIterator[BlinkDownloader]:
    subject = BlinkDownloader(base_config, MagicMock(), MagicMock())
    yield subject
    await subject.disconnect()


def _save_session() -> str:
    """Write a cached sign-in as an earlier run would have; return the text."""
    text = json.dumps(
        {
            "token": "access-old",
            "refresh_token": "refresh-old",
            "host": "u001.immedia-semi.com",
            "region_id": "u001",
            "account_id": 42,
        }
    )
    downloader_module.AUTH_FILE.write_text(text, encoding="utf-8")
    return text


def _saved_session() -> dict[str, Any]:
    return json.loads(downloader_module.AUTH_FILE.read_text(encoding="utf-8"))


def _outage(fake: FakeBlink, kind: str) -> None:
    if kind == "unreachable":
        fake.unreachable = True
    elif kind == "hang":
        fake.hang = True
    else:
        fake.everything = int(kind)


@pytest.mark.parametrize("kind", ["unreachable", "hang", "429", "500", "503"])
async def test_an_outage_keeps_the_saved_session(dl, blink, kind):
    saved = _save_session()
    _outage(blink, kind)

    with pytest.raises(BlinkUnavailable):
        await dl.connect()

    assert downloader_module.AUTH_FILE.read_text(encoding="utf-8") == saved
    assert blink.password_sign_ins == 0
    assert dl.auth_state == "error"
    assert "keeps trying" in dl.auth_message


@pytest.mark.parametrize("kind", ["unreachable", "hang", "429", "503"])
async def test_an_outage_at_a_first_sign_in_is_not_wrong_credentials(dl, blink, kind):
    _outage(blink, kind)

    with pytest.raises(BlinkUnavailable):
        await dl.connect()


async def test_the_saved_session_connects_once_blink_answers_again(dl, blink):
    _save_session()
    blink.everything = 503
    with pytest.raises(BlinkUnavailable):
        await dl.connect()

    blink.everything = None
    await dl.connect()

    assert dl.auth_state == "connected"
    assert blink.password_sign_ins == 0
    assert _saved_session()["refresh_token"] == "refresh-1"


@pytest.mark.parametrize("status", [429, 502])
async def test_a_busy_token_endpoint_does_not_cause_a_password_sign_in(
    dl, blink, status
):
    saved = _save_session()
    blink.refresh = status

    with pytest.raises(BlinkUnavailable, match=f"HTTP {status}"):
        await dl.connect()

    assert blink.password_sign_ins == 0
    assert downloader_module.AUTH_FILE.read_text(encoding="utf-8") == saved


@pytest.mark.parametrize("status", [400, 401])
async def test_a_refused_token_falls_back_to_the_password(dl, blink, status):
    _save_session()
    blink.refresh = status

    await dl.connect()

    assert dl.auth_state == "connected"
    assert blink.password_sign_ins == 1


@pytest.mark.parametrize("status", [200, 400, 401])
async def test_a_refused_password_clears_the_session_and_says_so(dl, blink, status):
    _save_session()
    blink.refresh = 400
    blink.signin = status

    with pytest.raises(AuthenticationError):
        await dl.connect()

    assert not downloader_module.AUTH_FILE.exists()
    assert "Check your Blink credentials" in dl.auth_message
    # Once with the saved session, once without it, and no more.
    assert blink.password_sign_ins == 2


@pytest.mark.parametrize("status", [403, 404])
async def test_a_blocked_sign_in_form_keeps_the_saved_session(dl, blink, status):
    saved = _save_session()
    blink.refresh = 400
    blink.signin = status

    with pytest.raises(BlinkUnavailable, match="could not be used"):
        await dl.connect()

    assert downloader_module.AUTH_FILE.read_text(encoding="utf-8") == saved


async def test_a_401_after_the_token_was_accepted_is_a_refusal(dl, blink):
    _save_session()
    blink.networks = 401

    with pytest.raises(AuthenticationError):
        await dl.connect()

    assert not downloader_module.AUTH_FILE.exists()


async def test_two_factor_authentication_is_still_asked_for(dl, blink):
    blink.signin = 412
    dl._config.two_fa_timeout = 0.05

    with pytest.raises(TwoFARequired):
        await dl.connect()

    assert blink.password_sign_ins == 1


async def test_a_renewed_token_is_saved_when_the_rest_of_the_setup_fails(dl, blink):
    """Blink replaces the refresh token on use, so the new one must not be lost."""
    _save_session()
    blink.homescreen = 503

    with pytest.raises(BlinkUnavailable, match="HTTP 503"):
        await dl.connect()

    assert _saved_session()["refresh_token"] == "refresh-1"


async def test_requests_outside_an_attempt_are_not_counted(blink):
    """Snapshots and Live View share the session while a reconnect runs."""
    blink.everything = 503
    async with aiohttp.ClientSession(trace_configs=[sign_in.trace_config()]) as session:

        async def other_request() -> None:
            async with session.get("https://rest-u001.immedia-semi.com/networks"):
                pass

        elsewhere = asyncio.create_task(other_request())
        with sign_in.watch() as attempt:
            await elsewhere
        assert attempt.problem == ""

        blink.unreachable = True
        with pytest.raises(aiohttp.ClientError):
            await other_request()
