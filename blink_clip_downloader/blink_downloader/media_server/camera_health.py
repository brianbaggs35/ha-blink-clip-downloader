"""The Status tab's camera health card: who is offline or has weak Wi-Fi."""

from __future__ import annotations

from aiohttp import web

from .core import _MediaServerBase


class CameraHealthRoutesMixin(_MediaServerBase):
    """Each camera's and Sync Module's health."""

    def _register_camerahealth_routes(self, app: web.Application) -> None:
        """Register this area's routes on *app*."""
        app.router.add_get("/api/camera-health", self._handle_camera_health)

    async def _handle_camera_health(  # NOSONAR
        self, _request: web.Request
    ) -> web.Response:
        """What the watcher (camera_health.py) sees now; empty without one."""
        if self._get_camera_health is None:
            return web.json_response(
                {"alerts_enabled": False, "wait_minutes": 0, "devices": []}
            )
        return web.json_response(self._get_camera_health())
