"""What one attempt to send an alert came to, and whether to try again.

``notification_channels.py`` turns every send into a :class:`Delivery` with
these; ``alert_outbox.py`` decides from it whether the alert is retried.

A failure's ``error`` is built from an exception's *class* and a status code
only, never its text: it is stored and shown in the web UI, and an HTTP
client's message can carry the webhook URL it was posting to.
"""

from __future__ import annotations

from dataclasses import dataclass

import aiohttp

# Request Timeout, Too Early, Too Many Requests: the server asking for later.
_TRY_LATER_STATUSES = frozenset({408, 425, 429})
_REFUSED_STATUSES = frozenset({401, 403})


@dataclass(frozen=True)
class Delivery:
    """The outcome of one attempt to send an alert through one channel."""

    ok: bool = False
    #: Why it failed, safe to store and show: no URL, no password.
    error: str = ""
    #: Trying again cannot help (a bad webhook, a refused login).
    permanent: bool = False
    #: The channel is switched off, so there was nothing to send.
    skipped: bool = False
    #: The HTTP status, when a server answered at all.
    status: int | None = None


DELIVERED = Delivery(ok=True)
SWITCHED_OFF = Delivery(skipped=True)


def not_set_up(what: str) -> Delivery:
    """A channel that is switched on but lacks a setting it needs."""
    return Delivery(error=f"Not set up: {what}", permanent=True)


def webhook_status(status: int) -> Delivery:
    """A webhook's answer: most 4xx mean the webhook itself is wrong."""
    if status < 400:
        return Delivery(ok=True, status=status)
    return Delivery(
        error=f"The server answered HTTP {status}",
        permanent=status < 500 and status not in _TRY_LATER_STATUSES,
        status=status,
    )


def home_assistant_status(status: int) -> Delivery:
    """Home Assistant's answer to a service call.

    Only a refused token is permanent. Core also answers 400 for a notify
    service it does not have *yet* — the companion app's is missing for a
    moment after a restart — so a 400 is tried again like any other.
    """
    if status in (200, 201):
        return Delivery(ok=True, status=status)
    return Delivery(
        error=f"Home Assistant answered HTTP {status}",
        permanent=status in _REFUSED_STATUSES,
        status=status,
    )


def request_failure(exc: BaseException) -> Delivery:
    """A request no server answered: only a malformed address is permanent."""
    if isinstance(exc, (aiohttp.InvalidURL, ValueError)):
        return Delivery(error="The address is not a valid URL", permanent=True)
    if isinstance(exc, TimeoutError):
        return Delivery(error="Timed out waiting for an answer")
    return Delivery(error=f"Could not connect ({type(exc).__name__})")


def smtp_failure(exc: BaseException) -> Delivery:
    """A failed email: SMTP's own 5xx codes mean "do not ask again"."""
    if isinstance(exc, ImportError):
        return Delivery(error="Email support is not installed", permanent=True)
    import aiosmtplib

    if isinstance(exc, aiosmtplib.SMTPRecipientsRefused):
        codes = [refused.code for refused in exc.recipients]
        return Delivery(
            error="The mail server refused every recipient",
            permanent=bool(codes) and min(codes) >= 500,
        )
    if isinstance(exc, aiosmtplib.SMTPNotSupported):
        return Delivery(
            error="The mail server does not support what is needed to sign in",
            permanent=True,
        )
    if isinstance(exc, aiosmtplib.SMTPAuthenticationError):
        return Delivery(
            error=f"The mail server refused the login ({exc.code})",
            permanent=exc.code >= 500,
        )
    if isinstance(exc, aiosmtplib.SMTPResponseException):
        return Delivery(
            error=f"The mail server answered {exc.code}", permanent=exc.code >= 500
        )
    if isinstance(exc, ValueError):
        return Delivery(error="The email settings are not valid", permanent=True)
    return Delivery(error=f"Could not reach the mail server ({type(exc).__name__})")
