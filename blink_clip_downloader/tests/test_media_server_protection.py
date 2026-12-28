"""The Storage tab's protected-clips endpoint."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from aiohttp.test_utils import TestClient, TestServer

from blink_downloader.media_server import MediaServer
from blink_downloader.media_server.access_control import TOKEN_ROUTES


async def _get(server: MediaServer) -> dict:
    async with TestClient(TestServer(server._build_app())) as client:
        response = await client.get("/api/storage/protection")
        assert response.status == 200
        return await response.json()


async def test_the_summary_is_passed_on():
    protection = MagicMock()
    protection.summary = AsyncMock(return_value={"available": True, "used_bytes": 7})

    body = await _get(MediaServer(db=MagicMock(), port=0, clip_protection=protection))

    assert body == {"available": True, "used_bytes": 7}


async def test_without_the_service_it_is_unavailable():
    assert await _get(MediaServer(db=MagicMock(), port=0)) == {"available": False}


def test_the_access_token_does_not_open_it():
    assert not any("protection" in str(route) for route in TOKEN_ROUTES)
