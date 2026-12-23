"""The Storage tab's "Protected clips" card."""

from __future__ import annotations

from aiohttp import web

from .core import _MediaServerBase


class ProtectionRoutesMixin(_MediaServerBase):
    """What cleanup keeps, and what happens at the storage limit."""

    def _register_protection_routes(self, app: web.Application) -> None:
        """Register this area's routes on *app*."""
        app.router.add_get("/api/storage/protection", self._handle_protection)

    async def _handle_protection(self, _request: web.Request) -> web.Response:
        """Protected clips and the settings behind them.

        ``available`` is false without the clip library or the protection
        service: nothing is marked as starred or suspicious then.
        """
        if self._clip_protection is None:
            return web.json_response({"available": False})
        return web.json_response(await self._clip_protection.summary())
