"""Telling a refused Blink sign-in from one that could not be completed.

blinkpy reports both the same way (``start()`` returns False), so this watches
the answers the sign-in got over HTTP. Only a refusal may clear the saved
session or stop the add-on from trying again: a network blip or a Blink outage
must do neither (BCD-149).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from types import SimpleNamespace
from urllib.parse import urlsplit

import aiohttp
from blinkpy import api
from blinkpy.auth import Auth

# Answers that say nothing about the account: try again later.
_TRANSIENT_STATUSES = frozenset({408, 425, 429})
# Answers to the password form that mean the credentials were not accepted. A
# success redirects, and two-factor authentication answers 412 (or a 202 that
# blinkpy recognises and raises before this is ever consulted).
_REFUSED_STATUSES = frozenset({200, 202, 400, 401})

_UNUSABLE_ANSWER = "Blink's answer could not be used"


class BlinkUnavailable(Exception):
    """Blink could not be reached or did not answer properly; try again later."""


class BlinkUnavailableAfterCode(BlinkUnavailable):
    """The same, after Blink had accepted a 2FA code, so none is wanted now."""


@dataclass
class SignInAttempt:
    """What one sign-in attempt was told."""

    refused: bool = False
    """Blink turned the credentials or the session down."""
    problem: str = ""
    """The first answer (or lack of one) that may well be different later."""

    def note_status(self, method: str, path: str, status: int) -> None:
        """Record the status of one HTTP answer."""
        if status in _TRANSIENT_STATUSES or status >= 500:
            self.problem = self.problem or f"HTTP {status}"
        elif (
            method == "POST"
            and path == urlsplit(api.OAUTH_SIGNIN_URL).path
            and status in _REFUSED_STATUSES
        ):
            self.refused = True

    def note_error(self, error: BaseException) -> None:
        """Record a request that got no answer at all."""
        self.problem = self.problem or type(error).__name__

    def describe(self) -> str:
        """Why the attempt could not be completed, for the log."""
        return self.problem or _UNUSABLE_ANSWER


# Set only inside watch(). Requests made by other tasks sharing the HTTP
# session during a reconnect (snapshots, Live View) do not see it.
_ATTEMPT: ContextVar[SignInAttempt | None] = ContextVar(
    "blink_sign_in_attempt", default=None
)


@contextmanager
def watch() -> Iterator[SignInAttempt]:
    """Collect the answers given to the requests made inside this block."""
    attempt = SignInAttempt()
    token = _ATTEMPT.set(attempt)
    try:
        yield attempt
    finally:
        _ATTEMPT.reset(token)


# aiohttp only takes coroutines as trace signal handlers, hence the two
# ``async`` functions with nothing to await.
async def _on_request_end(  # NOSONAR
    _session: aiohttp.ClientSession,
    _context: SimpleNamespace,
    params: aiohttp.TraceRequestEndParams,
) -> None:
    attempt = _ATTEMPT.get()
    if attempt is not None:
        attempt.note_status(params.method, params.url.path, params.response.status)


async def _on_request_exception(  # NOSONAR
    _session: aiohttp.ClientSession,
    _context: SimpleNamespace,
    params: aiohttp.TraceRequestExceptionParams,
) -> None:
    attempt = _ATTEMPT.get()
    if attempt is not None:
        attempt.note_error(params.exception)


def trace_config() -> aiohttp.TraceConfig:
    """Return the hooks the Blink HTTP session needs for watch() to work."""
    config = aiohttp.TraceConfig()
    config.on_request_end.append(_on_request_end)
    config.on_request_exception.append(_on_request_exception)
    return config


class SignInAuth(Auth):
    """blinkpy's Auth, without a password sign-in after a passing failure.

    blinkpy falls back to the full password login whenever the token refresh
    fails for any reason. If Blink was merely busy or unreachable, the saved
    token is still good: sending the password then only invites a lockout or a
    needless two-factor code.
    """

    async def _oauth_login_flow(self) -> bool:
        attempt = _ATTEMPT.get()
        if attempt is not None and attempt.problem:
            return False
        return await super()._oauth_login_flow()
