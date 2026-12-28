"""The calls to Home Assistant Core whose answers are read.

For the camera entities: whether Core is running (and whether it has MQTT),
writing and removing states, and calling ``mqtt.publish``. For the alert
rules: who is home. All through Supervisor's proxy
with the add-on's own token. Apart from :class:`~blink_downloader.notifier.HANotifier`
because these answers are read, not only sent. Publishing through Core's
``mqtt.publish`` service means the add-on needs no broker address, no broker
password and no MQTT library of its own.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import aiohttp

from .alert_rules import Person

_LOGGER = logging.getLogger(__name__)

# Internal HA Supervisor API on the isolated `hassio` Docker network — not
# exposed externally and does not terminate TLS, so http:// is correct here.
_HA_API = "http://supervisor/core/api"  # NOSONAR
_TIMEOUT = aiohttp.ClientTimeout(total=10)


class HACoreClient:
    """A small, never-raising client for the parts of Core's REST API used here."""

    def __init__(self, supervisor_token: str, base_url: str = _HA_API) -> None:
        self._token = supervisor_token
        self._base = base_url
        self._session: aiohttp.ClientSession | None = None
        # A failing call is retried every few seconds, so only the first
        # failure of each is worth a warning. Kept per call: reading the
        # configuration still works while publishing to a broker fails.
        self._failing: set[str] = set()

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def running_components(self) -> set[str] | None:
        """The integrations Home Assistant has loaded.

        None while it cannot be asked or is still starting: a state written
        then could take an entity id away from an integration not yet loaded.
        """
        body = await self._request("GET", "/config")
        if not isinstance(body, dict) or body.get("state") != "RUNNING":
            return None
        return set(body.get("components") or [])

    async def people(self) -> list[Person] | None:
        """Every ``person`` entity with its name and state (``home``,
        ``not_home``, a zone's name), or None when it cannot be asked."""
        body = await self._request("GET", "/states")
        if not isinstance(body, list):
            return None
        people = []
        for state in body:
            if not isinstance(state, dict):
                continue
            entity_id = str(state.get("entity_id", ""))
            if not entity_id.startswith("person."):
                continue
            attributes = state.get("attributes")
            name = (
                attributes.get("friendly_name")
                if isinstance(attributes, dict)
                else None
            )
            people.append(
                Person(entity_id, str(name or entity_id), str(state.get("state", "")))
            )
        return sorted(people, key=lambda p: p.name.casefold())

    async def set_state(
        self, entity_id: str, state: str, attributes: Mapping[str, Any]
    ) -> bool:
        body = await self._request(
            "POST",
            f"/states/{entity_id}",
            {"state": state, "attributes": dict(attributes)},
        )
        return body is not None

    async def delete_state(self, entity_id: str) -> bool:
        """Remove a state. True when it is gone, including when it never was."""
        return (
            await self._request("DELETE", f"/states/{entity_id}", missing_ok=True)
            is not None
        )

    async def mqtt_publish(self, topic: str, payload: str, retain: bool = True) -> bool:
        body = await self._request(
            "POST",
            "/services/mqtt/publish",
            {"topic": topic, "payload": payload, "retain": retain, "qos": 1},
        )
        return body is not None

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        missing_ok: bool = False,
    ) -> Any:
        """The decoded answer, or None when the call failed."""
        if not self._token:
            return None
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        try:
            async with self._session.request(
                method,
                f"{self._base}{path}",
                json=payload,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status == 404 and missing_ok:
                    return {}
                if resp.status in (200, 201):
                    self._failing.discard(f"{method} {path}")
                    return await resp.json()
                self._report(f"HTTP {resp.status}", method, path)
                return None
        # OSError covers the builtin TimeoutError a total timeout raises, and
        # ValueError a body that is not JSON.
        except (aiohttp.ClientError, OSError, ValueError) as exc:
            self._report(type(exc).__name__, method, path)
            return None

    def _report(self, problem: str, method: str, path: str) -> None:
        call = f"{method} {path}"
        level = logging.DEBUG if call in self._failing else logging.WARNING
        self._failing.add(call)
        _LOGGER.log(level, "Home Assistant %s %s failed: %s", method, path, problem)
