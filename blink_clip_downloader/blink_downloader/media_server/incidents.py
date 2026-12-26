"""The Settings tab's incident grouping: one alert per incident."""

from __future__ import annotations

import asyncio
import logging

from aiohttp import web

from ..incidents import (
    IncidentSettings,
    IncidentSettingsError,
    load_settings,
    parse_settings,
    save_settings,
)
from .core import _MediaServerBase
from .support import _SETTINGS_WRITE_FAILED, _json_object

_LOGGER = logging.getLogger(__name__)

_ROUTE = "/api/settings/incidents"


class IncidentRoutesMixin(_MediaServerBase):
    """Reading and saving how alerts are grouped into incidents."""

    def _register_incident_routes(self, app: web.Application) -> None:
        """Register this area's routes on *app*."""
        app.router.add_get(_ROUTE, self._handle_incident_settings_get)
        app.router.add_put(_ROUTE, self._handle_incident_settings_put)

    def _incident_view(
        self, settings: IncidentSettings, load_failed: bool
    ) -> web.Response:
        dispatcher = self._notification_dispatcher
        return web.json_response(
            {
                "settings": settings.to_dict(),
                "load_failed": load_failed,
                "alerts_configured": bool(dispatcher and dispatcher.enabled_channels),
            }
        )

    async def _handle_incident_settings_get(
        self, _request: web.Request
    ) -> web.Response:
        return self._incident_view(*await asyncio.to_thread(load_settings))

    async def _handle_incident_settings_put(self, request: web.Request) -> web.Response:
        body = await _json_object(request)
        try:
            settings = parse_settings(body)
        except IncidentSettingsError as exc:
            raise web.HTTPBadRequest(text=exc.reason) from exc
        try:
            save_settings(settings)
        except OSError as exc:
            _LOGGER.exception("Could not save the incident settings")
            raise web.HTTPInternalServerError(text=_SETTINGS_WRITE_FAILED) from exc
        return self._incident_view(settings, False)
