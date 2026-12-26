"""A usage limit on Ollama must leave queued clips waiting, not fail them.

The real queue, database and Ollama analyzers run against a small local server
standing in for Ollama, so the HTTP status reaches the code under test as it
would from the real service. Only frame extraction is stubbed.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from blink_downloader.analysis_queue import AnalysisQueue
from blink_downloader.analyzer import ClipAnalyzer, OllamaCloudAnalyzer
from blink_downloader.database import ClipDatabase

_CLIPS = ("c1", "c2", "c3")
_JPEG = b"\xff\xd8\xff\xe0frame\xff\xd9"


class FakeOllama:
    """Answers ``/api/chat`` with whatever status the test has set."""

    def __init__(self) -> None:
        self.status = 429
        self.chat_requests = 0

    async def tags(self, _request: web.Request) -> web.Response:
        return web.json_response({"models": []})

    async def chat(self, _request: web.Request) -> web.Response:
        self.chat_requests += 1
        if self.status != 200:
            return web.json_response(
                {"error": "you have reached your weekly usage limit"},
                status=self.status,
            )
        verdict = '{"suspicious": false, "confidence": 0.1, "description": "Quiet"}'
        return web.json_response({"message": {"content": verdict}})


@pytest.fixture
async def ollama() -> AsyncGenerator[tuple[FakeOllama, str]]:
    fake = FakeOllama()
    app = web.Application()
    app.router.add_get("/api/tags", fake.tags)
    app.router.add_post("/api/chat", fake.chat)
    server = TestServer(app)
    await server.start_server()
    try:
        yield fake, str(server.make_url("")).rstrip("/")
    finally:
        await server.close()


async def _queue_clips(db: ClipDatabase, queue: AnalysisQueue, *ids: str) -> None:
    for clip_id in ids:
        clip = {"id": clip_id, "camera": "Front Door", "path": f"/clips/{clip_id}.mp4"}
        await db.add_clip(clip)
        await queue.enqueue(clip)


def _analyzer(provider: str, url: str) -> ClipAnalyzer:
    if provider == "ollama":
        return ClipAnalyzer(ollama_url=url, model="llava", prompt="Analyze")
    cloud = OllamaCloudAnalyzer(api_key="key", model="gemma4", prompt="Analyze")
    cloud._ollama_url = url
    return cloud


async def _queued_rows(db: ClipDatabase) -> list[dict[str, Any]]:
    assert db._pool is not None
    rows = await db._pool.fetch(
        "SELECT clip_id, status, retry_count, error_message "
        "FROM analysis_queue ORDER BY clip_id"
    )
    return [dict(row) for row in rows]


@pytest.mark.parametrize("status", [429, 402])
@pytest.mark.parametrize("provider", ["ollama", "ollama_cloud"])
async def test_limit_pauses_the_batch_and_keeps_every_clip_queued(
    db: ClipDatabase,
    ollama: tuple[FakeOllama, str],
    provider: str,
    status: int,
) -> None:
    fake, url = ollama
    fake.status = status
    analyzer = _analyzer(provider, url)
    analyzer.extract_frames = AsyncMock(return_value=[_JPEG])
    queue = AnalysisQueue(analyzer=analyzer, db=db, dispatcher=None)
    await _queue_clips(db, queue, *_CLIPS)
    queue._running = True
    try:
        # More cycles than a clip has retries.
        for cycle in range(1, 6):
            await queue._process_pending()
            assert fake.chat_requests == cycle

        rows = await _queued_rows(db)
        assert [(r["status"], r["retry_count"]) for r in rows] == [("pending", 0)] * 3
        # With no recording times, the last clip queued is the one tried.
        assert f"HTTP {status}" in rows[2]["error_message"]

        fake.status = 200
        await queue._process_pending()
        assert [r["status"] for r in await _queued_rows(db)] == ["completed"] * 3
    finally:
        await analyzer.close()


@pytest.mark.parametrize("provider", ["ollama", "ollama_cloud"])
async def test_a_server_error_still_uses_a_retry(
    db: ClipDatabase, ollama: tuple[FakeOllama, str], provider: str
) -> None:
    fake, url = ollama
    fake.status = 500
    analyzer = _analyzer(provider, url)
    analyzer.extract_frames = AsyncMock(return_value=[_JPEG])
    queue = AnalysisQueue(analyzer=analyzer, db=db, dispatcher=None)
    await _queue_clips(db, queue, "c1")
    queue._running = True
    try:
        await queue._process_pending()

        rows = await _queued_rows(db)
        assert (rows[0]["status"], rows[0]["retry_count"]) == ("pending", 1)
        assert analyzer.rate_limited is False
    finally:
        await analyzer.close()
