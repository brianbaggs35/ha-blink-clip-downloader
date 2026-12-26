"""The Storage tab's cleanup settings: protected clips and the archive age limit."""

from __future__ import annotations

import logging

from aiohttp import web

from ..archive_rules import (
    load_retention_days,
    parse_retention_days,
    save_retention_days,
)
from ..archiver import ClipArchiver
from ..clip_protection import ClipProtection
from .core import _MediaServerBase
from .support import _SETTINGS_WRITE_FAILED, _json_object

_LOGGER = logging.getLogger(__name__)

_NO_AGE_LIMIT = "The archive age limit needs the clip library"


class ProtectionRoutesMixin(_MediaServerBase):
    """What cleanup keeps, what happens at the storage limit, and how long
    monthly archives are kept."""

    def _register_protection_routes(self, app: web.Application) -> None:
        """Register this area's routes on *app*."""
        app.router.add_get("/api/storage/protection", self._handle_protection)
        app.router.add_get(
            "/api/storage/archive/retention", self._handle_archive_retention_get
        )
        app.router.add_put(
            "/api/storage/archive/retention", self._handle_archive_retention_put
        )
        app.router.add_post(
            "/api/storage/archive/retention/preview",
            self._handle_archive_retention_preview,
        )

    async def _handle_protection(self, _request: web.Request) -> web.Response:
        """Protected clips and the settings behind them.

        ``available`` is false without the clip library or the protection
        service: nothing is marked as starred or suspicious then.
        """
        if self._clip_protection is None:
            return web.json_response({"available": False})
        return web.json_response(await self._clip_protection.summary())

    def _age_limit_parts(self) -> tuple[ClipArchiver, ClipProtection] | None:
        """What applying the age limit takes, or None where it cannot apply."""
        if (
            self._archiver is None
            or self._clip_protection is None
            or not self._clip_protection.has_library
        ):
            return None
        return self._archiver, self._clip_protection

    async def _requested_days(self, request: web.Request) -> int:
        body = await _json_object(request)
        try:
            return parse_retention_days(body.get("retention_days"))
        except ValueError as exc:
            raise web.HTTPBadRequest(
                text="Enter a whole number of days from 0 to 3650"
            ) from exc

    async def _handle_archive_retention_get(
        self, _request: web.Request
    ) -> web.Response:
        """The saved age limit, and what it will delete at the next check."""
        parts = self._age_limit_parts()
        if parts is None:
            return web.json_response({"available": False})
        archiver, protection = parts
        days = load_retention_days()
        return web.json_response(
            {
                "available": True,
                "retention_days": days,
                "keep_suspicious": protection.keeps_suspicious,
                "due": await archiver.preview_expired_archives(
                    days, protection.archived_clips
                ),
            }
        )

    async def _handle_archive_retention_preview(
        self, request: web.Request
    ) -> web.Response:
        """What the age limit in the body would delete, saving nothing."""
        parts = self._age_limit_parts()
        if parts is None:
            raise web.HTTPServiceUnavailable(text=_NO_AGE_LIMIT)
        archiver, protection = parts
        days = await self._requested_days(request)
        return web.json_response(
            await archiver.preview_expired_archives(days, protection.archived_clips)
        )

    async def _handle_archive_retention_put(self, request: web.Request) -> web.Response:
        """Save the age limit. The poll cycle applies it, not this request."""
        if self._age_limit_parts() is None:
            raise web.HTTPServiceUnavailable(text=_NO_AGE_LIMIT)
        days = await self._requested_days(request)
        try:
            save_retention_days(days)
        except OSError as exc:
            _LOGGER.warning("Could not save the archive age limit: %s", exc)
            raise web.HTTPInternalServerError(text=_SETTINGS_WRITE_FAILED) from exc
        return web.json_response({"saved": True})
