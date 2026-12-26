"""The Biometrics page's *Detection settings* window: how a recognized face may
clear a clip, and when a flag or an alert is raised.

The settings and their stored form are in
:mod:`blink_downloader.detection_settings`; app.py hands in what the add-on
options say and what applies a change to the running analysis. Never reachable
with the access token (``access_control.TOKEN_ROUTES``): it decides what gets
flagged.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiohttp import web

from ..detection_settings import (
    MAX_FACE_SIGHTINGS,
    PROBLEM_TEXT,
    DetectionSettings,
    SettingsError,
    effective,
    parse_changes,
    read_overrides,
    save_changes,
)
from .core import _MediaServerBase
from .support import _SETTINGS_WRITE_FAILED, _json_object

_LOGGER = logging.getLogger(__name__)


class DetectionSettingsRoutesMixin(_MediaServerBase):
    """``GET`` and ``PUT`` ``/api/ai/detection-settings``."""

    def _add_detection_settings_routes(self, app: web.Application) -> None:
        app.router.add_get(
            "/api/ai/detection-settings", self._handle_detection_settings_get
        )
        app.router.add_put(
            "/api/ai/detection-settings", self._handle_detection_settings_put
        )

    def _current_detection_settings(self) -> DetectionSettings:
        return effective(self._detection.defaults, read_overrides())

    def _detection_settings_payload(self) -> dict[str, Any]:
        overrides = read_overrides()
        return {
            "settings": effective(self._detection.defaults, overrides).as_dict(),
            "defaults": self._detection.defaults.as_dict(),
            "changed": sorted(overrides),
            "max_face_sightings": MAX_FACE_SIGHTINGS,
            "face_recognition_enabled": self._face_recognition_enabled,
            "analysis_enabled": self._analyzer is not None,
            "object_detection_enabled": self._detection.object_detection_enabled,
            "routine_door_blockers": self._detection.routine_door_blockers,
        }

    async def _handle_detection_settings_get(
        self, _request: web.Request
    ) -> web.Response:
        # Off the event loop: the payload reads the settings file.
        payload = await asyncio.to_thread(self._detection_settings_payload)
        return web.json_response(payload)

    async def _handle_detection_settings_put(
        self, request: web.Request
    ) -> web.Response:
        """Change some settings; ``null`` follows the add-on options again."""
        body = await _json_object(request)
        try:
            changes = parse_changes(body)
        except SettingsError as exc:
            text = PROBLEM_TEXT.get(exc.setting, "Unknown setting")
            raise web.HTTPBadRequest(text=text) from exc
        try:
            overrides = save_changes(self._detection.defaults, changes)
        except OSError as exc:
            _LOGGER.warning("Could not save the detection settings: %s", exc)
            raise web.HTTPInternalServerError(text=_SETTINGS_WRITE_FAILED) from exc
        self._detection.apply(effective(self._detection.defaults, overrides))
        return web.json_response(self._detection_settings_payload())
