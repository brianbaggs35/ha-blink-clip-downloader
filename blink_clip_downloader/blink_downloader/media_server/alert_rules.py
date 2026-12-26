"""The Settings tab's alert rules: quiet hours, home/away and mutes."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict
from typing import Any

from aiohttp import web

from ..alert_rules import ALL_CAMERAS, MAX_MUTE_MINUTES, RulesError, parse_rules
from ..alert_rules import AlertRules as AlertRulesService
from .core import _MediaServerBase
from .support import _SETTINGS_WRITE_FAILED, _json_object

_LOGGER = logging.getLogger(__name__)

_RULES_ROUTE = "/api/settings/alert-rules"
_MUTES_ROUTE = "/api/settings/alert-mutes"
_NOT_AVAILABLE = "Alert rules are not available"
_BAD_MUTE = f"Choose how long to mute, from 0 to {MAX_MUTE_MINUTES} minutes"


class AlertRulesRoutesMixin(_MediaServerBase):
    """Reading and saving the alert rules, and muting cameras."""

    def _register_alert_rules_routes(self, app: web.Application) -> None:
        """Register this area's routes on *app*."""
        app.router.add_get(_RULES_ROUTE, self._handle_alert_rules_get)
        app.router.add_put(_RULES_ROUTE, self._handle_alert_rules_put)
        app.router.add_get(_MUTES_ROUTE, self._handle_alert_mutes_get)
        app.router.add_put(_MUTES_ROUTE, self._handle_alert_mutes_put)

    def _require_alert_rules(self) -> AlertRulesService:
        if self._alert_rules is None:
            raise web.HTTPServiceUnavailable(text=_NOT_AVAILABLE)
        return self._alert_rules

    async def _alert_camera_names(self, ruled: list[str]) -> list[str]:
        """The cameras to offer a rule for: those on the account (or in the
        clip library while Blink is not connected), and any that has a rule."""
        live = [
            str(n)
            for n in (self._list_camera_names() if self._list_camera_names else [])
        ]
        known = live or [c["camera"] for c in await self._db.get_camera_stats()]
        names: dict[str, str] = {}
        for name in (*known, *ruled):
            names.setdefault(name.casefold(), name)
        return sorted(names.values(), key=str.casefold)

    async def _alert_rules_view(self, service: AlertRulesService) -> dict[str, Any]:
        rules, load_failed = service.load()
        people = await service.people()
        now = service.now()
        dispatcher = self._notification_dispatcher
        return {
            "available": True,
            "rules": rules.to_dict(),
            "load_failed": load_failed,
            "cameras": await self._alert_camera_names(list(rules.cameras)),
            "people": None if people is None else [asdict(p) for p in people],
            "mutes": service.mutes(),
            "held": service.held(),
            "severity_available": service.severity_available,
            "clock": {"now": now.strftime("%H:%M"), "timezone": now.tzname() or ""},
            "alerts_configured": bool(dispatcher and dispatcher.enabled_channels),
            "mute_button": bool(dispatcher and dispatcher.offers_phone_buttons),
        }

    async def _handle_alert_rules_get(self, _request: web.Request) -> web.Response:
        if self._alert_rules is None:
            return web.json_response({"available": False})
        return web.json_response(await self._alert_rules_view(self._alert_rules))

    async def _handle_alert_rules_put(self, request: web.Request) -> web.Response:
        service = self._require_alert_rules()
        body = await _json_object(request)
        try:
            rules = parse_rules(body)
        except RulesError as exc:
            raise web.HTTPBadRequest(text=exc.reason) from exc
        try:
            service.save(rules)
        except OSError as exc:
            _LOGGER.exception("Could not save the alert rules")
            raise web.HTTPInternalServerError(text=_SETTINGS_WRITE_FAILED) from exc
        return web.json_response(await self._alert_rules_view(service))

    async def _handle_alert_mutes_get(self, _request: web.Request) -> web.Response:
        """The running mutes alone, for the banner every tab shows."""
        service = self._alert_rules
        mutes = await asyncio.to_thread(service.mutes) if service else []
        return web.json_response({"mutes": mutes})

    async def _handle_alert_mutes_put(self, request: web.Request) -> web.Response:
        service = self._require_alert_rules()
        body = await _json_object(request)
        camera = body.get("camera", ALL_CAMERAS)
        minutes = body.get("minutes")
        if (
            not isinstance(camera, str)
            or len(camera) > 100
            or not isinstance(minutes, int)
            or isinstance(minutes, bool)
            or not 0 <= minutes <= MAX_MUTE_MINUTES
        ):
            raise web.HTTPBadRequest(text=_BAD_MUTE)
        try:
            service.mute(camera, minutes)
        except OSError as exc:
            _LOGGER.exception("Could not save the alert mute")
            raise web.HTTPInternalServerError(text=_SETTINGS_WRITE_FAILED) from exc
        return web.json_response({"mutes": service.mutes()})
