"""The Dashboard tab's API: the library figures behind its tiles and charts.

Everything else on that tab (cameras, batteries, the AI budget, whether the
system is armed) comes from the endpoints of the tabs that own it.
"""

from __future__ import annotations

from aiohttp import web

from .core import _MediaServerBase


class DashboardRoutesMixin(_MediaServerBase):
    """Clip counts for today, the past week and the past 24 hours."""

    def _register_dashboard_routes(self, app: web.Application) -> None:
        """Register this area's routes on *app*."""
        app.router.add_get("/api/dashboard", self._handle_dashboard)

    async def _handle_dashboard(self, _request: web.Request) -> web.Response:
        return web.json_response(await self._db.get_dashboard())
