"""A Moondream request that failed must never read as "nothing there" (BCD-154).

The Cloud cases run the real aiohttp client against a local stand-in, so
what a 500, a hang or a half-written body really raises is what is handled.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from blink_downloader.analysis_queue import AnalysisQueue
from blink_downloader.analyzer import (
    MoondreamCloudAnalyzer,
    MoondreamLocalAnalyzer,
    moondream_provider,
)

_JPEG = b"\xff\xd8\xff\xe0frame\xff\xd9"
_BOX = {"x_min": 0.2, "y_min": 0.1, "x_max": 0.4, "y_max": 0.9}
_SUSPICIOUS = '{"suspicious": true, "confidence": 0.9, "description": "Forcing door"}'
_CLEAR = '{"suspicious": false, "confidence": 0.9, "description": "Walking past"}'
_FAILURES = ["http_401", "http_429", "http_500", "timeout", "bad_json", "not_json"]


class _Service:
    """The three endpoints. ``fail`` picks which requests fail, and how."""

    def __init__(self) -> None:
        self.fail: Callable[[str, int], str] = lambda endpoint, call: ""
        self.boxes: list[dict[str, float]] = [_BOX]
        self.answers: list[str] = []
        self.calls: list[str] = []
        self.release = asyncio.Event()

    async def handle(self, request: web.Request) -> web.StreamResponse:
        endpoint = request.match_info["endpoint"]
        call = self.calls.count(endpoint)
        self.calls.append(endpoint)
        failure = self.fail(endpoint, call)
        if failure.startswith("http_"):
            return web.Response(status=int(failure[5:]), text="nope")
        if failure == "timeout":
            await self.release.wait()
        if failure == "bad_json":
            return web.Response(text='{"objects": [', content_type="application/json")
        if failure == "not_json":
            return web.Response(text="<html>gateway</html>", content_type="text/html")
        if failure == "wrong_shape":
            return web.json_response(["unexpected"])
        if endpoint == "detect":
            return web.json_response({"objects": self.boxes})
        if endpoint == "caption":
            return web.json_response({"caption": "A person by a door."})
        answer = self.answers[call] if call < len(self.answers) else _CLEAR
        return web.json_response({"answer": answer})


@pytest.fixture
async def service() -> AsyncIterator[_Service]:
    stand_in = _Service()
    app = web.Application()
    app.router.add_post("/v1/{endpoint}", stand_in.handle)
    server = TestServer(app)
    await server.start_server()
    stand_in.url = str(server.make_url("/v1"))  # type: ignore[attr-defined]
    yield stand_in
    stand_in.release.set()
    await server.close()


@pytest.fixture(autouse=True)
def _no_pacing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(moondream_provider.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(
        moondream_provider, "_API_TIMEOUT", aiohttp.ClientTimeout(total=0.5)
    )


@pytest.fixture
async def cloud(service: _Service) -> AsyncIterator[MoondreamCloudAnalyzer]:
    analyzer = MoondreamCloudAnalyzer(api_key="key", prompt="Analyze.")
    analyzer._BASE_URL = service.url  # type: ignore[attr-defined,misc]
    yield analyzer
    await analyzer.close()


def _ffmpeg_with_one_frame() -> Any:
    process = AsyncMock()
    process.communicate = AsyncMock(return_value=(_JPEG, b""))
    process.returncode = 0
    return patch("asyncio.create_subprocess_exec", return_value=process)


@pytest.mark.parametrize("endpoint", ["detect", "query"])
@pytest.mark.parametrize("failure", [*_FAILURES, "wrong_shape"])
async def test_a_failed_request_gives_no_verdict(
    service: _Service,
    cloud: MoondreamCloudAnalyzer,
    endpoint: str,
    failure: str,
) -> None:
    service.fail = lambda ep, _call: failure if ep == endpoint else ""

    with _ffmpeg_with_one_frame(), pytest.raises(RuntimeError) as raised:
        await cloud.analyze_clip("/clips/c1.mp4", "c1", "Porch")

    assert "moondream_cloud returned an empty response. What it reported" in str(
        raised.value
    )
    assert cloud.rate_limited is (failure == "http_429")
    assert cloud.transient_error is (failure != "http_401")


async def test_an_answer_with_nothing_found_is_still_no_subject(
    service: _Service, cloud: MoondreamCloudAnalyzer
) -> None:
    service.boxes = []

    with _ffmpeg_with_one_frame():
        result = await cloud.analyze_clip("/clips/c1.mp4", "c1", "Porch")

    assert not result.is_suspicious
    assert "No person detected" in result.summary
    assert "query" not in service.calls


@pytest.mark.parametrize("failure", ["http_500", "bad_json", "wrong_shape"])
async def test_a_failed_caption_only_loses_the_grounding_hint(
    service: _Service, cloud: MoondreamCloudAnalyzer, failure: str
) -> None:
    service.fail = lambda ep, _call: failure if ep == "caption" else ""

    assert await cloud._call_model([_JPEG], "Analyze.") == _CLEAR


async def test_other_frames_cannot_clear_a_clip_with_an_unexamined_one(
    service: _Service, cloud: MoondreamCloudAnalyzer
) -> None:
    service.fail = lambda ep, call: "http_500" if (ep, call) == ("query", 0) else ""

    assert await cloud._call_model([_JPEG, _JPEG], "Analyze.") == ""
    # A one-off failure does not stop the remaining frames being looked at.
    assert service.calls.count("query") == 2


@pytest.mark.parametrize("failure", ["http_500", "http_429"])
async def test_a_suspicious_frame_is_kept_when_another_fails(
    service: _Service, cloud: MoondreamCloudAnalyzer, failure: str
) -> None:
    service.answers = [_SUSPICIOUS]
    service.fail = lambda ep, call: failure if (ep, call) == ("query", 1) else ""

    assert await cloud._call_model([_JPEG, _JPEG], "Analyze.") == _SUSPICIOUS


@pytest.mark.parametrize(
    ("answer", "expected"), [(_CLEAR, ""), (_SUSPICIOUS, _SUSPICIOUS)]
)
async def test_sequential_strategy_follows_the_same_rule(
    service: _Service, answer: str, expected: str
) -> None:
    analyzer = MoondreamCloudAnalyzer(
        api_key="key", prompt="Analyze.", frame_strategy="sequential"
    )
    analyzer._BASE_URL = service.url  # type: ignore[attr-defined,misc]
    service.answers = [answer]
    service.fail = lambda ep, call: "http_500" if (ep, call) == ("query", 1) else ""
    try:
        assert await analyzer._generate_response([_JPEG, _JPEG], "Analyze.") == expected
    finally:
        await analyzer.close()


async def test_the_queue_records_why_the_clip_was_not_analyzed(
    service: _Service, cloud: MoondreamCloudAnalyzer
) -> None:
    service.fail = lambda ep, _call: "http_401"
    db = AsyncMock()
    db.get_clip.return_value = {"timestamp": "2026-12-22T10:00:00", "duration": 10}
    db.get_anomaly_score.return_value = 0.0
    db.get_prompt_corrections.return_value = []
    db.get_analysis_for_clip.return_value = None
    queue = AnalysisQueue(cloud, db, dispatcher=None)

    with _ffmpeg_with_one_frame():
        await queue._process_one(
            {"clip_id": "c1", "camera": "Porch", "clip_path": "/clips/c1.mp4"}
        )

    db.save_analysis.assert_not_called()
    status = db.update_queue_status.call_args
    assert status.args == ("c1", "failed")
    assert "invalid API key" in status.kwargs["error"]


def _local(**model: Any) -> MoondreamLocalAnalyzer:
    analyzer = MoondreamLocalAnalyzer(prompt="Analyze.")
    analyzer._md_model = MagicMock(**model)
    analyzer._model_ready = True
    return analyzer


@pytest.mark.parametrize(
    "detect",
    [{"side_effect": RuntimeError("CUDA out of memory")}, {"return_value": {}}],
)
async def test_local_failed_detect_gives_no_verdict(detect: dict[str, Any]) -> None:
    analyzer = _local(**{f"detect.{key}": value for key, value in detect.items()})

    with (
        patch("PIL.Image.open"),
        _ffmpeg_with_one_frame(),
        pytest.raises(RuntimeError, match="Moondream local inference failed: "),
    ):
        await analyzer.analyze_clip("/clips/c1.mp4", "c1", "Porch")


async def test_local_nothing_found_is_still_no_subject() -> None:
    analyzer = _local(**{"detect.return_value": {"objects": []}})

    with patch("PIL.Image.open"):
        result = await analyzer._call_model([_JPEG], "Analyze.")

    assert "No person detected" in result


@pytest.mark.parametrize(
    ("answer", "expected"), [(_CLEAR, ""), (_SUSPICIOUS, _SUSPICIOUS)]
)
async def test_local_partial_failure(answer: str, expected: str) -> None:
    analyzer = _local(
        **{
            "detect.return_value": {"objects": [_BOX]},
            "caption.return_value": {"caption": "A person."},
            "query.side_effect": [{"answer": answer}, RuntimeError("device lost")],
        }
    )

    with patch("PIL.Image.open"):
        assert await analyzer._call_model([_JPEG, _JPEG], "Analyze.") == expected
