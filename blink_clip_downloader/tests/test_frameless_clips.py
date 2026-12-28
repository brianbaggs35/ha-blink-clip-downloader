"""A clip no frame could be read from is a failed analysis, never an all clear
(BCD-155). Driven with a real ffmpeg against real broken files."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

from blink_downloader.analysis_queue import AnalysisQueue
from blink_downloader.analyzer import ClipAnalyzer, NoFramesError
from blink_downloader.app import BlinkClipDownloaderApp
from blink_downloader.config import AppConfig
from blink_downloader.database import ClipDatabase
from blink_downloader.e2e_fixtures import STAND_IN_SUMMARY, stand_in_analysis
from blink_downloader.media_server import MediaServer

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg not installed"
)

_CLEAR = json.dumps({"suspicious": False, "confidence": 0.1, "description": "Quiet."})


def _analyzer() -> ClipAnalyzer:
    analyzer = ClipAnalyzer(
        ollama_url="http://127.0.0.1:1", model="llava", prompt="Describe."
    )
    analyzer._call_model = AsyncMock(return_value=_CLEAR)  # type: ignore[method-assign]
    return analyzer


async def _make_video(path: Path) -> None:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=3:size=320x180:rate=5",
        "-pix_fmt",
        "yuv420p",
        str(path),
    )
    assert await proc.wait() == 0


async def _broken_clip(tmp_path: Path, kind: str) -> Path:
    path = tmp_path / f"{kind}.mp4"
    if kind == "empty":
        path.write_bytes(b"")
    elif kind == "truncated":
        # A download cut off part way: ffmpeg writes the index (moov) last,
        # so the first half of a file has none.
        await _make_video(path)
        whole = path.read_bytes()
        path.write_bytes(whole[: len(whole) // 2])
    return path


@needs_ffmpeg
@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("missing", "the video file is missing or cannot be read"),
        ("empty", "the video file is empty"),
        ("truncated", "damaged or incomplete. What it reported: ffmpeg exited"),
    ],
)
async def test_an_unreadable_clip_is_an_error_that_says_why(
    tmp_path: Path, kind: str, reason: str
) -> None:
    analyzer = _analyzer()
    path = await _broken_clip(tmp_path, kind)

    with pytest.raises(NoFramesError, match=reason) as caught:
        await analyzer.analyze_clip(str(path), "c1", "Front Door")

    assert str(caught.value).startswith("No frames could be extracted")
    call_model = cast(AsyncMock, analyzer._call_model)
    call_model.assert_not_awaited()


async def test_ffmpeg_missing_is_named_as_the_reason(tmp_path: Path) -> None:
    analyzer = _analyzer()
    path = tmp_path / "c1.mp4"
    path.write_bytes(b"clip")

    with (
        patch("asyncio.create_subprocess_exec", side_effect=OSError("no ffmpeg")),
        pytest.raises(NoFramesError, match="ffmpeg not available: no ffmpeg"),
    ):
        await analyzer.analyze_clip(str(path), "c1", "Front Door")


async def test_a_run_that_read_nothing_without_complaint_still_says_so(
    tmp_path: Path,
) -> None:
    analyzer = _analyzer()
    analyzer.extract_frames = AsyncMock(return_value=[])  # type: ignore[method-assign]
    path = tmp_path / "c1.mp4"
    path.write_bytes(b"clip")

    with pytest.raises(
        NoFramesError, match="ffmpeg could not get a picture from the video file"
    ):
        await analyzer.analyze_clip(str(path), "c1", "Front Door")


async def _add_clip(db: ClipDatabase, path: Path) -> None:
    await db.add_clip(
        {
            "id": "c1",
            "camera": "Front Door",
            "path": str(path),
            "timestamp": datetime.now(UTC).isoformat(),
            "size_bytes": 1,
            "duration": 3,
            "source": "pir",
        }
    )


async def _queued(db: ClipDatabase, path: Path) -> None:
    await _add_clip(db, path)
    await db.enqueue_for_analysis("c1", "Front Door", str(path))


async def _run_queue_once(queue: AnalysisQueue) -> None:
    queue._running = True
    await queue._process_pending()


@needs_ffmpeg
@pytest.mark.parametrize("kind", ["empty", "truncated"])
async def test_the_queue_retries_a_broken_clip_then_marks_it_failed(
    db: ClipDatabase, tmp_path: Path, kind: str
) -> None:
    await _queued(db, await _broken_clip(tmp_path, kind))
    queue = AnalysisQueue(analyzer=_analyzer(), db=db, dispatcher=None)

    for _ in range(3):
        await _run_queue_once(queue)
        assert (await db.get_queue_counts()).get("pending") == 1

    await _run_queue_once(queue)

    assert (await db.get_queue_counts()).get("failed") == 1
    failed = await db.get_failed_analysis_queue()
    assert failed[0]["error_message"].startswith(
        "NoFramesError: No frames could be extracted"
    )
    assert await db.get_analysis_for_clip("c1") is None


@needs_ffmpeg
async def test_a_one_off_ffmpeg_failure_is_retried_and_can_succeed(
    db: ClipDatabase, tmp_path: Path
) -> None:
    path = tmp_path / "c1.mp4"
    await _make_video(path)
    await _queued(db, path)
    queue = AnalysisQueue(analyzer=_analyzer(), db=db, dispatcher=None)

    with patch("asyncio.create_subprocess_exec", side_effect=OSError("busy")):
        await _run_queue_once(queue)
    assert await db.get_analysis_for_clip("c1") is None

    await _run_queue_once(queue)

    assert (await db.get_queue_counts()).get("completed") == 1
    stored = await db.get_analysis_for_clip("c1")
    assert stored is not None
    assert stored["frame_count"] > 0


@needs_ffmpeg
@pytest.mark.parametrize("url", ["/api/ai/analyze/c1", "/api/ai/test"])
async def test_analyze_now_and_test_analysis_show_the_reason_not_a_verdict(
    db: ClipDatabase, tmp_path: Path, url: str
) -> None:
    await _add_clip(db, await _broken_clip(tmp_path, "empty"))
    server = MediaServer(db=db, port=0, clip_storage_dir=tmp_path)
    server._analyzer = _analyzer()

    async with TestClient(TestServer(server._build_app())) as client:
        response = await client.post(url)
        body = await response.json()

    assert response.status == 500
    assert body["error"].endswith("the video file is empty")
    assert await db.get_analysis_for_clip("c1") is None


async def test_the_e2e_stand_in_answers_only_for_its_own_clips(tmp_path: Path) -> None:
    analyzer = _analyzer()
    stand_in_analysis(analyzer)

    stood_in = await analyzer.analyze_clip(
        "/nowhere/e2e-clip-000.mp4", "e2e-clip-000", "Front Door"
    )
    assert stood_in.summary == STAND_IN_SUMMARY
    assert stood_in.frame_count == 1

    with pytest.raises(NoFramesError):
        await analyzer.analyze_clip(
            str(tmp_path / "e2e-clip-002.mp4"), "e2e-clip-002", "Front Door"
        )
    # Frames from any other clip still go to the provider.
    assert await analyzer._call_model([b"frame"], "p") == _CLEAR


def test_the_e2e_fixtures_stand_in_for_the_apps_analyzer(
    base_config: AppConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    applied: list[object] = []
    monkeypatch.setattr("blink_downloader.app.stand_in_analysis", applied.append)
    app = BlinkClipDownloaderApp(base_config)
    app._e2e_fixtures = object()  # type: ignore[assignment]

    app._setup_ai_analysis(
        dataclasses.replace(
            base_config,
            ai_analysis_enabled=True,
            ai_provider="ollama",
            ollama_url="http://127.0.0.1:1",
            ollama_model="llava",
        )
    )

    assert app._analyzer is not None
    assert applied == [app._analyzer]
