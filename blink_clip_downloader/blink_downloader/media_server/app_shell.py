"""The pages and endpoints that are not part of any one tab.

The SPA itself, its favicon and static assets, the health probe, and the
Blink authentication state the UI polls while a login or 2FA is pending.
"""

from __future__ import annotations

import logging
import re
from html import escape

from aiohttp import web

from ..poll_health import health_response
from .core import _MediaServerBase
from .support import (
    _INVALID_REQUEST_BODY,
    _STATIC_DIR,
)

_LOGGER = logging.getLogger(__name__)

# What Supervisor's ingress sends: ``/api/hassio_ingress/<url-safe token>``.
# Anything else in the header is not from Supervisor and is not used.
_INGRESS_PATH_RE = re.compile(r"/[A-Za-z0-9/_.~-]*")

# Every file the build puts in assets/ has a hash of its contents in its name,
# so a browser that has one never needs to ask for it again.
_BUILT_ASSET_CACHE = "public, max-age=31536000, immutable"


async def _cache_built_assets(  # NOSONAR -- signals must be coroutines
    request: web.Request, response: web.StreamResponse
) -> None:
    """Let browsers keep the built files, but never an answer such as a 404.

    A signal rather than a header on the route: the status of a file
    response (304, 206, 404) is only known as it is sent.
    """
    if request.path.startswith("/assets/") and response.status in (200, 206, 304):
        response.headers["Cache-Control"] = _BUILT_ASSET_CACHE


class AppShellMixin(_MediaServerBase):
    """The SPA, its assets, the health probe and auth state."""

    def _register_core_routes(self, app: web.Application) -> None:
        """Register this area's routes on *app*."""
        app.router.add_get("/", self._handle_index)
        app.router.add_get("/favicon.svg", self._handle_favicon)
        assets_dir = _STATIC_DIR / "assets"
        if assets_dir.is_dir():
            app.router.add_static("/assets", assets_dir)
            app.on_response_prepare.append(_cache_built_assets)
        app.router.add_get("/health", self._handle_health)
        app.router.add_get("/api/auth/status", self._handle_auth_status)
        app.router.add_post("/api/auth/2fa", self._handle_two_fa)
        app.router.add_post("/api/auth/2fa/new-code", self._handle_new_two_fa_code)

    async def _handle_index(self, request: web.Request) -> web.Response:  # NOSONAR
        # HA ingress sends X-Ingress-Path so the JS can prefix all API calls.
        # For direct port access the header is absent and the prefix is empty.
        # The header value is attacker-controlled on any deployment where a
        # client can set arbitrary request headers, so it is used only if it
        # is a plain path (_INGRESS_PATH_RE: no quote, backslash or angle
        # bracket) and is HTML-escaped on the way into the page as well.
        index_file = _STATIC_DIR / "index.html"
        if not index_file.exists():
            raise web.HTTPInternalServerError(
                text=(
                    "Frontend build not found at "
                    f"{index_file}. Run `npm run build` in frontend/ (see "
                    "CONTRIBUTING.md) — the Docker image builds this "
                    "automatically, so this only happens in a bare checkout."
                )
            )
        ingress_path = request.headers.get("X-Ingress-Path", "").rstrip("/")
        if ingress_path and not _INGRESS_PATH_RE.fullmatch(ingress_path):
            _LOGGER.warning("Ignoring an X-Ingress-Path that is not a plain path")
            ingress_path = ""
        # The pattern leaves only characters escaping does not change, so
        # this is the same string literal as before; the escape is the
        # second, independent guard.
        safe_literal = f'"{escape(ingress_path, quote=True)}"'
        html = index_file.read_text().replace("'__HAROOT__'", safe_literal)
        # The page names the built files, so it is asked for again each time;
        # a stale copy would ask for files an update has replaced.
        return web.Response(
            text=html,
            content_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )

    async def _handle_favicon(  # NOSONAR
        self, _request: web.Request
    ) -> web.StreamResponse:
        favicon = _STATIC_DIR / "favicon.svg"
        if not favicon.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(
            favicon, headers={"Cache-Control": "public, max-age=86400"}
        )

    async def _handle_health(self, _request: web.Request) -> web.Response:  # NOSONAR
        if self._health_report is None:
            return web.json_response({"status": "ok"})
        return health_response(self._health_report())

    async def _handle_auth_status(  # NOSONAR
        self, _request: web.Request
    ) -> web.Response:
        if self._auth_state_getter:
            status = self._auth_state_getter()
        else:
            status = {"state": "connected", "message": ""}
        return web.json_response(status)

    async def _handle_two_fa(self, request: web.Request) -> web.Response:
        if not self._two_fa_callback:
            raise web.HTTPServiceUnavailable(text="2FA not available")
        try:
            body = await request.json()
            code = str(body.get("code", "")).strip()
        except Exception:  # noqa: BLE001
            raise web.HTTPBadRequest(text=_INVALID_REQUEST_BODY)
        if not code.isdigit() or len(code) != 6:
            raise web.HTTPBadRequest(text="Code must be exactly 6 digits")
        seq = self._two_fa_callback(code)
        return web.json_response({"submitted": True, "seq": seq})

    async def _handle_new_two_fa_code(  # NOSONAR
        self, _request: web.Request
    ) -> web.Response:
        if not self._new_two_fa_code_callback:
            raise web.HTTPServiceUnavailable(text="2FA not available")
        if not self._new_two_fa_code_callback():
            raise web.HTTPConflict(text="Blink isn't waiting for a code right now.")
        return web.json_response({"requested": True})
