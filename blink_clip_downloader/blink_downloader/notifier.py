"""Home Assistant notification and event sender."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from .delivery import request_failure
from .log_text import loggable

_LOGGER = logging.getLogger(__name__)

# Internal HA Supervisor API on the isolated `hassio` Docker network — not
# exposed externally and does not terminate TLS, so http:// is correct here.
_HA_API = "http://supervisor/core/api"  # NOSONAR
_TIMEOUT = aiohttp.ClientTimeout(total=15)


def _server_only(url: str) -> str:
    """The scheme, host and port of *url*, which is all of it safe to log.

    A webhook's path, query and user name usually hold its secret.
    """
    try:
        parts = urlsplit(url)
        scheme, host, port = parts.scheme, parts.hostname, parts.port
    except ValueError:
        return "(unreadable address)"
    if not scheme or not host:
        return "(unreadable address)"
    if ":" in host:
        host = f"[{host}]"
    server = f"{scheme}://{host}" if port is None else f"{scheme}://{host}:{port}"
    return loggable(server)


class HANotifier:
    """Sends persistent notifications, events, and sensor updates to HA."""

    def __init__(
        self,
        supervisor_token: str,
        enabled: bool,
        title: str,
        webhook_url: str = "",
    ) -> None:
        self._token = supervisor_token
        self._enabled = enabled
        self._title = title
        self._webhook_url = webhook_url
        self._session: aiohttp.ClientSession | None = None

    @property
    def enabled(self) -> bool:
        """Whether routine notifications (``notify_ha``) are on."""
        return self._enabled

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def notify(self, message: str, title: str | None = None) -> bool:
        """Create a persistent notification in Home Assistant."""
        if not self._enabled or not self._token:
            return False
        return await self._post(
            f"{_HA_API}/services/persistent_notification/create",
            {"message": message, "title": title or self._title},
        )

    async def announce(self, message: str, title: str, notification_id: str) -> bool:
        """Create a persistent notification whatever ``notify_ha`` says.

        For the rare notice someone has to act on after an update, which
        should not depend on having opted in to a notification per clip.
        *notification_id* replaces an earlier copy instead of stacking.
        """
        if not self._token:
            return False
        return await self._post(
            f"{_HA_API}/services/persistent_notification/create",
            {"message": message, "title": title, "notification_id": notification_id},
        )

    async def dismiss(self, notification_id: str) -> bool:
        """Take down a persistent notification; harmless when there is none."""
        if not self._token:
            return False
        return await self._post(
            f"{_HA_API}/services/persistent_notification/dismiss",
            {"notification_id": notification_id},
        )

    async def fire_event(self, event_type: str, event_data: dict[str, Any]) -> bool:
        """Fire a custom HA event."""
        if not self._token:
            return False
        return await self._post(
            f"{_HA_API}/events/{event_type}",
            event_data,
        )

    async def update_sensor(
        self, entity_id: str, state: str, attributes: dict[str, Any]
    ) -> bool:
        """Write a virtual sensor state via the HA REST API."""
        if not self._token:
            return False
        return await self._post(
            f"{_HA_API}/states/{entity_id}",
            {"state": state, "attributes": attributes},
        )

    async def call_webhook(self, payload: dict[str, Any]) -> bool:
        """POST *payload* to the user-configured webhook URL (fire-and-forget)."""
        if not self._webhook_url:
            return False
        try:
            session = self._get_session()
            async with session.post(
                self._webhook_url,
                json=payload,
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status < 400:
                    return True
                _LOGGER.warning(
                    "Webhook %s returned HTTP %d",
                    _server_only(self._webhook_url),
                    resp.status,
                )
                return False
        # ValueError too: aiohttp raises it for a URL it cannot parse.
        except (aiohttp.ClientError, OSError, ValueError) as exc:
            # Not the exception's text, which can hold the webhook URL.
            _LOGGER.warning(
                "Webhook request to %s failed: %s",
                _server_only(self._webhook_url),
                request_failure(exc).error,
            )
            return False

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_session(self) -> aiohttp.ClientSession:
        # No default headers here: this session is shared with call_webhook(),
        # which posts to an arbitrary user-configured URL. The Supervisor
        # token is attached per-request in _post() instead, so it's only ever
        # sent to the HA API and never leaked to a third-party webhook.
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def _post(self, url: str, payload: dict[str, Any]) -> bool:
        try:
            session = self._get_session()
            async with session.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status in (200, 201):
                    return True
                _LOGGER.warning("POST %s returned HTTP %d", url, resp.status)
                return False
        # OSError as well as ClientError: a *total* timeout surfaces as the
        # builtin TimeoutError, which is an OSError and not a ClientError, so
        # ClientError alone let a slow Supervisor raise straight out of
        # notify() — aborting the rest of the poll cycle that called it.
        # notification_channels.py already catches the pair; this is the
        # module that did not.
        except (aiohttp.ClientError, OSError) as exc:
            _LOGGER.warning("Failed to POST %s: %s", url, exc)
            return False
