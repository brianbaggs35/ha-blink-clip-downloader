"""Tests for MediaServer REST API endpoints."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import signal
import sys
import time
from collections.abc import AsyncGenerator, Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

import asyncpg
import pytest
from aiohttp.test_utils import TestClient, TestServer
from blinkpy.auth import TokenRefreshFailed

from blink_downloader import archive_cache
from blink_downloader.analyzer import AnalysisResult
from blink_downloader.archiver import ClipArchiver
from blink_downloader.database import ClipDatabase, local_date_bounds
from blink_downloader.face_enrollment import CANDIDATE_CAPACITY
from blink_downloader.ffmpeg_output import sampled_frame_time
from blink_downloader.gdrive_client import (
    DeviceFlowInfo,
    DriveFolder,
    DriveQuota,
    GDriveClient,
    TokenPollResult,
)
from blink_downloader.gdrive_queue import GDriveUploadQueue
from blink_downloader.ha_config import HAConfigError
from blink_downloader.live_view import (
    CameraNotFoundError,
    LiveViewError,
    LiveViewStatus,
)
from blink_downloader.media_server import MediaServer

# Patch targets must name the route module that *resolves* the name at
# call time, not the package facade — rebinding a name on the facade
# would not change what an already-imported route module looks up.
from blink_downloader.media_server import app_shell as media_server_app_shell
from blink_downloader.media_server import storage as media_server_storage
from blink_downloader.security import (
    SecurityEvent,
    SecurityEventType,
    Severity,
    VehicleSignature,
)
from blink_downloader.vision import FaceEmbedder
from blink_downloader.vision.faces import DetectedFace

# The conftest ``hold_back_task`` fixture: ``hold(name)`` catches the one
# background coroutine called ``name`` and lets every other task run.
HoldBackTask = Callable[[str], contextlib.AbstractContextManager[list[Any]]]

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_clip(clip_id: str = "c1", camera: str = "Front Door", **kw) -> dict:
    return {
        "id": clip_id,
        "camera": camera,
        "path": kw.get("path", f"/data/{clip_id}.mp4"),
        "timestamp": kw.get("timestamp", "2024-06-01T08:00:00+00:00"),
        "size_bytes": kw.get("size_bytes", 1_048_576),
        "duration": kw.get("duration", 5),
        "source": kw.get("source", "pir"),
        "network_id": kw.get("network_id", 1),
    }


def _make_analysis_result(
    clip_id: str = "c1", camera: str = "Front Door"
) -> AnalysisResult:
    return AnalysisResult(
        clip_id=clip_id,
        camera=camera,
        model="test-model",
        response_text="A person walks by.",
        is_suspicious=False,
        confidence=0.2,
        summary="Person walking",
        frame_count=3,
        analysis_duration=1.5,
        analyzed_at="2024-06-01T09:00:00+00:00",
    )


def _make_analyzer(provider: str = "ollama", **overrides) -> MagicMock:
    """A MagicMock standing in for a BaseAnalyzer subclass instance."""
    analyzer = MagicMock()
    analyzer.provider_name = provider
    analyzer.model_name.return_value = overrides.get("model_name", "llava:7b")
    analyzer.health_check = AsyncMock(return_value=overrides.get("health", True))
    analyzer.fetch_models = AsyncMock(return_value=overrides.get("models", []))
    analyzer.analyze_clip = AsyncMock(
        return_value=overrides.get("analyze_result", _make_analysis_result())
    )
    analyzer.model_pricing.return_value = overrides.get("pricing", (3.0, 15.0))
    analyzer.frames_per_clip = overrides.get("frames_per_clip", (5, 10))
    # BaseAnalyzer's pricing hooks: no provider-specific rates, so the usage
    # page falls through to the static tables, which is what these tests mean.
    analyzer.refresh_pricing = AsyncMock(return_value=None)
    analyzer.price_for_model.return_value = None
    analyzer.car_protection_active = overrides.get("car_protection_active", False)
    # A bare MagicMock auto-vivifies any attribute access (including this
    # one) as a non-None child mock, which would make _handle_ai_status
    # think escalation is always configured. Default to None (escalation
    # disabled) like a real BaseAnalyzer with no tier 2 attached; tests that
    # want to exercise the escalation-status path pass one explicitly.
    analyzer.escalation_analyzer = overrides.get("escalation_analyzer", None)
    return analyzer


@pytest.fixture
async def client(
    db: ClipDatabase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[TestClient]:
    # Stand in for the Vue build's output (see vite.config.ts's outDir and
    # the Dockerfile's frontend-builder stage, neither of which run as part
    # of the Python test suite) so _handle_index/_handle_favicon and the
    # /assets static route have something real to serve, without requiring
    # `npm run build` to have been run first. Mirrors frontend/index.html's
    # actual __HAROOT__ placeholder convention exactly, since the ingress-path
    # substitution tests below depend on it.
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(
        "<!doctype html><html><head><script>window.__HA_INGRESS_ROOT__ = "
        "'__HAROOT__'</script></head><body><div id=\"app\"></div></body></html>"
    )
    (static_dir / "favicon.svg").write_text("<svg></svg>")
    assets_dir = static_dir / "assets"
    assets_dir.mkdir()
    (assets_dir / "index.js").write_text("// built JS bundle stand-in")
    monkeypatch.setattr(media_server_app_shell, "_STATIC_DIR", static_dir)

    server = MediaServer(db=db, port=0, clip_storage_dir=tmp_path)
    app = server._build_app()
    # Inject the server instance so handlers can reference self._db etc.
    # We expose the server via the app's router directly.
    tc = TestClient(TestServer(app))
    await tc.start_server()
    yield tc
    await tc.close()


# ---------------------------------------------------------------------------
# /health
# ---------------------------------------------------------------------------


async def test_health(client: TestClient) -> None:
    resp = await client.get("/health")
    assert resp.status == 200
    data = await resp.json()
    assert data["status"] == "ok"


# ---------------------------------------------------------------------------
# / (index) — serves the Vue build's static/index.html (see _STATIC_DIR).
#
# Content-level regression tests against the page markup (mobile-layout CSS,
# stored-XSS escaping of camera/tag names in innerHTML templates, etc.) were
# removed as part of the Vue migration: that content now lives in
# frontend/src and is covered by frontend/src/**/*.spec.ts instead, and the
# stored-XSS bug class this used to guard against is now structurally
# impossible rather than something to keep re-verifying — Vue's default
# template interpolation always escapes, and frontend/eslint.config.js sets
# `vue/no-v-html: error` so nothing can opt back into raw HTML injection.
# What's left here is what's still actually Python-side behavior: serving
# the right file/headers and safely escaping the ingress-path header.
# ---------------------------------------------------------------------------


async def test_index_returns_html(client: TestClient) -> None:
    resp = await client.get("/")
    assert resp.status == 200
    assert "text/html" in resp.content_type
    body = await resp.text()
    assert '<div id="app">' in body


async def test_index_missing_build_returns_clear_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(media_server_app_shell, "_STATIC_DIR", tmp_path / "no-such-dir")
    resp = await client.get("/")
    assert resp.status == 500
    assert "npm run build" in await resp.text()


async def test_favicon_served(client: TestClient) -> None:
    resp = await client.get("/favicon.svg")
    assert resp.status == 200


async def test_favicon_missing_returns_404(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(media_server_app_shell, "_STATIC_DIR", tmp_path / "no-such-dir")
    resp = await client.get("/favicon.svg")
    assert resp.status == 404


async def test_assets_are_statically_served(client: TestClient) -> None:
    resp = await client.get("/assets/index.js")
    assert resp.status == 200


async def test_built_assets_may_be_kept_for_a_year(client: TestClient) -> None:
    """Their names carry a hash of their contents, so a new build asks for new
    names instead of trusting an old copy."""
    first = await client.get("/assets/index.js")
    assert first.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    again = await client.get(
        "/assets/index.js",
        headers={"If-Modified-Since": first.headers["Last-Modified"]},
    )
    assert again.status == 304
    assert again.headers["Cache-Control"] == first.headers["Cache-Control"]


async def test_a_missing_asset_is_not_cached(client: TestClient) -> None:
    """A page left open across an update asks for names that are gone. Caching
    that answer would keep it broken after the file exists again."""
    resp = await client.get("/assets/gone-0a1b2c3d.js")
    assert resp.status == 404
    assert "Cache-Control" not in resp.headers


async def test_index_is_checked_again_each_time(client: TestClient) -> None:
    resp = await client.get("/")
    assert resp.headers["Cache-Control"] == "no-cache"


async def test_app_builds_without_a_frontend_build_present(
    db: ClipDatabase, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A container whose static/ was never produced must still start and
    serve the API — only /assets goes missing. Worth asserting explicitly
    rather than leaning on CI's environment: CI's test job happens never to
    run `npm run build`, so it takes this branch by accident, while a
    developer checkout that has built the frontend never takes it at all."""
    monkeypatch.setattr(media_server_app_shell, "_STATIC_DIR", tmp_path / "never-built")
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        assert (await tc.get("/health")).status == 200
        assert (await tc.get("/assets/index.js")).status == 404
    finally:
        await tc.close()


async def test_index_has_security_headers(client: TestClient) -> None:
    resp = await client.get("/")
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert "Content-Security-Policy" in resp.headers
    # Video.js is bundled into the Vue build's own JS now (see
    # frontend/src/components/library/ClipModal.vue), not loaded from a CDN,
    # so no third-party origin should be allow-listed anymore.
    assert "cdn.jsdelivr.net" not in resp.headers["Content-Security-Policy"]


async def test_csp_allows_the_hls_transmuxer_worker(client: TestClient) -> None:
    """Live View plays nothing at all without this.

    Video.js's VHS engine transmuxes each MPEG-TS segment in a Web Worker it
    creates from a blob: URL. With no worker-src the browser falls back to
    script-src, which has no blob:, and blocks the worker — the player then
    attaches its source, fetches one segment, buffers nothing and sits on a
    black frame with no error to show for it. Verified end to end against a
    real ffmpeg/HLS pipeline in a real browser: buffered went 0 -> 16s and
    currentTime started advancing in real time the moment this was added.
    """
    csp = (await client.get("/")).headers["Content-Security-Policy"]
    assert "worker-src 'self' blob:" in csp


async def test_kiosk_page_on_the_direct_port_may_be_framed(
    client: TestClient,
) -> None:
    """The Dashboards builder's iframe card is cross-origin by construction —
    Home Assistant serves :8123, this add-on :8099 — so SAMEORIGIN refuses it
    and the card renders blank."""
    resp = await client.get("/?kiosk=1")
    assert "X-Frame-Options" not in resp.headers


async def test_kiosk_through_ingress_still_refuses_framing(
    client: TestClient,
) -> None:
    """The exemption is for the unauthenticated direct port only. Ingress is
    reachable through Home Assistant's own auth from outside the LAN, and
    keeps its clickjacking protection."""
    resp = await client.get(
        "/?kiosk=1", headers={"X-Ingress-Path": "/api/hassio_ingress/abc"}
    )
    assert resp.headers.get("X-Frame-Options") == "SAMEORIGIN"


async def test_ordinary_pages_are_never_framable(client: TestClient) -> None:
    resp = await client.get("/?tab=storage")
    assert resp.headers.get("X-Frame-Options") == "SAMEORIGIN"


async def test_index_ingress_path_header_is_used_when_present(
    client: TestClient,
) -> None:
    resp = await client.get("/", headers={"X-Ingress-Path": "/api/hassio_ingress/abc"})
    body = await resp.text()
    assert 'window.__HA_INGRESS_ROOT__ = "/api/hassio_ingress/abc"' in body


async def test_index_ingress_path_header_that_is_not_a_plain_path_is_ignored(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """A malicious X-Ingress-Path never reaches the page: not a plain path."""
    for malicious in (
        "</script><script>alert(1)</script>",
        "'; alert(1); x",
        '/ok"; alert(1); "',
        "no-leading-slash",
    ):
        with caplog.at_level("WARNING"):
            resp = await client.get("/", headers={"X-Ingress-Path": malicious})
        body = await resp.text()
        assert "alert(1)" not in body
        assert "no-leading-slash" not in body
        assert 'window.__HA_INGRESS_ROOT__ = ""' in body
    assert "Ignoring an X-Ingress-Path" in caplog.text


# ---------------------------------------------------------------------------
# /api/clips
# ---------------------------------------------------------------------------


async def test_list_clips_empty(client: TestClient) -> None:
    resp = await client.get("/api/clips")
    assert resp.status == 200
    data = await resp.json()
    assert isinstance(data, list)
    assert data == []


async def test_list_clips_returns_data(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("x1"))
    await db.add_clip(_make_clip("x2", camera="Back Yard"))
    resp = await client.get("/api/clips")
    assert resp.status == 200
    data = await resp.json()
    assert len(data) == 2


async def test_list_clips_camera_filter(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("a", camera="Front Door"))
    await db.add_clip(_make_clip("b", camera="Back Yard"))
    resp = await client.get("/api/clips?camera=front+door")
    data = await resp.json()
    assert all(c["camera"] == "Front Door" for c in data)
    assert len(data) == 1


async def test_list_clips_starred_filter(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("s1"))
    await db.add_clip(_make_clip("s2"))
    await db.star_clip("s1", True)
    resp = await client.get("/api/clips?starred=1")
    data = await resp.json()
    assert len(data) == 1
    assert data[0]["id"] == "s1"


async def test_list_clips_starred_filter_excludes_starred(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("s1"))
    await db.add_clip(_make_clip("s2"))
    await db.star_clip("s1", True)
    resp = await client.get("/api/clips?starred=0")
    data = await resp.json()
    assert len(data) == 1
    assert data[0]["id"] == "s2"


async def test_list_clips_archived_filter(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("regular1"))
    await db.add_clip(_make_clip("archived1"))
    await db.mark_archived("archived1", "/archives/2024-06.zip")

    resp = await client.get("/api/clips?archived=1")
    data = await resp.json()
    assert len(data) == 1
    assert data[0]["id"] == "archived1"

    resp_default = await client.get("/api/clips")
    data_default = await resp_default.json()
    assert [c["id"] for c in data_default] == ["regular1"]


async def test_list_clips_archived_all_lists_both(
    client: TestClient, db: ClipDatabase
) -> None:
    """The Library asks for archived=all, so clips moved into a monthly ZIP
    stay listed (BCD-61); the default and archived=1 are unchanged."""
    await db.add_clip(_make_clip("regular1", timestamp="2024-06-02T08:00:00+00:00"))
    await db.add_clip(_make_clip("archived1", timestamp="2024-05-01T08:00:00+00:00"))
    await db.mark_archived("archived1", "/archives/2024-05.zip")

    data = await (await client.get("/api/clips?archived=all")).json()
    assert [c["id"] for c in data] == ["regular1", "archived1"]
    assert [bool(c["archived"]) for c in data] == [False, True]
    assert [c["id"] for c in await (await client.get("/api/clips")).json()] == [
        "regular1"
    ]


async def test_the_library_keeps_its_clips_when_blink_returns_nothing_and_the_archiver_ran(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """BCD-61 regression: Blink's clip list went empty, the 30-day archiver
    moved the older clips into a monthly ZIP, and the Library showed nothing.
    Everything downloaded is in the database and on disk, so it all still
    lists, and an archived clip still plays."""
    from blink_downloader.archiver import ClipArchiver

    now = datetime.now(UTC)
    clips: dict[str, datetime] = {
        "recent1": now - timedelta(days=3),
        "recent2": now - timedelta(days=20),
        "old1": now - timedelta(days=45),
        "old2": now - timedelta(days=60),
    }
    for clip_id, when in clips.items():
        path = tmp_path / "clips" / "Front Door" / f"{clip_id}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"video-{clip_id}".encode())
        await db.add_clip(
            _make_clip(clip_id, path=str(path), timestamp=when.isoformat())
        )

    archiver = ClipArchiver(
        db, tmp_path / "archives", archive_after_days=30, enabled=True
    )
    assert len(await archiver.run()) == 2

    # Blink listing nothing changes nothing that is stored.
    listed = await (await client.get("/api/clips?archived=all")).json()
    assert [c["id"] for c in listed] == ["recent1", "recent2", "old1", "old2"]
    assert {c["id"] for c in listed if c["archived"]} == {"old1", "old2"}
    # Archived ones are named as such to the player and play from their ZIP.
    resp = await client.get("/api/clips/old2/stream")
    assert resp.status == 200
    assert await resp.read() == b"video-old2"

    stats = await (await client.get("/api/stats")).json()
    assert stats["total_count"] == 2
    assert stats["archived_count"] == 2


async def test_an_archived_clip_that_is_not_in_its_zip_is_not_found(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    import zipfile

    zip_path = tmp_path / "blink_archive_2024-05.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("Front Door/other.mp4", b"x")
    await db.add_clip(_make_clip("gone", path=str(tmp_path / "gone.mp4")))
    await db.mark_archived("gone", str(zip_path))
    assert (await client.get("/api/clips/gone/stream")).status == 404

    # Not archived at all, or archived with no ZIP named: also 404.
    await db.add_clip(_make_clip("plain", path=str(tmp_path / "plain.mp4")))
    assert (await client.get("/api/clips/plain/stream")).status == 404
    await db.mark_archived("plain", "")
    assert (await client.get("/api/clips/plain/stream")).status == 404

    # A ZIP that cannot be read.
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    await db.add_clip(_make_clip("broken", path=str(tmp_path / "broken.mp4")))
    await db.mark_archived("broken", str(bad))
    assert (await client.get("/api/clips/broken/stream")).status == 404


async def test_taking_an_archived_clip_out_of_its_zip_fails_cleanly(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    import zipfile

    zip_path = tmp_path / "blink_archive_2024-05.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("Front Door/bad.mp4", b"x")
    await db.add_clip(_make_clip("bad", path=str(tmp_path / "bad.mp4")))
    await db.mark_archived("bad", str(zip_path))
    with patch(
        "blink_downloader.media_server.library.extract_archive_member",
        side_effect=OSError("disk full"),
    ):
        assert (await client.get("/api/clips/bad/stream")).status == 404


async def test_the_archive_cache_is_reused_and_keeps_only_the_newest_clips(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    import os
    import zipfile

    from blink_downloader.media_server import library

    zip_path = tmp_path / "blink_archive_2024-05.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for n in range(4):
            zf.writestr(f"Front Door/c{n}.mp4", f"clip-{n}".encode())
    for n in range(4):
        await db.add_clip(_make_clip(f"c{n}", path=str(tmp_path / f"c{n}.mp4")))
        await db.mark_archived(f"c{n}", str(zip_path))

    with patch.object(library, "_ARCHIVE_CACHE_KEEP", 2):
        for n in range(3):
            resp = await client.get(f"/api/clips/c{n}/stream")
            assert await resp.read() == f"clip-{n}".encode()
            # Distinct modification times, oldest first.
            os.utime(
                archive_cache.ARCHIVE_CACHE_DIR / f"c{n}.mp4", (1000 + n, 1000 + n)
            )
        # Opening one again does not extract it again; it is now the newest.
        with patch.object(library, "extract_archive_member") as extract:
            resp = await client.get("/api/clips/c2/stream")
            assert await resp.read() == b"clip-2"
            extract.assert_not_called()
        # A fourth pushes the oldest out.
        await (await client.get("/api/clips/c3/stream")).read()

    cached = sorted(f.name for f in archive_cache.ARCHIVE_CACHE_DIR.iterdir())
    assert cached == ["c2.mp4", "c3.mp4"]


async def test_a_clip_deleted_while_being_taken_out_of_a_zip_leaves_no_copy(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    import zipfile

    zip_path = tmp_path / "blink_archive_2024-05.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("Front Door/gone.mp4", b"footage")
    await db.add_clip(_make_clip("gone", path=str(tmp_path / "gone.mp4")))
    await db.mark_archived("gone", str(zip_path))
    clip = await db.get_clip("gone")

    # Found when the request arrives, deleted by the time the copy is made.
    with patch.object(db, "get_clip", AsyncMock(side_effect=[clip, None])):
        assert (await client.get("/api/clips/gone/stream")).status == 404

    assert not (archive_cache.ARCHIVE_CACHE_DIR / "gone.mp4").exists()


def test_the_clip_just_taken_out_of_a_zip_survives_pruning_even_when_it_looks_oldest(
    tmp_path: Path,
) -> None:
    import os

    from blink_downloader.media_server import library

    for n in range(3):
        f = tmp_path / f"c{n}.mp4"
        f.write_bytes(b"x")
        os.utime(f, (1000 + n, 1000 + n))
    just_written = tmp_path / "c0.mp4"  # oldest time, as on a coarse clock
    with (
        patch.object(archive_cache, "ARCHIVE_CACHE_DIR", tmp_path),
        patch.object(library, "_ARCHIVE_CACHE_KEEP", 1),
    ):
        library.LibraryRoutesMixin._prune_archive_cache(just_written)
    assert sorted(f.name for f in tmp_path.iterdir()) == ["c0.mp4", "c2.mp4"]


async def test_list_clips_notified_filter(db: ClipDatabase, tmp_path: Path) -> None:
    await db.add_clip(_make_clip("n1"))
    await db.add_clip(_make_clip("n2"))
    await db.add_analysis_result(
        {
            "clip_id": "n1",
            "camera": "Front Door",
            "model": "test",
            "is_suspicious": True,
            "confidence": 0.9,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    queue = MagicMock()
    queue.min_confidence = 0.5
    server = MediaServer(db=db, port=0, analysis_queue=queue)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/clips?notified=1")
        data = await resp.json()
        assert len(data) == 1
        assert data[0]["id"] == "n1"
        assert data[0]["notified"] is True

        resp_all = await tc.get("/api/clips")
        data_all = await resp_all.json()
        by_id = {c["id"]: c for c in data_all}
        assert by_id["n1"]["notified"] is True
        assert by_id["n2"]["notified"] is False
    finally:
        await tc.close()


async def test_list_clips_recognized_filter(db: ClipDatabase, tmp_path: Path) -> None:
    await db.add_clip(_make_clip("r1"))
    await db.add_clip(_make_clip("r2"))
    await db.add_analysis_result(
        {
            "clip_id": "r1",
            "camera": "Front Door",
            "model": "test",
            "is_suspicious": False,
            "confidence": 0.1,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "approved_faces_seen": True,
        }
    )
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/clips?recognized=1")
        data = await resp.json()
        assert len(data) == 1
        assert data[0]["id"] == "r1"
        assert data[0]["face_recognized"] is True
    finally:
        await tc.close()


async def test_list_clips_sort_param(client: TestClient, db: ClipDatabase) -> None:
    for i in range(3):
        await db.add_clip(
            _make_clip(f"t{i}", timestamp=f"2024-06-0{i + 1}T00:00:00+00:00")
        )
    resp = await client.get("/api/clips?sort=oldest")
    data = await resp.json()
    if isinstance(data, list) and len(data) > 0:
        assert data[0]["id"] == "t0"


# ---------------------------------------------------------------------------
# /api/clips/{id}
# ---------------------------------------------------------------------------


async def test_get_clip_found(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("gc1"))
    resp = await client.get("/api/clips/gc1")
    assert resp.status == 200
    assert (await resp.json())["id"] == "gc1"


async def test_get_clip_not_found(client: TestClient) -> None:
    resp = await client.get("/api/clips/nope")
    assert resp.status == 404


# ---------------------------------------------------------------------------
# /api/clips/{id}/star
# ---------------------------------------------------------------------------


async def test_star_clip(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("st1"))
    resp = await client.put(
        "/api/clips/st1/star",
        json={"starred": True},
    )
    assert resp.status == 200
    clip = await db.get_clip("st1")
    assert clip is not None
    assert clip["starred"] is True


async def test_star_clip_not_found(client: TestClient) -> None:
    resp = await client.put("/api/clips/missing/star", json={"starred": True})
    assert resp.status == 404


# ---------------------------------------------------------------------------
# /api/clips/{id}/tags
# ---------------------------------------------------------------------------


async def test_set_tags(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("tg1"))
    resp = await client.put("/api/clips/tg1/tags", json={"tags": ["cat", "dog"]})
    assert resp.status == 200
    clip = await db.get_clip("tg1")
    assert clip is not None
    assert set(clip["tags"]) == {"cat", "dog"}


async def test_set_tags_bad_json(client: TestClient) -> None:
    resp = await client.put(
        "/api/clips/tg1/tags",
        data=b"not json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status == 400


# ---------------------------------------------------------------------------
# /api/clips/{id} DELETE
# ---------------------------------------------------------------------------


async def test_delete_clip_no_file(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("del1", path="/nonexistent/del1.mp4"))
    resp = await client.delete("/api/clips/del1")
    assert resp.status == 200
    assert await db.get_clip("del1") is None
    assert (await resp.json())["gdrive_deleted"] is None


async def test_delete_clip_with_gdrive_backup_trashes_on_drive(
    db: ClipDatabase,
) -> None:
    await db.add_clip(_make_clip("del-gd1", path="/nonexistent/del-gd1.mp4"))
    await db.mark_gdrive_uploaded("del-gd1", "drive-file-1")
    gdrive_client = MagicMock()
    gdrive_client.delete_file = AsyncMock(return_value=True)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.delete("/api/clips/del-gd1")
        assert resp.status == 200
        data = await resp.json()
        assert data["gdrive_deleted"] is True
        gdrive_client.delete_file.assert_awaited_once_with("drive-file-1")
        assert await db.get_clip("del-gd1") is None
    finally:
        await tc.close()


async def test_delete_clip_gdrive_trash_failure_still_deletes_locally(
    db: ClipDatabase,
) -> None:
    """A Drive-side failure must not block the local/DB delete — matches
    archiver.py's per-step resilience philosophy (log-and-continue)."""
    await db.add_clip(_make_clip("del-gd2", path="/nonexistent/del-gd2.mp4"))
    await db.mark_gdrive_uploaded("del-gd2", "drive-file-2")
    gdrive_client = MagicMock()
    gdrive_client.delete_file = AsyncMock(side_effect=RuntimeError("Drive is down"))
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.delete("/api/clips/del-gd2")
        assert resp.status == 200
        data = await resp.json()
        assert data["gdrive_deleted"] is False
        assert await db.get_clip("del-gd2") is None
    finally:
        await tc.close()


async def test_delete_clip_with_file(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    fp = tmp_path / "del2.mp4"
    fp.write_bytes(b"fake video")
    await db.add_clip(_make_clip("del2", path=str(fp)))
    resp = await client.delete("/api/clips/del2")
    assert resp.status == 200
    assert not fp.exists()


async def test_delete_clip_not_found(client: TestClient) -> None:
    resp = await client.delete("/api/clips/ghost")
    assert resp.status == 404


# ---------------------------------------------------------------------------
# /api/cameras
# ---------------------------------------------------------------------------


async def test_cameras_empty(client: TestClient) -> None:
    resp = await client.get("/api/cameras")
    assert resp.status == 200
    assert await resp.json() == []


async def test_cameras_returns_stats(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("cam1", camera="Front Door"))
    await db.add_clip(_make_clip("cam2", camera="Back Yard"))
    resp = await client.get("/api/cameras")
    data = await resp.json()
    cameras = {c["camera"] for c in data}
    assert "Front Door" in cameras
    assert "Back Yard" in cameras


async def test_cameras_includes_a_live_camera_with_no_clips_yet(
    db: ClipDatabase,
) -> None:
    """A camera the account currently reports but that has never had a
    clip downloaded (just installed, or renamed before this add-on's
    identity-tracking ever saw it under any name) must still show up --
    with zero stats -- rather than being unreachable from the nav sidebar
    until its first clip downloads. Regression test for a live report:
    a real, active camera ("Inside House 2") was completely absent from
    the Library nav even though it appeared correctly in the AI/Vehicles
    tabs (which already union in the live camera list).
    """
    await db.add_clip(_make_clip("c1", camera="Front Door"))
    server = MediaServer(
        db=db,
        port=0,
        list_camera_names=lambda: ["Front Door", "Inside House 2"],
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/cameras")
        data = await resp.json()
    finally:
        await tc.close()

    by_camera = {row["camera"]: row for row in data}
    assert by_camera["Front Door"]["total"] == 1
    assert by_camera["Inside House 2"] == {
        "camera": "Inside House 2",
        "total": 0,
        "size_bytes": 0,
        "today": 0,
        "this_week": 0,
        "last_seen": "",
    }


async def test_cameras_does_not_duplicate_a_live_camera_with_clip_history(
    db: ClipDatabase,
) -> None:
    """A camera name that's both in the live list and already has real
    clip stats must appear exactly once, using the real stats -- not a
    second, zeroed-out duplicate.
    """
    await db.add_clip(_make_clip("c1", camera="Front Door"))
    server = MediaServer(db=db, port=0, list_camera_names=lambda: ["front door"])
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/cameras")
        data = await resp.json()
    finally:
        await tc.close()

    assert len([row for row in data if row["camera"].lower() == "front door"]) == 1
    assert data[0]["total"] == 1


async def test_cameras_keeps_a_camera_with_history_that_is_no_longer_live(
    db: ClipDatabase,
) -> None:
    """A camera with real historical clips (e.g. its old name before a
    rename this add-on never observed) must stay visible even once it's
    no longer in the live camera list -- unlike the battery strip, this is
    a Library filter and those clips are still real, reachable footage.
    """
    await db.add_clip(_make_clip("c1", camera="Inside"))
    server = MediaServer(db=db, port=0, list_camera_names=lambda: ["Inside House"])
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/cameras")
        data = await resp.json()
    finally:
        await tc.close()

    cameras = {row["camera"] for row in data}
    assert "Inside" in cameras
    assert "Inside House" in cameras


async def test_cameras_without_a_live_camera_list_returns_history_only(
    client: TestClient, db: ClipDatabase
) -> None:
    """Without a live camera list wired in at all (list_camera_names is
    None -- the `client` fixture's default) -- e.g. before Blink has
    connected yet -- there's nothing to union in, so the response is
    exactly the clip-history stats, unchanged from before this endpoint
    gained the live-camera fallback.
    """
    await db.add_clip(_make_clip("c1", camera="Front Door"))
    resp = await client.get("/api/cameras")
    data = await resp.json()
    cameras = {row["camera"] for row in data}
    assert cameras == {"Front Door"}


# ---------------------------------------------------------------------------
# /api/battery
# ---------------------------------------------------------------------------


async def test_battery_status_empty(client: TestClient) -> None:
    resp = await client.get("/api/battery/status")
    assert resp.status == 200
    assert await resp.json() == []


async def test_battery_status_returns_latest_per_camera(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_battery_reading("Front Door", "ok", 3, 165)
    await db.add_battery_reading("Front Door", "low", 0, 105)
    await db.add_battery_reading("Backyard", "ok", 3, 170)

    resp = await client.get("/api/battery/status")
    assert resp.status == 200
    data = await resp.json()
    by_camera = {row["camera"]: row for row in data}
    assert by_camera["Front Door"]["battery_state"] == "low"
    assert by_camera["Backyard"]["battery_state"] == "ok"


async def test_battery_status_carries_the_live_temperature(
    db: ClipDatabase,
) -> None:
    """Temperature is not stored (history only changes with the battery
    state), so it comes from the live snapshot, matched to each camera by
    name without regard to capitals."""
    await db.add_battery_reading("Front Door", "ok", 3, 165)
    await db.add_battery_reading("Backyard", "ok", 3, 170)
    await db.add_battery_reading("Garage", "ok", 3, 170)

    server = MediaServer(
        db=db,
        port=0,
        get_battery_snapshot=lambda: [
            {"camera": "front door", "temperature_c": 21.5, "temperature_f": 70.7},
            {"camera": "Backyard", "temperature_c": None, "temperature_f": None},
        ],
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/battery/status")).json()
    finally:
        await tc.close()

    by_camera = {row["camera"]: row for row in data}
    assert by_camera["Front Door"]["temperature_c"] == 21.5
    assert by_camera["Front Door"]["temperature_f"] == 70.7
    # Reported as nothing by Blink, and not in the live snapshot at all.
    for camera in ("Backyard", "Garage"):
        assert by_camera[camera]["temperature_c"] is None
        assert by_camera[camera]["temperature_f"] is None


async def test_battery_status_temperature_is_null_without_a_live_snapshot(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_battery_reading("Front Door", "ok", 3, 165)

    row = (await (await client.get("/api/battery/status")).json())[0]

    assert row["temperature_c"] is None
    assert row["temperature_f"] is None


async def test_battery_status_excludes_cameras_no_longer_on_the_account(
    db: ClipDatabase,
) -> None:
    """A battery_history row for a camera that no longer exists under that
    name on the Blink account (e.g. renamed before this add-on's
    rename-tracking ever observed the old name -- the only way rename
    migration can ever fire) must not keep showing up forever as if it
    were still a real camera. Regression test for a live report: two
    renamed cameras' old default names kept appearing as extra tiles in
    the Status tab's battery strip alongside the real cameras.
    """
    await db.add_battery_reading("Front Door", "ok", 3, 165)
    await db.add_battery_reading("Outdoor 4 - JTU8", "ok", 3, 170)

    server = MediaServer(
        db=db, port=0, list_camera_names=lambda: ["Front Door", "Inside House"]
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/battery/status")
        data = await resp.json()
    finally:
        await tc.close()

    names = [row["camera"] for row in data]
    assert "Outdoor 4 - JTU8" not in names
    assert names == ["Front Door"]


async def test_battery_status_keeps_stale_entries_without_a_live_camera_list(
    db: ClipDatabase,
) -> None:
    """Without a live camera list wired in at all (list_camera_names is
    None) -- e.g. before Blink has connected yet -- fall back to the old
    behavior rather than risk hiding every camera's battery reading just
    because there's nothing to check against.
    """
    await db.add_battery_reading("Outdoor 4 - JTU8", "ok", 3, 170)

    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/battery/status")
        data = await resp.json()
    finally:
        await tc.close()

    assert {row["camera"] for row in data} == {"Outdoor 4 - JTU8"}


async def test_battery_history_empty(client: TestClient) -> None:
    resp = await client.get("/api/battery/history/Front Door")
    assert resp.status == 200
    assert await resp.json() == []


async def test_battery_history_returns_camera_rows_newest_first(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_battery_reading("Front Door", "ok", 3, 165)
    await db.add_battery_reading("Front Door", "low", 0, 105)
    await db.add_battery_reading("Backyard", "low", 0, 100)

    resp = await client.get("/api/battery/history/Front Door")
    assert resp.status == 200
    data = await resp.json()
    assert len(data) == 2
    assert data[0]["battery_state"] == "low"
    assert data[1]["battery_state"] == "ok"


# ---------------------------------------------------------------------------
# /api/stats
# ---------------------------------------------------------------------------


async def test_stats_returns_counts(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("s1"))
    resp = await client.get("/api/stats")
    assert resp.status == 200
    data = await resp.json()
    assert data["total_count"] >= 1


# ---------------------------------------------------------------------------
# /api/activity
# ---------------------------------------------------------------------------


async def test_activity_empty(client: TestClient) -> None:
    resp = await client.get("/api/activity")
    assert resp.status == 200
    assert await resp.json() == []


async def test_activity_default_days(client: TestClient, db: ClipDatabase) -> None:
    from datetime import datetime

    ts = datetime.now(UTC).isoformat()
    await db.add_clip(_make_clip("act1", timestamp=ts))
    resp = await client.get("/api/activity?days=1")
    data = await resp.json()
    assert len(data) >= 1
    assert "count" in data[0]


async def test_activity_invalid_days_falls_back(client: TestClient) -> None:
    resp = await client.get("/api/activity?days=notanumber")
    assert resp.status == 200  # falls back to 7 days, no error


async def test_activity_zero_or_negative_days_clamped_to_one(
    client: TestClient, db: ClipDatabase
) -> None:
    """A non-positive `days` must not shift get_activity_data()'s cutoff to
    today/the future and silently return nothing — it should be clamped up
    to 1 (today), matching how limit/offset are clamped elsewhere in this
    file, so a clip recorded today still shows up."""
    from datetime import datetime

    ts = datetime.now(UTC).isoformat()
    await db.add_clip(_make_clip("act-clamped", timestamp=ts))

    resp_zero = await client.get("/api/activity?days=0")
    assert resp_zero.status == 200
    assert len(await resp_zero.json()) >= 1

    resp_negative = await client.get("/api/activity?days=-5")
    assert resp_negative.status == 200
    assert len(await resp_negative.json()) >= 1


async def test_clips_for_one_date_use_the_add_ons_time_zone(
    client: TestClient, db: ClipDatabase
) -> None:
    """`date=` is one local day, the unit the activity chart counts in, and
    replaces since/until (BCD-170)."""
    day = date(2024, 3, 10)
    since, until = local_date_bounds(day)
    last = datetime.fromisoformat(until)
    for clip_id, instant in (
        ("first", datetime.fromisoformat(since)),
        ("last", last.replace(microsecond=0)),
        ("before", datetime.fromisoformat(since) - timedelta(seconds=1)),
        ("after", last + timedelta(microseconds=1)),
    ):
        await db.add_clip(_make_clip(clip_id, timestamp=instant.isoformat()))

    resp = await client.get(
        "/api/clips?date=2024-03-10&since=2030-01-01&sort=oldest&archived=all"
    )
    assert resp.status == 200
    assert [c["id"] for c in await resp.json()] == ["first", "last"]

    page = await client.get("/api/clips?date=2024-03-10&sort=oldest&limit=1&offset=1")
    assert [c["id"] for c in await page.json()] == ["last"]


@pytest.mark.parametrize("value", ["yesterday", "2024-13-01", "9999-12-31"])
async def test_clips_for_an_impossible_date_are_refused(
    client: TestClient, value: str
) -> None:
    resp = await client.get(f"/api/clips?date={value}")
    assert resp.status == 400
    assert await resp.text() == "date must be YYYY-MM-DD"


# ---------------------------------------------------------------------------
# /api/tags
# ---------------------------------------------------------------------------


async def test_tags_empty(client: TestClient) -> None:
    resp = await client.get("/api/tags")
    assert resp.status == 200
    assert await resp.json() == []


async def test_tags_returns_distinct_tags(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("t1"))
    await db.add_clip(_make_clip("t2"))
    await db.set_tags("t1", ["outdoor", "motion"])
    await db.set_tags("t2", ["outdoor", "night"])
    resp = await client.get("/api/tags")
    tags = await resp.json()
    assert set(tags) == {"outdoor", "motion", "night"}


# ---------------------------------------------------------------------------
# /api/clips/export-zip
# ---------------------------------------------------------------------------


async def test_export_zip_no_files_on_disk(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("z1", path="/nonexistent/z1.mp4"))
    resp = await client.post("/api/clips/export-zip", json={"ids": ["z1"]})
    assert resp.status == 404


async def test_export_zip_downloads_zip(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    import zipfile

    fp = tmp_path / "clip1.mp4"
    fp.write_bytes(b"fake video data")
    await db.add_clip(_make_clip("z2", path=str(fp)))

    resp = await client.post("/api/clips/export-zip", json={"ids": ["z2"]})
    assert resp.status == 200
    assert resp.content_type == "application/zip"

    body = await resp.read()
    with zipfile.ZipFile(__import__("io").BytesIO(body)) as zf:
        names = zf.namelist()
    assert "clip1.mp4" in names


async def test_export_zip_empty_ids(client: TestClient) -> None:
    resp = await client.post("/api/clips/export-zip", json={"ids": []})
    assert resp.status == 400


async def test_export_zip_bad_json(client: TestClient) -> None:
    resp = await client.post(
        "/api/clips/export-zip",
        data=b"not json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status == 400


# ---------------------------------------------------------------------------
# /api/download-now
# ---------------------------------------------------------------------------


async def test_download_now_triggers_callback(db: ClipDatabase, tmp_path: Path) -> None:
    triggered = []

    def fake_trigger():
        triggered.append(True)

    server = MediaServer(db=db, port=0, trigger_download=fake_trigger)
    app = server._build_app()
    tc = TestClient(TestServer(app))
    await tc.start_server()
    try:
        resp = await tc.post("/api/download-now")
        assert resp.status == 200
        assert triggered == [True]
    finally:
        await tc.close()


async def test_download_now_no_callback_touches_trigger_file(
    client: TestClient, data_dir: Path
) -> None:
    resp = await client.post("/api/download-now")
    assert resp.status == 200
    # The same file app.TRIGGER_FILE polls for between cycles.
    assert (data_dir / "trigger_download").exists()


async def test_download_now_no_callback_tolerates_an_unwritable_trigger_file(
    client: TestClient, tmp_path: Path
) -> None:
    with patch(
        "blink_downloader.media_server.library._TRIGGER_FILE",
        tmp_path / "missing" / "trigger_download",
    ):
        resp = await client.post("/api/download-now")
    assert resp.status == 200
    assert await resp.json() == {"triggered": True}


# ---------------------------------------------------------------------------
# /api/clips/{id}/stream — Range request
# ---------------------------------------------------------------------------


async def test_stream_clip_not_found(client: TestClient) -> None:
    resp = await client.get("/api/clips/noclip/stream")
    assert resp.status == 404


async def test_stream_clip_file_missing(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("nofile", path="/no/such/file.mp4"))
    resp = await client.get("/api/clips/nofile/stream")
    assert resp.status == 404


async def test_stream_clip_full(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    fp = tmp_path / "vid.mp4"
    fp.write_bytes(b"X" * 1024)
    await db.add_clip(_make_clip("vid1", path=str(fp)))
    resp = await client.get("/api/clips/vid1/stream")
    assert resp.status == 200
    body = await resp.read()
    assert body == b"X" * 1024


async def test_stream_clip_range_request(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    fp = tmp_path / "range.mp4"
    fp.write_bytes(bytes(range(256)))
    await db.add_clip(_make_clip("range1", path=str(fp)))
    resp = await client.get("/api/clips/range1/stream", headers={"Range": "bytes=0-9"})
    assert resp.status == 206
    body = await resp.read()
    assert body == bytes(range(10))


# ---------------------------------------------------------------------------
# /api/clips/{id}/thumb
# ---------------------------------------------------------------------------


async def test_thumbnail_not_found(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("th1", path="/data/th1.mp4"))
    resp = await client.get("/api/clips/th1/thumb")
    assert resp.status == 404


async def test_thumbnail_returns_jpeg(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    fp = tmp_path / "thumb.mp4"
    fp.write_bytes(b"vid")
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(b"\xff\xd8\xff" + b"\x00" * 16)  # minimal JPEG header
    await db.add_clip(_make_clip("th2", path=str(fp)))
    resp = await client.get("/api/clips/th2/thumb")
    assert resp.status == 200
    assert resp.content_type == "image/jpeg"


# ---------------------------------------------------------------------------
# /api/auth/status
# ---------------------------------------------------------------------------


async def test_auth_status_default_connected(client: TestClient) -> None:
    """Without an auth_state_getter the endpoint reports 'connected'."""
    resp = await client.get("/api/auth/status")
    assert resp.status == 200
    data = await resp.json()
    assert data["state"] == "connected"


async def test_auth_status_with_getter(db: ClipDatabase, tmp_path: Path) -> None:
    """auth_state_getter return value is forwarded to the client."""
    server = MediaServer(
        db=db,
        port=0,
        auth_state_getter=lambda: {"state": "needs_2fa", "message": "Enter your code."},
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/auth/status")
        data = await resp.json()
        assert data["state"] == "needs_2fa"
        assert data["message"] == "Enter your code."
    finally:
        await tc.close()


async def test_auth_status_forwards_two_fa_result_fields(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """two_fa_result_seq/ok from the getter are forwarded so the UI can
    detect a rejected (wrong) 2FA code for a specific submission."""
    server = MediaServer(
        db=db,
        port=0,
        auth_state_getter=lambda: {
            "state": "needs_2fa",
            "message": "Incorrect verification code. Please try again.",
            "two_fa_result_seq": 1,
            "two_fa_result_ok": False,
        },
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/auth/status")
        data = await resp.json()
        assert data["two_fa_result_seq"] == 1
        assert data["two_fa_result_ok"] is False
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# /api/auth/2fa
# ---------------------------------------------------------------------------


async def test_two_fa_submit_valid_code(db: ClipDatabase, tmp_path: Path) -> None:
    received: list[str] = []

    def _callback(code: str) -> int:
        received.append(code)
        return 0

    server = MediaServer(
        db=db,
        port=0,
        two_fa_callback=_callback,
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post(
            "/api/auth/2fa",
            json={"code": "123456"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["submitted"] is True
        assert received == ["123456"]
    finally:
        await tc.close()


async def test_two_fa_submit_returns_seq_from_callback(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """The seq number returned by the callback is forwarded to the client."""
    server = MediaServer(
        db=db,
        port=0,
        two_fa_callback=lambda _code: 7,
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/auth/2fa", json={"code": "123456"})
        assert resp.status == 200
        data = await resp.json()
        assert data["submitted"] is True
        assert data["seq"] == 7
    finally:
        await tc.close()


async def test_two_fa_submit_non_numeric_rejected(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = MediaServer(db=db, port=0, two_fa_callback=lambda _: 0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/auth/2fa", json={"code": "abc123"})
        assert resp.status == 400
    finally:
        await tc.close()


async def test_two_fa_submit_wrong_length_rejected(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = MediaServer(db=db, port=0, two_fa_callback=lambda _: 0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/auth/2fa", json={"code": "1234"})
        assert resp.status == 400
    finally:
        await tc.close()


@pytest.mark.parametrize(("waiting", "status"), [(True, 200), (False, 409)])
async def test_new_two_fa_code_request(
    db: ClipDatabase, waiting: bool, status: int
) -> None:
    server = MediaServer(db=db, port=0, new_two_fa_code_callback=lambda: waiting)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/auth/2fa/new-code")
        assert resp.status == status
    finally:
        await tc.close()


async def test_new_two_fa_code_no_callback_returns_503(client: TestClient) -> None:
    resp = await client.post("/api/auth/2fa/new-code")
    assert resp.status == 503


async def test_two_fa_no_callback_returns_503(client: TestClient) -> None:
    """Without a two_fa_callback the endpoint returns 503."""
    resp = await client.post("/api/auth/2fa", json={"code": "000000"})
    assert resp.status == 503


# ---------------------------------------------------------------------------
# /api/stats — disk field from extra_status (not request.app)
# ---------------------------------------------------------------------------


async def test_stats_returns_disk_from_extra_status(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Storage section is populated from MediaServer.extra_status['disk'], not
    from request.app (which is aiohttp's internal dict and is never populated)."""
    server = MediaServer(db=db, port=0)
    server.extra_status = {
        "connected": True,
        "disk": {
            "used_mb": 512.0,
            "free_gb": 10.5,
            "used_bytes": 536870912,
            "free_bytes": 11274289152,
            "total_bytes": 21474836480,
            "total_gb": 20.0,
            "quota_bytes": 10737418240,
            "quota_gb": 10.0,
        },
    }
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/stats")
        assert resp.status == 200
        data = await resp.json()
        assert "disk" in data, "disk key must be present when extra_status has it"
        assert data["disk"]["used_mb"] == 512.0
        assert data["disk"]["free_gb"] == 10.5
        assert data["connected"] is True
    finally:
        await tc.close()


async def test_stats_no_disk_when_extra_status_empty(client: TestClient) -> None:
    """When extra_status is empty (server just started), disk is absent from
    the stats response — the JS handles this gracefully with `if (s.disk)`."""
    resp = await client.get("/api/stats")
    assert resp.status == 200
    data = await resp.json()
    # 'disk' key should not appear since extra_status is empty
    assert "disk" not in data


# ---------------------------------------------------------------------------
# Streaming — footage may be cached by the browser, never by a proxy
# ---------------------------------------------------------------------------


async def test_stream_full_has_cache_control(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """The browser may keep the video, to seek without re-fetching it; a shared
    cache may not (BCD-172)."""
    fp = tmp_path / "cc.mp4"
    fp.write_bytes(b"Y" * 512)
    await db.add_clip(_make_clip("cc1", path=str(fp)))
    resp = await client.get("/api/clips/cc1/stream")
    assert resp.status == 200
    assert resp.headers["Cache-Control"] == "private, max-age=3600"

    again = await client.get(
        "/api/clips/cc1/stream", headers={"If-None-Match": resp.headers["ETag"]}
    )
    assert again.status == 304
    assert again.headers["Cache-Control"] == "private, max-age=3600"


async def test_stream_range_has_cache_control(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """A partial-content (range) response is private too."""
    fp = tmp_path / "ccr.mp4"
    fp.write_bytes(b"Z" * 512)
    await db.add_clip(_make_clip("ccr1", path=str(fp)))
    resp = await client.get("/api/clips/ccr1/stream", headers={"Range": "bytes=0-99"})
    assert resp.status == 206
    assert resp.headers["Cache-Control"] == "private, max-age=3600"


async def test_thumbnail_is_not_publicly_cacheable(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    fp = tmp_path / "th.mp4"
    fp.write_bytes(b"v")
    fp.with_suffix(".jpg").write_bytes(b"\xff\xd8\xff")
    await db.add_clip(_make_clip("th1", path=str(fp)))
    resp = await client.get("/api/clips/th1/thumb")
    assert resp.status == 200
    assert resp.headers["Cache-Control"] == "private, max-age=3600"


# ---------------------------------------------------------------------------
# AI Analysis endpoints
# ---------------------------------------------------------------------------


async def test_ai_status_disabled(client: TestClient) -> None:
    resp = await client.get("/api/ai/status")
    assert resp.status == 200
    data = await resp.json()
    assert data["enabled"] is False


async def test_ai_usage_disabled(client: TestClient) -> None:
    resp = await client.get("/api/ai/usage")
    assert resp.status == 200
    data = await resp.json()
    assert data["enabled"] is False
    assert "total_analyses" in data
    assert "by_model" in data


async def test_ai_usage_returns_token_stats(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("u1"))
    await db.add_analysis_result(
        {
            "clip_id": "u1",
            "camera": "Front Door",
            "model": "llava:7b",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "tokens_prompt": 120,
            "tokens_completion": 40,
        }
    )
    resp = await client.get("/api/ai/usage")
    assert resp.status == 200
    data = await resp.json()
    assert data["total_analyses"] == 1
    assert data["total_tokens_prompt"] == 120
    assert data["total_tokens_completion"] == 40
    assert data["total_tokens"] == 160
    assert len(data["by_model"]) == 1
    assert data["by_model"][0]["model"] == "llava:7b"


async def test_ai_usage_computes_cost_for_known_model(
    client: TestClient, db: ClipDatabase
) -> None:
    """by_model rows are priced from the real per-model pricing table.

    "llava:7b" isn't a priced model (Ollama), so its row gets cost=None and
    doesn't contribute to the total; "gpt-4o-mini" is priced at
    $0.15/$0.60 per 1M tokens regardless of which analyzer is currently active.
    """
    await db.add_clip(_make_clip("u1"))
    await db.add_analysis_result(
        {
            "clip_id": "u1",
            "camera": "Front Door",
            "model": "gpt-4o-mini",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "tokens_prompt": 1_000_000,
            "tokens_completion": 1_000_000,
        }
    )
    resp = await client.get("/api/ai/usage")
    data = await resp.json()

    row = next(m for m in data["by_model"] if m["model"] == "gpt-4o-mini")
    assert row["cost"] == pytest.approx(0.15 + 0.60)
    assert data["total_estimated_cost"] == pytest.approx(0.15 + 0.60)


async def test_ai_usage_unpriced_model_cost_is_none(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("u1"))
    await db.add_analysis_result(
        {
            "clip_id": "u1",
            "camera": "Front Door",
            "model": "llava:7b",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "tokens_prompt": 100,
            "tokens_completion": 40,
        }
    )
    resp = await client.get("/api/ai/usage")
    data = await resp.json()

    row = next(m for m in data["by_model"] if m["model"] == "llava:7b")
    assert row["cost"] is None
    assert data["total_estimated_cost"] is None


async def test_ai_usage_escalation_row_priced_separately(
    client: TestClient, db: ClipDatabase
) -> None:
    """An OpenAI escalation shows up as its own by_model row, priced at the
    escalation model's own rate rather than folded into tier 1's row."""
    await db.add_clip(_make_clip("u1"))
    await db.add_analysis_result(
        {
            "clip_id": "u1",
            "camera": "Front Door",
            "model": "gpt-4o-mini",
            "response_text": "",
            "is_suspicious": True,
            "confidence": 0.9,
            "summary": "Escalated",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "tokens_prompt": 1_000_000,
            "tokens_completion": 1_000_000,
            "escalation_model": "gpt-4o",
            "escalation_tokens_prompt": 1_000_000,
            "escalation_tokens_completion": 1_000_000,
        }
    )
    resp = await client.get("/api/ai/usage")
    data = await resp.json()

    assert data["total_escalations"] == 1
    assert data["total_escalation_tokens"] == 2_000_000
    tier1 = next(m for m in data["by_model"] if m["model"] == "gpt-4o-mini")
    escalated = next(m for m in data["by_model"] if m["model"] == "gpt-4o")
    assert tier1["escalated"] is False
    assert escalated["escalated"] is True
    assert tier1["cost"] == pytest.approx(0.15 + 0.60)
    assert escalated["cost"] == pytest.approx(2.50 + 10.00)
    assert data["total_estimated_cost"] == pytest.approx(0.15 + 0.60 + 2.50 + 10.00)


async def test_ai_usage_escalation_dedupes_across_provider_values(
    client: TestClient, db: ClipDatabase
) -> None:
    """Regression test for the AI Usage tab showing the same escalation
    model twice: rows from before ``escalation_provider`` existed backfill
    to ``''``, which used to produce a second duplicate-looking ``by_model``
    row alongside newer rows carrying the real provider value."""
    await db.add_clip(_make_clip("u1"))
    await db.add_clip(_make_clip("u2"))
    await db.add_analysis_result(
        {
            "clip_id": "u1",
            "camera": "Front Door",
            "model": "gpt-4o-mini",
            "response_text": "",
            "is_suspicious": True,
            "confidence": 0.9,
            "summary": "Escalated",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "tokens_prompt": 100,
            "tokens_completion": 20,
            "escalation_model": "gpt-4o",
            "escalation_tokens_prompt": 300,
            "escalation_tokens_completion": 60,
            "escalation_provider": "",
        }
    )
    await db.add_analysis_result(
        {
            "clip_id": "u2",
            "camera": "Front Door",
            "model": "gpt-4o-mini",
            "response_text": "",
            "is_suspicious": True,
            "confidence": 0.9,
            "summary": "Escalated",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-02T09:00:00+00:00",
            "tokens_prompt": 100,
            "tokens_completion": 20,
            "escalation_model": "gpt-4o",
            "escalation_tokens_prompt": 300,
            "escalation_tokens_completion": 60,
            "escalation_provider": "openai",
        }
    )

    resp = await client.get("/api/ai/usage")
    data = await resp.json()

    escalated_rows = [m for m in data["by_model"] if m["model"] == "gpt-4o"]
    assert len(escalated_rows) == 1
    assert escalated_rows[0]["analyses"] == 2
    assert escalated_rows[0]["tokens_prompt"] == 600
    assert escalated_rows[0]["tokens_completion"] == 120


async def test_ai_usage_daily_empty(client: TestClient) -> None:
    resp = await client.get("/api/ai/usage")
    data = await resp.json()
    assert data["daily"] == []


async def test_ai_usage_daily_totals_for_today(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("u1"))
    now = datetime.now(UTC).isoformat()
    await db.add_analysis_result(
        {
            "clip_id": "u1",
            "camera": "Front Door",
            "model": "gpt-4o-mini",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": now,
            "tokens_prompt": 1_000_000,
            "tokens_completion": 1_000_000,
        }
    )

    resp = await client.get("/api/ai/usage")
    data = await resp.json()

    assert len(data["daily"]) == 1
    row = data["daily"][0]
    # Bucketed by local calendar day (see database._local_days),
    # not the UTC date — this host's real UTC offset makes the two diverge
    # for part of each day, which is exactly the bug this asserts against.
    assert row["day"] == datetime.now(UTC).astimezone().date().isoformat()
    assert row["analyses"] == 1
    assert row["tokens_total"] == 2_000_000
    assert row["cost"] == pytest.approx(0.15 + 0.60)


async def test_ai_usage_gives_the_charts_every_day_and_each_camera(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("u1"))
    await db.add_analysis_result(
        {
            "clip_id": "u1",
            "camera": "Front Door",
            "model": "gpt-4o-mini",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": datetime.now(UTC).isoformat(),
        }
    )

    data = await (await client.get("/api/ai/usage")).json()

    today = datetime.now(UTC).astimezone().date()
    assert data["chart_days"] == [
        (today - timedelta(days=n)).isoformat() for n in range(13, -1, -1)
    ]
    assert data["daily_cameras"] == [
        {"day": today.isoformat(), "camera": "Front Door", "analyses": 1}
    ]


async def test_ai_usage_daily_sums_multiple_models_same_day(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("u1"))
    await db.add_clip(_make_clip("u2"))
    now = datetime.now(UTC).isoformat()
    for clip_id, model in (("u1", "gpt-4o-mini"), ("u2", "llava:7b")):
        await db.add_analysis_result(
            {
                "clip_id": clip_id,
                "camera": "Front Door",
                "model": model,
                "response_text": "",
                "is_suspicious": False,
                "confidence": 0.1,
                "summary": "ok",
                "frame_count": 1,
                "analysis_duration": 1.0,
                "analyzed_at": now,
                "tokens_prompt": 100,
                "tokens_completion": 20,
            }
        )

    resp = await client.get("/api/ai/usage")
    data = await resp.json()

    assert len(data["daily"]) == 1
    row = data["daily"][0]
    assert row["analyses"] == 2
    assert row["tokens_total"] == 240  # (100+20) * 2 clips
    # llava:7b is unpriced (Ollama) — only gpt-4o-mini contributes cost.
    assert row["cost"] == pytest.approx((100 * 0.15 + 20 * 0.60) / 1_000_000)


# ---------------------------------------------------------------------------
# Weekly / monthly usage rollups (/api/ai/usage/periods)
# ---------------------------------------------------------------------------


def _price(model: str):
    return {"gpt-4o": (2.50, 10.00), "gpt-4o-mini": (0.15, 0.60)}.get(model)


def test_week_of_uses_the_iso_year_not_the_calendar_year() -> None:
    """A late-December day can belong to week 01 of the *next* ISO year.

    Labelling it with the calendar year would split one week across two
    buckets that then sort apart from each other.
    """
    assert MediaServer._week_of("2025-12-29") == "2026-W01"  # Monday of ISO W01
    assert MediaServer._week_of("2025-12-28") == "2025-W52"  # the Sunday before
    assert MediaServer._week_of("2026-02-16") == "2026-W08"


def test_bucket_usage_rows_prices_each_model_then_sums_into_its_bucket() -> None:
    """A bucket can span models on very different rates, so summed tokens must
    never be priced at any single rate."""
    rows = [
        {
            "day": "2026-01-05",
            "model": "gpt-4o",
            "analyses": 10,
            "tokens_prompt": 1_000_000,
            "tokens_completion": 0,
            "escalated": False,
        },
        {
            "day": "2026-01-06",
            "model": "gpt-4o-mini",
            "analyses": 5,
            "tokens_prompt": 1_000_000,
            "tokens_completion": 0,
            "escalated": False,
        },
    ]

    out = MediaServer._bucket_usage_rows(rows, _price, MediaServer._week_of)

    assert len(out) == 1
    assert out[0]["period"] == "2026-W02"
    assert out[0]["analyses"] == 15
    assert out[0]["tokens_total"] == 2_000_000
    assert out[0]["cost"] == pytest.approx(2.50 + 0.15)


def test_bucket_usage_rows_counts_escalation_tokens_but_not_its_analyses() -> None:
    """An escalation row is a second call about a clip already counted by its
    tier-1 row — its tokens are real spend, its clip is not a new clip."""
    rows = [
        {
            "day": "2026-01-05",
            "model": "gpt-4o-mini",
            "analyses": 4,
            "tokens_prompt": 1000,
            "tokens_completion": 0,
            "escalated": False,
        },
        {
            "day": "2026-01-05",
            "model": "gpt-4o",
            "analyses": 4,
            "tokens_prompt": 500,
            "tokens_completion": 0,
            "escalated": True,
        },
    ]

    out = MediaServer._bucket_usage_rows(rows, _price, lambda d: d[:7])

    assert out[0]["analyses"] == 4
    assert out[0]["tokens_total"] == 1500


def test_bucket_usage_rows_counts_failed_tokens_but_no_clip() -> None:
    base = {"day": "2026-03-01", "model": "gpt-4o-mini", "tokens_completion": 0}
    rows = [
        {**base, "analyses": 2, "tokens_prompt": 100},
        {**base, "analyses": 3, "tokens_prompt": 50, "failed": True},
    ]

    out = MediaServer._bucket_usage_rows(rows, _price, lambda d: d)

    assert out[0]["analyses"] == 2
    assert out[0]["tokens_prompt"] == 150


def test_bucket_usage_rows_leaves_an_entirely_unpriced_bucket_as_none() -> None:
    """A free/local provider must not be shown a fabricated $0.00."""
    rows = [
        {
            "day": "2026-01-05",
            "model": "llava:7b",
            "analyses": 2,
            "tokens_prompt": 900,
            "tokens_completion": 100,
            "escalated": False,
        }
    ]

    out = MediaServer._bucket_usage_rows(rows, _price, lambda d: d[:7])

    assert out[0]["cost"] is None
    assert out[0]["tokens_total"] == 1000


def test_bucket_usage_rows_returns_newest_bucket_first() -> None:
    rows = [
        {
            "day": d,
            "model": "gpt-4o-mini",
            "analyses": 1,
            "tokens_prompt": 10,
            "tokens_completion": 0,
            "escalated": False,
        }
        for d in ("2026-01-05", "2026-03-05", "2026-02-05")
    ]

    out = MediaServer._bucket_usage_rows(rows, _price, lambda d: d[:7])

    assert [r["period"] for r in out] == ["2026-03", "2026-02", "2026-01"]


async def test_ai_usage_periods_endpoint_buckets_by_week_and_month(
    client: TestClient, db: ClipDatabase
) -> None:
    """Both granularities come back from one request, so the page can switch
    between Week and Month without another round trip."""
    await db.add_clip(_make_clip("p1"))
    now = datetime.now(UTC)
    await db.add_analysis_result(
        {
            "clip_id": "p1",
            "camera": "Front Door",
            "model": "gpt-4o-mini",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": now.isoformat(),
            "tokens_prompt": 1_000_000,
            "tokens_completion": 1_000_000,
        }
    )

    resp = await client.get("/api/ai/usage/periods")
    assert resp.status == 200
    data = await resp.json()

    today = now.astimezone().date()
    assert [r["period"] for r in data["monthly"]] == [today.strftime("%Y-%m")]
    iso = today.isocalendar()
    assert [r["period"] for r in data["weekly"]] == [f"{iso.year}-W{iso.week:02d}"]
    for row in (data["weekly"][0], data["monthly"][0]):
        assert row["analyses"] == 1
        assert row["tokens_total"] == 2_000_000
        assert row["cost"] == pytest.approx(0.15 + 0.60)


async def test_ai_usage_periods_endpoint_is_empty_without_analyses(
    client: TestClient,
) -> None:
    resp = await client.get("/api/ai/usage/periods")

    assert resp.status == 200
    assert await resp.json() == {"weekly": [], "monthly": []}


async def test_ai_usage_periods_trims_to_the_most_recent_buckets(
    db: ClipDatabase,
) -> None:
    """The lookback reaches into a 13th, partial month; showing it would put a
    half-counted month next to whole ones."""
    days = [f"2026-{m:02d}-15" for m in range(1, 13)] + ["2025-12-15", "2025-11-15"]
    rows = [
        {
            "day": d,
            "model": "gpt-4o-mini",
            "analyses": 1,
            "tokens_prompt": 10,
            "tokens_completion": 0,
            "escalated": False,
        }
        for d in days
    ]

    async def _fake_daily(days: int = 14):
        assert days == MediaServer._PERIOD_LOOKBACK_DAYS
        return rows

    server = MediaServer(db=db, port=0)
    server._db.get_daily_usage_stats = _fake_daily  # type: ignore[method-assign]

    out = await server._build_period_usage(_price)

    assert len(out["monthly"]) == MediaServer._PERIOD_BUCKETS
    assert out["monthly"][0]["period"] == "2026-12"
    assert out["monthly"][-1]["period"] == "2026-01"  # 2025 trimmed off
    assert len(out["weekly"]) == MediaServer._PERIOD_BUCKETS


async def test_ai_usage_daily_still_uses_the_day_key(
    client: TestClient, db: ClipDatabase
) -> None:
    """The daily table predates the weekly/monthly views and is part of the
    already-published /api/ai/usage shape — it must keep emitting `day`, not
    the generic `period` key the rollups use."""
    await db.add_clip(_make_clip("d1"))
    await db.add_analysis_result(
        {
            "clip_id": "d1",
            "camera": "Front Door",
            "model": "gpt-4o-mini",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": datetime.now(UTC).isoformat(),
            "tokens_prompt": 100,
            "tokens_completion": 20,
        }
    )

    data = await (await client.get("/api/ai/usage")).json()

    assert "day" in data["daily"][0]
    assert "period" not in data["daily"][0]


async def test_ai_usage_clear_endpoint(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("u1"))
    await db.add_analysis_result(
        {
            "clip_id": "u1",
            "camera": "Front Door",
            "model": "llava:7b",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "tokens_prompt": 120,
            "tokens_completion": 40,
        }
    )
    resp = await client.get("/api/ai/usage")
    assert (await resp.json())["total_analyses"] == 1

    clear_resp = await client.delete("/api/ai/usage")
    assert clear_resp.status == 200
    assert (await clear_resp.json())["cleared"] is True

    resp = await client.get("/api/ai/usage")
    data = await resp.json()
    assert data["total_analyses"] == 0
    assert data["by_model"] == []


async def test_ai_models_disabled(client: TestClient) -> None:
    resp = await client.get("/api/ai/models")
    assert resp.status == 200
    data = await resp.json()
    assert data["enabled"] is False
    assert data["models"] == []


async def test_ai_queue_disabled(client: TestClient) -> None:
    resp = await client.get("/api/ai/queue")
    assert resp.status == 200
    data = await resp.json()
    assert data["enabled"] is False


async def test_ai_queue_failed_empty(client: TestClient) -> None:
    resp = await client.get("/api/ai/queue/failed")
    assert resp.status == 200
    assert await resp.json() == []


async def test_ai_queue_failed_lists_error_details(
    client: TestClient, db: ClipDatabase
) -> None:
    """Available even though this fixture's client has no AnalysisQueue
    wired up (see test_ai_queue_disabled above) -- mirrors
    test_gdrive_queue_failed_works_without_gdrive_client_configured: a
    failed row's error is meaningful to look at regardless."""
    await db.add_clip(_make_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/c1.mp4")
    await db.requeue_for_retry("c1", retry_count=1, error="transient")
    await db.update_queue_status("c1", "failed", error="Ollama timeout")

    resp = await client.get("/api/ai/queue/failed")
    data = await resp.json()
    assert len(data) == 1
    assert data[0]["clip_id"] == "c1"
    assert data[0]["camera"] == "Front Door"
    assert data[0]["error_message"] == "Ollama timeout"
    assert data[0]["retry_count"] == 1


async def test_ai_suspicious_empty(client: TestClient) -> None:
    resp = await client.get("/api/ai/suspicious")
    assert resp.status == 200
    data = await resp.json()
    assert data == {"items": [], "total": 0}


async def test_ai_clip_result_not_found(client: TestClient) -> None:
    resp = await client.get("/api/ai/results/nonexistent")
    assert resp.status == 200


async def test_ai_suspicious_returns_results(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("s1"))
    await db.add_analysis_result(
        {
            "clip_id": "s1",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "Suspicious person",
            "is_suspicious": True,
            "confidence": 0.85,
            "summary": "Unknown person near car",
            "frame_count": 3,
            "analysis_duration": 4.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    resp = await client.get("/api/ai/suspicious")
    assert resp.status == 200
    data = await resp.json()
    assert data["total"] == 1
    assert len(data["items"]) == 1
    assert data["items"][0]["clip_id"] == "s1"
    assert data["items"][0]["is_suspicious"] is True


async def test_ai_analyze_now_no_analyzer(client: TestClient) -> None:
    resp = await client.post("/api/ai/analyze/c1")
    assert resp.status == 400


# ---------------------------------------------------------------------------
# /api/ai/moondream/install-status
# ---------------------------------------------------------------------------


async def test_moondream_install_status_returns_json(client: TestClient) -> None:
    resp = await client.get("/api/ai/moondream/install-status")
    assert resp.status == 200
    data = await resp.json()
    assert "installed" in data
    assert isinstance(data["installed"], bool)
    assert "install_state" in data
    assert "status" in data["install_state"]


# ---------------------------------------------------------------------------
# /api/ai/moondream/install
# ---------------------------------------------------------------------------


async def test_moondream_install_returns_installing_or_already_installed(
    client: TestClient, hold_back_task: HoldBackTask
) -> None:
    from blink_downloader.media_server import ai as ms

    # Reset state
    ms._moondream_install_state = {"status": "idle", "log": ""}

    with (
        patch(
            "blink_downloader.media_server.ai._moondream_arch_supported",
            return_value=True,
        ),
        patch(
            "blink_downloader.media_server.ai._is_moondream_installed",
            return_value=False,
        ),
        hold_back_task("_run_install"),
    ):
        resp = await client.post("/api/ai/moondream/install")

    assert resp.status == 200
    data = await resp.json()
    assert data["status"] in ("installing", "already_installed")


async def test_moondream_install_logs_a_packages_dir_it_cannot_create(
    client: TestClient,
    hold_back_task: HoldBackTask,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A packages directory that can't be created is logged rather than
    failing the request; the install still starts."""
    from blink_downloader.media_server import ai as ms

    monkeypatch.setattr(ms, "_moondream_install_state", {"status": "idle", "log": ""})
    not_a_dir = tmp_path / "not-a-dir"
    not_a_dir.write_text("")

    with (
        patch(
            "blink_downloader.media_server.ai._moondream_arch_supported",
            return_value=True,
        ),
        patch(
            "blink_downloader.media_server.ai._is_moondream_installed",
            return_value=False,
        ),
        patch(
            "blink_downloader.media_server.ai._MOONDREAM_PACKAGES_DIR",
            not_a_dir / "moondream_packages",
        ),
        hold_back_task("_run_install"),
        caplog.at_level("WARNING"),
    ):
        resp = await client.post("/api/ai/moondream/install")

    assert resp.status == 200
    assert await resp.json() == {"status": "installing"}
    assert "Could not create moondream packages dir" in caplog.text


async def test_moondream_install_already_installed(client: TestClient) -> None:
    from unittest.mock import patch

    with patch(
        "blink_downloader.media_server.ai._is_moondream_installed", return_value=True
    ):
        resp = await client.post("/api/ai/moondream/install")

    assert resp.status == 200
    data = await resp.json()
    assert data["status"] == "already_installed"


async def test_moondream_install_already_in_progress(client: TestClient) -> None:
    from unittest.mock import patch

    from blink_downloader.media_server import ai as ms

    ms._moondream_install_state = {"status": "installing", "log": "in progress"}

    with patch(
        "blink_downloader.media_server.ai._is_moondream_installed", return_value=False
    ):
        resp = await client.post("/api/ai/moondream/install")

    assert resp.status == 200
    data = await resp.json()
    assert data["status"] == "installing"

    # Restore state
    ms._moondream_install_state = {"status": "idle", "log": ""}


# ---------------------------------------------------------------------------
# /api/ai/camera-configs  (GET + PUT)
# ---------------------------------------------------------------------------


async def test_ai_camera_configs_get_empty(client: TestClient) -> None:
    """GET returns an empty list when no cameras and no saved configs."""
    resp = await client.get("/api/ai/camera-configs")
    assert resp.status == 200
    data = await resp.json()
    assert isinstance(data, list)


async def test_ai_camera_configs_get_excludes_cameras_no_longer_on_the_account(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A camera_configs.json entry for a camera that no longer exists under
    that name on the Blink account (e.g. renamed before this add-on's
    rename-tracking ever observed the old name -- the only way rename
    migration can ever fire) must not keep showing up forever as if it
    were still a real, selectable camera. Regression test for a live report:
    a renamed camera's old default name ("Outdoor 4 - JTU8"-style) kept
    appearing in the AI Analysis Configuration modal alongside the real
    cameras.
    """
    await db.add_clip(_make_clip("c1", camera="Inside House"))
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(
        json.dumps(
            [
                {
                    "camera": "Outdoor 4 - JTU8",
                    "description": "",
                    "custom_prompt": "",
                    "is_car_camera": False,
                    "car_zone": None,
                    "auto_analyze": True,
                },
                {
                    "camera": "Front Door",
                    "description": "Still real, just no recent clips",
                    "custom_prompt": "",
                    "is_car_camera": False,
                    "car_zone": None,
                    "auto_analyze": True,
                },
                {
                    "camera": "Inside House",
                    "description": "Has a recent clip too",
                    "custom_prompt": "",
                    "is_car_camera": False,
                    "car_zone": None,
                    "auto_analyze": True,
                },
            ]
        )
    )
    server = MediaServer(
        db=db, port=0, list_camera_names=lambda: ["Front Door", "Inside House"]
    )
    with patch.object(server, "_CAMERA_CONFIGS_FILE", cfg_file):
        tc = TestClient(TestServer(server._build_app()))
        await tc.start_server()
        try:
            resp = await tc.get("/api/ai/camera-configs")
            data = await resp.json()
        finally:
            await tc.close()

    names = [c["camera"] for c in data]
    assert "Outdoor 4 - JTU8" not in names
    assert "Front Door" in names
    # A configured camera that also has recent clips must appear exactly
    # once (via the recent-clips pass), not duplicated by the "configured
    # but not recently clipped" pass too.
    assert names.count("Inside House") == 1
    inside_house = next(c for c in data if c["camera"] == "Inside House")
    assert inside_house["description"] == "Has a recent clip too"


async def test_ai_camera_configs_get_excludes_a_stale_camera_that_has_clip_history(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A renamed-away camera that already had real clips *before* the
    rename (the common case, not the "battery-dead, never clipped" case
    the sibling test above covers) must also disappear from the AI/
    Vehicles camera list. Regression test for a live report: "Inside" (534
    old clips, renamed to "Inside House") kept showing up in the Vehicles
    tab -- because it went through the *first* pass below (built from
    clip-history cam_names), which previously had no live-camera check at
    all; only the second pass (configured-but-unclipped entries) did.
    """
    await db.add_clip(_make_clip("c1", camera="Inside"))
    await db.add_clip(_make_clip("c2", camera="Inside House"))
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(
        json.dumps(
            [
                {
                    "camera": "Inside",
                    "description": "",
                    "custom_prompt": "",
                    "is_car_camera": True,
                    "car_zone": None,
                    "auto_analyze": True,
                }
            ]
        )
    )
    server = MediaServer(
        db=db, port=0, list_camera_names=lambda: ["Inside House", "Front Door"]
    )
    with patch.object(server, "_CAMERA_CONFIGS_FILE", cfg_file):
        tc = TestClient(TestServer(server._build_app()))
        await tc.start_server()
        try:
            resp = await tc.get("/api/ai/camera-configs")
            data = await resp.json()
        finally:
            await tc.close()

    names = [c["camera"] for c in data]
    assert "Inside" not in names
    assert "Inside House" in names


async def test_ai_camera_configs_get_keeps_stale_entries_without_a_live_camera_list(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Without a live camera list wired in at all (list_camera_names is
    None) -- e.g. before Blink has connected yet -- fall back to the old
    behavior rather than risk hiding every not-yet-clipped camera's
    settings just because there's nothing to check against.
    """
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(
        json.dumps(
            [
                {
                    "camera": "Outdoor 4 - JTU8",
                    "description": "",
                    "custom_prompt": "",
                    "is_car_camera": False,
                    "car_zone": None,
                    "auto_analyze": True,
                }
            ]
        )
    )
    server = MediaServer(db=db, port=0)
    with patch.object(server, "_CAMERA_CONFIGS_FILE", cfg_file):
        tc = TestClient(TestServer(server._build_app()))
        await tc.start_server()
        try:
            resp = await tc.get("/api/ai/camera-configs")
            data = await resp.json()
        finally:
            await tc.close()

    assert {c["camera"] for c in data} == {"Outdoor 4 - JTU8"}


async def test_ai_camera_configs_get_includes_live_camera_with_no_clips_or_config(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A real, currently-live camera that has neither downloaded clip
    history nor a saved camera_configs.json entry yet (freshly added to the
    account, or one whose first clip just hasn't downloaded yet -- a fresh
    per-camera tracker cursor only looks forward, so real pre-existing
    footage on Blink's side does not retroactively populate local clip
    history) must still appear here with default settings -- mirrors
    _handle_cameras's identical union for the exact same reason. Regression
    test for a live report: a 5th camera ("Inside House 2", confirmed via
    blinkpy's own topology log to have real recorded footage on Blink's
    side) was completely invisible on the AI tab's Camera Configurations
    section, the Vehicles tab, and the AI Analysis Configuration modal --
    neither of this function's two passes (clip-history-based, or saved-
    config-based) had any way to surface it.
    """
    await db.add_clip(_make_clip("c1", camera="Front Door"))
    cfg_file = tmp_path / "camera_configs.json"  # never written
    server = MediaServer(
        db=db,
        port=0,
        list_camera_names=lambda: ["Front Door", "Inside House 2"],
    )
    with patch.object(server, "_CAMERA_CONFIGS_FILE", cfg_file):
        tc = TestClient(TestServer(server._build_app()))
        await tc.start_server()
        try:
            resp = await tc.get("/api/ai/camera-configs")
            data = await resp.json()
        finally:
            await tc.close()

    names = [c["camera"] for c in data]
    assert "Inside House 2" in names
    fresh = next(c for c in data if c["camera"] == "Inside House 2")
    assert fresh["description"] == ""
    assert fresh["custom_prompt"] == ""
    assert fresh["is_car_camera"] is False
    assert fresh["car_zone"] is None
    assert fresh["auto_analyze"] is True


# ---------------------------------------------------------------------------
# Camera settings that must hold across renames and spelling differences.
# Reported as "I turned automatic AI analysis off for one camera, saved, and
# when I came back it was on again" -- each test below is one way a saved
# setting was found under a different name than it was saved under.
# ---------------------------------------------------------------------------


def _camera_entry(camera: str, **overrides: Any) -> dict[str, Any]:
    return {
        "camera": camera,
        "description": "",
        "custom_prompt": "",
        "is_car_camera": False,
        "car_zone": None,
        "auto_analyze": True,
        **overrides,
    }


@contextlib.asynccontextmanager
async def _camera_configs_client(
    db: ClipDatabase,
    tmp_path: Path,
    *,
    live: list[str] | None = None,
    configs: list[dict[str, Any]] | None = None,
    aliases: dict[str, str] | None = None,
    **server_kwargs: Any,
) -> AsyncGenerator[tuple[TestClient, MediaServer, Path]]:
    """A test client whose camera configs / aliases files live in *tmp_path*."""
    cfg_file = tmp_path / "camera_configs.json"
    if configs is not None:
        cfg_file.write_text(json.dumps(configs))
    alias_file = tmp_path / "camera_name_aliases.json"
    if aliases is not None:
        alias_file.write_text(json.dumps(aliases))
    server = MediaServer(
        db=db,
        port=0,
        list_camera_names=(lambda: list(live)) if live is not None else None,
        **server_kwargs,
    )
    with (
        patch.object(server, "_CAMERA_CONFIGS_FILE", cfg_file),
        patch.object(server, "_CAMERA_NAME_ALIASES_FILE", alias_file),
    ):
        tc = TestClient(TestServer(server._build_app()))
        await tc.start_server()
        try:
            yield tc, server, cfg_file
        finally:
            await tc.close()


async def _switch_automatic_analysis(
    tc: TestClient, camera: str, enabled: bool
) -> dict[str, bool]:
    """What the AI Analysis Configuration modal does -- read the list, flip one
    camera, save it back with the revision it read -- then read it again."""
    got = await tc.get("/api/ai/camera-configs")
    latest = await got.json()
    payload = [
        {**c, "auto_analyze": enabled if c["camera"] == camera else c["auto_analyze"]}
        for c in latest
    ]
    saved = await tc.put(
        "/api/ai/camera-configs",
        json=payload,
        headers={"If-Match": got.headers["ETag"]},
    )
    assert saved.status == 200, await saved.text()
    reread = await tc.get("/api/ai/camera-configs")
    return {c["camera"]: c["auto_analyze"] for c in await reread.json()}


async def test_turning_automatic_analysis_off_for_one_camera_sticks(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await db.add_clip(_make_clip("c1", camera="Front Door"))
    await db.add_clip(_make_clip("c2", camera="Backyard"))
    disabled: list[set[str]] = []

    async with _camera_configs_client(
        db,
        tmp_path,
        live=["Front Door", "Backyard"],
        update_auto_analysis_cameras=disabled.append,
    ) as (tc, _server, cfg_file):
        state = await _switch_automatic_analysis(tc, "Backyard", False)
        # ...and still off on every later visit, until it is turned on again.
        again = await (await tc.get("/api/ai/camera-configs")).json()
        back_on = await _switch_automatic_analysis(tc, "Backyard", True)

    assert state == {"Front Door": True, "Backyard": False}
    assert {c["camera"]: c["auto_analyze"] for c in again} == state
    assert back_on == {"Front Door": True, "Backyard": True}
    assert disabled == [{"Backyard"}, set()]
    assert json.loads(cfg_file.read_text())[1]["auto_analyze"] is True


async def test_camera_config_is_found_when_clip_history_spells_the_name_differently(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """The clip history reports one spelling per camera (``MIN(camera)`` of
    every spelling it holds), the saved entry and Blink may each use another.
    Looking the entry up by exact spelling missed it, so the camera showed
    the defaults -- automatic analysis back on -- and the entry reappeared as
    a second row of the same camera."""
    await db.add_clip(_make_clip("c1", camera="Front door"))
    configs = [_camera_entry("Front Door", description="Entry", auto_analyze=False)]

    async with _camera_configs_client(
        db, tmp_path, live=["Front Door"], configs=configs
    ) as (tc, _server, _cfg):
        data = await (await tc.get("/api/ai/camera-configs")).json()

    assert [c["camera"] for c in data] == ["Front Door"]
    assert data[0]["description"] == "Entry"
    assert data[0]["auto_analyze"] is False


async def test_camera_config_with_no_clips_is_one_row_under_blinks_spelling(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A saved entry for a camera without clips, spelled differently from
    Blink's name, is that camera -- not a second row, and not lost."""
    configs = [_camera_entry("front door", auto_analyze=False)]

    async with _camera_configs_client(
        db, tmp_path, live=["Front Door"], configs=configs
    ) as (tc, _server, _cfg):
        data = await (await tc.get("/api/ai/camera-configs")).json()

    assert [(c["camera"], c["auto_analyze"]) for c in data] == [("Front Door", False)]


async def test_turning_automatic_analysis_off_sticks_for_a_camera_that_reuses_a_renamed_name(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """ "Garage" was renamed to "Driveway" once, so ``Garage -> Driveway`` is
    still on disk; another camera is now called "Garage". Saving rewrote its
    entry onto Driveway -- where the last one in the list won -- so the switch
    flipped the wrong camera and the right one never kept it."""
    await db.add_clip(_make_clip("c1", camera="Driveway"))
    await db.add_clip(_make_clip("c2", camera="Garage"))

    async with _camera_configs_client(
        db, tmp_path, live=["Driveway", "Garage"], aliases={"Garage": "Driveway"}
    ) as (tc, _server, cfg_file):
        state = await _switch_automatic_analysis(tc, "Garage", False)

    assert state == {"Driveway": True, "Garage": False}
    assert {c["camera"] for c in json.loads(cfg_file.read_text())} == {
        "Driveway",
        "Garage",
    }


async def test_a_camera_name_that_is_live_again_is_not_an_alias(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """The aliases the tab is told about are only the ones still standing for
    a rename; one whose old name a camera carries again is left out."""
    aliases = {"Garage": "Driveway", "Porch": "Front Door"}

    async with _camera_configs_client(
        db, tmp_path, live=["Driveway", "Garage", "Front Door"], aliases=aliases
    ) as (tc, server, _cfg):
        resp = await tc.get("/api/ai/camera-configs")
        header = json.loads(resp.headers["X-Camera-Aliases"])
        effective = server._effective_camera_aliases()

    assert header == {"porch": "Front Door"}
    assert effective == {"porch": "Front Door"}


async def test_every_alias_applies_before_blink_has_reported_its_cameras(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """No camera list yet is a startup window, not "no cameras": a stale
    alias cannot be told from a live one, so aliases apply as they always
    did rather than silently ceasing to."""
    async with _camera_configs_client(
        db, tmp_path, live=[], aliases={"Front Door": "Entryway"}
    ) as (_tc, server, _cfg):
        assert server._effective_camera_aliases() == {"front door": "Entryway"}

    no_provider = MediaServer(db=db, port=0)
    alias_file = tmp_path / "camera_name_aliases.json"
    with patch.object(no_provider, "_CAMERA_NAME_ALIASES_FILE", alias_file):
        assert no_provider._effective_camera_aliases() == {"front door": "Entryway"}


async def test_a_save_from_a_stale_name_still_follows_its_rename(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A page still holding the camera's old name saves it under the new one
    when nothing carries the old name any more."""
    await db.add_clip(_make_clip("c1", camera="Entryway"))
    payload = [_camera_entry("Front Door", auto_analyze=False)]

    async with _camera_configs_client(
        db, tmp_path, live=["Entryway"], aliases={"Front Door": "Entryway"}
    ) as (tc, _server, cfg_file):
        resp = await tc.put("/api/ai/camera-configs", json=payload)
        assert resp.status == 200

    saved = json.loads(cfg_file.read_text())
    assert [(c["camera"], c["auto_analyze"]) for c in saved] == [("Entryway", False)]


async def test_rename_that_only_changes_capitalisation_keeps_the_camera_settings(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """ "Front door" -> "Front Door" is the entry already named new_name, and
    migrating it merged it into itself and dropped it: its description, car
    zone and automatic-analysis switch were gone from the file (and from the
    running analyzer) after a rename that changed no letters."""
    disabled: list[set[str]] = []
    configs = [
        _camera_entry("Other"),
        _camera_entry(
            "Front door", description="Entry", is_car_camera=True, auto_analyze=False
        ),
    ]

    async with _camera_configs_client(
        db,
        tmp_path,
        live=["Other", "Front Door"],
        configs=configs,
        update_auto_analysis_cameras=disabled.append,
    ) as (_tc, server, cfg_file):
        await server.rename_camera("Front door", "Front Door")

    saved = json.loads(cfg_file.read_text())
    assert [c["camera"] for c in saved] == ["Other", "Front Door"]
    assert saved[1]["description"] == "Entry"
    assert saved[1]["is_car_camera"] is True
    assert saved[1]["auto_analyze"] is False
    assert disabled == [{"Front Door"}]


async def test_rename_that_only_changes_capitalisation_folds_duplicate_entries(
    db: ClipDatabase, tmp_path: Path
) -> None:
    configs = [
        _camera_entry("Front door", description="Kept"),
        _camera_entry("front door", description="Dropped", auto_analyze=False),
    ]

    async with _camera_configs_client(db, tmp_path, configs=configs) as (
        _tc,
        server,
        cfg_file,
    ):
        await server.rename_camera("Front door", "Front Door")

    saved = json.loads(cfg_file.read_text())
    assert [(c["camera"], c["description"]) for c in saved] == [("Front Door", "Kept")]
    assert saved[0]["auto_analyze"] is False


async def test_rename_onto_an_existing_entry_keeps_what_was_switched_off_or_on(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Renaming onto a name that already has an entry merges the two. An
    entry that is merely at its defaults must not win: a deliberate "off"
    for automatic analysis, or "on" for a car camera, survives."""
    configs = [
        _camera_entry("Entryway"),
        _camera_entry(
            "Front Door", description="Entry", is_car_camera=True, auto_analyze=False
        ),
    ]

    async with _camera_configs_client(db, tmp_path, configs=configs) as (
        _tc,
        server,
        cfg_file,
    ):
        await server.rename_camera("Front Door", "Entryway")

    saved = json.loads(cfg_file.read_text())
    assert len(saved) == 1
    assert saved[0]["camera"] == "Entryway"
    assert saved[0]["description"] == "Entry"
    assert saved[0]["is_car_camera"] is True
    assert saved[0]["auto_analyze"] is False


def test_merge_camera_config_fields_keeps_the_target_where_it_has_a_value() -> None:
    target = _camera_entry("A", description="Mine", auto_analyze=True)
    source = _camera_entry("B", description="Theirs", custom_prompt="Prompt")

    MediaServer._merge_camera_config_fields(target, source)

    assert target["description"] == "Mine"
    assert target["custom_prompt"] == "Prompt"
    assert target["auto_analyze"] is True
    assert target["is_car_camera"] is False


def test_merge_camera_config_fields_fills_in_fields_an_entry_never_had() -> None:
    """A hand-edited or very old entry may lack fields entirely."""
    target: dict[str, Any] = {"camera": "A"}

    MediaServer._merge_camera_config_fields(
        target, {"camera": "B", "description": "Entry", "auto_analyze": False}
    )

    assert target == {
        "camera": "A",
        "description": "Entry",
        "custom_prompt": None,
        "car_zone": None,
        "is_car_camera": False,
        "auto_analyze": False,
    }


def test_find_camera_config_ignores_capitalisation() -> None:
    entry = _camera_entry("Front Door")

    assert MediaServer._find_camera_config([entry], "front DOOR") is entry
    assert MediaServer._find_camera_config([entry], "Garage") is None
    assert MediaServer._find_camera_config([{}], "Garage") is None


async def test_rename_camera_migrates_persisted_settings(
    db: ClipDatabase, tmp_path: Path
) -> None:
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(
        json.dumps(
            [
                {
                    "camera": "Other",
                    "description": "",
                    "custom_prompt": "",
                    "is_car_camera": False,
                    "car_zone": None,
                    "auto_analyze": True,
                },
                {
                    "camera": "Front Door",
                    "description": "Entry",
                    "custom_prompt": "",
                    "is_car_camera": False,
                    "car_zone": None,
                    "auto_analyze": True,
                },
                {
                    "camera": "Entryway",
                    "description": "Preferred",
                    "custom_prompt": "Keep this",
                    "is_car_camera": True,
                    "car_zone": None,
                    "auto_analyze": False,
                },
            ]
        )
    )
    feed_file = tmp_path / "security_feed_settings.json"
    feed_file.write_text(
        json.dumps({"cameras": ["Front Door"], "columns": 2, "refresh_seconds": 15})
    )
    server = MediaServer(db=db, port=0)
    with (
        patch.object(server, "_CAMERA_CONFIGS_FILE", cfg_file),
        patch.object(server, "_SECURITY_FEED_SETTINGS_FILE", feed_file),
    ):
        await server.rename_camera("Front Door", "Entryway")

    configs = json.loads(cfg_file.read_text())
    assert [config["camera"] for config in configs] == ["Other", "Entryway"]
    assert configs[1]["description"] == "Preferred"
    assert json.loads(feed_file.read_text())["cameras"] == ["Entryway"]


def test_canonicalize_camera_configs_applies_aliases(
    db: ClipDatabase, tmp_path: Path
) -> None:
    alias_file = tmp_path / "camera_name_aliases.json"
    alias_file.write_text(json.dumps({"Front Door": "Entryway"}))
    server = MediaServer(db=db, port=0)
    with patch.object(server, "_CAMERA_NAME_ALIASES_FILE", alias_file):
        configs = server._canonicalize_camera_configs(
            [
                {"camera": "Entryway", "description": "Current"},
                {"camera": "Front Door", "description": "Edited"},
            ]
        )

    assert configs == [{"camera": "Entryway", "description": "Edited"}]

    alias_file.write_text("{invalid")
    with patch.object(server, "_CAMERA_NAME_ALIASES_FILE", alias_file):
        assert server._canonicalize_camera_configs(
            [{"camera": "Front Door", "description": "Fallback"}]
        ) == [{"camera": "Front Door", "description": "Fallback"}]

    alias_file.write_text("[]")
    with patch.object(server, "_CAMERA_NAME_ALIASES_FILE", alias_file):
        assert server._canonicalize_camera_configs(
            [{"camera": "Front Door", "description": "Not an object"}]
        ) == [{"camera": "Front Door", "description": "Not an object"}]


async def test_rename_camera_creates_config_and_logs_settings_write_failures(
    db: ClipDatabase, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(json.dumps([{"camera": "Front Door"}]))
    feed_file = tmp_path / "security_feed_settings.json"
    feed_file.write_text(json.dumps({"cameras": ["Front Door"]}))
    server = MediaServer(db=db, port=0)
    with (
        patch.object(server, "_CAMERA_CONFIGS_FILE", cfg_file),
        patch.object(server, "_SECURITY_FEED_SETTINGS_FILE", feed_file),
        patch("os.fsync", side_effect=OSError("disk full")),
        caplog.at_level("WARNING"),
        pytest.raises(OSError, match="disk full"),
    ):
        await server.rename_camera("Front Door", "Entryway")

    assert "Could not save camera configs" in caplog.text
    assert json.loads(cfg_file.read_text()) == [{"camera": "Front Door"}]

    cfg_file.write_text("[]")
    with (
        patch.object(server, "_CAMERA_CONFIGS_FILE", cfg_file),
        patch.object(server, "_SECURITY_FEED_SETTINGS_FILE", feed_file),
        patch("os.fsync", side_effect=OSError("disk full")),
        caplog.at_level("WARNING"),
        pytest.raises(OSError, match="disk full"),
    ):
        await server.rename_camera("Front Door", "Entryway")
    assert "Could not save security feed settings" in caplog.text
    assert json.loads(feed_file.read_text()) == {"cameras": ["Front Door"]}


async def test_rename_camera_migrates_vehicle_zone_snapshot(
    db: ClipDatabase, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    server = MediaServer(db=db, port=0)
    snapshot_dir = tmp_path / "snapshots"
    old_snapshot = snapshot_dir / "front-door.jpg"
    new_snapshot = snapshot_dir / "entryway.jpg"
    snapshot_dir.mkdir()
    old_snapshot.write_bytes(b"old")
    with patch.object(
        server, "_vehicle_zone_snapshot_path", side_effect=[old_snapshot, new_snapshot]
    ):
        await server.rename_camera("Front Door", "Entryway")
    assert new_snapshot.read_bytes() == b"old"
    assert not old_snapshot.exists()

    old_snapshot.write_bytes(b"old-again")
    new_snapshot.write_bytes(b"new")
    with patch.object(
        server, "_vehicle_zone_snapshot_path", side_effect=[old_snapshot, new_snapshot]
    ):
        await server.rename_camera("Front Door", "Entryway")
    assert new_snapshot.read_bytes() == b"new"
    assert not old_snapshot.exists()

    old_snapshot.write_bytes(b"old-failing")
    new_snapshot.unlink()
    with (
        patch.object(
            server,
            "_vehicle_zone_snapshot_path",
            side_effect=[old_snapshot, new_snapshot],
        ),
        patch.object(Path, "replace", side_effect=OSError("disk full")),
        caplog.at_level("WARNING"),
        pytest.raises(OSError, match="disk full"),
    ):
        await server.rename_camera("Front Door", "Entryway")
    assert "Could not migrate vehicle zone snapshot" in caplog.text


async def test_security_feed_settings_rejects_non_object_file(
    db: ClipDatabase, tmp_path: Path
) -> None:
    settings_file = tmp_path / "security_feed_settings.json"
    settings_file.write_text("[]")
    server = MediaServer(db=db, port=0)
    with patch.object(server, "_SECURITY_FEED_SETTINGS_FILE", settings_file):
        assert server._read_security_feed_settings() == {
            "cameras": [],
            "columns": 2,
            "refresh_seconds": 15,
        }


async def test_ai_camera_configs_get_returns_is_car_camera_field(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """GET includes is_car_camera=True for cameras saved with that flag."""
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(
        json.dumps(
            [
                {
                    "camera": "Driveway",
                    "description": "Points at car",
                    "custom_prompt": "",
                    "is_car_camera": True,
                    "auto_analyze": False,
                }
            ]
        )
    )
    from unittest.mock import patch

    with patch(
        "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
        new=cfg_file,
    ):
        resp = await client.get("/api/ai/camera-configs")

    assert resp.status == 200
    data = await resp.json()
    # If Driveway appears in the result it must have is_car_camera=True
    driveway = next((c for c in data if c["camera"] == "Driveway"), None)
    if driveway:
        assert driveway["is_car_camera"] is True
        assert driveway["auto_analyze"] is False


async def test_ai_camera_configs_put_saves_is_car_camera(
    client: TestClient, tmp_path: Path
) -> None:
    """PUT persists is_car_camera flag and returns saved count."""
    payload = [
        {
            "camera": "Driveway",
            "description": "Side driveway",
            "custom_prompt": "",
            "is_car_camera": True,
            "auto_analyze": False,
        },
        {
            "camera": "Front Door",
            "description": "Front entrance",
            "custom_prompt": "",
            "is_car_camera": False,
            "auto_analyze": True,
        },
    ]
    cfg_file = tmp_path / "camera_configs.json"

    from unittest.mock import patch

    with patch(
        "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
        new=cfg_file,
    ):
        resp = await client.put(
            "/api/ai/camera-configs",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )

    assert resp.status == 200
    data = await resp.json()
    assert data["saved"] is True
    assert data["count"] == 2

    saved = json.loads(cfg_file.read_text())
    driveway = next(c for c in saved if c["camera"] == "Driveway")
    assert driveway["is_car_camera"] is True
    assert driveway["auto_analyze"] is False
    front = next(c for c in saved if c["camera"] == "Front Door")
    assert front["is_car_camera"] is False
    assert front["auto_analyze"] is True


async def test_ai_camera_configs_get_returns_car_zone_field(
    client: TestClient, tmp_path: Path
) -> None:
    """GET includes a normalised car_zone dict for cameras that have one."""
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(
        json.dumps(
            [
                {
                    "camera": "Driveway",
                    "description": "",
                    "custom_prompt": "",
                    "is_car_camera": True,
                    "car_zone": {
                        "x_min": 0.2,
                        "y_min": 0.3,
                        "x_max": 0.8,
                        "y_max": 0.9,
                    },
                }
            ]
        )
    )

    with patch(
        "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
        new=cfg_file,
    ):
        resp = await client.get("/api/ai/camera-configs")

    assert resp.status == 200
    data = await resp.json()
    driveway = next((c for c in data if c["camera"] == "Driveway"), None)
    if driveway:
        assert driveway["car_zone"] == {
            "shape": "rect",
            "x_min": 0.2,
            "y_min": 0.3,
            "x_max": 0.8,
            "y_max": 0.9,
        }


async def test_ai_camera_configs_get_malformed_car_zone_becomes_none(
    client: TestClient, tmp_path: Path
) -> None:
    """A malformed stored car_zone (min >= max) must not be echoed back as-is."""
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(
        json.dumps(
            [
                {
                    "camera": "Driveway",
                    "description": "",
                    "custom_prompt": "",
                    "is_car_camera": True,
                    "car_zone": {
                        "x_min": 0.8,
                        "y_min": 0.3,
                        "x_max": 0.2,
                        "y_max": 0.9,
                    },
                }
            ]
        )
    )

    with patch(
        "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
        new=cfg_file,
    ):
        resp = await client.get("/api/ai/camera-configs")

    data = await resp.json()
    driveway = next((c for c in data if c["camera"] == "Driveway"), None)
    if driveway:
        assert driveway["car_zone"] is None


def test_normalize_car_zone_valid() -> None:
    assert MediaServer._normalize_car_zone(
        {"x_min": 0.1, "y_min": "0.2", "x_max": 0.9, "y_max": 0.95}
    ) == {"shape": "rect", "x_min": 0.1, "y_min": 0.2, "x_max": 0.9, "y_max": 0.95}


def test_normalize_car_zone_valid_polygon() -> None:
    assert MediaServer._normalize_car_zone(
        {
            "shape": "polygon",
            "points": [["0.1", 0.2], [0.5, 0.1], [0.3, 0.5]],
        }
    ) == {
        "shape": "polygon",
        "points": [[0.1, 0.2], [0.5, 0.1], [0.3, 0.5]],
    }


def test_normalize_car_zone_polygon_too_few_points() -> None:
    assert (
        MediaServer._normalize_car_zone(
            {"shape": "polygon", "points": [[0.1, 0.2], [0.5, 0.1]]}
        )
        is None
    )


def test_normalize_car_zone_polygon_not_a_list() -> None:
    assert (
        MediaServer._normalize_car_zone({"shape": "polygon", "points": "nope"}) is None
    )


def test_normalize_car_zone_polygon_non_numeric_point() -> None:
    assert (
        MediaServer._normalize_car_zone(
            {"shape": "polygon", "points": [[0.1, 0.2], [0.5, "x"], [0.3, 0.5]]}
        )
        is None
    )


def test_normalize_car_zone_polygon_out_of_bounds_point() -> None:
    assert (
        MediaServer._normalize_car_zone(
            {"shape": "polygon", "points": [[0.1, 0.2], [1.5, 0.1], [0.3, 0.5]]}
        )
        is None
    )


def test_normalize_car_zone_missing_shape_key_defaults_to_rect() -> None:
    """Zones saved before the polygon feature existed have no `shape` key at
    all — they must keep working without a data migration."""
    assert MediaServer._normalize_car_zone(
        {"x_min": 0.1, "y_min": 0.2, "x_max": 0.9, "y_max": 0.95}
    ) == {"shape": "rect", "x_min": 0.1, "y_min": 0.2, "x_max": 0.9, "y_max": 0.95}


def test_normalize_car_zone_not_a_dict() -> None:
    assert MediaServer._normalize_car_zone("not a dict") is None
    assert MediaServer._normalize_car_zone(None) is None


def test_normalize_car_zone_missing_key() -> None:
    assert MediaServer._normalize_car_zone({"x_min": 0.1, "y_min": 0.2}) is None


def test_normalize_car_zone_non_numeric_value() -> None:
    assert (
        MediaServer._normalize_car_zone(
            {"x_min": "abc", "y_min": 0.2, "x_max": 0.9, "y_max": 0.95}
        )
        is None
    )


def test_normalize_car_zone_inverted_rectangle() -> None:
    assert (
        MediaServer._normalize_car_zone(
            {"x_min": 0.9, "y_min": 0.2, "x_max": 0.1, "y_max": 0.95}
        )
        is None
    )


async def test_ai_camera_configs_put_saves_and_normalizes_car_zone(
    client: TestClient, tmp_path: Path
) -> None:
    """PUT persists a valid car_zone and drops an invalid one to null."""
    payload = [
        {
            "camera": "Driveway",
            "description": "",
            "custom_prompt": "",
            "is_car_camera": True,
            "auto_analyze": False,
            "car_zone": {"x_min": "0.1", "y_min": 0.2, "x_max": 0.9, "y_max": 0.95},
        },
        {
            "camera": "Front Door",
            "description": "",
            "custom_prompt": "",
            "is_car_camera": False,
            "auto_analyze": True,
            "car_zone": {"x_min": 0.9, "y_min": 0.2, "x_max": 0.1, "y_max": 0.95},
        },
    ]
    cfg_file = tmp_path / "camera_configs.json"

    with patch(
        "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
        new=cfg_file,
    ):
        resp = await client.put(
            "/api/ai/camera-configs",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )

    assert resp.status == 200
    saved = json.loads(cfg_file.read_text())
    driveway = next(c for c in saved if c["camera"] == "Driveway")
    assert driveway["car_zone"] == {
        "shape": "rect",
        "x_min": 0.1,
        "y_min": 0.2,
        "x_max": 0.9,
        "y_max": 0.95,
    }
    front = next(c for c in saved if c["camera"] == "Front Door")
    assert front["car_zone"] is None
    assert driveway["auto_analyze"] is False
    assert front["auto_analyze"] is True


async def test_ai_camera_configs_put_updates_auto_analysis_callback(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Saving the shared camera config immediately updates the app's
    automatic-analysis gate without requiring a restart."""
    disabled_cameras: list[set[str]] = []
    server = MediaServer(
        db=db,
        port=0,
        update_auto_analysis_cameras=disabled_cameras.append,
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    cfg_file = tmp_path / "camera_configs.json"
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
            new=cfg_file,
        ):
            resp = await tc.put(
                "/api/ai/camera-configs",
                json=[
                    {
                        "camera": "Driveway",
                        "description": "",
                        "custom_prompt": "",
                        "is_car_camera": False,
                        "auto_analyze": False,
                    },
                    {
                        "camera": "Front Door",
                        "description": "",
                        "custom_prompt": "",
                        "is_car_camera": False,
                    },
                ],
            )
        assert resp.status == 200
        assert disabled_cameras == [{"Driveway"}]
    finally:
        await tc.close()


async def test_ai_camera_configs_put_rejects_stale_revision(
    client: TestClient, tmp_path: Path
) -> None:
    """A stale full-array save must not overwrite a newer camera-config write."""
    cfg_file = tmp_path / "camera_configs.json"
    initial = [
        {
            "camera": "Driveway",
            "description": "",
            "custom_prompt": "",
            "is_car_camera": False,
            "car_zone": None,
            "auto_analyze": False,
        }
    ]
    current = [{**initial[0], "auto_analyze": True}]
    cfg_file.write_text(json.dumps(initial))

    with patch(
        "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
        new=cfg_file,
    ):
        get_response = await client.get("/api/ai/camera-configs")
        revision = get_response.headers["ETag"]
        assert revision.startswith('"')
        assert revision.endswith('"')
        cfg_file.write_text(json.dumps(current))
        put_response = await client.put(
            "/api/ai/camera-configs",
            json=initial,
            headers={"If-Match": revision},
        )

    assert put_response.status == 409
    saved = json.loads(cfg_file.read_text())
    assert saved == current


async def test_ai_camera_configs_put_bad_json(client: TestClient) -> None:
    """PUT with invalid JSON returns 400."""
    resp = await client.put(
        "/api/ai/camera-configs",
        data="not json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status == 400


async def test_ai_camera_configs_put_dict_body_rejected(
    client: TestClient, tmp_path: Path
) -> None:
    """A syntactically-valid JSON body of the wrong shape (a dict, not a
    list) must be rejected with 400 rather than silently iterating to zero
    entries and wiping every camera's saved settings with an empty array."""
    cfg_file = tmp_path / "camera_configs.json"
    existing = [
        {
            "camera": "Driveway",
            "description": "existing description",
            "custom_prompt": "",
            "is_car_camera": True,
            "car_zone": None,
        }
    ]
    cfg_file.write_text(json.dumps(existing))

    with patch(
        "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
        new=cfg_file,
    ):
        resp = await client.put(
            "/api/ai/camera-configs",
            data=json.dumps({}),
            headers={"Content-Type": "application/json"},
        )

    assert resp.status == 400
    assert json.loads(cfg_file.read_text()) == existing


async def test_ai_camera_configs_get_malformed_json_file(
    client: TestClient, tmp_path: Path
) -> None:
    """A corrupt camera_configs.json falls back to an empty config list."""
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text("{not valid json")

    with patch(
        "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
        new=cfg_file,
    ):
        resp = await client.get("/api/ai/camera-configs")

    assert resp.status == 200
    assert await resp.json() == []


async def test_ai_camera_configs_get_default_entry_for_unconfigured_camera(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """A camera with clips but no saved config gets zeroed-out defaults."""
    await db.add_clip(_make_clip("cc1", camera="Garage"))
    cfg_file = tmp_path / "camera_configs.json"  # never written

    with patch(
        "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
        new=cfg_file,
    ):
        resp = await client.get("/api/ai/camera-configs")

    assert resp.status == 200
    data = await resp.json()
    garage = next(c for c in data if c["camera"] == "Garage")
    assert garage["description"] == ""
    assert garage["custom_prompt"] == ""
    assert garage["is_car_camera"] is False
    assert garage["auto_analyze"] is True


async def test_ai_camera_configs_put_write_failure_returns_500(
    client: TestClient, tmp_path: Path
) -> None:
    """A write failure (e.g. read-only /data) is logged *and* reported to
    the client as an error — the caller has no other way to know its
    change was actually discarded rather than saved."""
    bad_path = tmp_path / "missing_dir" / "camera_configs.json"
    payload = [
        {
            "camera": "Driveway",
            "description": "",
            "custom_prompt": "",
            "is_car_camera": False,
        }
    ]

    with patch(
        "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
        new=bad_path,
    ):
        resp = await client.put(
            "/api/ai/camera-configs",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )

    assert resp.status == 500
    assert "Could not save" in await resp.text()


async def test_ai_camera_configs_put_updates_live_analyzer(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """PUT pushes descriptions/prompts/car-cameras into the live analyzer."""
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        cfg_file = tmp_path / "camera_configs.json"
        payload = [
            {
                "camera": "Driveway",
                "description": "Points at the driveway",
                "custom_prompt": "Watch for cars",
                "is_car_camera": True,
            }
        ]
        with patch(
            "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
            new=cfg_file,
        ):
            resp = await tc.put(
                "/api/ai/camera-configs",
                data=json.dumps(payload),
                headers={"Content-Type": "application/json"},
            )
        assert resp.status == 200
        analyzer.update_camera_descriptions.assert_called_once_with(
            {"Driveway": "Points at the driveway"}
        )
        analyzer.update_camera_prompts.assert_called_once_with(
            {"Driveway": "Watch for cars"}
        )
        analyzer.update_car_cameras.assert_called_once_with({"Driveway"})
    finally:
        await tc.close()


async def test_ai_camera_configs_put_updates_live_analyzer_car_zones(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """PUT pushes a valid car_zone into the live analyzer, keyed by camera,
    and omits cameras with no (or an invalid) zone configured."""
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        cfg_file = tmp_path / "camera_configs.json"
        payload = [
            {
                "camera": "Driveway",
                "description": "",
                "custom_prompt": "",
                "is_car_camera": True,
                "car_zone": {"x_min": 0.2, "y_min": 0.3, "x_max": 0.8, "y_max": 0.9},
            },
            {
                "camera": "Front Door",
                "description": "",
                "custom_prompt": "",
                "is_car_camera": False,
            },
        ]
        with patch(
            "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
            new=cfg_file,
        ):
            resp = await tc.put(
                "/api/ai/camera-configs",
                data=json.dumps(payload),
                headers={"Content-Type": "application/json"},
            )
        assert resp.status == 200
        analyzer.update_car_zones.assert_called_once_with(
            {
                "Driveway": {
                    "shape": "rect",
                    "x_min": 0.2,
                    "y_min": 0.3,
                    "x_max": 0.8,
                    "y_max": 0.9,
                }
            }
        )
    finally:
        await tc.close()


async def test_ai_camera_configs_put_can_clear_car_cameras(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Unchecking every 'protected vehicle' box must clear the live analyzer's
    car-camera set, not silently preserve the previous one — camera_configs.json
    is the single source of truth for is_car_camera."""
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        cfg_file = tmp_path / "camera_configs.json"
        payload = [
            {
                "camera": "Driveway",
                "description": "Points at the driveway",
                "custom_prompt": "",
                "is_car_camera": False,
            }
        ]
        with patch(
            "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
            new=cfg_file,
        ):
            resp = await tc.put(
                "/api/ai/camera-configs",
                data=json.dumps(payload),
                headers={"Content-Type": "application/json"},
            )
        assert resp.status == 200
        analyzer.update_car_cameras.assert_called_once_with(set())
    finally:
        await tc.close()


async def test_ai_camera_configs_put_clears_removed_custom_prompt(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Clearing a camera's custom prompt in the AI tab must actually clear it
    on the live analyzer — a naive dict.update() merge would silently keep
    the stale prompt around until the add-on restarted."""
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        cfg_file = tmp_path / "camera_configs.json"
        payload = [
            {
                "camera": "Driveway",
                "description": "Points at the driveway",
                "custom_prompt": "",
                "is_car_camera": False,
            }
        ]
        with patch(
            "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
            new=cfg_file,
        ):
            resp = await tc.put(
                "/api/ai/camera-configs",
                data=json.dumps(payload),
                headers={"Content-Type": "application/json"},
            )
        assert resp.status == 200
        # Empty custom_prompt values are dropped from the payload entirely,
        # so the live analyzer gets an empty dict rather than a stale entry.
        analyzer.update_camera_prompts.assert_called_once_with({})
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# Module-level moondream helpers
# ---------------------------------------------------------------------------


def test_is_moondream_installed_inserts_path_when_dir_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The packages dir is added to sys.path so the import below can find it, and
    added last so nothing in it replaces the image's own packages."""
    from blink_downloader.media_server import ai as ms

    fake_dir = tmp_path / "moondream_packages"
    fake_dir.mkdir()
    monkeypatch.setattr(ms, "_MOONDREAM_PACKAGES_DIR", fake_dir)
    monkeypatch.delitem(sys.modules, "moondream", raising=False)
    # A copy, so the in-place sys.path.append() below mutates only this
    # test's copy — monkeypatch restores the original list reference
    # (discarding the copy) at teardown, regardless of what was inserted.
    monkeypatch.setattr(sys, "path", list(sys.path))

    assert str(fake_dir) not in sys.path
    ms._is_moondream_installed()
    assert sys.path[-1] == str(fake_dir)


def test_is_moondream_installed_true_when_importable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from blink_downloader.media_server import ai as ms

    monkeypatch.setattr(ms, "_MOONDREAM_PACKAGES_DIR", tmp_path / "does_not_exist")
    monkeypatch.setitem(sys.modules, "moondream", MagicMock())
    assert ms._is_moondream_installed() is True


def test_is_moondream_installed_false_when_not_importable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """moondream happens to be a real, installed package in this dev/CI
    environment (unlike e.g. facenet_pytorch), so the two tests above never
    actually exercise the ImportError branch below — a `None` entry in
    sys.modules is the standard way to force the import system to raise
    ModuleNotFoundError for a name regardless of what's really installed.
    """
    from blink_downloader.media_server import ai as ms

    monkeypatch.setattr(ms, "_MOONDREAM_PACKAGES_DIR", tmp_path / "does_not_exist")
    monkeypatch.setitem(sys.modules, "moondream", None)
    assert ms._is_moondream_installed() is False


# ---------------------------------------------------------------------------
# Server lifecycle
# ---------------------------------------------------------------------------


async def test_start_and_stop_lifecycle(db: ClipDatabase, tmp_path: Path) -> None:
    server = MediaServer(db=db, port=0)
    await server.start()
    try:
        assert server._runner is not None
    finally:
        await server.stop()
    assert server._runner is None


# ---------------------------------------------------------------------------
# /api/clips — invalid query params
# ---------------------------------------------------------------------------


async def test_list_clips_invalid_limit_offset_falls_back(client: TestClient) -> None:
    resp = await client.get("/api/clips?limit=abc&offset=xyz")
    assert resp.status == 200


async def test_list_clips_negative_limit_and_offset_are_clamped(
    client: TestClient, db: ClipDatabase
) -> None:
    """A negative SQLite LIMIT means "no limit" - clamp to 0 so a crafted
    query string can't bypass pagination and dump the whole table."""
    with patch.object(db, "get_clips", AsyncMock(return_value=[])) as mock_get_clips:
        resp = await client.get("/api/clips?limit=-1&offset=-5")
    assert resp.status == 200
    assert mock_get_clips.call_args.kwargs["limit"] == 0
    assert mock_get_clips.call_args.kwargs["offset"] == 0


# ---------------------------------------------------------------------------
# /api/clips/{id} DELETE — thumbnail cleanup + OSError handling
# ---------------------------------------------------------------------------


async def test_delete_clip_with_file_and_thumb(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    fp = tmp_path / "del3.mp4"
    fp.write_bytes(b"fake video")
    thumb = tmp_path / "del3.jpg"
    thumb.write_bytes(b"\xff\xd8\xff")
    await db.add_clip(_make_clip("del3", path=str(fp)))
    resp = await client.delete("/api/clips/del3")
    assert resp.status == 200
    assert not fp.exists()
    assert not thumb.exists()


async def test_delete_clip_keeps_the_record_when_the_file_will_not_go(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    fp = tmp_path / "del4.mp4"
    fp.write_bytes(b"fake video")
    await db.add_clip(_make_clip("del4", path=str(fp)))
    with patch.object(Path, "unlink", side_effect=OSError("permission denied")):
        resp = await client.delete("/api/clips/del4")
    assert resp.status == 500
    assert await resp.text() == "Could not delete the video file"
    assert await db.get_clip("del4") is not None


# ---------------------------------------------------------------------------
# /api/clips/{id}/star — malformed body is rejected, matching /tags' sibling
# behavior (regression test: this used to silently fall back to
# starred=True instead of surfacing the client bug)
# ---------------------------------------------------------------------------


async def test_star_clip_bad_json_returns_400(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("st2"))
    resp = await client.put(
        "/api/clips/st2/star",
        data=b"not json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status == 400
    clip = await db.get_clip("st2")
    assert clip is not None
    assert clip["starred"] is False


# ---------------------------------------------------------------------------
# /api/clips/{id}/tags — not found
# ---------------------------------------------------------------------------


async def test_set_tags_not_found(client: TestClient) -> None:
    resp = await client.put("/api/clips/ghost/tags", json={"tags": ["a"]})
    assert resp.status == 404


# ---------------------------------------------------------------------------
# /api/clips/{id}/thumb — unknown clip id
# ---------------------------------------------------------------------------


async def test_thumbnail_clip_not_found(client: TestClient) -> None:
    """Unknown clip id (not just a missing thumbnail file) also 404s."""
    resp = await client.get("/api/clips/ghost/thumb")
    assert resp.status == 404


# ---------------------------------------------------------------------------
# /api/clips/export-zip — missing ids are skipped, not fatal
# ---------------------------------------------------------------------------


async def test_export_zip_skips_missing_clip_ids(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """IDs with no DB row are silently skipped as long as one clip succeeds."""
    import zipfile

    fp = tmp_path / "clip2.mp4"
    fp.write_bytes(b"fake video data")
    await db.add_clip(_make_clip("z3", path=str(fp)))

    resp = await client.post("/api/clips/export-zip", json={"ids": ["ghost-id", "z3"]})
    assert resp.status == 200
    assert resp.content_type == "application/zip"

    body = await resp.read()
    with zipfile.ZipFile(__import__("io").BytesIO(body)) as zf:
        names = zf.namelist()
    assert "clip2.mp4" in names


# ---------------------------------------------------------------------------
# /api/auth/2fa — malformed body
# ---------------------------------------------------------------------------


async def test_two_fa_bad_json_body(db: ClipDatabase, tmp_path: Path) -> None:
    server = MediaServer(db=db, port=0, two_fa_callback=lambda _: 0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post(
            "/api/auth/2fa",
            data=b"not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 400
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# AI Analysis endpoints — analyzer/queue enabled
# ---------------------------------------------------------------------------


async def test_ai_status_enabled_ollama(db: ClipDatabase, tmp_path: Path) -> None:
    analyzer = _make_analyzer(provider="ollama")
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/status")
        assert resp.status == 200
        data = await resp.json()
        assert data["enabled"] is True
        assert data["ai_online"] is True
        assert data["provider"] == "ollama"
        assert data["model"] == "llava:7b"
        assert data["car_protection_active"] is False
        assert data["smtp_configured"] is False
        assert "moondream_installed" not in data
    finally:
        await tc.close()


async def test_ai_status_lists_vision_stages_whose_models_were_tried(
    db: ClipDatabase,
) -> None:
    from blink_downloader.vision.runtime import StageHealth

    analyzer = _make_analyzer()
    analyzer.vision_stage_health.return_value = [
        StageHealth(
            "object detection",
            "failed",
            detail="OSError: offline",
            retry_in=59.6,
        ),
        StageHealth("face recognition", "ready"),
    ]
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/ai/status")).json()
    finally:
        await tc.close()
    assert data["vision_stages"] == [
        {
            "stage": "object detection",
            "state": "failed",
            "detail": "OSError: offline",
            "permanent": False,
            "retry_in": 60,
        },
        {
            "stage": "face recognition",
            "state": "ready",
            "detail": "",
            "permanent": False,
            "retry_in": None,
        },
    ]


async def test_ai_status_has_no_vision_stages_until_something_asked(
    db: ClipDatabase,
) -> None:
    server = MediaServer(db=db, port=0, analyzer=_make_analyzer())
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/ai/status")).json()
    finally:
        await tc.close()
    assert data["vision_stages"] == []


async def test_ai_status_smtp_configured_true(db: ClipDatabase, tmp_path: Path) -> None:
    from blink_downloader.notification_channels import NotificationDispatcher

    analyzer = _make_analyzer(provider="ollama")
    dispatcher = NotificationDispatcher(
        smtp_host="smtp.example.com", smtp_recipients=["a@b.com"]
    )
    server = MediaServer(
        db=db,
        port=0,
        analyzer=analyzer,
        notification_dispatcher=dispatcher,
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/status")
        data = await resp.json()
        assert data["smtp_configured"] is True
    finally:
        await tc.close()


async def test_ai_status_car_protection_active_true(
    db: ClipDatabase, tmp_path: Path
) -> None:
    analyzer = _make_analyzer(provider="openai", car_protection_active=True)
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/status")
        data = await resp.json()
        assert data["car_protection_active"] is True
    finally:
        await tc.close()


async def test_ai_status_enabled_moondream_local(
    db: ClipDatabase, tmp_path: Path
) -> None:
    analyzer = _make_analyzer(provider="moondream_local")
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/status")
        data = await resp.json()
        assert data["provider"] == "moondream_local"
        assert "moondream_installed" in data
        assert "moondream_arch_supported" in data
    finally:
        await tc.close()


async def test_ai_status_includes_escalation_info_when_configured(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """v4.0.0: cross-provider escalation status is surfaced so a
    misconfigured tier 2 is visible before it silently falls back."""
    analyzer = _make_analyzer(provider="openai")
    escalation = _make_analyzer(provider="moondream_cloud", health=True)
    analyzer.escalation_analyzer = escalation
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/status")
        data = await resp.json()
        assert data["escalation_provider"] == "moondream_cloud"
        assert data["escalation_model"] == "llava:7b"
        assert data["escalation_online"] is True
    finally:
        await tc.close()


async def test_ai_status_omits_escalation_info_when_not_configured(
    db: ClipDatabase, tmp_path: Path
) -> None:
    analyzer = _make_analyzer(provider="openai")
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/status")
        data = await resp.json()
        assert "escalation_provider" not in data
    finally:
        await tc.close()


async def test_ai_status_includes_queue_status(
    db: ClipDatabase, tmp_path: Path
) -> None:
    queue = MagicMock()
    queue.get_queue_status = AsyncMock(return_value={"pending": 2, "processing": 0})
    server = MediaServer(db=db, port=0, analysis_queue=queue)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/status")
        data = await resp.json()
        assert data["queue"]["pending"] == 2
    finally:
        await tc.close()


async def test_ai_status_includes_frame_analysis_stats(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await db.add_clip(_make_clip("c1"))
    await db.add_analysis_result(_make_analysis_result("c1").to_dict())
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/status")
        data = await resp.json()
        assert data["analysis_stats"]["total_frames_analyzed"] == 3
        assert "frames_analyzed_today" in data["analysis_stats"]
    finally:
        await tc.close()


async def test_ai_usage_enabled_non_anthropic(db: ClipDatabase, tmp_path: Path) -> None:
    """Ollama has no model_pricing() at all (it's free/local) — the cost
    header must be omitted based on that capability, not a provider-name
    allowlist (see test_ai_usage_moondream_cloud_gets_cost_fields for the
    v4.0.0 fix that made this hasattr()-based rather than name-based)."""
    analyzer = _make_analyzer(provider="ollama")
    del analyzer.model_pricing
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/usage")
        data = await resp.json()
        assert data["enabled"] is True
        assert data["provider"] == "ollama"
        assert "cost_per_1m_input" not in data
    finally:
        await tc.close()


async def test_ai_usage_reports_the_frames_each_clip_length_sends(
    db: ClipDatabase, tmp_path: Path
) -> None:
    analyzer = _make_analyzer(frames_per_clip=(4, 20))
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/ai/usage")).json()
        assert data["frames_per_clip"] == {"short": 4, "long": 20}
    finally:
        await tc.close()


async def test_ai_usage_enabled_anthropic_includes_pricing(
    db: ClipDatabase, tmp_path: Path
) -> None:
    analyzer = _make_analyzer(provider="anthropic", pricing=(3.0, 15.0))
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/usage")
        data = await resp.json()
        assert data["cost_per_1m_input"] == 3.0
        assert data["cost_per_1m_output"] == 15.0
    finally:
        await tc.close()


async def test_ai_usage_enabled_openai_includes_pricing(
    db: ClipDatabase, tmp_path: Path
) -> None:
    analyzer = _make_analyzer(provider="openai", pricing=(2.5, 10.0))
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/usage")
        data = await resp.json()
        assert data["cost_per_1m_input"] == 2.5
        assert data["cost_per_1m_output"] == 10.0
    finally:
        await tc.close()


async def test_ai_models_enabled(db: ClipDatabase, tmp_path: Path) -> None:
    analyzer = _make_analyzer(models=[{"name": "llava:7b"}])
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/models")
        data = await resp.json()
        assert data["enabled"] is True
        assert data["models"] == [{"name": "llava:7b"}]
    finally:
        await tc.close()


async def test_ai_queue_enabled(db: ClipDatabase, tmp_path: Path) -> None:
    queue = MagicMock()
    queue.get_queue_status = AsyncMock(return_value={"pending": 1})
    server = MediaServer(db=db, port=0, analysis_queue=queue)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/queue")
        data = await resp.json()
        assert data["enabled"] is True
        assert data["pending"] == 1
    finally:
        await tc.close()


async def test_ai_clip_result_found(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("ar1"))
    await db.add_analysis_result(
        {
            "clip_id": "ar1",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    resp = await client.get("/api/ai/results/ar1")
    assert resp.status == 200
    data = await resp.json()
    assert data["clip_id"] == "ar1"


async def test_ai_clip_result_parses_audio_labels(
    client: TestClient, db: ClipDatabase
) -> None:
    """Stored as JSON text in one column; the modal wants a real list."""
    await db.add_clip(_make_clip("aud1"))
    await db.add_analysis_result(
        {
            "clip_id": "aud1",
            "camera": "Front Door",
            "model": "llava",
            "is_suspicious": False,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "audio_labels": '[{"label": "Shout", "score": 0.61}]',
        }
    )
    data = await (await client.get("/api/ai/results/aud1")).json()
    assert data["audio_labels"] == [{"label": "Shout", "score": 0.61}]


@pytest.mark.parametrize(
    "stored",
    ["", "not json at all", '{"label": "Shout"}', "[1, 2, 3]", '[{"score": 0.4}]'],
    ids=["absent", "unparseable", "not-a-list", "not-objects", "no-label"],
)
async def test_ai_clip_result_survives_unusable_audio_labels(
    client: TestClient, db: ClipDatabase, stored: str
) -> None:
    """These are decorative chips. A row written by a future version, or
    corrupted by hand, must not stop the rest of a clip's analysis from
    loading in the modal."""
    await db.add_clip(_make_clip("aud2"))
    await db.add_analysis_result(
        {
            "clip_id": "aud2",
            "camera": "Front Door",
            "model": "llava",
            "summary": "still here",
            "is_suspicious": False,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "audio_labels": stored,
        }
    )
    resp = await client.get("/api/ai/results/aud2")
    assert resp.status == 200
    data = await resp.json()
    assert data["audio_labels"] == []
    assert data["summary"] == "still here"


async def test_ai_clip_result_includes_detected_objects_summary(
    client: TestClient, db: ClipDatabase
) -> None:
    from blink_downloader.vision import DetectedObject

    await db.add_clip(_make_clip("ar4"))
    await db.add_analysis_result(
        {
            "clip_id": "ar4",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    await db.save_detected_objects(
        "ar4",
        [
            DetectedObject(
                label="person",
                confidence=0.9,
                box=(0.0, 0.0, 5.0, 5.0),
                track_id=1,
                frame_index=0,
            )
        ],
    )
    resp = await client.get("/api/ai/results/ar4")
    data = await resp.json()
    assert data["detected_objects"] == [
        {
            "label": "person",
            "count": 1,
            "detections": 1,
            "max_confidence": pytest.approx(0.9),
        }
    ]


async def test_ai_clip_result_detected_objects_empty_when_none_detected(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("ar5"))
    await db.add_analysis_result(
        {
            "clip_id": "ar5",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    resp = await client.get("/api/ai/results/ar5")
    data = await resp.json()
    assert data["detected_objects"] == []


async def test_ai_clip_result_omits_prompt_text_when_debug_disabled(
    client: TestClient, db: ClipDatabase
) -> None:
    """Off means fully hidden, even if a prompt happens to be stored from
    when ai_prompt_debug_enabled was previously on (v4.0.0)."""
    await db.add_clip(_make_clip("ar2"))
    await db.add_analysis_result(
        {
            "clip_id": "ar2",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "prompt_text": "the exact prompt",
        }
    )
    resp = await client.get("/api/ai/results/ar2")
    data = await resp.json()
    assert "prompt_text" not in data


async def test_ai_clip_result_includes_prompt_text_when_debug_enabled(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = MediaServer(db=db, port=0, prompt_debug_enabled=True)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        await db.add_clip(_make_clip("ar3"))
        await db.add_analysis_result(
            {
                "clip_id": "ar3",
                "camera": "Front Door",
                "model": "llava",
                "response_text": "",
                "is_suspicious": False,
                "confidence": 0.1,
                "summary": "ok",
                "frame_count": 1,
                "analysis_duration": 1.0,
                "analyzed_at": "2024-06-01T09:00:00+00:00",
                "prompt_text": "the exact prompt",
            }
        )
        resp = await tc.get("/api/ai/results/ar3")
        data = await resp.json()
        assert data["prompt_text"] == "the exact prompt"
    finally:
        await tc.close()


async def test_ai_status_reports_prompt_debug_enabled(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = MediaServer(db=db, port=0, prompt_debug_enabled=True)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/status")
        data = await resp.json()
        assert data["prompt_debug_enabled"] is True
    finally:
        await tc.close()


async def test_ai_status_prompt_debug_disabled_by_default(
    client: TestClient,
) -> None:
    resp = await client.get("/api/ai/status")
    data = await resp.json()
    assert data["prompt_debug_enabled"] is False


async def test_ai_suspicious_invalid_limit_falls_back(client: TestClient) -> None:
    resp = await client.get("/api/ai/suspicious?limit=notanumber")
    assert resp.status == 200


async def test_ai_suspicious_negative_limit_and_offset_are_clamped(
    client: TestClient, db: ClipDatabase
) -> None:
    with patch.object(
        db, "get_suspicious_clips", AsyncMock(return_value=[])
    ) as mock_get_suspicious:
        resp = await client.get("/api/ai/suspicious?limit=-10&offset=-1")
    assert resp.status == 200
    data = await resp.json()
    assert data == {"items": [], "total": 0}
    assert mock_get_suspicious.call_args.kwargs["limit"] == 0
    assert mock_get_suspicious.call_args.kwargs["offset"] == 0
    assert mock_get_suspicious.call_args.kwargs["period"] is None


async def test_ai_suspicious_default_limit_is_20(
    client: TestClient, db: ClipDatabase
) -> None:
    with patch.object(
        db, "get_suspicious_clips", AsyncMock(return_value=[])
    ) as mock_get_suspicious:
        resp = await client.get("/api/ai/suspicious")
    assert resp.status == 200
    assert mock_get_suspicious.call_args.kwargs["limit"] == 20
    assert mock_get_suspicious.call_args.kwargs["offset"] == 0


async def test_ai_suspicious_rejects_unknown_period(
    client: TestClient, db: ClipDatabase
) -> None:
    """An unrecognized period value is treated as "no filter" rather than
    erroring, so a stale/typo'd query param degrades gracefully."""
    with patch.object(
        db, "get_suspicious_clips", AsyncMock(return_value=[])
    ) as mock_get_suspicious:
        resp = await client.get("/api/ai/suspicious?period=decade")
    assert resp.status == 200
    assert mock_get_suspicious.call_args.kwargs["period"] is None


@pytest.mark.parametrize("period", ["today", "yesterday", "week", "month"])
async def test_ai_suspicious_accepts_each_period(
    client: TestClient, db: ClipDatabase, period: str
) -> None:
    with patch.object(
        db, "get_suspicious_clips", AsyncMock(return_value=[])
    ) as mock_get_suspicious:
        resp = await client.get(f"/api/ai/suspicious?period={period}")
    assert resp.status == 200
    assert mock_get_suspicious.call_args.kwargs["period"] == period


async def test_ai_suspicious_total_reflects_full_count_beyond_page(
    client: TestClient, db: ClipDatabase
) -> None:
    """total in the response must be the full matching count, not just the
    length of the current page — this is what lets the frontend build
    accurate pagination instead of guessing from a single page's length."""
    for i in range(3):
        await db.add_clip(_make_clip(f"sp{i}"))
        await db.add_analysis_result(
            {
                "clip_id": f"sp{i}",
                "camera": "Front Door",
                "model": "llava",
                "response_text": "Suspicious person",
                "is_suspicious": True,
                "confidence": 0.85,
                "summary": "Unknown person near car",
                "frame_count": 3,
                "analysis_duration": 4.0,
                "analyzed_at": "2024-06-01T09:00:00+00:00",
            }
        )
    resp = await client.get("/api/ai/suspicious?limit=2&offset=0")
    assert resp.status == 200
    data = await resp.json()
    assert len(data["items"]) == 2
    assert data["total"] == 3

    resp2 = await client.get("/api/ai/suspicious?limit=2&offset=2")
    data2 = await resp2.json()
    assert len(data2["items"]) == 1
    assert data2["total"] == 3


async def test_ai_suspicious_period_excludes_older_clips(
    client: TestClient, db: ClipDatabase
) -> None:
    """period=today must exclude a suspicious clip analyzed weeks ago."""
    await db.add_clip(_make_clip("old1"))
    await db.add_analysis_result(
        {
            "clip_id": "old1",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "Suspicious person",
            "is_suspicious": True,
            "confidence": 0.85,
            "summary": "Unknown person near car",
            "frame_count": 3,
            "analysis_duration": 4.0,
            "analyzed_at": "2024-01-01T09:00:00+00:00",
        }
    )
    resp = await client.get("/api/ai/suspicious?period=today")
    assert resp.status == 200
    data = await resp.json()
    assert data == {"items": [], "total": 0}


async def test_ai_analyze_now_clip_not_found(db: ClipDatabase, tmp_path: Path) -> None:
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/ai/analyze/ghost")
        assert resp.status == 404
    finally:
        await tc.close()


async def _failed_analysis(db: ClipDatabase, clip_id: str, path: Path) -> None:
    await db.add_clip(_make_clip(clip_id, path=str(path)))
    await db.enqueue_for_analysis(clip_id, "Front Door", str(path))
    await db.update_queue_status(clip_id, "failed", error="Ollama timeout")


async def _ai_post(db: ClipDatabase, analyzer: MagicMock | None, url: str, **kwargs):
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    async with TestClient(TestServer(server._build_app())) as tc:
        resp = await tc.post(url, **kwargs)
        return resp.status, await resp.json()


async def test_ai_queue_retry_one_leaves_the_others(
    db: ClipDatabase, tmp_path: Path
) -> None:
    (tmp_path / "a.mp4").write_bytes(b"v")
    (tmp_path / "b.mp4").write_bytes(b"v")
    await _failed_analysis(db, "a", tmp_path / "a.mp4")
    await _failed_analysis(db, "b", tmp_path / "b.mp4")

    status, data = await _ai_post(
        db, _make_analyzer(), "/api/ai/queue/retry", json={"clip_id": "a"}
    )

    assert (status, data) == (200, {"retried": 1, "missing": 0})
    assert [r["clip_id"] for r in await db.get_pending_analysis()] == ["a"]
    assert [r["clip_id"] for r in await db.get_failed_analysis_queue()] == ["b"]


async def test_ai_queue_retry_all_keeps_clips_whose_video_is_gone(
    db: ClipDatabase, tmp_path: Path
) -> None:
    (tmp_path / "here.mp4").write_bytes(b"v")
    await _failed_analysis(db, "here", tmp_path / "here.mp4")
    await _failed_analysis(db, "gone", tmp_path / "gone.mp4")

    status, data = await _ai_post(db, _make_analyzer(), "/api/ai/queue/retry")

    assert (status, data) == (200, {"retried": 1, "missing": 1})
    assert [r["clip_id"] for r in await db.get_failed_analysis_queue()] == ["gone"]


async def test_ai_queue_retry_needs_an_analyzer(
    db: ClipDatabase, tmp_path: Path
) -> None:
    (tmp_path / "a.mp4").write_bytes(b"v")
    await _failed_analysis(db, "a", tmp_path / "a.mp4")

    status, data = await _ai_post(db, None, "/api/ai/queue/retry")

    assert status == 400
    assert data == {"error": "AI analysis not configured"}
    assert (await db.get_queue_counts())["failed"] == 1


@pytest.mark.parametrize("url", ["/api/ai/analyze/a", "/api/ai/test"])
async def test_analysis_by_hand_clears_the_failed_entry(
    db: ClipDatabase, tmp_path: Path, url: str
) -> None:
    await _failed_analysis(db, "a", tmp_path / "a.mp4")
    analyzer = _make_analyzer(analyze_result=_make_analysis_result("a"))

    status, _ = await _ai_post(db, analyzer, url)

    assert status == 200
    assert await db.get_failed_analysis_queue() == []
    assert (await db.get_queue_counts())["completed"] == 1


async def test_analyze_now_that_saw_no_frames_stays_in_the_failed_list(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _failed_analysis(db, "a", tmp_path / "a.mp4")
    result = _make_analysis_result("a")
    result.frame_count = 0

    status, _ = await _ai_post(
        db, _make_analyzer(analyze_result=result), "/api/ai/analyze/a"
    )

    assert status == 200
    assert (await db.get_queue_counts())["failed"] == 1


async def test_ai_analyze_now_success(db: ClipDatabase, tmp_path: Path) -> None:
    await db.add_clip(_make_clip("an1", duration=47))
    analyzer = _make_analyzer(analyze_result=_make_analysis_result("an1"))
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/ai/analyze/an1")
        assert resp.status == 200
        data = await resp.json()
        assert data["clip_id"] == "an1"
        stored = await db.get_analysis_for_clip("an1")
        assert stored is not None
        # Ground-truth clip duration (from the Blink API metadata already in
        # the DB) must reach the analyzer so long-clip frame doubling is
        # driven by the real duration, not an estimate.
        assert analyzer.analyze_clip.call_args.kwargs["clip_duration"] == 47.0
    finally:
        await tc.close()


async def test_ai_analyze_now_saves_detected_objects(
    db: ClipDatabase, tmp_path: Path
) -> None:
    from blink_downloader.vision import DetectedObject

    await db.add_clip(_make_clip("an3"))
    result = _make_analysis_result("an3")
    result.detected_objects = [
        DetectedObject(
            label="dog",
            confidence=0.85,
            box=(0.0, 0.0, 5.0, 5.0),
            track_id=None,
            frame_index=0,
        )
    ]
    analyzer = _make_analyzer(analyze_result=result)
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/ai/analyze/an3")
        assert resp.status == 200
        summary = await db.get_detected_objects_summary("an3")
        assert summary == [
            {
                "label": "dog",
                "count": 1,
                "detections": 1,
                "max_confidence": pytest.approx(0.85),
            }
        ]
    finally:
        await tc.close()


async def test_ai_analyze_now_exception_returns_500(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """An unexpected analyze_clip() failure must return a clean {"error": ...}
    JSON response (mirroring /api/ai/test's error handling) rather than
    propagating and surfacing as aiohttp's generic HTML 500 page."""
    await db.add_clip(_make_clip("an2"))
    analyzer = _make_analyzer()
    analyzer.analyze_clip = AsyncMock(side_effect=RuntimeError("model unreachable"))
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/ai/analyze/an2")
        assert resp.status == 500
        data = await resp.json()
        assert "model unreachable" in data["error"]
        # The failed analysis must not be persisted to the DB.
        assert await db.get_analysis_for_clip("an2") is None
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# /api/ai/test
# ---------------------------------------------------------------------------


async def test_ai_test_no_analyzer(client: TestClient) -> None:
    resp = await client.post("/api/ai/test")
    assert resp.status == 400


async def test_ai_test_no_clips_in_library(db: ClipDatabase, tmp_path: Path) -> None:
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/ai/test")
        assert resp.status == 404
    finally:
        await tc.close()


async def test_ai_test_success(db: ClipDatabase, tmp_path: Path) -> None:
    await db.add_clip(_make_clip("at1", duration=52))
    analyzer = _make_analyzer(analyze_result=_make_analysis_result("at1"))
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/ai/test")
        assert resp.status == 200
        data = await resp.json()
        assert data["success"] is True
        assert data["clip_id"] == "at1"
        assert analyzer.analyze_clip.call_args.kwargs["clip_duration"] == 52.0
    finally:
        await tc.close()


@pytest.mark.parametrize(
    ("route", "clip_id"), [("/api/ai/analyze/ls1", "ls1"), ("/api/ai/test", "ls1")]
)
async def test_only_a_clips_first_analysis_teaches_the_cameras_background(
    db: ClipDatabase, route: str, clip_id: str
) -> None:
    """Analyze now and Test analysis re-run a clip that was already analysed.
    Its opening frame is already part of the camera's learned background, and
    folding it in again would count one clip as several: five presses of Test
    on one odd clip look like five clips showing a changed view."""
    await db.add_clip(_make_clip(clip_id))
    analyzer = _make_analyzer(analyze_result=_make_analysis_result(clip_id))
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        assert (await tc.post(route)).status == 200
        assert analyzer.analyze_clip.call_args.kwargs["learn_scene"] is True
        assert (await tc.post(route)).status == 200
        assert analyzer.analyze_clip.call_args.kwargs["learn_scene"] is False
    finally:
        await tc.close()


@pytest.mark.parametrize(
    ("route", "clip_id"), [("/api/ai/analyze/ctx1", "ctx1"), ("/api/ai/test", "ctx1")]
)
async def test_an_analysis_run_by_hand_gets_the_context_the_queue_gives(
    db: ClipDatabase, route: str, clip_id: str
) -> None:
    """Re-analyze and the AI tab's Test used to hand the analyzer nothing but
    the file. The hour a clip was recorded at, how unusual it is for that
    camera and the corrections people have made decide what the prompt says
    -- and whether ``ai_routine_door_use_enabled`` may clear a flag -- so a
    manual run that skipped them could clear what the queue would keep."""
    await db.add_clip(
        _make_clip(clip_id, duration=12, timestamp="2024-06-01T03:30:00+00:00")
    )
    analyzer = _make_analyzer(analyze_result=_make_analysis_result(clip_id))
    corrections = [{"original_suspicious": True, "correction_note": "my own dog"}]
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.media_server.ai.compute_anomaly_score",
                new=AsyncMock(return_value=0.5),
            ) as score,
            patch.object(
                db, "get_prompt_corrections", AsyncMock(return_value=corrections)
            ),
        ):
            assert (await tc.post(route)).status == 200
    finally:
        await tc.close()

    kwargs = analyzer.analyze_clip.call_args.kwargs
    assert kwargs["anomaly_score"] == 0.5
    assert kwargs["clip_timestamp"] == "2024-06-01T03:30:00+00:00"
    assert kwargs["clip_duration"] == 12.0
    assert kwargs["recent_corrections"] == corrections
    assert score.await_args is not None
    camera, clip = score.await_args.args[1:]
    assert camera == "Front Door"
    assert (clip["id"], clip["timestamp"], clip["duration"]) == (
        clip_id,
        "2024-06-01T03:30:00+00:00",
        12,
    )


async def test_ai_test_saves_detected_objects(db: ClipDatabase, tmp_path: Path) -> None:
    from blink_downloader.vision import DetectedObject

    await db.add_clip(_make_clip("at3"))
    result = _make_analysis_result("at3")
    result.detected_objects = [
        DetectedObject(
            label="car",
            confidence=0.77,
            box=(0.0, 0.0, 5.0, 5.0),
            track_id=None,
            frame_index=0,
        )
    ]
    analyzer = _make_analyzer(analyze_result=result)
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/ai/test")
        assert resp.status == 200
        summary = await db.get_detected_objects_summary("at3")
        assert summary == [
            {
                "label": "car",
                "count": 1,
                "detections": 1,
                "max_confidence": pytest.approx(0.77),
            }
        ]
    finally:
        await tc.close()


async def test_ai_test_analyze_exception_returns_500(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await db.add_clip(_make_clip("at2"))
    analyzer = _make_analyzer()
    analyzer.analyze_clip = AsyncMock(side_effect=RuntimeError("model unreachable"))
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/ai/test")
        assert resp.status == 500
        data = await resp.json()
        assert "model unreachable" in data["error"]
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# /api/notifications/test-email
# ---------------------------------------------------------------------------


async def test_test_email_no_dispatcher(client: TestClient) -> None:
    # Always 200 — this is a UI-facing "try it and report the outcome"
    # action, not a malformed request; a non-2xx status makes apiPost()
    # (frontend/src/api/client.ts) throw before the frontend ever sees the
    # success/message body, discarding the whole reason for the failure
    # behind a generic "check the add-on logs" toast (see
    # NotificationChannelsCard.vue's runTest()).
    resp = await client.post("/api/notifications/test-email")
    assert resp.status == 200
    data = await resp.json()
    assert data["success"] is False


async def test_test_email_success(db: ClipDatabase, tmp_path: Path) -> None:
    from blink_downloader.notification_channels import NotificationDispatcher

    dispatcher = NotificationDispatcher(
        smtp_host="smtp.example.com", smtp_recipients=["a@b.com"]
    )
    dispatcher.send_test_email = AsyncMock(
        return_value=(True, "Test email sent to a@b.com.")
    )
    server = MediaServer(db=db, port=0, notification_dispatcher=dispatcher)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/notifications/test-email")
        assert resp.status == 200
        data = await resp.json()
        assert data["success"] is True
        assert "a@b.com" in data["message"]
    finally:
        await tc.close()


async def test_test_email_failure(db: ClipDatabase, tmp_path: Path) -> None:
    from blink_downloader.notification_channels import NotificationDispatcher

    dispatcher = NotificationDispatcher(smtp_host="", smtp_recipients=[])
    server = MediaServer(db=db, port=0, notification_dispatcher=dispatcher)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/notifications/test-email")
        assert resp.status == 200
        data = await resp.json()
        assert data["success"] is False
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# /api/ai/moondream/install — unsupported arch + background install task
# ---------------------------------------------------------------------------


async def test_moondream_install_unsupported_arch(client: TestClient) -> None:
    with patch(
        "blink_downloader.media_server.ai._moondream_arch_supported", return_value=False
    ):
        resp = await client.post("/api/ai/moondream/install")
    assert resp.status == 422
    data = await resp.json()
    assert data["status"] == "unsupported"


async def test_moondream_run_install_success(
    client: TestClient,
    hold_back_task: HoldBackTask,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercises the background _run_install() coroutine's success branch."""
    from blink_downloader.media_server import ai as ms

    ms._moondream_install_state = {"status": "idle", "log": ""}
    # A copy, so the install flow's sys.path.append() mutates only this
    # test's copy — monkeypatch restores the original list reference at
    # teardown regardless of what got inserted into the copy.
    monkeypatch.setattr(sys, "path", list(sys.path))
    fake_pkg_dir = tmp_path / "moondream_packages"

    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.communicate = AsyncMock(
        return_value=(b"Successfully installed moondream\n", None)
    )

    with (
        patch(
            "blink_downloader.media_server.ai._is_moondream_installed",
            return_value=False,
        ),
        hold_back_task("_run_install") as captured,
    ):
        resp = await client.post("/api/ai/moondream/install")
    assert resp.status == 200

    try:
        with (
            patch(
                "blink_downloader.media_server.ai._MOONDREAM_PACKAGES_DIR", fake_pkg_dir
            ),
            patch("asyncio.create_subprocess_exec", AsyncMock(return_value=mock_proc)),
        ):
            _ = await captured[0]
        assert ms._moondream_install_state["status"] == "installed"
        assert sys.path[-1] == str(fake_pkg_dir)
    finally:
        ms._moondream_install_state = {"status": "idle", "log": ""}


async def test_moondream_run_install_success_leaves_existing_sys_path_alone(
    client: TestClient,
    hold_back_task: HoldBackTask,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Installing over an install that this process already imported from
    (a re-install, or a second click) must not stack another copy of the
    same directory onto sys.path."""
    from blink_downloader.media_server import ai as ms

    # monkeypatch rather than assigning the module global and restoring it
    # in a finally: it restores on teardown whatever the test does, and it
    # is already in hand for sys.path below.
    monkeypatch.setattr(ms, "_moondream_install_state", {"status": "idle", "log": ""})
    fake_pkg_dir = tmp_path / "moondream_packages"
    # Bound to a name and asserted on below instead of reading sys.path
    # back: the list monkeypatch installs *is* the object the code under
    # test mutates (media_server's `sys.path.append(pkg)`), so the two
    # are equivalent, and this keeps the assertion pointed at the state
    # this test set up rather than at the ambient interpreter's.
    fake_sys_path = [str(fake_pkg_dir), *sys.path]
    monkeypatch.setattr(sys, "path", fake_sys_path)

    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.communicate = AsyncMock(return_value=(b"Requirement satisfied\n", None))

    with (
        patch(
            "blink_downloader.media_server.ai._is_moondream_installed",
            return_value=False,
        ),
        hold_back_task("_run_install") as captured,
    ):
        resp = await client.post("/api/ai/moondream/install")
    assert resp.status == 200

    with (
        patch("blink_downloader.media_server.ai._MOONDREAM_PACKAGES_DIR", fake_pkg_dir),
        patch("asyncio.create_subprocess_exec", AsyncMock(return_value=mock_proc)),
    ):
        _ = await captured[0]
    assert ms._moondream_install_state["status"] == "installed"
    assert fake_sys_path.count(str(fake_pkg_dir)) == 1


async def test_moondream_run_install_failure_nonzero_returncode(
    client: TestClient, hold_back_task: HoldBackTask
) -> None:
    from blink_downloader.media_server import ai as ms

    ms._moondream_install_state = {"status": "idle", "log": ""}

    mock_proc = MagicMock()
    mock_proc.returncode = 1
    mock_proc.communicate = AsyncMock(return_value=(b"error: no wheel found\n", None))

    with (
        patch(
            "blink_downloader.media_server.ai._is_moondream_installed",
            return_value=False,
        ),
        hold_back_task("_run_install") as captured,
    ):
        resp = await client.post("/api/ai/moondream/install")
    assert resp.status == 200

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=mock_proc)):
        _ = await captured[0]

    assert ms._moondream_install_state["status"] == "failed"
    ms._moondream_install_state = {"status": "idle", "log": ""}


async def test_moondream_run_install_timeout(
    client: TestClient, hold_back_task: HoldBackTask
) -> None:
    from blink_downloader.media_server import ai as ms

    ms._moondream_install_state = {"status": "idle", "log": ""}

    with (
        patch(
            "blink_downloader.media_server.ai._is_moondream_installed",
            return_value=False,
        ),
        hold_back_task("_run_install") as captured,
    ):
        resp = await client.post("/api/ai/moondream/install")
    assert resp.status == 200

    # A sync (non-coroutine-returning) side_effect raises before wait_for's
    # inner coroutine is ever created, so nothing is left un-awaited.
    mock_proc = MagicMock()
    mock_proc.pid = 4321
    mock_proc.wait = AsyncMock()
    mock_proc.communicate = MagicMock(side_effect=asyncio.TimeoutError)
    spawn = AsyncMock(return_value=mock_proc)
    with (
        patch("asyncio.create_subprocess_exec", spawn),
        patch("os.killpg") as killpg,
    ):
        _ = await captured[0]

    assert ms._moondream_install_state["status"] == "failed"
    assert "timed out" in ms._moondream_install_state["log"].lower()
    # pip and everything it started are stopped, not left writing.
    assert spawn.await_args.kwargs["start_new_session"] is True
    killpg.assert_called_once_with(4321, signal.SIGKILL)
    mock_proc.wait.assert_awaited_once()
    ms._moondream_install_state = {"status": "idle", "log": ""}


async def test_moondream_run_install_timeout_after_pip_exited(
    client: TestClient, hold_back_task: HoldBackTask
) -> None:
    from blink_downloader.media_server import ai as ms

    ms._moondream_install_state = {"status": "idle", "log": ""}

    with (
        patch(
            "blink_downloader.media_server.ai._is_moondream_installed",
            return_value=False,
        ),
        hold_back_task("_run_install") as captured,
    ):
        resp = await client.post("/api/ai/moondream/install")
    assert resp.status == 200

    mock_proc = MagicMock()
    mock_proc.wait = AsyncMock()
    mock_proc.communicate = MagicMock(side_effect=asyncio.TimeoutError)
    with (
        patch("asyncio.create_subprocess_exec", AsyncMock(return_value=mock_proc)),
        patch("os.killpg", side_effect=ProcessLookupError),
    ):
        _ = await captured[0]

    assert "timed out" in ms._moondream_install_state["log"].lower()
    ms._moondream_install_state = {"status": "idle", "log": ""}


async def test_moondream_run_install_generic_exception(
    client: TestClient, hold_back_task: HoldBackTask
) -> None:
    from blink_downloader.media_server import ai as ms

    ms._moondream_install_state = {"status": "idle", "log": ""}

    with (
        patch(
            "blink_downloader.media_server.ai._is_moondream_installed",
            return_value=False,
        ),
        hold_back_task("_run_install") as captured,
    ):
        resp = await client.post("/api/ai/moondream/install")
    assert resp.status == 200

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=RuntimeError("pip3 not found")),
    ):
        _ = await captured[0]

    assert ms._moondream_install_state["status"] == "failed"
    assert "pip3 not found" in ms._moondream_install_state["log"]
    ms._moondream_install_state = {"status": "idle", "log": ""}


# ===========================================================================
# v4.0.0 — Adaptive learning feedback endpoints
# ===========================================================================


async def test_ai_feedback_get_missing(client: TestClient) -> None:
    resp = await client.get("/api/ai/feedback/ghost")
    assert resp.status == 200
    assert await resp.json() is None


async def test_ai_feedback_submit_requires_existing_analysis(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("c1"))
    resp = await client.post("/api/ai/feedback/c1", json={"correct": False})
    assert resp.status == 400
    data = await resp.json()
    assert "not been analyzed" in data["error"]


async def test_ai_feedback_submit_bad_json(client: TestClient) -> None:
    resp = await client.post(
        "/api/ai/feedback/c1", data="not json", headers={"Content-Type": "text/plain"}
    )
    assert resp.status == 400


async def test_ai_feedback_submit_and_get(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("c1"))
    await db.add_analysis_result(
        {
            "clip_id": "c1",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "",
            "is_suspicious": True,
            "confidence": 0.8,
            "summary": "Person at door",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    resp = await client.post(
        "/api/ai/feedback/c1",
        json={
            "correct": False,
            "correction_note": "Just the mail carrier.",
            "corrected_suspicious": False,
        },
    )
    assert resp.status == 200
    assert (await resp.json())["saved"] is True

    resp = await client.get("/api/ai/feedback/c1")
    data = await resp.json()
    assert data["camera"] == "Front Door"
    assert data["original_suspicious"] is True
    assert data["correct"] is False
    assert data["correction_note"] == "Just the mail carrier."
    assert data["corrected_suspicious"] is False


async def test_ai_feedback_submit_derives_corrected_suspicious_for_false_positive(
    client: TestClient, db: ClipDatabase
) -> None:
    """correct=False always means the single is_suspicious boolean was wrong
    — there's no third option, so when the caller omits corrected_suspicious
    entirely it must be derived as the opposite of the original verdict, not
    left null. A clip flagged suspicious (True) and marked incorrect must
    derive corrected_suspicious=False (it should NOT have been flagged) —
    the correction direction that was previously impossible to express and
    silently fell back to the *original* (wrong) label at fine-tune time."""
    await db.add_clip(_make_clip("c1"))
    await db.add_analysis_result(
        {
            "clip_id": "c1",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "",
            "is_suspicious": True,
            "confidence": 0.8,
            "summary": "Person at door",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    resp = await client.post(
        "/api/ai/feedback/c1",
        json={"correct": False, "correction_note": "Just the mail carrier."},
    )
    assert resp.status == 200

    data = await (await client.get("/api/ai/feedback/c1")).json()
    assert data["corrected_suspicious"] is False


async def test_ai_feedback_submit_derives_corrected_suspicious_for_false_negative(
    client: TestClient, db: ClipDatabase
) -> None:
    """The reverse direction: a clip cleared by the AI (is_suspicious=False)
    and marked incorrect must derive corrected_suspicious=True when omitted."""
    await db.add_clip(_make_clip("c1"))
    await db.add_analysis_result(
        {
            "clip_id": "c1",
            "camera": "Driveway",
            "model": "llava",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.89,
            "summary": "Person pauses near the car",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    resp = await client.post(
        "/api/ai/feedback/c1",
        json={"correct": False, "correction_note": "Actually suspicious."},
    )
    assert resp.status == 200

    data = await (await client.get("/api/ai/feedback/c1")).json()
    assert data["corrected_suspicious"] is True


async def test_ai_feedback_submit_correct_true_leaves_corrected_suspicious_null(
    client: TestClient, db: ClipDatabase
) -> None:
    """When the reviewer confirms the verdict was correct, there is nothing
    to correct — corrected_suspicious must stay null, not be derived."""
    await db.add_clip(_make_clip("c1"))
    await db.add_analysis_result(
        {
            "clip_id": "c1",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "",
            "is_suspicious": True,
            "confidence": 0.8,
            "summary": "Person at door",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    resp = await client.post("/api/ai/feedback/c1", json={"correct": True})
    assert resp.status == 200

    data = await (await client.get("/api/ai/feedback/c1")).json()
    assert data["corrected_suspicious"] is None


async def test_ai_feedback_submit_explicit_corrected_suspicious_is_respected(
    client: TestClient, db: ClipDatabase
) -> None:
    """An explicit corrected_suspicious from the caller is still honored
    rather than always overridden by the derivation."""
    await db.add_clip(_make_clip("c1"))
    await db.add_analysis_result(
        {
            "clip_id": "c1",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "",
            "is_suspicious": True,
            "confidence": 0.8,
            "summary": "Person at door",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    resp = await client.post(
        "/api/ai/feedback/c1",
        json={"correct": False, "corrected_suspicious": False},
    )
    assert resp.status == 200
    data = await (await client.get("/api/ai/feedback/c1")).json()
    assert data["corrected_suspicious"] is False


async def test_ai_feedback_delete_removes_row(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("c1"))
    await db.add_feedback(
        clip_id="c1",
        camera="Front Door",
        analysis_result_id=None,
        original_suspicious=True,
        original_confidence=0.8,
        correct=False,
        corrected_suspicious=False,
    )
    resp = await client.delete("/api/ai/feedback/c1")
    assert resp.status == 200
    assert (await resp.json())["deleted"] is True
    assert await db.get_feedback_for_clip("c1") is None


async def test_ai_feedback_delete_missing_returns_false(client: TestClient) -> None:
    resp = await client.delete("/api/ai/feedback/ghost")
    assert resp.status == 200
    assert (await resp.json())["deleted"] is False


async def test_ai_feedback_submit_autofills_note_for_false_positive(
    client: TestClient, db: ClipDatabase
) -> None:
    """A bare thumbs-down with no typed note must still get a usable
    correction_note — get_prompt_corrections() only folds in rows with a
    non-empty note, so a silent thumbs-down would otherwise teach the
    prompt nothing."""
    await db.add_clip(_make_clip("c1"))
    await db.add_analysis_result(
        {
            "clip_id": "c1",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "",
            "is_suspicious": True,
            "confidence": 0.85,
            "summary": "Person handles the door before leaving",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    resp = await client.post(
        "/api/ai/feedback/c1",
        json={"correct": False, "correction_note": "", "corrected_suspicious": False},
    )
    assert resp.status == 200

    resp = await client.get("/api/ai/feedback/c1")
    data = await resp.json()
    assert data["correction_note"]
    assert "incorrectly flagged suspicious" in data["correction_note"]


async def test_ai_feedback_submit_autofills_note_for_false_negative(
    client: TestClient, db: ClipDatabase
) -> None:
    """The reverse direction — a clip cleared by the AI but marked incorrect
    with no note — also gets an auto-generated note, so a missed detection
    (e.g. the protected-vehicle proximity miss) still feeds back into future
    prompts even without free text."""
    await db.add_clip(_make_clip("c1"))
    await db.add_analysis_result(
        {
            "clip_id": "c1",
            "camera": "Driveway",
            "model": "llava",
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.89,
            "summary": "Person pauses near the car",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    resp = await client.post(
        "/api/ai/feedback/c1",
        json={"correct": False, "correction_note": "", "corrected_suspicious": True},
    )
    assert resp.status == 200

    resp = await client.get("/api/ai/feedback/c1")
    data = await resp.json()
    assert data["correction_note"]
    assert "incorrectly cleared" in data["correction_note"]


async def test_ai_feedback_submit_keeps_typed_note(
    client: TestClient, db: ClipDatabase
) -> None:
    """A note the user actually typed is never overwritten by the
    auto-generated fallback."""
    await db.add_clip(_make_clip("c1"))
    await db.add_analysis_result(
        {
            "clip_id": "c1",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "",
            "is_suspicious": True,
            "confidence": 0.85,
            "summary": "Person at door",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    resp = await client.post(
        "/api/ai/feedback/c1",
        json={"correct": False, "correction_note": "Just the mail carrier."},
    )
    assert resp.status == 200

    resp = await client.get("/api/ai/feedback/c1")
    data = await resp.json()
    assert data["correction_note"] == "Just the mail carrier."


# ---------------------------------------------------------------------------
# /api/ai/faces — finding faces to enroll, enrolling them, managing people
# ---------------------------------------------------------------------------


def _concat_jpegs(*frames: bytes) -> bytes:
    return b"".join(b"\xff\xd8" + f + b"\xff\xd9" for f in frames)


def _face(
    embedding: list[float],
    *,
    quality: float = 0.8,
    probability: float = 0.99,
    thumbnail: bytes = b"thumb",
) -> DetectedFace:
    return DetectedFace(
        embedding=embedding,
        probability=probability,
        width=60,
        quality=quality,
        thumbnail=thumbnail,
    )


@contextlib.contextmanager
def _detection(result: Any = None, *, ready: bool = True, side_effect: Any = None):
    """Face recognition installed and loaded, answering every detect() with
    *result* (or *side_effect*) — the real models are an optional extra this
    suite never installs."""
    with (
        patch(
            "blink_downloader.media_server.faces.is_face_recognition_available",
            return_value=True,
        ),
        patch.object(FaceEmbedder, "ensure_ready", AsyncMock(return_value=ready)),
        patch.object(
            FaceEmbedder,
            "detect",
            AsyncMock(return_value=result, side_effect=side_effect),
        ) as detect,
    ):
        yield detect


def _photo_body() -> dict[str, str]:
    import base64

    return {
        "image_base64": "data:image/jpeg;base64," + base64.b64encode(b"jpeg").decode()
    }


async def _offer(client: TestClient, *faces: DetectedFace) -> list[dict[str, Any]]:
    """Run faces through the photo detector and return the candidates offered."""
    with _detection(list(faces)):
        resp = await client.post("/api/ai/faces/detect", json=_photo_body())
    assert resp.status == 200
    return (await resp.json())["faces"]


async def _enroll(
    client: TestClient, name: str, *embeddings: list[float], approved: bool = True
) -> dict[str, Any]:
    offered = await _offer(client, *(_face(e) for e in embeddings))
    resp = await client.post(
        "/api/ai/faces",
        json={
            "name": name,
            "approved": approved,
            "candidate_ids": [f["id"] for f in offered],
        },
    )
    assert resp.status == 200
    return await resp.json()


async def test_faces_list_empty(client: TestClient) -> None:
    resp = await client.get("/api/ai/faces")
    assert resp.status == 200
    data = await resp.json()
    assert data["faces"] == []
    assert data["recognition_enabled"] is False
    assert data["analysis_enabled"] is False


async def test_faces_list_reports_whether_recognition_actually_runs(
    db: ClipDatabase,
) -> None:
    """Recognition runs inside clip analysis, so it needs both the option
    and an AI provider — the tab says which one is missing."""
    server = MediaServer(
        db=db, port=0, face_recognition_enabled=True, analyzer=_make_analyzer()
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/ai/faces")).json()
    finally:
        await tc.close()
    assert data["recognition_enabled"] is True
    assert data["analysis_enabled"] is True


def _failed_health(**changes: Any) -> Any:
    from blink_downloader.vision.runtime import StageHealth

    fields: dict[str, Any] = {
        "stage": "face recognition",
        "state": "failed",
        "detail": "OSError: offline",
        "permanent": False,
        "retry_in": 42.0,
    }
    return StageHealth(**{**fields, **changes})


async def test_faces_list_has_no_model_report_until_something_asked(
    client: TestClient,
) -> None:
    assert (await (await client.get("/api/ai/faces")).json())["models"] is None


async def test_faces_list_reports_why_the_tabs_own_models_did_not_load(
    client: TestClient,
) -> None:
    with patch.object(
        FaceEmbedder, "health", return_value=_failed_health(permanent=True)
    ):
        models = (await (await client.get("/api/ai/faces")).json())["models"]
    assert models["state"] == "failed"
    assert models["detail"] == "OSError: offline"
    assert models["permanent"] is True


async def test_faces_list_reports_a_failure_in_the_analysis_pipeline_too(
    db: ClipDatabase,
) -> None:
    """Clips are recognized by the pipeline's own copy of the models, so its
    failure is the one that matters even when the tab's copy never loaded."""
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch.object(
            analyzer, "vision_stage_health", return_value=[_failed_health()]
        ):
            data = await (await tc.get("/api/ai/faces")).json()
    finally:
        await tc.close()
    assert data["models"] == {
        "stage": "face recognition",
        "state": "failed",
        "detail": "OSError: offline",
        "permanent": False,
        "retry_in": 42,
    }


async def test_faces_list_shows_a_failure_ahead_of_a_success(
    db: ClipDatabase,
) -> None:
    from blink_downloader.vision.runtime import StageHealth

    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch.object(
                FaceEmbedder,
                "health",
                return_value=StageHealth("face recognition", "ready"),
            ),
            patch.object(
                analyzer, "vision_stage_health", return_value=[_failed_health()]
            ),
        ):
            data = await (await tc.get("/api/ai/faces")).json()
    finally:
        await tc.close()
    assert data["models"]["state"] == "failed"


async def test_faces_list_ignores_other_stages_health(db: ClipDatabase) -> None:
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch.object(
            analyzer,
            "vision_stage_health",
            return_value=[_failed_health(stage="depth estimation")],
        ):
            data = await (await tc.get("/api/ai/faces")).json()
    finally:
        await tc.close()
    assert data["models"] is None


async def test_a_scan_that_cannot_load_the_models_says_why(client: TestClient) -> None:
    with (
        _detection(ready=False),
        patch.object(FaceEmbedder, "health", return_value=_failed_health()),
    ):
        resp = await client.post("/api/ai/faces/detect", json=_photo_body())
    body = await resp.json()
    assert "could not be loaded" in body["error"]
    assert "OSError: offline" in body["error"]


async def test_a_scan_asks_for_a_retry_rather_than_waiting_out_the_backoff(
    client: TestClient,
) -> None:
    with _detection([]):
        await client.post("/api/ai/faces/detect", json=_photo_body())
        FaceEmbedder.ensure_ready.assert_awaited_with(retry_now=True)  # type: ignore[attr-defined]


async def test_faces_list_flags_a_photo_unlike_the_persons_others(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_face_enrollment("Amy", [1.0, 0.0])
    await db.add_face_enrollment("Amy", [0.99, 0.1])
    stranger = await db.add_face_enrollment("Amy", [0.0, 1.0])
    faces = (await (await client.get("/api/ai/faces")).json())["faces"]
    warnings = {f["id"]: f["warning"] for f in faces}
    assert warnings[stranger] == {"unlike_others": True, "also_matches": ""}
    assert sum(1 for w in warnings.values() if w) == 1


# --- the face-recognition backend --------------------------------------------


@pytest.fixture
async def sface_client(db: ClipDatabase, tmp_path: Path) -> AsyncGenerator[TestClient]:
    """A server running the OpenCV (SFace) face backend."""
    server = MediaServer(
        db=db, port=0, clip_storage_dir=tmp_path, face_backend="opencv"
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    yield tc
    await tc.close()


async def test_faces_list_says_which_backend_runs(client: TestClient) -> None:
    body = await (await client.get("/api/ai/faces")).json()
    assert body["backend"] == "facenet"
    assert body["backend_measured"] is True


async def test_faces_list_says_the_opencv_backend_is_unmeasured(
    sface_client: TestClient,
) -> None:
    body = await (await sface_client.get("/api/ai/faces")).json()
    assert body["backend"] == "opencv"
    assert body["backend_measured"] is False


async def test_the_server_asks_availability_of_its_own_backend(
    sface_client: TestClient,
) -> None:
    with patch(
        "blink_downloader.media_server.faces.is_face_recognition_available",
        return_value=False,
    ) as available:
        body = await (await sface_client.get("/api/ai/faces")).json()
        resp = await sface_client.post("/api/ai/faces/detect", json=_photo_body())
    assert body["available"] is False
    assert resp.status == 400
    assert {call.args for call in available.call_args_list} == {("opencv",)}


async def test_enrolling_records_the_model_that_made_the_embedding(
    client: TestClient, sface_client: TestClient, db: ClipDatabase
) -> None:
    await _enroll(client, "Brian", [1.0, 0.0])
    await _enroll(sface_client, "Amy", [0.0, 1.0])
    models = {e["name"]: e["model"] for e in await db.list_face_enrollments()}
    assert models == {"Brian": "facenet-vggface2", "Amy": "opencv-sface"}


async def test_the_list_marks_photos_made_with_another_backend(
    client: TestClient, sface_client: TestClient
) -> None:
    """Both stay visible (so they can be deleted or the backend switched back),
    but only the running backend's photos are in use."""
    await _enroll(client, "Brian", [1.0, 0.0])
    await _enroll(sface_client, "Amy", [0.0, 1.0])
    for tc, in_use in ((client, "Brian"), (sface_client, "Amy")):
        faces = (await (await tc.get("/api/ai/faces")).json())["faces"]
        assert {f["name"]: f["other_backend"] for f in faces} == {
            "Brian": in_use != "Brian",
            "Amy": in_use != "Amy",
        }


async def test_a_face_is_only_compared_with_photos_from_its_own_backend(
    client: TestClient, sface_client: TestClient
) -> None:
    await _enroll(client, "Brian", [1.0, 0.0])
    (same_space,) = await _offer(client, _face([1.0, 0.0]))
    assert same_space["match"]["name"] == "Brian"
    (other_space,) = await _offer(sface_client, _face([1.0, 0.0]))
    assert other_space["match"] is None


async def test_the_review_ignores_photos_from_another_backend(
    client: TestClient, sface_client: TestClient
) -> None:
    """A photo unlike its person's others is only unlike them in the same space."""
    await _enroll(client, "Amy", [1.0, 0.0], [0.99, 0.1])
    await _enroll(sface_client, "Amy", [0.0, 1.0])
    for tc in (client, sface_client):
        faces = (await (await tc.get("/api/ai/faces")).json())["faces"]
        assert not any(f["warning"] for f in faces)


async def test_grouping_and_matching_use_the_running_backends_bars(
    sface_client: TestClient, client: TestClient
) -> None:
    """Two faces 45 degrees apart: one person to SFace's group bar, two to FaceNet's."""
    import math

    near = [math.cos(math.radians(45)), math.sin(math.radians(45))]
    groups: dict[str, int] = {}
    for label, tc in (("facenet", client), ("opencv", sface_client)):
        offered = await _offer(tc, _face([1.0, 0.0]), _face(near))
        resp = await tc.post(
            "/api/ai/faces/group", json={"candidate_ids": [f["id"] for f in offered]}
        )
        groups[label] = len((await resp.json())["groups"])
    assert groups == {"facenet": 2, "opencv": 1}


# --- photo detection -------------------------------------------------------


async def test_faces_detect_offers_every_face_best_first(client: TestClient) -> None:
    """A photo with more than one face offers each of them instead of being
    refused — the old enrollment endpoint rejected it outright."""
    offered = await _offer(
        client, _face([1.0, 0.0], quality=0.4), _face([0.0, 1.0], quality=0.9)
    )
    assert [f["quality"] for f in offered] == [0.9, 0.4]
    assert offered[0]["thumbnail"] == "data:image/jpeg;base64,dGh1bWI="
    assert offered[0]["time"] is None
    assert offered[0]["match"] is None


async def test_faces_detect_drops_low_confidence_detections(client: TestClient) -> None:
    """Measured on a real portrait: MTCNN found the face at 1.0 and two
    "faces" in the background at 0.80-0.85. Only the real one is offered."""
    offered = await _offer(
        client, _face([1.0, 0.0], probability=1.0), _face([0.0, 1.0], probability=0.85)
    )
    assert len(offered) == 1


async def test_faces_detect_says_who_a_face_is_already_recognized_as(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_face_enrollment("Brian", [1.0, 0.0])
    offered = await _offer(client, _face([0.99, 0.05]), _face([0.0, 1.0]))
    matches = [f["match"] for f in offered]
    assert {"name": "Brian", "similarity": pytest.approx(0.999, abs=0.001)} in matches
    assert None in matches


async def test_faces_detect_requires_an_image(client: TestClient) -> None:
    resp = await client.post("/api/ai/faces/detect", json={})
    assert resp.status == 400


async def test_faces_detect_rejects_invalid_base64(client: TestClient) -> None:
    resp = await client.post(
        "/api/ai/faces/detect", json={"image_base64": "not-base64!!"}
    )
    assert resp.status == 400


async def test_faces_detect_bad_json(client: TestClient) -> None:
    resp = await client.post(
        "/api/ai/faces/detect",
        data="not json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status == 400


async def test_faces_detect_unavailable_when_dependency_missing(
    client: TestClient,
) -> None:
    with patch(
        "blink_downloader.media_server.faces.is_face_recognition_available",
        return_value=False,
    ):
        resp = await client.post("/api/ai/faces/detect", json=_photo_body())
    assert resp.status == 400


async def test_faces_detect_reports_models_that_would_not_load(
    client: TestClient,
) -> None:
    with _detection([], ready=False):
        resp = await client.post("/api/ai/faces/detect", json=_photo_body())
    assert resp.status == 200
    body = await resp.json()
    assert body["faces"] == []
    assert "could not be loaded" in body["error"]


async def test_faces_detect_reports_a_photo_it_could_not_read(
    client: TestClient,
) -> None:
    """None from detect() means the image could not be examined — an
    iPhone's HEIC is the usual culprit — not "no face in it"."""
    with _detection(None):
        resp = await client.post("/api/ai/faces/detect", json=_photo_body())
    assert resp.status == 200
    body = await resp.json()
    assert body["faces"] == []
    assert "HEIC" in body["error"]


async def test_faces_detect_accepts_realistic_photo_size(client: TestClient) -> None:
    """A real phone photo, base64-encoded, routinely exceeds aiohttp's
    default 1 MB request-body limit — _build_app() raises client_max_size
    so a legitimate enrollment photo isn't rejected with an opaque 413
    before the handler even runs."""
    import base64

    large_payload = base64.b64encode(b"\xff" * (2 * 1024 * 1024)).decode()
    with _detection([]):
        resp = await client.post(
            "/api/ai/faces/detect", json={"image_base64": large_payload}
        )
    assert resp.status == 200


# --- clip scanning ---------------------------------------------------------


def _ffmpeg(stdout: bytes = b"", stderr: bytes = b"", returncode: int = 0) -> AsyncMock:
    proc = AsyncMock()
    proc.communicate = AsyncMock(return_value=(stdout, stderr))
    proc.returncode = returncode
    return proc


async def _scannable_clip(
    db: ClipDatabase,
    tmp_path: Path,
    clip_id: str = "s1",
    duration: float = 10,
    camera: str = "Front Door",
) -> None:
    video = tmp_path / f"{clip_id}.mp4"
    video.write_bytes(b"video")
    await db.add_clip(
        _make_clip(clip_id, camera=camera, path=str(video), duration=duration)
    )


async def _scan(client: TestClient, clip_id: str, *faces: DetectedFace) -> list[dict]:
    """Scan one clip whose single frame holds *faces*; the faces offered."""
    with (
        patch(
            "asyncio.create_subprocess_exec",
            return_value=_ffmpeg(_concat_jpegs(b"f0")),
        ),
        _detection(list(faces)),
    ):
        resp = await client.get(f"/api/ai/faces/scan/{clip_id}")
    assert resp.status == 200
    return (await resp.json())["faces"]


async def test_faces_scan_not_found(client: TestClient) -> None:
    resp = await client.get("/api/ai/faces/scan/missing")
    assert resp.status == 404


async def test_faces_scan_finds_faces_with_their_time_in_the_clip(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _scannable_clip(db, tmp_path, duration=10)
    frames = _concat_jpegs(b"f0", b"f1", b"f2")
    per_frame = [[], [_face([1.0, 0.0])], [_face([0.0, 1.0], quality=0.95)]]
    with (
        patch("asyncio.create_subprocess_exec", return_value=_ffmpeg(frames)),
        _detection(side_effect=per_frame) as detect,
    ):
        resp = await client.get("/api/ai/faces/scan/s1")
    assert resp.status == 200
    body = await resp.json()
    assert body["clip_id"] == "s1"
    assert body["frames_scanned"] == 3
    assert body["duplicates_hidden"] == 0
    # Frames are 0.5s apart for a 10s clip, the first of them half a spacing
    # in (see sampled_frame_time); best face first.
    assert [(f["time"], f["quality"]) for f in body["faces"]] == [
        (round(sampled_frame_time(2, 0.5), 1), 0.95),
        (round(sampled_frame_time(1, 0.5), 1), 0.8),
    ]
    assert all(f["time"] > 0.5 for f in body["faces"])
    assert all(call.kwargs == {"thumbnails": True} for call in detect.call_args_list)


async def test_faces_scan_collapses_near_identical_shots(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """The same face a fraction of a second later is one choice, not three —
    what made the old frame-by-frame picker look full of duplicates."""
    await _scannable_clip(db, tmp_path)
    frames = _concat_jpegs(b"f0", b"f1", b"f2")
    per_frame = [
        [_face([1.0, 0.0], quality=0.5)],
        [_face([0.999, 0.01], quality=0.9)],
        [_face([0.998, 0.02], quality=0.6), _face([0.0, 1.0], probability=0.5)],
    ]
    with (
        patch("asyncio.create_subprocess_exec", return_value=_ffmpeg(frames)),
        _detection(side_effect=per_frame),
    ):
        body = await (await client.get("/api/ai/faces/scan/s1")).json()
    assert body["duplicates_hidden"] == 2
    assert [f["quality"] for f in body["faces"]] == [0.9]


async def test_faces_scan_skips_a_frame_detection_could_not_read(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _scannable_clip(db, tmp_path)
    frames = _concat_jpegs(b"f0", b"f1")
    with (
        patch("asyncio.create_subprocess_exec", return_value=_ffmpeg(frames)),
        _detection(side_effect=[None, [_face([1.0, 0.0])]]),
    ):
        body = await (await client.get("/api/ai/faces/scan/s1")).json()
    assert len(body["faces"]) == 1


async def test_faces_scan_samples_densely_but_caps_long_clips(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _scannable_clip(db, tmp_path, "short", duration=6)
    await _scannable_clip(db, tmp_path, "long", duration=200)
    await _scannable_clip(db, tmp_path, "unknown", duration=0)
    commands = []
    for clip_id in ("short", "long", "unknown"):
        with (
            patch("asyncio.create_subprocess_exec", return_value=_ffmpeg()) as exec_,
            _detection([]),
        ):
            await client.get(f"/api/ai/faces/scan/{clip_id}")
        commands.append(list(exec_.call_args.args))
    short, long, unknown = commands
    assert short[short.index("-frames:v") + 1] == "12"  # every half second
    assert "fps=1/0.5,scale=640:-1" in short
    assert long[long.index("-frames:v") + 1] == "40"
    assert "fps=1/5.0,scale=640:-1" in long
    # An unknown duration is treated as 10s rather than dividing by zero.
    assert unknown[unknown.index("-frames:v") + 1] == "20"
    assert "-hide_banner" in short
    assert short[short.index("-loglevel") + 1] == "error"


async def test_faces_scan_uses_the_recognition_resolution(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Enrollment scans extract at the width recognition matches at, and
    each enrolled photo records it, so the tab can flag photos captured at
    a width recognition no longer uses."""
    await _scannable_clip(db, tmp_path)
    server = MediaServer(db=db, port=0, face_frame_width=1280)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "asyncio.create_subprocess_exec",
                return_value=_ffmpeg(_concat_jpegs(b"f0")),
            ) as exec_,
            _detection([_face([1.0, 0.0])]),
        ):
            scan = await (await tc.get("/api/ai/faces/scan/s1")).json()
        assert "scale=1280:-1" in " ".join(exec_.call_args.args)
        await tc.post(
            "/api/ai/faces",
            json={"name": "Brian", "candidate_ids": [scan["faces"][0]["id"]]},
        )
        listing = await (await tc.get("/api/ai/faces")).json()
    finally:
        await tc.close()
    assert listing["frame_width"] == 1280
    assert listing["faces"][0]["frame_width"] == 1280


async def test_faces_enrolled_from_a_photo_record_no_frame_width(
    client: TestClient,
) -> None:
    await _enroll(client, "Brian", [1.0, 0.0])
    listing = await (await client.get("/api/ai/faces")).json()
    assert listing["frame_width"] == 640
    assert listing["faces"][0]["frame_width"] is None
    assert listing["faces"][0]["camera"] is None


async def test_faces_one_person_enrolled_from_several_cameras(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """Enroll someone from the Driveway, then add photos of them from the
    Front Door and an uploaded photo: one person, each photo remembering
    where it came from, all taking the approval they were enrolled with."""
    await _scannable_clip(db, tmp_path, "drive", camera="Driveway")
    await _scannable_clip(db, tmp_path, "door", camera="Front Door")

    driveway = await _scan(client, "drive", _face([1.0, 0.0]))
    first = await client.post(
        "/api/ai/faces",
        json={"name": "Brian", "approved": False, "candidate_ids": [driveway[0]["id"]]},
    )
    assert (await first.json())["existing"] is False

    front_door = await _scan(client, "door", _face([0.8, 0.6]), _face([0.2, 0.98]))
    uploaded = await _offer(client, _face([0.7, 0.7]))
    added = await client.post(
        "/api/ai/faces",
        json={
            "name": "Brian",
            "candidate_ids": [f["id"] for f in [*front_door, *uploaded]],
        },
    )
    assert await added.json() == {
        "name": "Brian",
        "enrolled": 3,
        "expired": 0,
        "approved": False,
        "existing": True,
    }

    faces = (await (await client.get("/api/ai/faces")).json())["faces"]
    assert {f["name"] for f in faces} == {"Brian"}
    assert sorted((f["camera"] or "", f["frame_width"] or 0) for f in faces) == [
        ("", 0),
        ("Driveway", 640),
        ("Front Door", 640),
        ("Front Door", 640),
    ]
    assert not any(f["approved"] for f in faces)


async def test_faces_scan_unavailable_when_dependency_missing(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _scannable_clip(db, tmp_path)
    with patch(
        "blink_downloader.media_server.faces.is_face_recognition_available",
        return_value=False,
    ):
        resp = await client.get("/api/ai/faces/scan/s1")
    assert resp.status == 400


async def test_faces_scan_reports_models_that_would_not_load(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _scannable_clip(db, tmp_path)
    with _detection([], ready=False):
        body = await (await client.get("/api/ai/faces/scan/s1")).json()
    assert body["faces"] == []
    assert "could not be loaded" in body["error"]


async def test_faces_scan_reports_a_missing_video_file(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("gone", path="/nonexistent/gone.mp4"))
    with _detection([]):
        body = await (await client.get("/api/ai/faces/scan/gone")).json()
    assert "no longer on disk" in body["error"]


async def test_faces_scan_ffmpeg_not_available(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _scannable_clip(db, tmp_path)
    with (
        patch("asyncio.create_subprocess_exec", side_effect=OSError("no ffmpeg")),
        _detection([]),
    ):
        body = await (await client.get("/api/ai/faces/scan/s1")).json()
    assert body["faces"] == []
    assert "No frames could be extracted" in body["error"]


async def test_faces_scan_ffmpeg_timeout(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _scannable_clip(db, tmp_path)
    proc = AsyncMock()
    proc.communicate = AsyncMock(side_effect=asyncio.TimeoutError)
    proc.kill = MagicMock()
    proc.wait = AsyncMock()
    with patch("asyncio.create_subprocess_exec", return_value=proc), _detection([]):
        body = await (await client.get("/api/ai/faces/scan/s1")).json()
    assert body["faces"] == []
    proc.kill.assert_called_once()


async def test_faces_scan_failure_logs_the_end_of_ffmpeg_stderr(
    client: TestClient,
    db: ClipDatabase,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """ffmpeg names the actual reason on its last stderr line, so the log
    must keep the tail rather than the head — and keep it on one line."""
    await _scannable_clip(db, tmp_path)
    stderr = (
        b"[h264] error while decoding MB 1\n" * 40
        + b"Error opening output files: Invalid argument\n"
    )
    with (
        caplog.at_level(logging.WARNING),
        patch(
            "asyncio.create_subprocess_exec",
            return_value=_ffmpeg(stderr=stderr, returncode=234),
        ),
        _detection([]),
    ):
        body = await (await client.get("/api/ai/faces/scan/s1")).json()
    assert body["faces"] == []
    assert "Error opening output files: Invalid argument" in caplog.text
    assert "\n" not in caplog.records[-1].getMessage()


# --- grouping ----------------------------------------------------------------


async def test_faces_group_groups_candidates_and_lists_expired_ones(
    client: TestClient,
) -> None:
    offered = await _offer(
        client, _face([1.0, 0.0]), _face([0.98, 0.1]), _face([0.0, 1.0])
    )
    ids = [f["id"] for f in offered]
    resp = await client.post(
        "/api/ai/faces/group", json={"candidate_ids": [*ids, "gone"]}
    )
    assert resp.status == 200
    body = await resp.json()
    assert sorted(len(g) for g in body["groups"]) == [1, 2]
    assert body["expired"] == ["gone"]
    assert body["matches"] == dict.fromkeys(ids)


async def test_faces_group_says_who_each_face_is_recognized_as_now(
    client: TestClient, db: ClipDatabase
) -> None:
    """A scan records who a face matched when it was found; regrouping
    answers again against the people enrolled now, so a label never names
    someone since renamed or removed, and a face of someone just enrolled
    from another camera shows as recognized."""
    (face,) = await _offer(client, _face([1.0, 0.0]))
    assert face["match"] is None

    async def matches() -> dict[str, Any]:
        resp = await client.post(
            "/api/ai/faces/group", json={"candidate_ids": [face["id"]]}
        )
        return (await resp.json())["matches"]

    await db.add_face_enrollment("Brian", [0.98, 0.2])
    assert await matches() == {face["id"]: {"name": "Brian", "similarity": 0.98}}

    await db.rename_face_enrollments_by_name("Brian", "Bri")
    assert (await matches())[face["id"]]["name"] == "Bri"

    await db.delete_face_enrollments_by_name("Bri")
    assert await matches() == {face["id"]: None}


@pytest.mark.parametrize(
    "body",
    [{}, {"candidate_ids": []}, {"candidate_ids": "abc"}, {"candidate_ids": [1, 2]}],
)
async def test_faces_group_requires_a_list_of_ids(
    client: TestClient, body: dict[str, Any]
) -> None:
    resp = await client.post("/api/ai/faces/group", json=body)
    assert resp.status == 400


async def test_faces_group_bounds_a_crafted_request(client: TestClient) -> None:
    ids = [f"x{i}" for i in range(CANDIDATE_CAPACITY + 1)]
    resp = await client.post("/api/ai/faces/group", json={"candidate_ids": ids})
    assert resp.status == 400


async def test_faces_group_handles_more_faces_than_one_busy_scan(
    client: TestClient,
) -> None:
    """The picker regroups every face found so far in one request. The cap
    used to be 500, so after a few dozen busy clips every regroup was a 400
    and new faces stopped being grouped at all."""
    offered = await _offer(client, *(_face([1.0, i / 1000.0]) for i in range(501)))
    ids = [f["id"] for f in offered]
    resp = await client.post("/api/ai/faces/group", json={"candidate_ids": ids})
    assert resp.status == 200
    body = await resp.json()
    assert body["expired"] == []
    assert sorted(i for group in body["groups"] for i in group) == sorted(ids)


# --- enrolling ---------------------------------------------------------------


async def test_faces_enroll_picked_faces_then_list_then_delete_one(
    client: TestClient,
) -> None:
    result = await _enroll(client, "Brian", [1.0, 0.0], [0.9, 0.1])
    assert result == {
        "name": "Brian",
        "enrolled": 2,
        "expired": 0,
        "approved": True,
        "existing": False,
    }

    faces = (await (await client.get("/api/ai/faces")).json())["faces"]
    assert [f["name"] for f in faces] == ["Brian", "Brian"]
    assert all(f["has_thumbnail"] and f["approved"] for f in faces)

    resp = await client.delete(f"/api/ai/faces/{faces[0]['id']}")
    assert resp.status == 200
    remaining = (await (await client.get("/api/ai/faces")).json())["faces"]
    assert [f["id"] for f in remaining] == [faces[1]["id"]]


async def test_faces_enroll_stores_the_thumbnail_it_was_offered(
    client: TestClient,
) -> None:
    await _enroll(client, "Brian", [1.0, 0.0])
    face_id = (await (await client.get("/api/ai/faces")).json())["faces"][0]["id"]
    resp = await client.get(f"/api/ai/faces/thumbs/{face_id}")
    assert resp.status == 200
    assert resp.content_type == "image/jpeg"
    assert await resp.read() == b"thumb"
    # A face: cacheable by this browser only, never by a proxy in between.
    assert resp.headers["Cache-Control"].startswith("private")


async def test_faces_enroll_explicitly_unapproved(client: TestClient) -> None:
    result = await _enroll(client, "Nanny", [1.0, 0.0], approved=False)
    assert result["approved"] is False
    faces = (await (await client.get("/api/ai/faces")).json())["faces"]
    assert faces[0]["approved"] is False


async def test_faces_enroll_without_approved_approves_a_new_person(
    client: TestClient,
) -> None:
    offered = await _offer(client, _face([1.0, 0.0]))
    resp = await client.post(
        "/api/ai/faces",
        json={"name": "Brian", "candidate_ids": [offered[0]["id"]]},
    )
    assert (await resp.json())["approved"] is True


@pytest.mark.parametrize("approved", ["false", "true", 0, 1, None, [], {}])
async def test_faces_enroll_refuses_an_approved_that_is_not_a_boolean(
    client: TestClient, db: ClipDatabase, approved: Any
) -> None:
    """``bool("false")`` is ``True``: read by truthiness, a request saying the
    opposite approved someone for the suspicious-flag bypass."""
    offered = await _offer(client, _face([1.0, 0.0]))
    resp = await client.post(
        "/api/ai/faces",
        json={
            "name": "Brian",
            "approved": approved,
            "candidate_ids": [offered[0]["id"]],
        },
    )
    assert resp.status == 400
    assert await db.list_face_enrollments() == []


async def test_faces_enroll_adding_to_a_person_inherits_their_approval(
    client: TestClient,
) -> None:
    """Photos added to someone already enrolled take that person's approval,
    whatever the request asked — so adding photos can never leave a person
    half-approved, which is what the old per-photo flow could do."""
    await _enroll(client, "Nanny", [1.0, 0.0], approved=False)
    result = await _enroll(client, "Nanny", [0.9, 0.1], approved=True)
    assert result["existing"] is True
    assert result["approved"] is False
    faces = (await (await client.get("/api/ai/faces")).json())["faces"]
    assert [f["approved"] for f in faces] == [False, False]


async def test_faces_enroll_a_candidate_only_once(client: TestClient) -> None:
    offered = await _offer(client, _face([1.0, 0.0]))
    body = {"name": "Brian", "candidate_ids": [offered[0]["id"]]}
    first = await (await client.post("/api/ai/faces", json=body)).json()
    again = await (await client.post("/api/ai/faces", json=body)).json()
    assert first["enrolled"] == 1
    assert again["enrolled"] == 0
    assert "scan again" in again["error"]
    assert len((await (await client.get("/api/ai/faces")).json())["faces"]) == 1


async def test_faces_enroll_a_double_submit_stores_each_face_once(
    client: TestClient, db: ClipDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A double-clicked Enroll sends the same request twice at once. The
    first must claim each face before awaiting its insert, or the second
    finds it still held and enrolls the same face again."""
    insert = db.add_face_enrollment

    async def busy_insert(*args: Any, **kwargs: Any) -> int:
        # A database under load: the other request runs while this waits.
        await asyncio.sleep(0.05)
        return await insert(*args, **kwargs)

    monkeypatch.setattr(db, "add_face_enrollment", busy_insert)
    offered = await _offer(client, _face([1.0, 0.0]), _face([0.0, 1.0]))
    body = {"name": "Brian", "candidate_ids": [f["id"] for f in offered]}
    first, second = await asyncio.gather(
        client.post("/api/ai/faces", json=body),
        client.post("/api/ai/faces", json=body),
    )
    results = [await first.json(), await second.json()]
    assert sum(r["enrolled"] for r in results) == 2
    assert len((await (await client.get("/api/ai/faces")).json())["faces"]) == 2


async def test_faces_enroll_counts_the_faces_that_had_expired(
    client: TestClient,
) -> None:
    offered = await _offer(client, _face([1.0, 0.0]))
    resp = await client.post(
        "/api/ai/faces",
        json={"name": "Brian", "candidate_ids": [offered[0]["id"], "long-gone"]},
    )
    body = await resp.json()
    assert (body["enrolled"], body["expired"]) == (1, 1)


@pytest.mark.parametrize(
    "name", ["", "   ", "x" * 61, "Bad\x00Name", "Two\nLines", 42, None]
)
async def test_faces_enroll_rejects_an_unusable_name(
    client: TestClient, name: Any
) -> None:
    offered = await _offer(client, _face([1.0, 0.0]))
    resp = await client.post(
        "/api/ai/faces", json={"name": name, "candidate_ids": [offered[0]["id"]]}
    )
    assert resp.status == 400


async def test_faces_enroll_trims_the_name(client: TestClient) -> None:
    offered = await _offer(client, _face([1.0, 0.0]))
    body = await (
        await client.post(
            "/api/ai/faces",
            json={"name": "  Brian  ", "candidate_ids": [offered[0]["id"]]},
        )
    ).json()
    assert body["name"] == "Brian"


async def test_faces_enroll_requires_candidates(client: TestClient) -> None:
    resp = await client.post("/api/ai/faces", json={"name": "Brian"})
    assert resp.status == 400


async def test_faces_enroll_bad_json(client: TestClient) -> None:
    resp = await client.post(
        "/api/ai/faces", data="not json", headers={"Content-Type": "application/json"}
    )
    assert resp.status == 400


async def test_face_thumbnail_missing(client: TestClient, db: ClipDatabase) -> None:
    legacy = await db.add_face_enrollment("Brian", [1.0, 0.0])
    assert (await client.get(f"/api/ai/faces/thumbs/{legacy}")).status == 404
    assert (await client.get("/api/ai/faces/thumbs/999")).status == 404


@pytest.mark.parametrize("bad_id", ["abc", "0", "-3", "99999999999999999999"])
async def test_face_ids_out_of_range_are_bad_requests(
    client: TestClient, bad_id: str
) -> None:
    """An id past the INTEGER column's range used to reach asyncpg and come
    back as a bare 500."""
    assert (await client.get(f"/api/ai/faces/thumbs/{bad_id}")).status == 400
    resp = await client.delete(f"/api/ai/faces/{bad_id}")
    assert resp.status == 400


# --- people ----------------------------------------------------------------


async def test_people_patch_approves_every_photo(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_face_enrollment("Brian", [0.1], approved=True)
    await db.add_face_enrollment("Brian", [0.2], approved=True)
    await db.add_face_enrollment("Amy", [0.3], approved=True)
    resp = await client.patch(
        "/api/ai/faces/people", json={"name": "Brian", "approved": False}
    )
    assert resp.status == 200
    faces = (await (await client.get("/api/ai/faces")).json())["faces"]
    assert {(f["name"], f["approved"]) for f in faces} == {
        ("Brian", False),
        ("Amy", True),
    }


@pytest.mark.parametrize("approved", ["false", "true", 0, 1, None, [], {}])
async def test_people_patch_refuses_an_approved_that_is_not_a_boolean(
    client: TestClient, db: ClipDatabase, approved: Any
) -> None:
    await db.add_face_enrollment("Brian", [0.1], approved=False)
    resp = await client.patch(
        "/api/ai/faces/people",
        json={"name": "Brian", "approved": approved, "new_name": "Brain"},
    )
    assert resp.status == 400
    faces = await db.list_face_enrollments()
    assert [(f["name"], f["approved"]) for f in faces] == [("Brian", False)]


async def test_people_patch_renames_every_photo(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_face_enrollment("Brain", [0.1])
    await db.add_face_enrollment("Brain", [0.2])
    resp = await client.patch(
        "/api/ai/faces/people", json={"name": "Brain", "new_name": " Brian "}
    )
    assert resp.status == 200
    faces = (await (await client.get("/api/ai/faces")).json())["faces"]
    assert [f["name"] for f in faces] == ["Brian", "Brian"]


async def test_people_names_that_a_path_segment_could_not_carry(
    client: TestClient, db: ClipDatabase
) -> None:
    """Home Assistant's ingress decodes a path before forwarding it, so a
    person called "Mom/Dad" became two path segments and 404'd under the old
    /by-name/{name} routes. A name in the body survives any proxy."""
    await db.add_face_enrollment("Mom/Dad", [0.1])
    resp = await client.patch(
        "/api/ai/faces/people", json={"name": "Mom/Dad", "new_name": "Parents"}
    )
    assert resp.status == 200
    resp = await client.delete("/api/ai/faces/people", json={"name": "Parents"})
    assert resp.status == 200
    assert (await (await client.get("/api/ai/faces")).json())["faces"] == []


async def test_people_patch_validates_before_writing_anything(
    client: TestClient, db: ClipDatabase
) -> None:
    """An invalid new name used to be refused only after the approval had
    already been applied, leaving half the request done behind a 400."""
    await db.add_face_enrollment("Brian", [0.1], approved=True)
    resp = await client.patch(
        "/api/ai/faces/people",
        json={"name": "Brian", "approved": False, "new_name": "  "},
    )
    assert resp.status == 400
    faces = (await (await client.get("/api/ai/faces")).json())["faces"]
    assert faces[0]["approved"] is True


@pytest.mark.parametrize(
    "body",
    [{"name": "Brian"}, {"approved": True}, {"name": "", "approved": True}],
)
async def test_people_patch_requires_a_name_and_a_change(
    client: TestClient, body: dict[str, Any]
) -> None:
    resp = await client.patch("/api/ai/faces/people", json=body)
    assert resp.status == 400


async def test_people_requests_reject_a_nul_in_the_name(client: TestClient) -> None:
    body = {"name": "Bri\x00an", "approved": True}
    assert (await client.patch("/api/ai/faces/people", json=body)).status == 400
    resp = await client.delete("/api/ai/faces/people", json=body)
    assert resp.status == 400


async def test_people_patch_bad_json(client: TestClient) -> None:
    resp = await client.patch(
        "/api/ai/faces/people",
        data="not json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status == 400


async def test_people_delete_removes_every_photo(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_face_enrollment("Brian", [0.1])
    await db.add_face_enrollment("Brian", [0.2])
    await db.add_face_enrollment("Amy", [0.3])
    resp = await client.delete("/api/ai/faces/people", json={"name": "Brian"})
    assert resp.status == 200
    faces = (await (await client.get("/api/ai/faces")).json())["faces"]
    assert [f["name"] for f in faces] == ["Amy"]


# ---------------------------------------------------------------------------
# Vehicle settings (Vehicles tab) — /api/vehicle/settings
# ---------------------------------------------------------------------------


async def test_vehicle_settings_get_falls_back_to_analyzer_when_no_file(
    db: ClipDatabase, tmp_path: Path
) -> None:
    analyzer = _make_analyzer()
    analyzer.car_description = "Silver Kia Forte"
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._VEHICLE_SETTINGS_FILE",
            new=tmp_path / "no-such-file.json",
        ):
            resp = await tc.get("/api/vehicle/settings")
        assert resp.status == 200
        assert (await resp.json())["car_description"] == "Silver Kia Forte"
    finally:
        await tc.close()


async def test_vehicle_settings_get_empty_without_analyzer(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._VEHICLE_SETTINGS_FILE",
            new=tmp_path / "no-such-file.json",
        ):
            resp = await tc.get("/api/vehicle/settings")
        assert resp.status == 200
        assert (await resp.json())["car_description"] == ""
    finally:
        await tc.close()


async def test_vehicle_settings_put_then_get_round_trips(
    db: ClipDatabase, tmp_path: Path
) -> None:
    analyzer = _make_analyzer()
    analyzer.car_description = ""
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    settings_file = tmp_path / "vehicle_settings.json"
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._VEHICLE_SETTINGS_FILE",
            new=settings_file,
        ):
            resp = await tc.put(
                "/api/vehicle/settings", json={"car_description": "Silver Kia Forte"}
            )
            assert resp.status == 200
            assert (await resp.json())["saved"] is True

            resp = await tc.get("/api/vehicle/settings")
            assert (await resp.json())["car_description"] == "Silver Kia Forte"
        analyzer.update_car_description.assert_called_once_with("Silver Kia Forte")
    finally:
        await tc.close()


async def test_vehicle_settings_get_falls_back_on_corrupt_file(
    db: ClipDatabase, tmp_path: Path
) -> None:
    analyzer = _make_analyzer()
    analyzer.car_description = "Silver Kia Forte"
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    corrupt_file = tmp_path / "vehicle_settings.json"
    corrupt_file.write_text("not valid json")
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._VEHICLE_SETTINGS_FILE",
            new=corrupt_file,
        ):
            resp = await tc.get("/api/vehicle/settings")
        assert resp.status == 200
        assert (await resp.json())["car_description"] == "Silver Kia Forte"
    finally:
        await tc.close()


async def test_vehicle_settings_put_applies_live_but_returns_500_on_write_failure(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A filesystem error saving to disk must be reported to the client as
    an error — but the live analyzer still gets updated for this run
    regardless, matching the camera_configs.json precedent
    (_handle_ai_camera_configs_put): failing to persist for next restart
    shouldn't also cost the user the immediate, in-process effect of the
    change they just made this session."""
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    # A directory used as the settings "file" makes write_text() raise OSError.
    unwritable = tmp_path / "not-a-file"
    unwritable.mkdir()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._VEHICLE_SETTINGS_FILE",
            new=unwritable,
        ):
            resp = await tc.put(
                "/api/vehicle/settings", json={"car_description": "Silver Kia"}
            )
        assert resp.status == 500
        analyzer.update_car_description.assert_called_once_with("Silver Kia")
    finally:
        await tc.close()


async def test_vehicle_settings_put_persists_without_an_analyzer(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """The Vehicles tab is reachable with no AI provider configured, so the
    description still has to reach disk — there is simply no live analyzer
    to hand it to as well."""
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    settings_file = tmp_path / "vehicle_settings.json"
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._VEHICLE_SETTINGS_FILE",
            new=settings_file,
        ):
            resp = await tc.put(
                "/api/vehicle/settings", json={"car_description": "Silver Kia Forte"}
            )
            assert resp.status == 200
            assert (await resp.json())["saved"] is True
        assert json.loads(settings_file.read_text()) == {
            "car_description": "Silver Kia Forte"
        }
    finally:
        await tc.close()


async def test_vehicle_settings_put_bad_json(db: ClipDatabase, tmp_path: Path) -> None:
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.put(
            "/api/vehicle/settings",
            data="not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 400
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# Vehicle zone (Vehicles tab picker) — PUT/DELETE /api/vehicle/zone/{camera},
# GET /api/vehicle/zone-snapshot/{camera}
# ---------------------------------------------------------------------------


def _make_clip_with_thumb(
    db_dir: Path,
    clip_id: str,
    jpeg: bytes = b"\xff\xd8\xff" + b"\x00" * 16,
    camera: str = "Front Door",
) -> dict:
    fp = db_dir / f"{clip_id}.mp4"
    fp.write_bytes(b"vid")
    (db_dir / f"{clip_id}.jpg").write_bytes(jpeg)
    return _make_clip(clip_id, camera, path=str(fp))


def test_vehicle_zone_snapshot_path_slugifies_the_camera_name() -> None:
    snapshots_dir = Path("/data/vehicle_zone_snapshots")
    with patch(
        "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
        new=snapshots_dir,
    ):
        camera_path = MediaServer._vehicle_zone_snapshot_path("Front Door Cam!")
        empty_path = MediaServer._vehicle_zone_snapshot_path("")
        traversal_path = MediaServer._vehicle_zone_snapshot_path("../../outside")
        assert camera_path.parent == snapshots_dir
        assert camera_path.name.startswith("front-door-cam-")
        assert camera_path.suffix == ".jpg"
        assert empty_path.name.startswith("camera-")
        assert empty_path.suffix == ".jpg"
        assert traversal_path.parent == snapshots_dir


def test_confined_vehicle_zone_snapshot_path_rejects_traversal(
    tmp_path: Path,
) -> None:
    snapshots_dir = tmp_path / "snapshots"
    snapshots_dir.mkdir()
    with (
        patch(
            "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
            new=snapshots_dir,
        ),
        pytest.raises(ValueError, match="escapes its directory"),
    ):
        MediaServer._confined_vehicle_zone_snapshot_path("../outside.jpg")


def test_vehicle_zone_snapshot_path_rejects_symlinks_outside_directory(
    tmp_path: Path,
) -> None:
    snapshots_dir = tmp_path / "snapshots"
    snapshots_dir.mkdir()
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"not a snapshot")
    with patch(
        "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
        new=snapshots_dir,
    ):
        snapshot_path = MediaServer._vehicle_zone_snapshot_path("Driveway")
        snapshot_path.symlink_to(outside)
        with pytest.raises(ValueError, match="escapes its directory"):
            MediaServer._vehicle_zone_snapshot_path("Driveway")


async def test_vehicle_zone_put_saves_zone_snapshot_and_updates_analyzer(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await db.add_clip(_make_clip_with_thumb(tmp_path, "z1"))
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    cfg_file = tmp_path / "camera_configs.json"
    snapshots_dir = tmp_path / "snapshots"
    try:
        with (
            patch(
                "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
                new=cfg_file,
            ),
            patch(
                "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
                new=snapshots_dir,
            ),
        ):
            resp = await tc.put(
                "/api/vehicle/zone/Front Door",
                json={
                    "zone": {
                        "shape": "rect",
                        "x_min": 0.1,
                        "y_min": 0.1,
                        "x_max": 0.5,
                        "y_max": 0.5,
                    },
                    "clip_id": "z1",
                },
            )
            assert resp.status == 200
            body = await resp.json()
            assert body["saved"] is True
            assert body["car_zone"] == {
                "shape": "rect",
                "x_min": 0.1,
                "y_min": 0.1,
                "x_max": 0.5,
                "y_max": 0.5,
            }

            saved = json.loads(cfg_file.read_text())
            entry = next(c for c in saved if c["camera"] == "Front Door")
            assert entry["car_zone"]["shape"] == "rect"
            assert entry["is_car_camera"] is True

            snapshot = MediaServer._vehicle_zone_snapshot_path("Front Door")
            assert snapshot.exists()
            assert snapshot.read_bytes() == (tmp_path / "z1.jpg").read_bytes()

            analyzer.update_car_zones.assert_called_once()
    finally:
        await tc.close()


async def test_vehicle_zone_put_and_delete_find_the_entry_whatever_its_capitalisation(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """The picker sends the camera spelling it was shown; an entry saved
    under another spelling is still that camera's. Not found, a second entry
    was created with automatic analysis back on -- undoing a switch that had
    been turned off, just by saving a zone."""
    await db.add_clip(_make_clip_with_thumb(tmp_path, "zc"))
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(
        json.dumps(
            [_camera_entry("front door", description="Entry", auto_analyze=False)]
        )
    )
    zone = {"shape": "rect", "x_min": 0.1, "y_min": 0.1, "x_max": 0.5, "y_max": 0.5}
    try:
        with (
            patch(
                "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
                new=cfg_file,
            ),
            patch(
                "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
                new=tmp_path / "snapshots",
            ),
        ):
            put = await tc.put(
                "/api/vehicle/zone/Front Door", json={"zone": zone, "clip_id": "zc"}
            )
            assert put.status == 200
            after_put = json.loads(cfg_file.read_text())

            deleted = await tc.delete("/api/vehicle/zone/FRONT DOOR")
            assert deleted.status == 200
            after_delete = json.loads(cfg_file.read_text())
    finally:
        await tc.close()

    assert len(after_put) == 1
    assert after_put[0]["car_zone"]["shape"] == "rect"
    assert after_put[0]["description"] == "Entry"
    assert after_put[0]["auto_analyze"] is False
    assert len(after_delete) == 1
    assert after_delete[0]["car_zone"] is None
    assert after_delete[0]["auto_analyze"] is False


async def test_vehicle_zone_put_saves_polygon_zone(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await db.add_clip(_make_clip_with_thumb(tmp_path, "z2", camera="Driveway"))
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    cfg_file = tmp_path / "camera_configs.json"
    snapshots_dir = tmp_path / "snapshots"
    try:
        with (
            patch(
                "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
                new=cfg_file,
            ),
            patch(
                "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
                new=snapshots_dir,
            ),
        ):
            resp = await tc.put(
                "/api/vehicle/zone/Driveway",
                json={
                    "zone": {
                        "shape": "polygon",
                        "points": [[0.1, 0.1], [0.5, 0.1], [0.3, 0.5]],
                    },
                    "clip_id": "z2",
                },
            )
            assert resp.status == 200
            body = await resp.json()
            assert body["car_zone"]["shape"] == "polygon"
            assert body["car_zone"]["points"] == [[0.1, 0.1], [0.5, 0.1], [0.3, 0.5]]
    finally:
        await tc.close()


async def test_vehicle_zone_put_preserves_other_camera_config_fields(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Saving a zone must not clobber description/custom_prompt someone set
    from the AI tab's Camera Configurations section for the same camera."""
    await db.add_clip(_make_clip_with_thumb(tmp_path, "z3", camera="Driveway"))
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(
        json.dumps(
            [
                {
                    "camera": "Driveway",
                    "description": "Front driveway camera",
                    "custom_prompt": "Watch for the mail truck",
                    "is_car_camera": False,
                    "car_zone": None,
                }
            ]
        )
    )
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    snapshots_dir = tmp_path / "snapshots"
    try:
        with (
            patch(
                "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
                new=cfg_file,
            ),
            patch(
                "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
                new=snapshots_dir,
            ),
        ):
            resp = await tc.put(
                "/api/vehicle/zone/Driveway",
                json={
                    "zone": {
                        "shape": "rect",
                        "x_min": 0.1,
                        "y_min": 0.1,
                        "x_max": 0.5,
                        "y_max": 0.5,
                    },
                    "clip_id": "z3",
                },
            )
            assert resp.status == 200
    finally:
        await tc.close()

    saved = json.loads(cfg_file.read_text())
    entry = next(c for c in saved if c["camera"] == "Driveway")
    assert entry["description"] == "Front driveway camera"
    assert entry["custom_prompt"] == "Watch for the mail truck"
    # The picker is only reachable once is_car_camera is (or becomes) true —
    # saving a zone must force this even if the toggle's own separate save
    # (the Vehicles page's batch button) hasn't happened yet, or the just-
    # saved zone would silently have no effect (see _car_protection_applies).
    assert entry["is_car_camera"] is True


async def test_vehicle_zone_put_refuses_a_clip_from_another_camera(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A zone drawn on another camera's frame would be saved against a
    picture of somewhere else; the Assets tab refuses it and so does this."""
    await db.add_clip(_make_clip_with_thumb(tmp_path, "zx"))  # camera "Front Door"
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    cfg_file = tmp_path / "camera_configs.json"
    zone = {"shape": "rect", "x_min": 0.1, "y_min": 0.1, "x_max": 0.5, "y_max": 0.5}
    try:
        with (
            patch(
                "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
                new=cfg_file,
            ),
            patch(
                "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
                new=tmp_path / "snapshots",
            ),
        ):
            resp = await tc.put(
                "/api/vehicle/zone/Driveway", json={"zone": zone, "clip_id": "zx"}
            )
            assert resp.status == 400
            assert not cfg_file.exists()
            assert not (tmp_path / "snapshots").exists()
    finally:
        await tc.close()


async def test_vehicle_zone_put_invalid_zone_returns_400(client: TestClient) -> None:
    resp = await client.put(
        "/api/vehicle/zone/Driveway",
        json={"zone": {"x_min": 0.9, "x_max": 0.1}, "clip_id": "z1"},
    )
    assert resp.status == 400


async def test_vehicle_zone_put_missing_clip_id_returns_400(client: TestClient) -> None:
    resp = await client.put(
        "/api/vehicle/zone/Driveway",
        json={
            "zone": {
                "shape": "rect",
                "x_min": 0.1,
                "y_min": 0.1,
                "x_max": 0.5,
                "y_max": 0.5,
            }
        },
    )
    assert resp.status == 400


async def test_vehicle_zone_put_bad_json_returns_400(client: TestClient) -> None:
    resp = await client.put(
        "/api/vehicle/zone/Driveway",
        data="not json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status == 400


async def test_vehicle_zone_put_unknown_clip_returns_404(client: TestClient) -> None:
    resp = await client.put(
        "/api/vehicle/zone/Driveway",
        json={
            "zone": {
                "shape": "rect",
                "x_min": 0.1,
                "y_min": 0.1,
                "x_max": 0.5,
                "y_max": 0.5,
            },
            "clip_id": "does-not-exist",
        },
    )
    assert resp.status == 404


async def test_vehicle_zone_put_clip_with_no_thumbnail_returns_404(
    db: ClipDatabase, tmp_path: Path
) -> None:
    fp = tmp_path / "z4.mp4"
    fp.write_bytes(b"vid")
    await db.add_clip(_make_clip("z4", "Driveway", path=str(fp)))  # no .jpg written
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.put(
            "/api/vehicle/zone/Driveway",
            json={
                "zone": {
                    "shape": "rect",
                    "x_min": 0.1,
                    "y_min": 0.1,
                    "x_max": 0.5,
                    "y_max": 0.5,
                },
                "clip_id": "z4",
            },
        )
        assert resp.status == 404
    finally:
        await tc.close()


async def test_vehicle_zone_put_survives_snapshot_write_failure(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await db.add_clip(_make_clip_with_thumb(tmp_path, "z5", camera="Driveway"))
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    cfg_file = tmp_path / "camera_configs.json"
    # A file (not a directory) where the snapshots dir should be makes
    # mkdir(parents=True, exist_ok=True) raise OSError (NotADirectoryError).
    unwritable = tmp_path / "snapshots-blocked"
    unwritable.write_text("blocking file")
    try:
        with (
            patch(
                "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
                new=cfg_file,
            ),
            patch(
                "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
                new=unwritable / "nested",
            ),
        ):
            resp = await tc.put(
                "/api/vehicle/zone/Driveway",
                json={
                    "zone": {
                        "shape": "rect",
                        "x_min": 0.1,
                        "y_min": 0.1,
                        "x_max": 0.5,
                        "y_max": 0.5,
                    },
                    "clip_id": "z5",
                },
            )
        assert resp.status == 200
        assert (await resp.json())["saved"] is True
    finally:
        await tc.close()


async def test_vehicle_zone_put_applies_live_but_returns_500_on_camera_configs_write_failure(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A filesystem error saving camera_configs.json must be reported to
    the client as an error — but the snapshot and live analyzer are still
    updated for this run regardless, matching the vehicle_settings.json
    precedent."""
    await db.add_clip(_make_clip_with_thumb(tmp_path, "z6", camera="Driveway"))
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    # A directory used as the config "file" makes write_text() raise OSError.
    unwritable = tmp_path / "not-a-file"
    unwritable.mkdir()
    snapshots_dir = tmp_path / "snapshots"
    try:
        with (
            patch(
                "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
                new=unwritable,
            ),
            patch(
                "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
                new=snapshots_dir,
            ),
        ):
            resp = await tc.put(
                "/api/vehicle/zone/Driveway",
                json={
                    "zone": {
                        "shape": "rect",
                        "x_min": 0.1,
                        "y_min": 0.1,
                        "x_max": 0.5,
                        "y_max": 0.5,
                    },
                    "clip_id": "z6",
                },
            )
            assert resp.status == 500
            assert MediaServer._vehicle_zone_snapshot_path("Driveway").exists()
        analyzer.update_car_zones.assert_called_once()
    finally:
        await tc.close()


async def test_vehicle_zone_put_with_corrupt_existing_camera_configs_starts_fresh(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A corrupt camera_configs.json on disk must not block saving a new
    zone — treated as empty, same as the AI tab's GET handler does."""
    await db.add_clip(_make_clip_with_thumb(tmp_path, "z7", camera="Driveway"))
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text("not valid json")
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    snapshots_dir = tmp_path / "snapshots"
    try:
        with (
            patch(
                "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
                new=cfg_file,
            ),
            patch(
                "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
                new=snapshots_dir,
            ),
        ):
            resp = await tc.put(
                "/api/vehicle/zone/Driveway",
                json={
                    "zone": {
                        "shape": "rect",
                        "x_min": 0.1,
                        "y_min": 0.1,
                        "x_max": 0.5,
                        "y_max": 0.5,
                    },
                    "clip_id": "z7",
                },
            )
        assert resp.status == 200
    finally:
        await tc.close()

    saved = json.loads(cfg_file.read_text())
    assert [c["camera"] for c in saved] == ["Driveway"]


async def test_vehicle_zone_delete_returns_500_on_camera_configs_write_failure(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A filesystem error saving camera_configs.json must be reported to
    the client as an error, not silently discarded. Needs a *readable*
    existing file (so _read_camera_configs finds the "Driveway" entry and
    reaches the write attempt at all) with only the write itself failing —
    unlike the PUT precedent, a directory standing in for the file would
    break the read step too, since delete reads-then-writes rather than
    just writing."""
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(
        json.dumps(
            [
                {
                    "camera": "Driveway",
                    "description": "",
                    "custom_prompt": "",
                    "is_car_camera": True,
                    "car_zone": {
                        "shape": "rect",
                        "x_min": 0.1,
                        "y_min": 0.1,
                        "x_max": 0.5,
                        "y_max": 0.5,
                    },
                }
            ]
        )
    )
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
                new=cfg_file,
            ),
            patch("os.fsync", side_effect=OSError("disk full")),
        ):
            resp = await tc.delete("/api/vehicle/zone/Driveway")
        assert resp.status == 500
        assert json.loads(cfg_file.read_text())[0]["car_zone"] is not None
    finally:
        await tc.close()


async def test_vehicle_zone_delete_clears_zone_and_snapshot(
    db: ClipDatabase, tmp_path: Path
) -> None:
    cfg_file = tmp_path / "camera_configs.json"
    cfg_file.write_text(
        json.dumps(
            [
                {
                    "camera": "Driveway",
                    "description": "",
                    "custom_prompt": "",
                    "is_car_camera": True,
                    "car_zone": {
                        "shape": "rect",
                        "x_min": 0.1,
                        "y_min": 0.1,
                        "x_max": 0.5,
                        "y_max": 0.5,
                    },
                }
            ]
        )
    )
    snapshots_dir = tmp_path / "snapshots"
    snapshots_dir.mkdir()
    analyzer = _make_analyzer()
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.media_server.MediaServer._CAMERA_CONFIGS_FILE",
                new=cfg_file,
            ),
            patch(
                "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
                new=snapshots_dir,
            ),
        ):
            snapshot_path = MediaServer._vehicle_zone_snapshot_path("Driveway")
            snapshot_path.write_bytes(b"\xff\xd8\xff")

            resp = await tc.delete("/api/vehicle/zone/Driveway")
            assert resp.status == 200
            assert (await resp.json())["saved"] is True

            saved = json.loads(cfg_file.read_text())
            entry = next(c for c in saved if c["camera"] == "Driveway")
            assert entry["car_zone"] is None
            assert not snapshot_path.exists()
            analyzer.update_car_zones.assert_called_once_with({})
    finally:
        await tc.close()


async def test_vehicle_zone_delete_missing_camera_and_snapshot_is_a_no_op(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Clearing a camera that was never saved (no config entry, no
    snapshot) must not error."""
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
            new=tmp_path / "snapshots",
        ):
            resp = await tc.delete("/api/vehicle/zone/Nowhere")
        assert resp.status == 200
        assert (await resp.json())["saved"] is True
    finally:
        await tc.close()


async def test_vehicle_zone_snapshot_get_returns_jpeg(
    client: TestClient, tmp_path: Path
) -> None:
    snapshots_dir = tmp_path / "snapshots"
    snapshots_dir.mkdir()
    with patch(
        "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
        new=snapshots_dir,
    ):
        snapshot_path = MediaServer._vehicle_zone_snapshot_path("Driveway")
        snapshot_path.write_bytes(b"\xff\xd8\xff" + b"\x00" * 16)
        resp = await client.get("/api/vehicle/zone-snapshot/Driveway")
    assert resp.status == 200
    assert resp.content_type == "image/jpeg"


async def test_vehicle_zone_snapshot_get_not_found(
    client: TestClient, tmp_path: Path
) -> None:
    with patch(
        "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
        new=tmp_path / "no-such-dir",
    ):
        resp = await client.get("/api/vehicle/zone-snapshot/Driveway")
    assert resp.status == 404


async def test_vehicle_zone_snapshot_get_falls_back_to_legacy_path(
    client: TestClient, tmp_path: Path
) -> None:
    """A car_zone saved before the hashed-suffix snapshot scheme (added
    alongside camera rename support, to avoid two differently-cased/renamed
    cameras slugifying to the same filename) only has a file at the old,
    unsuffixed path. The GET endpoint must still find and serve it rather
    than 404 just because the new-scheme path is empty.
    """
    snapshots_dir = tmp_path / "snapshots"
    snapshots_dir.mkdir()
    with patch(
        "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
        new=snapshots_dir,
    ):
        legacy_path = MediaServer._legacy_vehicle_zone_snapshot_path("Driveway")
        legacy_path.write_bytes(b"\xff\xd8\xff" + b"\x00" * 16)
        resp = await client.get("/api/vehicle/zone-snapshot/Driveway")
    assert resp.status == 200
    assert resp.content_type == "image/jpeg"


async def test_vehicle_zone_snapshot_get_falls_back_to_newest_clip_thumbnail(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """A car_zone saved before the persisted-snapshot redesign has no
    snapshot file on disk. Rather than 404 (which silently breaks the
    preview overlay client-side — see _handle_vehicle_zone_snapshot_get),
    this should fall back to the camera's newest clip thumbnail and persist
    it so the camera gets a stable snapshot going forward.
    """
    await db.add_clip(_make_clip_with_thumb(tmp_path, "z1"))
    snapshots_dir = tmp_path / "snapshots"
    with patch(
        "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
        new=snapshots_dir,
    ):
        resp = await client.get("/api/vehicle/zone-snapshot/Front Door")
        assert resp.status == 200
        assert resp.content_type == "image/jpeg"

        snapshot = MediaServer._vehicle_zone_snapshot_path("Front Door")
        assert snapshot.exists()
        assert snapshot.read_bytes() == (tmp_path / "z1.jpg").read_bytes()


async def test_vehicle_zone_snapshot_get_rejects_thumbnail_outside_clip_storage(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    outside_dir = tmp_path.parent / f"{tmp_path.name}-outside"
    outside_dir.mkdir()
    await db.add_clip(_make_clip_with_thumb(outside_dir, "outside"))
    snapshots_dir = tmp_path / "snapshots"
    with patch(
        "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
        new=snapshots_dir,
    ):
        resp = await client.get("/api/vehicle/zone-snapshot/Front Door")
        assert resp.status == 404
        assert not MediaServer._vehicle_zone_snapshot_path("Front Door").exists()


async def test_vehicle_zone_snapshot_get_fallback_serves_even_if_persist_fails(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """If the fallback thumbnail can't be persisted as the real snapshot
    (read-only filesystem, disk full, ...), the response should still serve
    the thumbnail directly rather than failing the request — persisting it
    is a nice-to-have for next time, not a precondition for this one.
    """
    await db.add_clip(_make_clip_with_thumb(tmp_path, "z1"))
    snapshots_dir = tmp_path / "snapshots"
    with (
        patch(
            "blink_downloader.media_server.MediaServer._VEHICLE_ZONE_SNAPSHOTS_DIR",
            new=snapshots_dir,
        ),
        patch(
            "blink_downloader.media_server.vehicles.write_atomic",
            side_effect=OSError("read-only filesystem"),
        ),
    ):
        resp = await client.get("/api/vehicle/zone-snapshot/Front Door")
    assert resp.status == 200
    assert resp.content_type == "image/jpeg"
    assert not MediaServer._vehicle_zone_snapshot_path("Front Door").exists()


# ---------------------------------------------------------------------------
# Escalation model picker — /api/ai/models/escalation
# ---------------------------------------------------------------------------


async def test_ai_models_escalation_no_analyzer(client: TestClient) -> None:
    resp = await client.get("/api/ai/models/escalation")
    assert resp.status == 400
    assert (await resp.json())["enabled"] is False


async def test_ai_models_escalation_no_escalation_configured(
    db: ClipDatabase, tmp_path: Path
) -> None:
    analyzer = _make_analyzer(escalation_analyzer=None)
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/models/escalation")
        assert resp.status == 400
        data = await resp.json()
        assert data["enabled"] is False
        assert "error" in data
    finally:
        await tc.close()


async def test_ai_models_escalation_returns_models(
    db: ClipDatabase, tmp_path: Path
) -> None:
    escalation = _make_analyzer(models=["claude-haiku-4-5", "claude-opus-4-8"])
    analyzer = _make_analyzer(escalation_analyzer=escalation)
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/models/escalation")
        assert resp.status == 200
        data = await resp.json()
        assert data["enabled"] is True
        assert data["models"] == ["claude-haiku-4-5", "claude-opus-4-8"]
        escalation.fetch_models.assert_awaited_once()
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# Notification test endpoints — /api/notifications/test-discord, test-mobile
# ---------------------------------------------------------------------------


async def test_test_discord_without_dispatcher(client: TestClient) -> None:
    # Always 200 — see test_test_email_no_dispatcher for why.
    resp = await client.post("/api/notifications/test-discord")
    assert resp.status == 200
    assert (await resp.json())["success"] is False


async def test_test_mobile_without_dispatcher(client: TestClient) -> None:
    resp = await client.post("/api/notifications/test-mobile")
    assert resp.status == 200
    assert (await resp.json())["success"] is False


async def test_test_discord_success(db: ClipDatabase, tmp_path: Path) -> None:
    dispatcher = MagicMock()
    dispatcher.send_test_discord = AsyncMock(return_value=(True, "Test message sent."))
    server = MediaServer(db=db, port=0, notification_dispatcher=dispatcher)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/notifications/test-discord")
        assert resp.status == 200
        data = await resp.json()
        assert data["success"] is True
        assert data["message"] == "Test message sent."
    finally:
        await tc.close()


async def test_test_discord_failure_status(db: ClipDatabase, tmp_path: Path) -> None:
    dispatcher = MagicMock()
    dispatcher.send_test_discord = AsyncMock(return_value=(False, "Webhook not set."))
    server = MediaServer(db=db, port=0, notification_dispatcher=dispatcher)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/notifications/test-discord")
        # 200 even on failure — the reason lives in the body, not the status
        # (see test_test_email_no_dispatcher).
        assert resp.status == 200
        data = await resp.json()
        assert data["success"] is False
        assert data["message"] == "Webhook not set."
    finally:
        await tc.close()


async def test_test_mobile_success(db: ClipDatabase, tmp_path: Path) -> None:
    dispatcher = MagicMock()
    dispatcher.send_test_mobile = AsyncMock(return_value=(True, "Test sent."))
    server = MediaServer(db=db, port=0, notification_dispatcher=dispatcher)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/notifications/test-mobile")
        assert resp.status == 200
        data = await resp.json()
        assert data["success"] is True
    finally:
        await tc.close()


async def test_test_mobile_failure_status(db: ClipDatabase, tmp_path: Path) -> None:
    dispatcher = MagicMock()
    dispatcher.send_test_mobile = AsyncMock(
        return_value=(False, "Mobile app target is not configured.")
    )
    server = MediaServer(db=db, port=0, notification_dispatcher=dispatcher)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/notifications/test-mobile")
        # 200 even on failure — see test_test_email_no_dispatcher for why a
        # non-2xx status here breaks the frontend's error reporting.
        assert resp.status == 200
        data = await resp.json()
        assert data["success"] is False
        assert data["message"] == "Mobile app target is not configured."
    finally:
        await tc.close()


async def test_test_ha_notification_without_dispatcher(client: TestClient) -> None:
    resp = await client.post("/api/notifications/test-ha")
    assert resp.status == 200
    assert (await resp.json())["success"] is False


async def test_test_ha_notification_success(db: ClipDatabase, tmp_path: Path) -> None:
    dispatcher = MagicMock()
    dispatcher.send_test_ha_notification = AsyncMock(
        return_value=(True, "Test notification sent to Home Assistant.")
    )
    server = MediaServer(db=db, port=0, notification_dispatcher=dispatcher)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/notifications/test-ha")
        assert resp.status == 200
        data = await resp.json()
        assert data["success"] is True
        assert data["message"] == "Test notification sent to Home Assistant."
    finally:
        await tc.close()


async def test_test_ha_notification_failure_status(
    db: ClipDatabase, tmp_path: Path
) -> None:
    dispatcher = MagicMock()
    dispatcher.send_test_ha_notification = AsyncMock(
        return_value=(False, "No Supervisor token available.")
    )
    server = MediaServer(db=db, port=0, notification_dispatcher=dispatcher)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/notifications/test-ha")
        assert resp.status == 200
        data = await resp.json()
        assert data["success"] is False
        assert data["message"] == "No Supervisor token available."
    finally:
        await tc.close()


async def test_ai_feedback_stats_empty(client: TestClient) -> None:
    resp = await client.get("/api/ai/feedback/stats")
    assert resp.status == 200
    data = await resp.json()
    assert data["total"] == 0


async def test_ai_feedback_stats_filters_by_camera(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("c1", camera="Front Door"))
    await db.add_feedback(
        "c1",
        "Front Door",
        None,
        original_suspicious=True,
        original_confidence=0.8,
        correct=True,
    )
    resp = await client.get("/api/ai/feedback/stats?camera=Front Door")
    data = await resp.json()
    assert data["total"] == 1

    resp2 = await client.get("/api/ai/feedback/stats?camera=Nowhere")
    data2 = await resp2.json()
    assert data2["total"] == 0


async def test_faces_bypass_stats_empty(client: TestClient) -> None:
    resp = await client.get("/api/ai/faces/bypass-stats")
    assert resp.status == 200
    data = await resp.json()
    assert data == {"total_bypassed": 0, "by_name": [], "recent": []}


async def test_faces_bypass_stats_reflects_recorded_bypasses(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("c1", camera="Front Door"))
    await db.add_analysis_result(
        {
            "clip_id": "c1",
            "camera": "Front Door",
            "model": "gpt-4o-mini",
            "response_text": "{}",
            "is_suspicious": False,
            "confidence": 0.9,
            "summary": "Brian arrived home.",
            "frame_count": 5,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "face_bypass_applied": True,
            "face_bypass_names": "Brian",
        }
    )
    resp = await client.get("/api/ai/faces/bypass-stats")
    data = await resp.json()
    assert data["total_bypassed"] == 1
    assert data["by_name"] == [{"name": "Brian", "count": 1}]
    assert data["recent"][0]["clip_id"] == "c1"


async def test_faces_recognition_stats_empty(client: TestClient) -> None:
    resp = await client.get("/api/ai/faces/recognition-stats")
    assert resp.status == 200
    data = await resp.json()
    assert data["days"] == 30
    assert data["recognition_enabled"] is False
    assert data["ignore_unclear_faces"] is False
    assert data["clips_checked"] == 0
    assert data["clips_with_faces"] == 0
    assert data["held_back"] == {
        "unfamiliar": 0,
        "too_small": 0,
        "unclear_ignorable": 0,
        "unclear": 0,
        "not_approved": 0,
        "extra_people": 0,
        "unexamined": 0,
    }


async def test_faces_recognition_stats_sum_what_analyses_recorded(
    client: TestClient, db: ClipDatabase
) -> None:
    rows = [
        ("c1", "recognized", 4, 4, 0),
        ("c2", "set_aside", 5, 4, 1),
        ("c3", "unclear_ignorable", 3, 2, 1),
        ("c4", "no_faces", 0, 0, 0),
        ("c5", "too_small", 2, 0, 2),
    ]
    for clip_id, outcome, seen, matched, unclear in rows:
        await db.add_clip(_make_clip(clip_id))
        await db.add_analysis_result(
            {
                "clip_id": clip_id,
                "camera": "Front Door",
                "model": "llava",
                "response_text": "{}",
                "is_suspicious": False,
                "confidence": 0.1,
                "summary": "Someone home.",
                "frame_count": 3,
                "analysis_duration": 1.0,
                "analyzed_at": datetime.now(UTC).isoformat(),
                "faces_seen": seen,
                "faces_matched": matched,
                "faces_unclear": unclear,
                "face_outcome": outcome,
            }
        )
    data = await (await client.get("/api/ai/faces/recognition-stats")).json()
    assert data["clips_checked"] == 5
    assert data["clips_with_faces"] == 4
    assert data["clips_recognized"] == 2
    assert data["clips_set_aside"] == 1
    assert data["held_back"]["unclear_ignorable"] == 1
    assert data["held_back"]["too_small"] == 1
    assert (data["faces_seen"], data["faces_matched"], data["faces_unclear"]) == (
        14,
        10,
        4,
    )


async def test_faces_recognition_stats_report_how_recognition_is_set(
    db: ClipDatabase,
) -> None:
    """The panel words its advice about unclear faces for the setting as it
    is right now, so the server has to say what it is."""
    server = MediaServer(
        db=db,
        port=0,
        face_recognition_enabled=True,
        face_ignore_unclear=True,
        analyzer=_make_analyzer(),
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/ai/faces/recognition-stats")).json()
    finally:
        await tc.close()
    assert data["recognition_enabled"] is True
    assert data["ignore_unclear_faces"] is True


async def test_face_recognition_feedback_list_empty(client: TestClient) -> None:
    resp = await client.get("/api/ai/faces/feedback")
    assert resp.status == 200
    assert await resp.json() == []


async def test_face_recognition_feedback_submit_false_positive(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("c1", camera="Front Door"))
    resp = await client.post(
        "/api/ai/faces/feedback/c1",
        json={
            "report_type": "false_positive",
            "note": "Not me.",
            "person_name": "Brian",
        },
    )
    assert resp.status == 200
    assert await resp.json() == {"saved": True}

    listing = await client.get("/api/ai/faces/feedback")
    data = await listing.json()
    assert len(data) == 1
    assert data[0]["clip_id"] == "c1"
    assert data[0]["camera"] == "Front Door"
    assert data[0]["report_type"] == "false_positive"
    assert data[0]["note"] == "Not me."
    assert data[0]["person_name"] == "Brian"


async def test_face_recognition_feedback_submit_false_negative_no_analysis_needed(
    client: TestClient, db: ClipDatabase
) -> None:
    """Unlike /api/ai/feedback/{clip_id}, this endpoint doesn't require an
    existing analysis result — a missed match can be reported on any clip."""
    await db.add_clip(_make_clip("c1"))
    resp = await client.post(
        "/api/ai/faces/feedback/c1", json={"report_type": "false_negative"}
    )
    assert resp.status == 200


async def test_face_recognition_feedback_submit_person_name_defaults_empty(
    client: TestClient, db: ClipDatabase
) -> None:
    """person_name is optional on the wire — omitting it (older frontend
    build, or a report with no enrolled people to disambiguate) must not
    error, and should be stored as ''."""
    await db.add_clip(_make_clip("c1"))
    resp = await client.post(
        "/api/ai/faces/feedback/c1", json={"report_type": "false_negative"}
    )
    assert resp.status == 200

    listing = await client.get("/api/ai/faces/feedback")
    data = await listing.json()
    assert data[0]["person_name"] == ""


async def test_face_recognition_feedback_submit_missing_clip(
    client: TestClient,
) -> None:
    resp = await client.post(
        "/api/ai/faces/feedback/ghost", json={"report_type": "false_positive"}
    )
    assert resp.status == 404


async def test_face_recognition_feedback_submit_bad_json(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("c1"))
    resp = await client.post(
        "/api/ai/faces/feedback/c1",
        data="not json",
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status == 400


@pytest.mark.parametrize("field", ["note", "person_name"])
async def test_face_recognition_feedback_submit_rejects_a_nul(
    client: TestClient, db: ClipDatabase, field: str
) -> None:
    """A NUL cannot be stored in a text column; it used to reach asyncpg
    and come back as a bare 500 rather than a bad request."""
    await db.add_clip(_make_clip("c1"))
    resp = await client.post(
        "/api/ai/faces/feedback/c1",
        json={"report_type": "false_negative", field: "Bri\x00an"},
    )
    assert resp.status == 400
    assert await db.get_face_recognition_feedback() == []


async def test_face_recognition_feedback_submit_invalid_report_type(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("c1"))
    resp = await client.post("/api/ai/faces/feedback/c1", json={"report_type": "maybe"})
    assert resp.status == 400


async def test_ai_feedback_submit_db_failure_returns_500(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("c1"))
    await db.add_analysis_result(
        {
            "clip_id": "c1",
            "camera": "Front Door",
            "model": "llava",
            "response_text": "",
            "is_suspicious": True,
            "confidence": 0.8,
            "summary": "Person at door",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    with patch.object(db, "add_feedback", side_effect=RuntimeError("db locked")):
        resp = await client.post("/api/ai/feedback/c1", json={"correct": False})
    assert resp.status == 500
    data = await resp.json()
    assert "db locked" in data["error"]


# ===========================================================================
# v4.0.0 — AI Usage cost header available for any priced provider
# ===========================================================================


async def test_ai_usage_moondream_cloud_gets_cost_fields(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Regression test: the cost_per_1m_* header used to be shown only for
    anthropic/openai even though MoondreamCloudAnalyzer also has
    model_pricing() — dropping that allowlist lets any priced provider's
    AI Usage tab show its own cost rate."""
    analyzer = _make_analyzer(provider="moondream_cloud", pricing=(3.0, 15.0))
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/usage")
        data = await resp.json()
        assert data["cost_per_1m_input"] == 3.0
        assert data["cost_per_1m_output"] == 15.0
    finally:
        await tc.close()


# ===========================================================================
# v4.0.0 — Moondream Cloud fine-tuning endpoints
# ===========================================================================


async def test_finetune_list_not_configured(client: TestClient) -> None:
    resp = await client.get("/api/ai/finetune")
    assert resp.status == 200
    data = await resp.json()
    assert data == {"enabled": False, "finetunes": []}


async def test_finetune_list_wrong_provider(db: ClipDatabase, tmp_path: Path) -> None:
    analyzer = _make_analyzer(provider="openai")
    server = MediaServer(
        db=db,
        port=0,
        analyzer=analyzer,
        moondream_api_key="md-key",
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/finetune")
        data = await resp.json()
        assert data["enabled"] is False
    finally:
        await tc.close()


def _make_finetune_server(db: ClipDatabase, tmp_path: Path, analyzer=None):
    from blink_downloader.analyzer import MoondreamCloudAnalyzer

    if analyzer is None:
        analyzer = MoondreamCloudAnalyzer(api_key="md-key", prompt="test")
    return MediaServer(
        db=db,
        port=0,
        analyzer=analyzer,
        moondream_api_key="md-key",
    )


async def test_finetune_list_success(db: ClipDatabase, tmp_path: Path) -> None:
    server = _make_finetune_server(db, tmp_path)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.list_finetunes",
                new=AsyncMock(return_value=[{"finetune_id": "ft1", "name": "test"}]),
            ),
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.get("/api/ai/finetune")
        assert resp.status == 200
        data = await resp.json()
        assert data["enabled"] is True
        assert data["finetunes"] == [{"finetune_id": "ft1", "name": "test"}]
    finally:
        await tc.close()


async def test_finetune_create_missing_name(db: ClipDatabase, tmp_path: Path) -> None:
    server = _make_finetune_server(db, tmp_path)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
            new=AsyncMock(),
        ):
            resp = await tc.post("/api/ai/finetune", json={"name": "", "rank": 16})
        assert resp.status == 400
    finally:
        await tc.close()


async def test_finetune_create_success(db: ClipDatabase, tmp_path: Path) -> None:
    server = _make_finetune_server(db, tmp_path)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.create_finetune",
                new=AsyncMock(return_value="ft-new"),
            ),
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.post(
                "/api/ai/finetune", json={"name": "my-tune", "rank": 16}
            )
        assert resp.status == 200
        data = await resp.json()
        assert data["finetune_id"] == "ft-new"
    finally:
        await tc.close()


async def test_finetune_create_not_configured(client: TestClient) -> None:
    resp = await client.post("/api/ai/finetune", json={"name": "x"})
    assert resp.status == 400


async def test_finetune_create_bad_json(db: ClipDatabase, tmp_path: Path) -> None:
    server = _make_finetune_server(db, tmp_path)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
            new=AsyncMock(),
        ):
            resp = await tc.post(
                "/api/ai/finetune",
                data="not json",
                headers={"Content-Type": "text/plain"},
            )
        assert resp.status == 400
    finally:
        await tc.close()


async def test_finetune_create_manager_returns_none(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = _make_finetune_server(db, tmp_path)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.create_finetune",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.post("/api/ai/finetune", json={"name": "my-tune"})
        assert resp.status == 500
    finally:
        await tc.close()


async def test_finetune_create_raises_returns_500(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = _make_finetune_server(db, tmp_path)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.create_finetune",
                new=AsyncMock(side_effect=RuntimeError("network error")),
            ),
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.post("/api/ai/finetune", json={"name": "my-tune"})
        assert resp.status == 500
        data = await resp.json()
        assert "network error" in data["error"]
    finally:
        await tc.close()


async def test_finetune_delete(db: ClipDatabase, tmp_path: Path) -> None:
    server = _make_finetune_server(db, tmp_path)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.delete_finetune",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.delete("/api/ai/finetune/ft1")
        assert resp.status == 200
        assert (await resp.json())["deleted"] is True
    finally:
        await tc.close()


@pytest.mark.parametrize(
    ("active", "deleted", "after"),
    [
        ("moondream3-preview/ft1@50", True, "moondream3-preview"),
        # Another fine-tune whose id merely starts the same way is kept.
        ("moondream3-preview/ft10@50", True, "moondream3-preview/ft10@50"),
        ("moondream3-preview/ft1@50", False, "moondream3-preview/ft1@50"),
    ],
)
async def test_finetune_delete_of_the_model_in_use_reverts_to_the_base_model(
    db: ClipDatabase, tmp_path: Path, active: str, deleted: bool, after: str
) -> None:
    from blink_downloader.analyzer import MoondreamCloudAnalyzer

    analyzer = MoondreamCloudAnalyzer(api_key="md-key", prompt="test")
    analyzer.set_finetune_model(active)
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    state_file = tmp_path / "finetune_state.json"
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.delete_finetune",
                new=AsyncMock(return_value=deleted),
            ),
            patch(
                "blink_downloader.media_server.MediaServer._FINETUNE_STATE_FILE",
                new=state_file,
            ),
        ):
            resp = await tc.delete("/api/ai/finetune/ft1")
        assert (await resp.json())["deleted"] is deleted
        assert analyzer.model_name() == after
        if after == "moondream3-preview":
            assert json.loads(state_file.read_text()) == {"active_model_id": ""}
        else:
            assert not state_file.exists()
    finally:
        await tc.close()


async def test_finetune_delete_succeeds_when_the_choice_cannot_be_saved(
    db: ClipDatabase, tmp_path: Path
) -> None:
    from blink_downloader.analyzer import MoondreamCloudAnalyzer

    analyzer = MoondreamCloudAnalyzer(api_key="md-key", prompt="test")
    analyzer.set_finetune_model("moondream3-preview/ft1@50")
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.delete_finetune",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "blink_downloader.media_server.MediaServer._FINETUNE_STATE_FILE",
                new=tmp_path / "missing" / "finetune_state.json",
            ),
        ):
            resp = await tc.delete("/api/ai/finetune/ft1")
        assert resp.status == 200
        assert analyzer.model_name() == "moondream3-preview"
    finally:
        await tc.close()


async def test_finetune_delete_leaves_another_kind_of_analyzer_alone(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Only the Moondream Cloud analyzer has a fine-tune to switch away from."""
    analyzer = MagicMock()
    analyzer.provider_name = "moondream_cloud"
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.moondream_finetune.MoondreamFineTuneManager.delete_finetune",
            new=AsyncMock(return_value=True),
        ):
            resp = await tc.delete("/api/ai/finetune/ft1")
        assert (await resp.json())["deleted"] is True
        analyzer.set_finetune_model.assert_not_called()
    finally:
        await tc.close()


async def test_finetune_delete_not_configured(client: TestClient) -> None:
    resp = await client.delete("/api/ai/finetune/ft1")
    assert resp.status == 400


async def test_finetune_checkpoints(db: ClipDatabase, tmp_path: Path) -> None:
    server = _make_finetune_server(db, tmp_path)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.list_checkpoints",
                new=AsyncMock(return_value=[{"step": 50}]),
            ),
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.get("/api/ai/finetune/ft1/checkpoints")
        assert resp.status == 200
        data = await resp.json()
        assert data == {"enabled": True, "checkpoints": [{"step": 50}]}
    finally:
        await tc.close()


async def test_finetune_checkpoints_not_configured(client: TestClient) -> None:
    resp = await client.get("/api/ai/finetune/ft1/checkpoints")
    data = await resp.json()
    assert data == {"enabled": False, "checkpoints": []}


async def test_finetune_activate_success(db: ClipDatabase, tmp_path: Path) -> None:
    from blink_downloader.analyzer import MoondreamCloudAnalyzer

    analyzer = MoondreamCloudAnalyzer(api_key="md-key", prompt="test")
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        # Without this, the handler's own write to the *real* default
        # _FINETUNE_STATE_FILE (/data/finetune_state.json, absent outside
        # the real add-on container) would fail and this test would only
        # be passing because that failure used to be silently swallowed —
        # see test_finetune_activate_returns_500_on_write_failure below for
        # that path specifically; this test is about the activation/model-
        # swap mechanism itself, matching test_finetune_activate_persists_state's
        # own setup for the same reason.
        with patch(
            "blink_downloader.media_server.MediaServer._FINETUNE_STATE_FILE",
            new=tmp_path / "finetune_state.json",
        ):
            resp = await tc.post("/api/ai/finetune/ft1/activate", json={"step": 50})
        assert resp.status == 200
        data = await resp.json()
        assert data["activated"] is True
        assert analyzer.model_name() == data["model"]
        assert "ft1" in analyzer.model_name()
    finally:
        await tc.close()


async def test_finetune_activate_returns_500_on_write_failure(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """The hot-swap takes effect for this session regardless (see the
    handler's own comment on why), but a failure to persist it must still
    be reported to the client — the whole point of persisting is surviving
    a restart, so a silently-discarded failure here would only surface
    much later, as a confusing unexplained revert."""
    from blink_downloader.analyzer import MoondreamCloudAnalyzer

    analyzer = MoondreamCloudAnalyzer(api_key="md-key", prompt="test")
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    unwritable = tmp_path / "not-a-file"
    unwritable.mkdir()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._FINETUNE_STATE_FILE",
            new=unwritable,
        ):
            resp = await tc.post("/api/ai/finetune/ft1/activate", json={"step": 50})
        assert resp.status == 500
        assert "ft1" in analyzer.model_name()
    finally:
        await tc.close()


async def test_finetune_activate_persists_state(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Activating a checkpoint survives a restart via finetune_state.json."""
    from blink_downloader.analyzer import MoondreamCloudAnalyzer

    analyzer = MoondreamCloudAnalyzer(api_key="md-key", prompt="test")
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    state_file = tmp_path / "finetune_state.json"
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._FINETUNE_STATE_FILE",
            new=state_file,
        ):
            resp = await tc.post("/api/ai/finetune/ft1/activate", json={"step": 50})
        assert resp.status == 200
        data = await resp.json()
        saved = json.loads(state_file.read_text())
        assert saved == {"active_model_id": data["model"]}
    finally:
        await tc.close()


async def test_finetune_activate_wrong_provider(client: TestClient) -> None:
    resp = await client.post("/api/ai/finetune/ft1/activate", json={"step": 50})
    assert resp.status == 400


async def test_finetune_activate_bad_json(db: ClipDatabase, tmp_path: Path) -> None:
    from blink_downloader.analyzer import MoondreamCloudAnalyzer

    analyzer = MoondreamCloudAnalyzer(api_key="md-key", prompt="test")
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post(
            "/api/ai/finetune/ft1/activate",
            data="not json",
            headers={"Content-Type": "text/plain"},
        )
        assert resp.status == 400
    finally:
        await tc.close()


# ===========================================================================
# v5.0.0 — training a Moondream fine-tune from stored human feedback
# ===========================================================================


async def _add_feedback_with_clip(
    db: ClipDatabase,
    clip_id: str = "c1",
    camera: str = "Front Door",
    corrected_suspicious: bool | None = False,
) -> None:
    await db.add_clip(_make_clip(clip_id, camera=camera))
    await db.add_feedback(
        clip_id=clip_id,
        camera=camera,
        analysis_result_id=None,
        original_suspicious=True,
        original_confidence=0.8,
        correct=False,
        correction_note="It was just the mail carrier.",
        corrected_suspicious=corrected_suspicious,
    )


def _moondream_train_analyzer(**overrides) -> MagicMock:
    analyzer = _make_analyzer(provider="moondream_cloud", **overrides)
    analyzer.extract_frames = AsyncMock(
        return_value=overrides.get("frames", [b"f1", b"f2", b"f3"])
    )
    analyzer.base_prompt_for_camera = MagicMock(
        return_value="Is anything suspicious happening?"
    )
    return analyzer


async def test_finetune_train_not_configured(client: TestClient) -> None:
    resp = await client.post("/api/ai/finetune/ft1/train", json={})
    assert resp.status == 400


async def test_finetune_train_no_feedback(db: ClipDatabase, tmp_path: Path) -> None:
    analyzer = _moondream_train_analyzer()
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/ai/finetune/ft1/train", json={})
        assert resp.status == 200
        data = await resp.json()
        assert data["trained"] == 0
    finally:
        await tc.close()


async def test_finetune_train_success(db: ClipDatabase, tmp_path: Path) -> None:
    await _add_feedback_with_clip(db)
    analyzer = _moondream_train_analyzer()
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.train_from_examples",
                new=AsyncMock(
                    return_value={
                        "steps_completed": 1,
                        "results": [{}],
                        "successful_indices": [0],
                    }
                ),
            ) as mock_train,
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.post("/api/ai/finetune/ft1/train", json={"limit": 5})
        assert resp.status == 200
        data = await resp.json()
        assert data["trained"] == 1
        assert data["finetune_id"] == "ft1"

        # The example passed to train_from_examples used the corrected
        # verdict and the analyzer's base prompt as the training question.
        examples = mock_train.call_args.args[1]
        assert examples[0]["question"] == "Is anything suspicious happening?"
        ground_truth = json.loads(examples[0]["ground_truth"])
        assert ground_truth["suspicious"] is False

        # Trained feedback is not returned again.
        remaining = await db.get_untrained_feedback(limit=10)
        assert remaining == []
    finally:
        await tc.close()


async def test_finetune_train_failed_step_leaves_feedback_untrained(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A feedback row behind a training step that didn't actually complete
    (e.g. a transient Moondream API error) must not be marked trained —
    otherwise that feedback's signal is silently and permanently lost with
    no way to retry it on a later run."""
    await _add_feedback_with_clip(db)
    analyzer = _moondream_train_analyzer()
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.train_from_examples",
                new=AsyncMock(
                    return_value={
                        "steps_completed": 0,
                        "results": [],
                        "successful_indices": [],
                    }
                ),
            ),
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.post("/api/ai/finetune/ft1/train", json={"limit": 5})
        assert resp.status == 200
        data = await resp.json()
        assert data["trained"] == 0

        # Left untrained so a future run can retry it.
        remaining = await db.get_untrained_feedback(limit=10)
        assert len(remaining) == 1
    finally:
        await tc.close()


async def test_finetune_train_skips_feedback_with_missing_clip(
    db: ClipDatabase, tmp_path: Path
) -> None:
    # A clip with no stored file path (e.g. archived/purged from disk but
    # its DB row and feedback survive) — get_clip() succeeds but there's
    # nothing to extract a training frame from.
    await db.add_clip(_make_clip("c1", path=""))
    await db.add_feedback(
        clip_id="c1",
        camera="Front Door",
        analysis_result_id=None,
        original_suspicious=True,
        original_confidence=0.8,
        correct=False,
        corrected_suspicious=False,
    )
    analyzer = _moondream_train_analyzer()
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/ai/finetune/ft1/train", json={})
        assert resp.status == 200
        data = await resp.json()
        assert data["trained"] == 0
        # Left untrained so a future run (once the clip exists again) retries it.
        assert len(await db.get_untrained_feedback(limit=10)) == 1
    finally:
        await tc.close()


async def test_finetune_train_bad_json_falls_back_to_default_limit(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _add_feedback_with_clip(db)
    analyzer = _moondream_train_analyzer()
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.train_from_examples",
                new=AsyncMock(
                    return_value={
                        "steps_completed": 1,
                        "results": [{}],
                        "successful_indices": [0],
                    }
                ),
            ),
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.post(
                "/api/ai/finetune/ft1/train",
                data="not json",
                headers={"Content-Type": "text/plain"},
            )
        assert resp.status == 200
        data = await resp.json()
        assert data["trained"] == 1
    finally:
        await tc.close()


@pytest.mark.parametrize(
    ("sent", "expected"),
    [
        (-5, 1),  # reached Postgres as a negative LIMIT, i.e. a 500
        ("lots", 10),  # raised out of int(), also a 500
        (10_000, 100),  # a paid Moondream call per pending feedback row
        (7, 7),
    ],
)
async def test_finetune_train_limit_is_bounded(
    db: ClipDatabase, tmp_path: Path, sent: object, expected: int
) -> None:
    """Every other limit on this server is clamped; this one was not, and it
    is the one that spends money per row."""
    await _add_feedback_with_clip(db)
    server = _make_finetune_server(db, tmp_path, analyzer=_moondream_train_analyzer())
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    seen: dict[str, int] = {}

    async def _capture(*_args: object, limit: int = 0, **_kw: object) -> list[dict]:
        seen["limit"] = limit
        return []

    try:
        with patch.object(db, "get_untrained_feedback", new=_capture):
            resp = await tc.post("/api/ai/finetune/ft1/train", json={"limit": sent})
        assert resp.status == 200
        assert seen["limit"] == expected
    finally:
        await tc.close()


async def test_finetune_train_skips_feedback_with_no_extractable_frames(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _add_feedback_with_clip(db)
    analyzer = _moondream_train_analyzer(frames=[])
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.post("/api/ai/finetune/ft1/train", json={})
        assert resp.status == 200
        data = await resp.json()
        assert data["trained"] == 0
        assert data["message"] == "No usable clip frames for pending feedback"
    finally:
        await tc.close()


async def test_finetune_train_falls_back_to_original_suspicious_when_uncorrected(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _add_feedback_with_clip(db, corrected_suspicious=None)
    analyzer = _moondream_train_analyzer()
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.train_from_examples",
                new=AsyncMock(
                    return_value={
                        "steps_completed": 1,
                        "results": [{}],
                        "successful_indices": [0],
                    }
                ),
            ) as mock_train,
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.post("/api/ai/finetune/ft1/train", json={})
        assert resp.status == 200
        examples = mock_train.call_args.args[1]
        ground_truth = json.loads(examples[0]["ground_truth"])
        # No explicit correction, so ground truth falls back to the
        # original (thumbs-up-confirmed) verdict, which was suspicious=True.
        assert ground_truth["suspicious"] is True
    finally:
        await tc.close()


async def test_finetune_train_manager_raises_returns_500(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _add_feedback_with_clip(db)
    analyzer = _moondream_train_analyzer()
    server = _make_finetune_server(db, tmp_path, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.train_from_examples",
                new=AsyncMock(side_effect=RuntimeError("api down")),
            ),
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.post("/api/ai/finetune/ft1/train", json={})
        assert resp.status == 500
    finally:
        await tc.close()


async def test_finetune_save_checkpoint_success(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = _make_finetune_server(db, tmp_path)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.save_checkpoint",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "blink_downloader.moondream_finetune.MoondreamFineTuneManager.close",
                new=AsyncMock(),
            ),
        ):
            resp = await tc.post("/api/ai/finetune/ft1/save-checkpoint")
        assert resp.status == 200
        data = await resp.json()
        assert data["saved"] is True
    finally:
        await tc.close()


async def test_finetune_save_checkpoint_not_configured(client: TestClient) -> None:
    resp = await client.post("/api/ai/finetune/ft1/save-checkpoint")
    assert resp.status == 400


async def test_feedback_untrained_count_zero(client: TestClient) -> None:
    resp = await client.get("/api/ai/feedback/untrained-count")
    assert resp.status == 200
    data = await resp.json()
    assert data["count"] == 0


async def test_feedback_untrained_count_reflects_pending_rows(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _add_feedback_with_clip(db, clip_id="c1")
    await _add_feedback_with_clip(db, clip_id="c2")
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.get("/api/ai/feedback/untrained-count")
        data = await resp.json()
        assert data["count"] == 2
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# Storage tab: archived clip groups
# ---------------------------------------------------------------------------


async def test_storage_archives_empty(client: TestClient) -> None:
    resp = await client.get("/api/storage/archives")
    assert resp.status == 200
    assert await resp.json() == []


async def test_storage_archives_returns_groups(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("a1", timestamp="2024-06-01T08:00:00+00:00"))
    await db.add_clip(_make_clip("a2", timestamp="2024-06-15T08:00:00+00:00"))
    await db.mark_archived("a1", "/archives/2024-06.zip")
    await db.mark_archived("a2", "/archives/2024-06.zip")

    resp = await client.get("/api/storage/archives")
    data = await resp.json()

    assert len(data) == 1
    assert data[0]["archive_path"] == "/archives/2024-06.zip"
    assert data[0]["clip_count"] == 2


async def test_storage_archives_excludes_unarchived_clips(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("plain"))
    resp = await client.get("/api/storage/archives")
    assert await resp.json() == []


async def test_storage_archives_camera_filter(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("a1", camera="Front Door"))
    await db.add_clip(_make_clip("a2", camera="Driveway"))
    await db.mark_archived("a1", "/archives/2024-06.zip")
    await db.mark_archived("a2", "/archives/2024-06.zip")

    resp = await client.get("/api/storage/archives?camera=Front+Door")
    data = await resp.json()

    assert len(data) == 1
    assert data[0]["clip_count"] == 1


async def test_storage_archives_since_until_filter(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("june", timestamp="2024-06-01T00:00:00+00:00"))
    await db.add_clip(_make_clip("july", timestamp="2024-07-01T00:00:00+00:00"))
    await db.mark_archived("june", "/archives/2024-06.zip")
    await db.mark_archived("july", "/archives/2024-07.zip")

    resp = await client.get("/api/storage/archives?since=2024-07-01T00:00:00%2B00:00")
    data = await resp.json()

    assert [g["archive_path"] for g in data] == ["/archives/2024-07.zip"]


async def test_storage_archives_date_range_keeps_mixed_archive(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("in-range", timestamp="2024-06-10T00:00:00+00:00"))
    await db.add_clip(_make_clip("out-of-range", timestamp="2024-07-10T00:00:00+00:00"))
    await db.mark_archived("in-range", "/archives/mixed.zip")
    await db.mark_archived("out-of-range", "/archives/mixed.zip")

    resp = await client.get(
        "/api/storage/archives?since=2024-06-01&until=2024-06-30T23%3A59%3A59"
    )

    data = await resp.json()
    assert len(data) == 1
    assert data[0]["archive_path"] == "/archives/mixed.zip"
    assert data[0]["clip_count"] == 1


async def test_storage_archive_clips_returns_page_and_total(
    client: TestClient, db: ClipDatabase
) -> None:
    for clip_id, camera, timestamp in (
        ("page-1", "Front Door", "2024-06-01T00:00:00+00:00"),
        ("page-2", "Driveway", "2024-06-02T00:00:00+00:00"),
    ):
        await db.add_clip(_make_clip(clip_id, camera=camera, timestamp=timestamp))
        await db.mark_archived(clip_id, "/archives/2024-06.zip")

    resp = await client.get(
        "/api/storage/archive-clips"
        "?archive_path=%2Farchives%2F2024-06.zip&camera=Driveway"
        "&since=2024-06-02&until=2024-06-02T23%3A59%3A59&limit=1&offset=0"
    )

    assert resp.status == 200
    data = await resp.json()
    assert data["total"] == 1
    assert [clip["id"] for clip in data["items"]] == ["page-2"]


async def test_storage_archive_clips_requires_archive_path(client: TestClient) -> None:
    resp = await client.get("/api/storage/archive-clips")
    assert resp.status == 400


async def test_storage_archive_clips_invalid_pagination_uses_defaults(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("default-page"))
    await db.mark_archived("default-page", "/archives/default.zip")

    resp = await client.get(
        "/api/storage/archive-clips?archive_path=%2Farchives%2Fdefault.zip"
        "&limit=invalid&offset=invalid"
    )

    assert resp.status == 200
    data = await resp.json()
    assert data["total"] == 1
    assert [clip["id"] for clip in data["items"]] == ["default-page"]


# ---------------------------------------------------------------------------
# Storage tab: delete entire archive
# ---------------------------------------------------------------------------


async def test_delete_archive_requires_archive_path(client: TestClient) -> None:
    resp = await client.delete("/api/storage/archive")
    assert resp.status == 400


async def test_delete_archive_not_found(client: TestClient) -> None:
    resp = await client.delete(
        "/api/storage/archive", params={"archive_path": "/no/such/archive.zip"}
    )
    assert resp.status == 404


async def test_delete_archive_removes_all_clips_and_zip_file(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    zip_path = tmp_path / "blink_archive_2024-06.zip"
    zip_path.write_bytes(b"fake zip")
    await db.add_clip(_make_clip("a1", camera="Front Door"))
    await db.add_clip(_make_clip("a2", camera="Backyard"))
    await db.add_clip(_make_clip("other"))
    await db.mark_archived("a1", str(zip_path))
    await db.mark_archived("a2", str(zip_path))
    await db.mark_archived("other", "/archives/keep.zip")

    resp = await client.delete(
        "/api/storage/archive", params={"archive_path": str(zip_path)}
    )

    assert resp.status == 200
    data = await resp.json()
    assert data == {
        "deleted_clips": 2,
        "gdrive_deleted": 0,
    }
    assert await db.get_clip("a1") is None
    assert await db.get_clip("a2") is None
    assert await db.get_clip("other") is not None
    assert not zip_path.exists()


async def test_delete_archive_removes_the_played_copies(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    import zipfile

    zip_path = tmp_path / "blink_archive_2024-06.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("Front Door/a1.mp4", b"footage")
    await db.add_clip(_make_clip("a1", path=str(tmp_path / "a1.mp4")))
    await db.mark_archived("a1", str(zip_path))
    assert await (await client.get("/api/clips/a1/stream")).read() == b"footage"
    assert (archive_cache.ARCHIVE_CACHE_DIR / "a1.mp4").exists()

    resp = await client.delete(
        "/api/storage/archive", params={"archive_path": str(zip_path)}
    )

    assert resp.status == 200
    assert not list(archive_cache.ARCHIVE_CACHE_DIR.iterdir())


async def test_delete_archive_removes_the_thumbnails(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """A thumbnail is a frame of the footage that was asked to be deleted."""
    zip_path = tmp_path / "blink_archive_2024-06.zip"
    zip_path.write_bytes(b"fake zip")
    for clip_id in ("a1", "a2", "shared", "other"):
        await db.add_clip(_make_clip_with_thumb(tmp_path, clip_id))
        (tmp_path / f"{clip_id}.mp4").unlink()  # as the archiver leaves it
    # A record outside the archive that uses the same video file as one in it.
    await db.add_clip(_make_clip("twin", path=str(tmp_path / "shared.mp4")))
    for clip_id in ("a1", "a2", "shared"):
        await db.mark_archived(clip_id, str(zip_path))

    resp = await client.delete(
        "/api/storage/archive", params={"archive_path": str(zip_path)}
    )

    assert resp.status == 200
    assert sorted(p.name for p in tmp_path.glob("*.jpg")) == [
        "other.jpg",
        "shared.jpg",
    ]


async def test_a_clip_archived_while_an_archive_is_deleted_is_kept(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """The run goes into another ZIP than the one being deleted (BCD-248)."""
    import zipfile

    archive_dir = tmp_path / "archives"
    archive_dir.mkdir()
    zip_path = archive_dir / "blink_archive_2024-06.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("Front Door/old.mp4", b"old")
    await db.add_clip(_make_clip("old", path=str(tmp_path / "old.mp4")))
    await db.mark_archived("old", str(zip_path))
    late = tmp_path / "late.mp4"
    late.write_bytes(b"late")
    await db.add_clip(_make_clip("late", path=str(late)))
    archiver = ClipArchiver(db, archive_dir, archive_after_days=1, enabled=True)
    server = MediaServer(db=db, port=0, archiver=archiver)

    read = db.get_clips_by_archive_path
    runs: list[asyncio.Task[Any]] = []

    async def read_then_archive(archive_path: str) -> list[dict[str, Any]]:
        clips = await read(archive_path)
        runs.append(asyncio.create_task(archiver.run()))
        await asyncio.wait(runs, timeout=5)
        return clips

    tc = await _start_server(server)
    try:
        with patch.object(db, "get_clips_by_archive_path", read_then_archive):
            resp = await tc.delete(
                "/api/storage/archive", params={"archive_path": str(zip_path)}
            )
        assert resp.status == 200
        await runs[0]
    finally:
        await tc.close()

    assert await db.get_clip("old") is None
    assert not zip_path.exists()
    second = archive_dir / "blink_archive_2024-06_2.zip"
    kept = await db.get_clip("late")
    assert kept is not None
    assert kept["archive_path"] == str(second)
    with zipfile.ZipFile(second) as zf:
        assert zf.namelist() == ["Front Door/late.mp4"]


async def test_a_delete_stopped_during_drive_can_be_done_again(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A restart part way must not lose the records that name the Drive files,
    neither at once nor to the start-up prune (BCD-293)."""
    import zipfile

    archive_dir = tmp_path / "archives"
    archive_dir.mkdir()
    zip_path = archive_dir / "blink_archive_2024-06.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("Front Door/a1.mp4", b"footage")
    await db.add_clip(_make_clip("a1", path=str(tmp_path / "a1.mp4")))
    await db.mark_archived("a1", str(zip_path))
    await db.mark_gdrive_uploaded("a1", "drive-file-1")
    archiver = ClipArchiver(db, archive_dir, archive_after_days=1, enabled=True)
    reached = asyncio.Event()

    async def hang(_file_id: str) -> bool:
        reached.set()
        await asyncio.Event().wait()
        return True

    gdrive_client = MagicMock()
    gdrive_client.delete_file = AsyncMock(side_effect=hang)
    server = MediaServer(db=db, port=0, archiver=archiver, gdrive_client=gdrive_client)
    request = MagicMock()
    request.rel_url.query = {"archive_path": str(zip_path)}
    handler = asyncio.create_task(server._handle_delete_archive(request))
    await asyncio.wait_for(reached.wait(), 5)
    handler.cancel()
    with pytest.raises(asyncio.CancelledError):
        await handler

    # What start-up does with records whose ZIP has gone.
    assert await archiver.prune_orphaned_archives() == 0
    assert zip_path.exists()
    kept = await db.get_clip("a1")
    assert kept is not None
    assert kept["gdrive_file_id"] == "drive-file-1"

    gdrive_client.delete_file = AsyncMock(return_value=True)
    resp = await server._handle_delete_archive(request)

    assert json.loads(resp.text or "") == {"deleted_clips": 1, "gdrive_deleted": 1}
    gdrive_client.delete_file.assert_awaited_once_with("drive-file-1")
    assert not zip_path.exists()


async def test_the_same_archive_deleted_twice_at_once_is_deleted_once(
    db: ClipDatabase, tmp_path: Path
) -> None:
    zip_path = tmp_path / "blink_archive_2024-06.zip"
    zip_path.write_bytes(b"fake zip")
    await db.add_clip(_make_clip("a1"))
    await db.mark_archived("a1", str(zip_path))
    await db.mark_gdrive_uploaded("a1", "drive-file-1")
    archiver = ClipArchiver(db, tmp_path, archive_after_days=1, enabled=True)
    gdrive_client = MagicMock()
    gdrive_client.delete_file = AsyncMock(return_value=True)
    server = MediaServer(db=db, port=0, archiver=archiver, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        params = {"archive_path": str(zip_path)}
        responses = await asyncio.gather(
            tc.delete("/api/storage/archive", params=params),
            tc.delete("/api/storage/archive", params=params),
        )
        assert sorted(r.status for r in responses) == [200, 404]
    finally:
        await tc.close()
    gdrive_client.delete_file.assert_awaited_once_with("drive-file-1")


async def test_a_run_that_had_chosen_the_zip_leaves_it_once_it_is_being_deleted(
    db: ClipDatabase, tmp_path: Path
) -> None:

    archive_dir = tmp_path / "archives"
    archive_dir.mkdir()
    zip_path = archive_dir / "blink_archive_2024-06.zip"
    for clip_id in ("first", "second"):
        video = tmp_path / f"{clip_id}.mp4"
        video.write_bytes(b"footage")
        await db.add_clip(_make_clip(clip_id, path=str(video)))
    archiver = ClipArchiver(db, archive_dir, archive_after_days=1, enabled=True)
    mark = db.mark_archived
    started = asyncio.Event()
    finished = asyncio.Event()
    deleting: list[asyncio.Task[None]] = []

    async def hold() -> None:
        async with archiver.retiring(str(zip_path)):
            started.set()
            await finished.wait()

    async def mark_then_delete(clip_id: str, archive_path: str) -> None:
        await mark(clip_id, archive_path)
        if not deleting:
            deleting.append(asyncio.create_task(hold()))
            await asyncio.sleep(0)  # let it queue behind this write

    with patch.object(db, "mark_archived", mark_then_delete):
        assert len(await archiver.run()) == 2
    assert started.is_set()
    finished.set()
    await deleting[0]

    records = await db.get_archived_clip_records()
    assert sorted(r["archive_path"] for r in records) == [
        str(zip_path),
        str(archive_dir / "blink_archive_2024-06_2.zip"),
    ]


async def test_delete_archive_missing_zip_file_still_deletes_clips(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    """The ZIP may already be gone (e.g. manually removed) — the DB rows
    must still be cleaned up rather than getting stuck forever."""
    missing_zip = tmp_path / "already-gone.zip"
    await db.add_clip(_make_clip("a1"))
    await db.mark_archived("a1", str(missing_zip))

    resp = await client.delete(
        "/api/storage/archive", params={"archive_path": str(missing_zip)}
    )

    assert resp.status == 200
    data = await resp.json()
    assert data == {
        "deleted_clips": 1,
        "gdrive_deleted": 0,
    }
    assert await db.get_clip("a1") is None


async def test_delete_archive_zip_unlink_oserror_is_logged(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    zip_path = tmp_path / "blink_archive_2024-06.zip"
    zip_path.write_bytes(b"fake zip")
    await db.add_clip(_make_clip("a1"))
    await db.mark_archived("a1", str(zip_path))

    with patch.object(Path, "unlink", side_effect=OSError("permission denied")):
        resp = await client.delete(
            "/api/storage/archive", params={"archive_path": str(zip_path)}
        )

    assert resp.status == 200
    data = await resp.json()
    assert data["deleted_clips"] == 1
    assert await db.get_clip("a1") is None


async def test_delete_archive_trashes_gdrive_backups(
    db: ClipDatabase, tmp_path: Path
) -> None:
    zip_path = tmp_path / "blink_archive_2024-06.zip"
    await db.add_clip(_make_clip("a1"))
    await db.add_clip(_make_clip("a2"))
    await db.mark_archived("a1", str(zip_path))
    await db.mark_archived("a2", str(zip_path))
    await db.mark_gdrive_uploaded("a1", "drive-file-1")
    # a2 is left without a Drive backup -- proves a clip with no
    # gdrive_file_id is skipped rather than calling delete_file with one.
    gdrive_client = MagicMock()
    gdrive_client.delete_file = AsyncMock(return_value=True)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.delete(
            "/api/storage/archive", params={"archive_path": str(zip_path)}
        )
        assert resp.status == 200
        data = await resp.json()
        assert data == {
            "deleted_clips": 2,
            "gdrive_deleted": 1,
        }
        gdrive_client.delete_file.assert_awaited_once_with("drive-file-1")
    finally:
        await tc.close()


async def test_delete_archive_never_trashes_a_drive_folder(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Under the drive.file scope a folder holding only the user's own files
    lists as empty, so trashing an "empty" folder could take them with it."""
    zip_path = tmp_path / "blink_archive_2024-06.zip"
    await db.add_clip(_make_clip("a1"))
    await db.mark_archived("a1", str(zip_path))
    await db.mark_gdrive_uploaded("a1", "drive-file-1")
    gdrive_client = MagicMock(spec=GDriveClient)
    gdrive_client.connected = True
    gdrive_client.delete_file = AsyncMock(return_value=True)
    server = MediaServer(
        db=db,
        port=0,
        gdrive_client=gdrive_client,
        gdrive_queue=GDriveUploadQueue(gdrive_client, db),
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.delete(
            "/api/storage/archive", params={"archive_path": str(zip_path)}
        )
        assert resp.status == 200
        gdrive_client.delete_file.assert_awaited_once_with("drive-file-1")
    finally:
        await tc.close()


async def test_delete_archive_gdrive_trash_failure_still_deletes_locally(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A Drive-side failure must not block the local/DB delete — matches
    archiver.py's per-step resilience philosophy (log-and-continue)."""
    zip_path = tmp_path / "blink_archive_2024-06.zip"
    await db.add_clip(_make_clip("a1"))
    await db.mark_archived("a1", str(zip_path))
    await db.mark_gdrive_uploaded("a1", "drive-file-1")
    gdrive_client = MagicMock()
    gdrive_client.delete_file = AsyncMock(side_effect=RuntimeError("Drive is down"))
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        resp = await tc.delete(
            "/api/storage/archive", params={"archive_path": str(zip_path)}
        )
        assert resp.status == 200
        data = await resp.json()
        assert data == {
            "deleted_clips": 1,
            "gdrive_deleted": 0,
        }
        assert await db.get_clip("a1") is None
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# Storage tab: Google Drive backup
# ---------------------------------------------------------------------------


def _make_gdrive_client_mock(**kwargs) -> MagicMock:
    m = MagicMock(spec=GDriveClient)
    m.client_id = kwargs.get("client_id", "")
    m.has_client_secret = kwargs.get("has_client_secret", False)
    m.backup_policy = kwargs.get("backup_policy", "archived_only")
    m.is_configured = kwargs.get("is_configured", False)
    m.connected = kwargs.get("connected", False)
    m.needs_reauthorization = kwargs.get("needs_reauthorization", False)
    m.account_email = kwargs.get("account_email", "")
    m.folder_id = kwargs.get("folder_id", "")
    m.folder_name = kwargs.get("folder_name", "")
    # An instance attribute, so MagicMock(spec=...) would otherwise resolve
    # it to a truthy child Mock and report every client as paused.
    m.uploads_paused = kwargs.get("uploads_paused", False)
    m.pause_reason = kwargs.get("pause_reason", "")
    m.set_settings = MagicMock()
    m.set_uploads_paused = MagicMock()
    m.select_folder = MagicMock()
    m.start_device_flow = AsyncMock(return_value=kwargs.get("device_flow_info"))
    m.disconnect = AsyncMock()
    m.get_quota = AsyncMock(return_value=kwargs.get("quota"))
    m.list_folders = AsyncMock(return_value=kwargs.get("folders", []))
    m.create_folder = AsyncMock(return_value=kwargs.get("created_folder"))
    return m


async def _start_server(server: MediaServer) -> TestClient:
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    return tc


async def test_gdrive_settings_get_not_configured(client: TestClient) -> None:
    resp = await client.get("/api/storage/gdrive/settings")
    assert resp.status == 200
    data = await resp.json()
    assert data == {
        "client_id": "",
        "has_client_secret": False,
        "backup_policy": "archived_only",
    }


async def test_gdrive_settings_get_reflects_client_state(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock(
        client_id="cid", has_client_secret=True, backup_policy="all_clips"
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/storage/gdrive/settings")
        data = await resp.json()
        assert data == {
            "client_id": "cid",
            "has_client_secret": True,
            "backup_policy": "all_clips",
        }
    finally:
        await tc.close()


async def test_gdrive_settings_put_not_configured_returns_503(
    client: TestClient,
) -> None:
    resp = await client.put("/api/storage/gdrive/settings", json={"client_id": "x"})
    assert resp.status == 503


async def test_gdrive_settings_put_invalid_json_returns_400(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock()
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.put("/api/storage/gdrive/settings", data="not json")
        assert resp.status == 400
    finally:
        await tc.close()


async def test_gdrive_settings_put_saves(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock()
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.put(
            "/api/storage/gdrive/settings",
            json={
                "client_id": "cid",
                "client_secret": "csecret",
                "backup_policy": "all_clips",
            },
        )
        assert resp.status == 200
        assert (await resp.json())["saved"] is True
        gdrive_client.set_settings.assert_called_once_with(
            "cid", "csecret", "all_clips"
        )
    finally:
        await tc.close()


async def test_gdrive_settings_put_write_failure_returns_500(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock()
    gdrive_client.set_settings.side_effect = OSError("disk full")
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.put(
            "/api/storage/gdrive/settings",
            json={"client_id": "cid", "client_secret": "csecret"},
        )
        assert resp.status == 500
    finally:
        await tc.close()


async def test_gdrive_status_not_configured(client: TestClient) -> None:
    resp = await client.get("/api/storage/gdrive/status")
    assert resp.status == 200
    data = await resp.json()
    assert data["configured"] is False
    assert data["connected"] is False


async def test_gdrive_status_reports_a_rejected_sign_in(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock(
        is_configured=True,
        connected=False,
        needs_reauthorization=True,
        account_email="me@example.com",
        folder_id="f1",
        folder_name="Blink Clips",
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        data = await (await tc.get("/api/storage/gdrive/status")).json()
    finally:
        await tc.close()
    assert data["connected"] is False
    assert data["needs_reauthorization"] is True
    assert data["folder_id"] == "f1"


async def test_gdrive_status_reflects_client(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock(
        is_configured=True,
        connected=True,
        account_email="me@example.com",
        folder_id="f1",
        folder_name="Blink Clips",
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/storage/gdrive/status")
        data = await resp.json()
        assert data == {
            "configured": True,
            "connected": True,
            "needs_reauthorization": False,
            "account_email": "me@example.com",
            "folder_id": "f1",
            "folder_name": "Blink Clips",
            "uploads_paused": False,
            "pause_reason": "",
        }
    finally:
        await tc.close()


async def test_gdrive_connect_not_configured_returns_503(client: TestClient) -> None:
    resp = await client.post("/api/storage/gdrive/connect")
    assert resp.status == 503


async def test_gdrive_connect_missing_credentials_returns_400(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock(is_configured=False)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/connect")
        assert resp.status == 400
    finally:
        await tc.close()


async def test_gdrive_connect_device_flow_failure_returns_502(
    db: ClipDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        media_server_storage, "_gdrive_connect_state", {"phase": "idle"}
    )
    gdrive_client = _make_gdrive_client_mock(is_configured=True, device_flow_info=None)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/connect")
        assert resp.status == 502
    finally:
        await tc.close()


async def test_gdrive_connect_starts_device_flow(
    db: ClipDatabase,
    hold_back_task: HoldBackTask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        media_server_storage, "_gdrive_connect_state", {"phase": "idle"}
    )
    info = DeviceFlowInfo(
        device_code="dc1",
        user_code="ABCD-1234",
        verification_url="https://google.com/device",
        expires_in=1800,
        interval=5,
    )
    gdrive_client = _make_gdrive_client_mock(is_configured=True, device_flow_info=info)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        with hold_back_task("_poll_for_token") as captured:
            resp = await tc.post("/api/storage/gdrive/connect")
        assert resp.status == 200
        data = await resp.json()
        assert data["phase"] == "pending"
        assert data["user_code"] == "ABCD-1234"
        assert data["verification_url"] == "https://google.com/device"

        # Drain the captured background poll coroutine so it doesn't leak
        # as an unawaited coroutine warning past this test.
        gdrive_client.poll_once_for_token = AsyncMock(
            return_value=TokenPollResult(status="expired")
        )
        with patch("asyncio.sleep", AsyncMock()):
            _ = await captured[0]
        assert media_server_storage._gdrive_connect_state["phase"] == "expired"
    finally:
        await tc.close()


async def test_gdrive_connect_returns_existing_state_when_already_pending(
    db: ClipDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        media_server_storage,
        "_gdrive_connect_state",
        {
            "phase": "pending",
            "user_code": "EXISTING-CODE",
            "verification_url": "https://google.com/device",
            "expires_in": 1800,
        },
    )
    gdrive_client = _make_gdrive_client_mock(is_configured=True)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/connect")
        data = await resp.json()
        assert data["user_code"] == "EXISTING-CODE"
        gdrive_client.start_device_flow.assert_not_awaited()
    finally:
        await tc.close()


async def test_gdrive_connect_poll_success_sets_connected_state(
    db: ClipDatabase,
    hold_back_task: HoldBackTask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        media_server_storage, "_gdrive_connect_state", {"phase": "idle"}
    )
    info = DeviceFlowInfo(
        device_code="dc1",
        user_code="ABCD-1234",
        verification_url="https://google.com/device",
        expires_in=1800,
        interval=5,
    )
    gdrive_client = _make_gdrive_client_mock(
        is_configured=True, device_flow_info=info, account_email="me@example.com"
    )
    gdrive_client.poll_once_for_token = AsyncMock(
        return_value=TokenPollResult(status="success")
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        with hold_back_task("_poll_for_token") as captured:
            await tc.post("/api/storage/gdrive/connect")
        with patch("asyncio.sleep", AsyncMock()):
            _ = await captured[0]
        assert media_server_storage._gdrive_connect_state == {
            "phase": "connected",
            "account_email": "me@example.com",
        }
    finally:
        await tc.close()


async def test_gdrive_connect_poll_denied_sets_error_state(
    db: ClipDatabase,
    hold_back_task: HoldBackTask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        media_server_storage, "_gdrive_connect_state", {"phase": "idle"}
    )
    info = DeviceFlowInfo(
        device_code="dc1",
        user_code="ABCD-1234",
        verification_url="https://google.com/device",
        expires_in=1800,
        interval=5,
    )
    gdrive_client = _make_gdrive_client_mock(is_configured=True, device_flow_info=info)
    gdrive_client.poll_once_for_token = AsyncMock(
        return_value=TokenPollResult(status="denied")
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        with hold_back_task("_poll_for_token") as captured:
            await tc.post("/api/storage/gdrive/connect")
        with patch("asyncio.sleep", AsyncMock()):
            _ = await captured[0]
        assert media_server_storage._gdrive_connect_state["phase"] == "error"
    finally:
        await tc.close()


async def test_gdrive_connect_poll_generic_error_sets_error_state(
    db: ClipDatabase,
    hold_back_task: HoldBackTask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        media_server_storage, "_gdrive_connect_state", {"phase": "idle"}
    )
    info = DeviceFlowInfo(
        device_code="dc1",
        user_code="ABCD-1234",
        verification_url="https://google.com/device",
        expires_in=1800,
        interval=5,
    )
    gdrive_client = _make_gdrive_client_mock(is_configured=True, device_flow_info=info)
    gdrive_client.poll_once_for_token = AsyncMock(
        return_value=TokenPollResult(status="error", message="invalid_client")
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        with hold_back_task("_poll_for_token") as captured:
            await tc.post("/api/storage/gdrive/connect")
        with patch("asyncio.sleep", AsyncMock()):
            _ = await captured[0]
        assert media_server_storage._gdrive_connect_state == {
            "phase": "error",
            "message": "invalid_client",
        }
    finally:
        await tc.close()


async def test_gdrive_connect_poll_slow_down_then_success(
    db: ClipDatabase,
    hold_back_task: HoldBackTask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slow_down response must not end the poll loop — it keeps polling
    (at a backed-off interval) until a terminal outcome."""
    monkeypatch.setattr(
        media_server_storage, "_gdrive_connect_state", {"phase": "idle"}
    )
    info = DeviceFlowInfo(
        device_code="dc1",
        user_code="ABCD-1234",
        verification_url="https://google.com/device",
        expires_in=1800,
        interval=5,
    )
    gdrive_client = _make_gdrive_client_mock(is_configured=True, device_flow_info=info)
    gdrive_client.poll_once_for_token = AsyncMock(
        side_effect=[
            TokenPollResult(status="slow_down"),
            TokenPollResult(status="success"),
        ]
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        with hold_back_task("_poll_for_token") as captured:
            await tc.post("/api/storage/gdrive/connect")
        with patch("asyncio.sleep", AsyncMock()):
            _ = await captured[0]
        assert gdrive_client.poll_once_for_token.await_count == 2
        assert media_server_storage._gdrive_connect_state["phase"] == "connected"
    finally:
        await tc.close()


async def test_gdrive_connect_poll_pending_then_success(
    db: ClipDatabase,
    hold_back_task: HoldBackTask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pending result is the ordinary answer for every tick before the
    user finishes signing in — the one status that falls through every
    terminal check and goes round the loop again."""
    monkeypatch.setattr(
        media_server_storage, "_gdrive_connect_state", {"phase": "idle"}
    )
    info = DeviceFlowInfo(
        device_code="dc1",
        user_code="ABCD-1234",
        verification_url="https://google.com/device",
        expires_in=1800,
        interval=5,
    )
    gdrive_client = _make_gdrive_client_mock(is_configured=True, device_flow_info=info)
    gdrive_client.poll_once_for_token = AsyncMock(
        side_effect=[
            TokenPollResult(status="pending"),
            TokenPollResult(status="pending"),
            TokenPollResult(status="success"),
        ]
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        with hold_back_task("_poll_for_token") as captured:
            await tc.post("/api/storage/gdrive/connect")
        with patch("asyncio.sleep", AsyncMock()) as sleep_mock:
            _ = await captured[0]
        assert gdrive_client.poll_once_for_token.await_count == 3
        # The interval is only backed off by slow_down — pending keeps it flat.
        assert {c.args[0] for c in sleep_mock.await_args_list} == {5}
        assert media_server_storage._gdrive_connect_state["phase"] == "connected"
    finally:
        await tc.close()


async def test_gdrive_connect_poll_gives_up_after_deadline_with_no_terminal_result(
    db: ClipDatabase,
    hold_back_task: HoldBackTask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the deadline is already passed before the loop's first check (a
    code_code that expired faster than expected, or a slow first tick), the
    poll loop must still terminate into "expired" rather than spin forever."""
    monkeypatch.setattr(
        media_server_storage, "_gdrive_connect_state", {"phase": "idle"}
    )
    info = DeviceFlowInfo(
        device_code="dc1",
        user_code="ABCD-1234",
        verification_url="https://google.com/device",
        expires_in=1800,
        interval=5,
    )
    gdrive_client = _make_gdrive_client_mock(is_configured=True, device_flow_info=info)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        with hold_back_task("_poll_for_token") as captured:
            await tc.post("/api/storage/gdrive/connect")
        # First call computes deadline = 0 + 1800; second call (the while
        # condition) sees 99999, which is already past it — the loop body
        # (and its asyncio.sleep/poll call) never runs at all.
        with patch("time.monotonic", side_effect=[0, 99999]):
            _ = await captured[0]
        assert media_server_storage._gdrive_connect_state == {"phase": "expired"}
        gdrive_client.poll_once_for_token.assert_not_awaited()
    finally:
        await tc.close()


async def test_gdrive_connect_status_returns_shared_state(
    db: ClipDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        media_server_storage,
        "_gdrive_connect_state",
        {"phase": "connected", "account_email": "me@example.com"},
    )
    server = MediaServer(db=db, port=0)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/storage/gdrive/connect-status")
        data = await resp.json()
        assert data["phase"] == "connected"
    finally:
        await tc.close()


async def test_gdrive_disconnect_not_configured_returns_503(client: TestClient) -> None:
    resp = await client.post("/api/storage/gdrive/disconnect")
    assert resp.status == 503


async def test_gdrive_disconnect_clears_state(
    db: ClipDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        media_server_storage,
        "_gdrive_connect_state",
        {"phase": "connected", "account_email": "me@example.com"},
    )
    gdrive_client = _make_gdrive_client_mock(connected=True)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/disconnect")
        assert resp.status == 200
        assert (await resp.json())["disconnected"] is True
        gdrive_client.disconnect.assert_awaited_once()
        assert media_server_storage._gdrive_connect_state == {"phase": "idle"}
    finally:
        await tc.close()


async def test_gdrive_quota_not_connected(client: TestClient) -> None:
    resp = await client.get("/api/storage/gdrive/quota")
    data = await resp.json()
    assert data["available"] is False


async def test_gdrive_quota_available(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock(
        connected=True, quota=DriveQuota(limit=1000, usage=250, usage_in_drive=200)
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/storage/gdrive/quota")
        data = await resp.json()
        assert data == {
            "available": True,
            "limit": 1000,
            "usage": 250,
            "usage_in_drive": 200,
        }
    finally:
        await tc.close()


async def test_gdrive_quota_none_from_client_returns_unavailable(
    db: ClipDatabase,
) -> None:
    gdrive_client = _make_gdrive_client_mock(connected=True, quota=None)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/storage/gdrive/quota")
        assert (await resp.json())["available"] is False
    finally:
        await tc.close()


async def test_gdrive_queue_status_no_queue_configured(client: TestClient) -> None:
    resp = await client.get("/api/storage/gdrive/queue")
    data = await resp.json()
    assert data == {
        "connected": False,
        "uploads_paused": False,
        "pause_reason": "",
        "hold_off_reason": "",
        "hold_off_seconds": 0,
        "limit_reached": False,
        "pending": 0,
        "processing": 0,
        "completed": 0,
        "failed": 0,
    }


async def test_gdrive_queue_status_reflects_queue(db: ClipDatabase) -> None:
    gdrive_queue = MagicMock(spec=GDriveUploadQueue)
    gdrive_queue.get_queue_status = AsyncMock(
        return_value={
            "connected": True,
            "pending": 2,
            "processing": 0,
            "completed": 5,
            "failed": 1,
        }
    )
    server = MediaServer(db=db, port=0, gdrive_queue=gdrive_queue)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/storage/gdrive/queue")
        data = await resp.json()
        assert data["pending"] == 2
        assert data["completed"] == 5
    finally:
        await tc.close()


async def test_gdrive_folders_no_client_returns_empty(client: TestClient) -> None:
    resp = await client.get("/api/storage/gdrive/folders")
    assert (await resp.json()) == {"folders": []}


async def test_gdrive_folders_lists_and_defaults_to_root(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock(
        folders=[
            DriveFolder(
                id="f1", name="Blink Clips", modified_time="2026-01-01T00:00:00Z"
            )
        ]
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/storage/gdrive/folders")
        data = await resp.json()
        assert data["folders"] == [
            {"id": "f1", "name": "Blink Clips", "modified_time": "2026-01-01T00:00:00Z"}
        ]
        gdrive_client.list_folders.assert_awaited_once_with("root")
    finally:
        await tc.close()


async def test_gdrive_folders_passes_parent_id(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock(folders=[])
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        await tc.get("/api/storage/gdrive/folders?parent_id=parent-xyz")
        gdrive_client.list_folders.assert_awaited_once_with("parent-xyz")
    finally:
        await tc.close()


async def test_gdrive_folders_that_could_not_be_read_are_an_error(
    db: ClipDatabase,
) -> None:
    """An empty list would tell the person their Drive has no folders."""
    gdrive_client = _make_gdrive_client_mock()
    gdrive_client.list_folders = AsyncMock(return_value=None)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/storage/gdrive/folders")
        assert resp.status == 502
    finally:
        await tc.close()


async def test_gdrive_create_folder_not_configured_returns_503(
    client: TestClient,
) -> None:
    resp = await client.post("/api/storage/gdrive/folders", json={"name": "New Folder"})
    assert resp.status == 503


async def test_gdrive_create_folder_missing_name_returns_400(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock()
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/folders", json={"name": "  "})
        assert resp.status == 400
    finally:
        await tc.close()


async def test_gdrive_create_folder_invalid_json_returns_400(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock()
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/folders", data="not json")
        assert resp.status == 400
    finally:
        await tc.close()


async def test_gdrive_create_folder_success(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock(
        created_folder=DriveFolder(
            id="f-new", name="New Folder", modified_time="2026-01-01T00:00:00Z"
        )
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/storage/gdrive/folders",
            json={"name": "New Folder", "parent_id": "parent-1"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["id"] == "f-new"
        gdrive_client.create_folder.assert_awaited_once_with("New Folder", "parent-1")
    finally:
        await tc.close()


async def test_gdrive_create_folder_failure_returns_502(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock(created_folder=None)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/folders", json={"name": "New Folder"})
        assert resp.status == 502
    finally:
        await tc.close()


async def test_gdrive_select_folder_not_configured_returns_503(
    client: TestClient,
) -> None:
    resp = await client.put("/api/storage/gdrive/folder", json={"folder_id": "f1"})
    assert resp.status == 503


async def test_gdrive_select_folder_missing_folder_id_returns_400(
    db: ClipDatabase,
) -> None:
    gdrive_client = _make_gdrive_client_mock()
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.put("/api/storage/gdrive/folder", json={})
        assert resp.status == 400
    finally:
        await tc.close()


async def test_gdrive_select_folder_invalid_json_returns_400(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock()
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.put("/api/storage/gdrive/folder", data="not json")
        assert resp.status == 400
    finally:
        await tc.close()


async def test_gdrive_select_folder_saves(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock()
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.put(
            "/api/storage/gdrive/folder",
            json={"folder_id": "f1", "folder_name": "Blink Clips"},
        )
        assert resp.status == 200
        gdrive_client.select_folder.assert_called_once_with("f1", "Blink Clips")
    finally:
        await tc.close()


async def test_gdrive_backup_now_not_configured_returns_503(client: TestClient) -> None:
    resp = await client.post("/api/storage/gdrive/backup-now")
    assert resp.status == 503


async def test_gdrive_backup_now_enqueues_pending_clips(db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("archived-bn1"))
    await db.mark_archived("archived-bn1", "/archives/2024-06.zip")
    gdrive_client = _make_gdrive_client_mock(backup_policy="archived_only")
    gdrive_queue = MagicMock(spec=GDriveUploadQueue)
    gdrive_queue.enqueue = AsyncMock()
    server = MediaServer(
        db=db, port=0, gdrive_client=gdrive_client, gdrive_queue=gdrive_queue
    )
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/backup-now")
        assert resp.status == 200
        data = await resp.json()
        assert data["enqueued"] == 1
        gdrive_queue.enqueue.assert_awaited_once()
    finally:
        await tc.close()


async def test_gdrive_backup_now_reports_only_actually_queued_clips(
    db: ClipDatabase,
) -> None:
    """The core bug: len(pending) used to be reported unconditionally, even
    for clips enqueue() silently no-op'd on (already pending/processing/
    completed) — this asserts the count reflects real work done."""
    await db.add_clip(_make_clip("archived-bn1"))
    await db.mark_archived("archived-bn1", "/archives/2024-06.zip")
    await db.add_clip(_make_clip("archived-bn2"))
    await db.mark_archived("archived-bn2", "/archives/2024-06.zip")
    gdrive_client = _make_gdrive_client_mock(backup_policy="archived_only")
    gdrive_queue = MagicMock(spec=GDriveUploadQueue)
    # First clip actually queues; second is a no-op (e.g. already processing).
    gdrive_queue.enqueue = AsyncMock(side_effect=[True, False])
    server = MediaServer(
        db=db, port=0, gdrive_client=gdrive_client, gdrive_queue=gdrive_queue
    )
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/backup-now")
        data = await resp.json()
        assert data["enqueued"] == 1
        assert gdrive_queue.enqueue.await_count == 2
    finally:
        await tc.close()


# ------------------------------------------------------------------
# Storage tab: Run Archiving Now
# ------------------------------------------------------------------


async def test_archive_run_now_not_configured_returns_503(client: TestClient) -> None:
    resp = await client.post("/api/storage/archive/run-now")
    assert resp.status == 503


async def test_archive_run_now_returns_archived_count(db: ClipDatabase) -> None:
    archiver = MagicMock(spec=ClipArchiver)
    archiver.run = AsyncMock(return_value=[{"id": "c1"}, {"id": "c2"}])
    server = MediaServer(db=db, port=0, archiver=archiver)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/archive/run-now")
        assert resp.status == 200
        data = await resp.json()
        assert data["archived"] == 2
        archiver.run.assert_awaited_once()
    finally:
        await tc.close()


@pytest.mark.parametrize("policy", ["archived_only", "all_clips"])
async def test_archive_run_now_queues_the_archived_clips_for_drive(
    db: ClipDatabase, policy: str
) -> None:
    archiver = MagicMock(spec=ClipArchiver)
    archiver.run = AsyncMock(return_value=[{"id": "c1"}, {"id": "c2"}])
    gdrive_queue = MagicMock(spec=GDriveUploadQueue)
    gdrive_queue.enqueue = AsyncMock()
    server = MediaServer(
        db=db,
        port=0,
        archiver=archiver,
        gdrive_client=_make_gdrive_client_mock(backup_policy=policy),
        gdrive_queue=gdrive_queue,
    )
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/archive/run-now")
        assert resp.status == 200
    finally:
        await tc.close()

    assert gdrive_queue.enqueue.await_args_list == [
        call({"id": "c1"}),
        call({"id": "c2"}),
    ]


async def test_archive_run_now_succeeds_when_queueing_fails(
    db: ClipDatabase, caplog
) -> None:
    archiver = MagicMock(spec=ClipArchiver)
    archiver.run = AsyncMock(return_value=[{"id": "c1"}, {"id": "c2"}])
    gdrive_queue = MagicMock(spec=GDriveUploadQueue)
    gdrive_queue.enqueue = AsyncMock(side_effect=[OSError("down"), True])
    server = MediaServer(db=db, port=0, archiver=archiver, gdrive_queue=gdrive_queue)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/archive/run-now")
        assert resp.status == 200
        assert (await resp.json())["archived"] == 2
    finally:
        await tc.close()

    assert gdrive_queue.enqueue.await_count == 2
    assert "Could not queue clip c1" in caplog.text


async def test_archive_run_now_zero_when_nothing_eligible(db: ClipDatabase) -> None:
    archiver = MagicMock(spec=ClipArchiver)
    archiver.run = AsyncMock(return_value=[])
    server = MediaServer(db=db, port=0, archiver=archiver)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/archive/run-now")
        data = await resp.json()
        assert data["archived"] == 0
    finally:
        await tc.close()


# ------------------------------------------------------------------
# Storage tab: failed Google Drive uploads (list + retry)
# ------------------------------------------------------------------


async def test_gdrive_queue_failed_empty(client: TestClient) -> None:
    resp = await client.get("/api/storage/gdrive/queue/failed")
    assert resp.status == 200
    assert await resp.json() == {"items": [], "total": 0}


async def test_gdrive_queue_failed_lists_error_details(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("c1"))
    await db.enqueue_for_gdrive_upload("c1", "Front Door", "/c1.mp4")
    await db.update_gdrive_queue_status("c1", "failed", error="quota exceeded")

    resp = await client.get("/api/storage/gdrive/queue/failed")
    data = await resp.json()
    assert data["total"] == 1
    assert len(data["items"]) == 1
    assert data["items"][0]["clip_id"] == "c1"
    assert data["items"][0]["error_message"] == "quota exceeded"


async def test_gdrive_queue_failed_works_without_gdrive_client_configured(
    client: TestClient,
) -> None:
    """Unlike most Storage-tab Drive routes, this one only needs self._db —
    a failed row is still worth seeing/retrying while currently disconnected."""
    resp = await client.get("/api/storage/gdrive/queue/failed")
    assert resp.status == 200


# ---------------------------------------------------------------------------
# Inputs the database or the file system cannot take are the caller's error
# ---------------------------------------------------------------------------


async def test_a_nul_byte_in_an_export_request_is_a_400(client: TestClient) -> None:
    resp = await client.post("/api/clips/export-zip", json={"ids": ["a\x00b"]})
    assert resp.status == 400
    assert await resp.text() == "Request contains an invalid null byte"


async def test_a_very_long_camera_name_has_no_asset_snapshot(
    client: TestClient,
) -> None:
    resp = await client.get(f"/api/assets/snapshot/{'x' * 600}")
    assert resp.status == 404


@pytest.mark.parametrize(
    "route",
    ["/api/storage/gdrive/retry", "/api/storage/gdrive/queue/failed/clear"],
)
async def test_a_nul_byte_in_a_drive_clip_id_is_a_400(
    client: TestClient, route: str
) -> None:
    resp = await client.post(route, json={"clip_id": "a\x00b"})
    assert resp.status == 400


# A JSON body can spell half a surrogate pair, which UTF-8 cannot encode.
_HALF_A_CHARACTER = "a\ud800b"


@pytest.mark.parametrize(
    ("method", "route", "body"),
    [
        ("POST", "/api/storage/gdrive/retry", {"clip_id": _HALF_A_CHARACTER}),
        (
            "POST",
            "/api/storage/gdrive/queue/failed/clear",
            {"clip_id": _HALF_A_CHARACTER},
        ),
        ("PATCH", "/api/assistant/chats/abc", {"title": _HALF_A_CHARACTER}),
        ("DELETE", "/api/ai/faces/people", {"name": _HALF_A_CHARACTER}),
        (
            "PATCH",
            "/api/ai/faces/people",
            {"name": _HALF_A_CHARACTER, "approved": True},
        ),
    ],
)
async def test_a_body_that_is_not_real_text_is_a_400(
    client: TestClient, method: str, route: str, body: dict[str, Any]
) -> None:
    resp = await client.request(method, route, json=body)
    assert resp.status == 400
    assert await resp.text() == "Request contains invalid text"


async def test_retrying_a_clip_id_that_is_not_real_text_is_a_400(
    db: ClipDatabase,
) -> None:
    server = MediaServer(db=db, port=0, analyzer=_make_analyzer())
    async with TestClient(TestServer(server._build_app())) as tc:
        resp = await tc.post("/api/ai/queue/retry", json={"clip_id": _HALF_A_CHARACTER})
        assert resp.status == 400


async def test_a_wrong_kind_of_value_from_our_own_code_is_still_a_server_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only unencodable text is the caller's fault; any other DataError is a bug."""

    async def broken(*_args: Any) -> None:
        raise asyncpg.DataError("invalid input for query argument $1")

    monkeypatch.setattr(ClipDatabase, "delete_face_enrollments_by_name", broken)
    resp = await client.delete("/api/ai/faces/people", json={"name": "Sam"})
    assert resp.status == 500


async def test_gdrive_retry_one_clip(client: TestClient, db: ClipDatabase) -> None:
    await db.add_clip(_make_clip("c1"))
    await db.add_clip(_make_clip("c2"))
    await db.enqueue_for_gdrive_upload("c1", "A", "/c1.mp4")
    await db.enqueue_for_gdrive_upload("c2", "B", "/c2.mp4")
    await db.update_gdrive_queue_status("c1", "failed", error="e1")
    await db.update_gdrive_queue_status("c2", "failed", error="e2")

    resp = await client.post("/api/storage/gdrive/retry", json={"clip_id": "c1"})
    assert resp.status == 200
    data = await resp.json()
    assert data["retried"] == 1
    counts = await db.get_gdrive_queue_counts()
    assert counts["pending"] == 1
    assert counts["failed"] == 1


async def test_gdrive_retry_all_with_no_body(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("c1"))
    await db.add_clip(_make_clip("c2"))
    await db.enqueue_for_gdrive_upload("c1", "A", "/c1.mp4")
    await db.enqueue_for_gdrive_upload("c2", "B", "/c2.mp4")
    await db.update_gdrive_queue_status("c1", "failed", error="e1")
    await db.update_gdrive_queue_status("c2", "failed", error="e2")

    resp = await client.post("/api/storage/gdrive/retry")
    assert resp.status == 200
    data = await resp.json()
    assert data["retried"] == 2


async def test_gdrive_retry_invalid_json_still_retries_all(
    client: TestClient, db: ClipDatabase
) -> None:
    """The body is optional — malformed JSON must not 400, just fall back
    to "no clip_id specified" (retry everything failed)."""
    await db.add_clip(_make_clip("c1"))
    await db.enqueue_for_gdrive_upload("c1", "A", "/c1.mp4")
    await db.update_gdrive_queue_status("c1", "failed", error="e1")

    resp = await client.post("/api/storage/gdrive/retry", data="not json")
    assert resp.status == 200
    data = await resp.json()
    assert data["retried"] == 1


async def test_gdrive_queue_failed_pages(client: TestClient, db: ClipDatabase) -> None:
    """A spell of Drive being unreachable fails every queued clip at once,
    so the page on screen is not the size of the problem — hence `total`."""
    for i in range(8):
        clip_id = f"c{i}"
        await db.add_clip(_make_clip(clip_id))
        await db.enqueue_for_gdrive_upload(clip_id, "Front Door", f"/{clip_id}.mp4")
        await db.update_gdrive_queue_status(clip_id, "failed", error="quota exceeded")

    resp = await client.get("/api/storage/gdrive/queue/failed?limit=3&offset=3")
    data = await resp.json()

    assert len(data["items"]) == 3
    assert data["total"] == 8


async def test_gdrive_clear_failed_one(client: TestClient, db: ClipDatabase) -> None:
    for clip_id in ("c1", "c2"):
        await db.add_clip(_make_clip(clip_id))
        await db.enqueue_for_gdrive_upload(clip_id, "A", f"/{clip_id}.mp4")
        await db.update_gdrive_queue_status(clip_id, "failed", error="e")

    resp = await client.post(
        "/api/storage/gdrive/queue/failed/clear", json={"clip_id": "c1"}
    )

    assert resp.status == 200
    assert (await resp.json())["cleared"] == 1
    assert (await db.get_gdrive_queue_counts())["failed"] == 1


async def test_gdrive_clear_failed_all_with_no_body(
    client: TestClient, db: ClipDatabase
) -> None:
    """Same optional-body contract as retry: no body means "all of them",
    not a 400."""
    for clip_id in ("c1", "c2"):
        await db.add_clip(_make_clip(clip_id))
        await db.enqueue_for_gdrive_upload(clip_id, "A", f"/{clip_id}.mp4")
        await db.update_gdrive_queue_status(clip_id, "failed", error="e")

    resp = await client.post("/api/storage/gdrive/queue/failed/clear")

    assert resp.status == 200
    assert (await resp.json())["cleared"] == 2
    assert (await db.get_gdrive_queue_counts())["failed"] == 0


async def test_gdrive_clear_failed_invalid_json_clears_all(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("c1"))
    await db.enqueue_for_gdrive_upload("c1", "A", "/c1.mp4")
    await db.update_gdrive_queue_status("c1", "failed", error="e")

    resp = await client.post("/api/storage/gdrive/queue/failed/clear", data="not json")

    assert resp.status == 200
    assert (await resp.json())["cleared"] == 1


async def test_gdrive_pause_not_configured_returns_503(client: TestClient) -> None:
    resp = await client.post("/api/storage/gdrive/pause", json={"paused": True})
    assert resp.status == 503


async def test_gdrive_pause_and_resume(db: ClipDatabase) -> None:
    """Pausing used to mean disconnecting, which throws away the OAuth
    tokens and the chosen backup folder to achieve it."""
    gdrive_client = _make_gdrive_client_mock(is_configured=True, connected=True)
    gdrive_queue = MagicMock(spec=GDriveUploadQueue)
    gdrive_queue.resume = MagicMock()
    server = MediaServer(
        db=db, port=0, gdrive_client=gdrive_client, gdrive_queue=gdrive_queue
    )
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/pause", json={"paused": True})
        assert (await resp.json())["paused"] is True
        gdrive_client.set_uploads_paused.assert_called_once_with(True)
        # Pausing must not clear a hold-off — only resuming does.
        gdrive_queue.resume.assert_not_called()

        resp = await tc.post("/api/storage/gdrive/pause", json={"paused": False})
        assert (await resp.json())["paused"] is False
        for body in ({}, {"paused": "no"}):
            resp = await tc.post("/api/storage/gdrive/pause", json=body)
            assert resp.status == 400
        gdrive_client.set_uploads_paused.assert_called_with(False)
        # Someone pressing Resume has usually just fixed whatever caused
        # the queue to hold off, so it should not sit out the rest of it.
        gdrive_queue.resume.assert_called_once()
    finally:
        await tc.close()


async def test_gdrive_status_reports_why_the_queue_paused_itself(
    db: ClipDatabase,
) -> None:
    """So the Storage tab can explain a stalled queue rather than leaving it
    looking broken."""
    gdrive_client = _make_gdrive_client_mock(
        is_configured=True,
        connected=True,
        uploads_paused=True,
        pause_reason="Google Drive storage quota exceeded",
    )
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        data = await (await tc.get("/api/storage/gdrive/status")).json()
        assert data["uploads_paused"] is True
        assert data["pause_reason"] == "Google Drive storage quota exceeded"
    finally:
        await tc.close()


async def test_gdrive_pause_write_failure_returns_500(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock(is_configured=True)
    gdrive_client.set_uploads_paused = MagicMock(side_effect=OSError("disk full"))
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/pause", json={"paused": True})
        assert resp.status == 500
    finally:
        await tc.close()


async def test_gdrive_pause_without_a_queue_still_saves(db: ClipDatabase) -> None:
    """Resuming with no queue wired up (web-only mode) must not blow up on
    the queue.resume() call."""
    gdrive_client = _make_gdrive_client_mock(is_configured=True)
    server = MediaServer(db=db, port=0, gdrive_client=gdrive_client)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/pause", json={"paused": False})
        assert resp.status == 200
        gdrive_client.set_uploads_paused.assert_called_once_with(False)
    finally:
        await tc.close()


async def test_gdrive_retry_clears_the_hold_off(db: ClipDatabase) -> None:
    """Waiting out the rest of an hour-long hold-off that is no longer true
    would look exactly like the Retry button not working."""
    await db.add_clip(_make_clip("c1"))
    await db.enqueue_for_gdrive_upload("c1", "A", "/c1.mp4")
    await db.update_gdrive_queue_status("c1", "failed", error="e")
    gdrive_queue = MagicMock(spec=GDriveUploadQueue)
    gdrive_queue.resume = MagicMock()
    server = MediaServer(db=db, port=0, gdrive_queue=gdrive_queue)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/retry")
        assert (await resp.json())["retried"] == 1
        gdrive_queue.resume.assert_called_once()
    finally:
        await tc.close()


async def test_gdrive_upload_not_configured_returns_503(client: TestClient) -> None:
    resp = await client.post("/api/storage/gdrive/upload", json={"clip_ids": ["c1"]})
    assert resp.status == 503


async def test_gdrive_upload_invalid_json_returns_400(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock()
    gdrive_queue = MagicMock(spec=GDriveUploadQueue)
    server = MediaServer(
        db=db, port=0, gdrive_client=gdrive_client, gdrive_queue=gdrive_queue
    )
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/upload", data="not json")
        assert resp.status == 400
    finally:
        await tc.close()


async def test_gdrive_upload_missing_clip_ids_returns_400(db: ClipDatabase) -> None:
    gdrive_client = _make_gdrive_client_mock()
    gdrive_queue = MagicMock(spec=GDriveUploadQueue)
    server = MediaServer(
        db=db, port=0, gdrive_client=gdrive_client, gdrive_queue=gdrive_queue
    )
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/storage/gdrive/upload", json={"clip_ids": []})
        assert resp.status == 400
    finally:
        await tc.close()


async def test_gdrive_upload_enqueues_existing_clips_with_folder(
    db: ClipDatabase,
) -> None:
    await db.add_clip(_make_clip("up1"))
    await db.add_clip(_make_clip("up2"))
    gdrive_client = _make_gdrive_client_mock()
    gdrive_queue = MagicMock(spec=GDriveUploadQueue)
    gdrive_queue.enqueue = AsyncMock()
    server = MediaServer(
        db=db, port=0, gdrive_client=gdrive_client, gdrive_queue=gdrive_queue
    )
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/storage/gdrive/upload",
            json={"clip_ids": ["up1", "up2", "ghost"], "folder_id": "f1"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["enqueued"] == 2  # "ghost" doesn't exist, skipped
        assert gdrive_queue.enqueue.await_count == 2
        for queued in gdrive_queue.enqueue.call_args_list:
            assert queued.kwargs["folder_id"] == "f1"
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# Live View — /api/liveview/*
# ---------------------------------------------------------------------------


def _make_live_view(**kwargs) -> MagicMock:
    """A MagicMock standing in for a LiveViewManager instance.

    live_view.py's own internals are already covered end-to-end by
    tests/test_live_view.py — these tests only exercise the HTTP layer
    (routing, status codes, request/response shapes), matching how
    analyzer/gdrive_client are already mocked rather than real elsewhere in
    this file.
    """
    lv = MagicMock()
    lv.list_cameras.return_value = kwargs.get("cameras", [])
    lv.get_status.return_value = kwargs.get("status", LiveViewStatus(active=False))
    lv.start_session = AsyncMock(
        return_value=kwargs.get("start_result", LiveViewStatus(active=False)),
        side_effect=kwargs.get("start_side_effect"),
    )
    lv.stop_session = AsyncMock(return_value=kwargs.get("stopped", True))
    lv.heartbeat.return_value = kwargs.get("heartbeat_ok", True)
    lv.get_hls_dir.return_value = kwargs.get("hls_dir")
    return lv


async def test_liveview_cameras_unavailable_without_manager(
    client: TestClient,
) -> None:
    resp = await client.get("/api/liveview/cameras")
    assert resp.status == 503


async def test_liveview_status_unavailable_without_manager(
    client: TestClient,
) -> None:
    resp = await client.get("/api/liveview/status")
    assert resp.status == 503


async def test_liveview_start_unavailable_without_manager(
    client: TestClient,
) -> None:
    resp = await client.post("/api/liveview/start", json={"camera": "Front Door"})
    assert resp.status == 503


async def test_liveview_stop_unavailable_without_manager(client: TestClient) -> None:
    resp = await client.post("/api/liveview/stop", json={})
    assert resp.status == 503


async def test_liveview_heartbeat_unavailable_without_manager(
    client: TestClient,
) -> None:
    resp = await client.post("/api/liveview/heartbeat", json={"session_id": "abc"})
    assert resp.status == 503


async def test_liveview_hls_file_unavailable_without_manager(
    client: TestClient,
) -> None:
    resp = await client.get("/api/liveview/hls/abc/stream.m3u8")
    assert resp.status == 503


async def test_liveview_cameras_returns_list(db: ClipDatabase) -> None:
    live_view = _make_live_view(cameras=["Front Door", "Backyard"])
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/liveview/cameras")
        assert resp.status == 200
        assert (await resp.json())["cameras"] == ["Front Door", "Backyard"]
    finally:
        await tc.close()


async def test_liveview_status_returns_snapshot(db: ClipDatabase) -> None:
    status = LiveViewStatus(
        active=True, session_id="s1", camera="Front Door", state="live"
    )
    live_view = _make_live_view(status=status)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/liveview/status")
        assert resp.status == 200
        data = await resp.json()
        assert data["active"] is True
        assert data["session_id"] == "s1"
        assert data["camera"] == "Front Door"
        assert data["state"] == "live"
    finally:
        await tc.close()


async def test_liveview_start_missing_camera_field(db: ClipDatabase) -> None:
    live_view = _make_live_view()
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/start", json={"camera": ""})
        assert resp.status == 400
        resp2 = await tc.post("/api/liveview/start", json={})
        assert resp2.status == 400
        live_view.start_session.assert_not_awaited()
    finally:
        await tc.close()


async def test_liveview_start_invalid_json(db: ClipDatabase) -> None:
    live_view = _make_live_view()
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/liveview/start",
            data="not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 400
    finally:
        await tc.close()


async def test_liveview_start_happy_path(db: ClipDatabase) -> None:
    result = LiveViewStatus(
        active=True, session_id="s1", camera="Front Door", state="starting"
    )
    live_view = _make_live_view(start_result=result)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/start", json={"camera": "Front Door"})
        assert resp.status == 200
        data = await resp.json()
        assert data["session_id"] == "s1"
        assert data["state"] == "starting"
        live_view.start_session.assert_awaited_once_with("Front Door")
    finally:
        await tc.close()


async def test_liveview_start_camera_not_found(db: ClipDatabase) -> None:
    live_view = _make_live_view(start_side_effect=CameraNotFoundError("Nonexistent"))
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/start", json={"camera": "Nonexistent"})
        assert resp.status == 404
    finally:
        await tc.close()


async def test_liveview_start_blink_reconnecting(db: ClipDatabase) -> None:
    live_view = _make_live_view(start_side_effect=TokenRefreshFailed("expired"))
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/start", json={"camera": "Front Door"})
        assert resp.status == 503
        assert "reconnecting" in (await resp.text()).lower()
    finally:
        await tc.close()


async def test_liveview_start_generic_live_view_error(db: ClipDatabase) -> None:
    live_view = _make_live_view(
        start_side_effect=LiveViewError("ffmpeg is not available on this system.")
    )
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/start", json={"camera": "Front Door"})
        assert resp.status == 502
        assert "ffmpeg" in (await resp.text()).lower()
    finally:
        await tc.close()


async def test_liveview_start_error_text_is_only_ever_the_add_ons_own(
    db: ClipDatabase,
) -> None:
    """A LiveViewError carrying anything but a sentence the add-on wrote
    (a library's own text, a path) is answered with a fixed sentence."""
    live_view = _make_live_view(
        start_side_effect=LiveViewError("/data/auth_credentials.json: boom")
    )
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/start", json={"camera": "Front Door"})
        assert resp.status == 502
        text = await resp.text()
        assert "auth_credentials" not in text
        assert text == "Could not start live view. The add-on log has the details."
    finally:
        await tc.close()


async def test_liveview_stop_returns_stopped_true(db: ClipDatabase) -> None:
    live_view = _make_live_view(stopped=True)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/stop", json={"session_id": "s1"})
        assert resp.status == 200
        assert (await resp.json())["stopped"] is True
        live_view.stop_session.assert_awaited_once_with("s1")
    finally:
        await tc.close()


async def test_liveview_stop_returns_stopped_false(db: ClipDatabase) -> None:
    live_view = _make_live_view(stopped=False)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/stop", json={})
        assert resp.status == 200
        assert (await resp.json())["stopped"] is False
        live_view.stop_session.assert_awaited_once_with(None)
    finally:
        await tc.close()


async def test_liveview_stop_lenient_on_missing_body(db: ClipDatabase) -> None:
    live_view = _make_live_view(stopped=True)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/stop")
        assert resp.status == 200
        assert (await resp.json())["stopped"] is True
        live_view.stop_session.assert_awaited_once_with(None)
    finally:
        await tc.close()


async def test_liveview_heartbeat_missing_session_id(db: ClipDatabase) -> None:
    live_view = _make_live_view()
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/heartbeat", json={})
        assert resp.status == 400
    finally:
        await tc.close()


async def test_liveview_heartbeat_invalid_json_body(db: ClipDatabase) -> None:
    live_view = _make_live_view()
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/liveview/heartbeat",
            data="not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 400
    finally:
        await tc.close()


async def test_liveview_heartbeat_ok_true(db: ClipDatabase) -> None:
    live_view = _make_live_view(heartbeat_ok=True)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/heartbeat", json={"session_id": "s1"})
        assert resp.status == 200
        assert (await resp.json())["ok"] is True
        live_view.heartbeat.assert_called_once_with("s1")
    finally:
        await tc.close()


async def test_liveview_heartbeat_ok_false_for_stale(db: ClipDatabase) -> None:
    live_view = _make_live_view(heartbeat_ok=False)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/liveview/heartbeat", json={"session_id": "stale"})
        assert resp.status == 200
        assert (await resp.json())["ok"] is False
    finally:
        await tc.close()


async def test_liveview_hls_serves_playlist_with_correct_headers(
    db: ClipDatabase, tmp_path: Path
) -> None:
    (tmp_path / "stream.m3u8").write_text("#EXTM3U\n")
    live_view = _make_live_view(hls_dir=tmp_path)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/liveview/hls/s1/stream.m3u8")
        assert resp.status == 200
        assert resp.headers["Content-Type"] == "application/vnd.apple.mpegurl"
        assert resp.headers["Cache-Control"] == "no-store"
        assert await resp.text() == "#EXTM3U\n"
    finally:
        await tc.close()


async def test_liveview_hls_serves_segment_with_correct_content_type(
    db: ClipDatabase, tmp_path: Path
) -> None:
    (tmp_path / "seg_00001.ts").write_bytes(b"\x47fake-ts-data")
    live_view = _make_live_view(hls_dir=tmp_path)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/liveview/hls/s1/seg_00001.ts")
        assert resp.status == 200
        assert resp.headers["Content-Type"] == "video/mp2t"
        assert resp.headers["Cache-Control"] == "no-store"
    finally:
        await tc.close()


async def test_liveview_hls_unknown_session_returns_404(db: ClipDatabase) -> None:
    live_view = _make_live_view(hls_dir=None)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/liveview/hls/unknown/stream.m3u8")
        assert resp.status == 404
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# Sync Module tab
# ---------------------------------------------------------------------------


def _make_sync_module_snapshot() -> list[dict]:
    return [
        {
            "name": "Home",
            "network_id": 12345,
            "serial": "ABCDEF123",
            "version": "2.13.30",
            "status": "online",
            "online": True,
            "armed": True,
            "region_id": "u001",
            "local_storage": False,
            "cameras": [
                {
                    "name": "Front Door",
                    "armed": True,
                    "online": True,
                    "battery_state": "ok",
                    "battery_level": 3,
                    "wifi_strength": -55,
                    "type": "catalina",
                }
            ],
        }
    ]


async def test_sync_modules_get_empty_without_snapshot_callable(
    client: TestClient,
) -> None:
    resp = await client.get("/api/sync-modules")
    assert resp.status == 200
    assert await resp.json() == []


async def test_sync_modules_get_returns_snapshot(db: ClipDatabase) -> None:
    snapshot = _make_sync_module_snapshot()
    server = MediaServer(db=db, port=0, get_sync_module_snapshot=lambda: snapshot)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/sync-modules")
        assert resp.status == 200
        assert await resp.json() == snapshot
    finally:
        await tc.close()


async def test_sync_module_arm_unavailable_without_callable(
    client: TestClient,
) -> None:
    resp = await client.post("/api/sync-modules/Home/arm", json={"armed": True})
    assert resp.status == 503


async def test_sync_module_arm_invalid_json(db: ClipDatabase) -> None:
    server = MediaServer(db=db, port=0, arm_sync_module=AsyncMock(return_value=True))
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/sync-modules/Home/arm",
            data="not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 400
    finally:
        await tc.close()


async def test_sync_module_arm_not_found(db: ClipDatabase) -> None:
    arm_sync_module = AsyncMock(return_value=None)
    server = MediaServer(db=db, port=0, arm_sync_module=arm_sync_module)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/sync-modules/Nonexistent/arm", json={"armed": True})
        assert resp.status == 404
    finally:
        await tc.close()


async def test_sync_module_arm_blink_failure(db: ClipDatabase) -> None:
    arm_sync_module = AsyncMock(return_value=False)
    server = MediaServer(db=db, port=0, arm_sync_module=arm_sync_module)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/sync-modules/Home/arm", json={"armed": True})
        assert resp.status == 502
    finally:
        await tc.close()


async def test_sync_module_arm_happy_path(db: ClipDatabase) -> None:
    arm_sync_module = AsyncMock(return_value=True)
    server = MediaServer(db=db, port=0, arm_sync_module=arm_sync_module)
    tc = await _start_server(server)
    try:
        resp = await tc.post("/api/sync-modules/Home/arm", json={"armed": True})
        assert resp.status == 200
        assert await resp.json() == {"armed": True}
        arm_sync_module.assert_awaited_once_with("Home", True)

        resp2 = await tc.post("/api/sync-modules/Home/arm", json={"armed": False})
        assert resp2.status == 200
        assert await resp2.json() == {"armed": False}
        arm_sync_module.assert_awaited_with("Home", False)
    finally:
        await tc.close()


async def test_sync_module_camera_arm_unavailable_without_callable(
    client: TestClient,
) -> None:
    resp = await client.post(
        "/api/sync-modules/cameras/Front Door/arm", json={"armed": True}
    )
    assert resp.status == 503


async def test_sync_module_camera_arm_invalid_json(db: ClipDatabase) -> None:
    server = MediaServer(db=db, port=0, arm_camera=AsyncMock(return_value=True))
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/sync-modules/cameras/Front Door/arm",
            data="not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 400
    finally:
        await tc.close()


async def test_sync_module_camera_arm_not_found(db: ClipDatabase) -> None:
    arm_camera = AsyncMock(return_value=None)
    server = MediaServer(db=db, port=0, arm_camera=arm_camera)
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/sync-modules/cameras/Nonexistent/arm", json={"armed": True}
        )
        assert resp.status == 404
    finally:
        await tc.close()


async def test_sync_module_camera_arm_blink_failure(db: ClipDatabase) -> None:
    arm_camera = AsyncMock(return_value=False)
    server = MediaServer(db=db, port=0, arm_camera=arm_camera)
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/sync-modules/cameras/Front Door/arm", json={"armed": True}
        )
        assert resp.status == 502
    finally:
        await tc.close()


async def test_sync_module_camera_arm_happy_path(db: ClipDatabase) -> None:
    arm_camera = AsyncMock(return_value=True)
    server = MediaServer(db=db, port=0, arm_camera=arm_camera)
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/sync-modules/cameras/Front Door/arm", json={"armed": False}
        )
        assert resp.status == 200
        assert await resp.json() == {"armed": False}
        arm_camera.assert_awaited_once_with("Front Door", False)
    finally:
        await tc.close()


@pytest.mark.parametrize(
    "path", ["/api/sync-modules/Home/arm", "/api/sync-modules/cameras/Front Door/arm"]
)
@pytest.mark.parametrize(
    "body",
    [
        {},
        {"arm": True},
        {"armed": None},
        {"armed": "false"},
        {"armed": "true"},
        {"armed": 0},
        {"armed": 1},
        {"armed": []},
    ],
)
async def test_sync_module_arm_requires_a_real_boolean(
    db: ClipDatabase, path: str, body: dict
) -> None:
    """The body used to go through bool(): a missing or misspelled "armed"
    disarmed the system, and the string "false" armed it."""
    arm = AsyncMock(return_value=True)
    server = MediaServer(db=db, port=0, arm_sync_module=arm, arm_camera=arm)
    tc = await _start_server(server)
    try:
        resp = await tc.post(path, json=body)
        assert resp.status == 400
        assert "true or false" in await resp.text()
        arm.assert_not_awaited()
    finally:
        await tc.close()


async def test_sync_module_arm_passes_the_network_id_on(db: ClipDatabase) -> None:
    arm_sync_module = AsyncMock(return_value=True)
    server = MediaServer(db=db, port=0, arm_sync_module=arm_sync_module)
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/sync-modules/Home/arm", json={"armed": False, "network_id": 12345}
        )
        assert resp.status == 200
        arm_sync_module.assert_awaited_once_with("Home", False, network_id="12345")
    finally:
        await tc.close()


async def test_sync_module_camera_arm_passes_the_ids_on(db: ClipDatabase) -> None:
    arm_camera = AsyncMock(return_value=True)
    server = MediaServer(db=db, port=0, arm_camera=arm_camera)
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/sync-modules/cameras/Front Door/arm",
            json={"armed": True, "camera_id": "777", "network_id": "12345"},
        )
        assert resp.status == 200
        arm_camera.assert_awaited_once_with(
            "Front Door", True, camera_id="777", network_id="12345"
        )
    finally:
        await tc.close()


async def test_sync_module_camera_arm_ignores_empty_ids(db: ClipDatabase) -> None:
    """A tab that was handed no id (null) sends none, and gets the by-name
    behavior Home Assistant's own calls rely on."""
    arm_camera = AsyncMock(return_value=True)
    server = MediaServer(db=db, port=0, arm_camera=arm_camera)
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/sync-modules/cameras/Front Door/arm",
            json={"armed": True, "camera_id": None, "network_id": ""},
        )
        assert resp.status == 200
        arm_camera.assert_awaited_once_with("Front Door", True)
    finally:
        await tc.close()


@pytest.mark.parametrize("bad", [True, ["11"], {"id": 11}, 1.5])
async def test_sync_module_camera_arm_rejects_a_malformed_id(
    db: ClipDatabase, bad: object
) -> None:
    arm_camera = AsyncMock(return_value=True)
    server = MediaServer(db=db, port=0, arm_camera=arm_camera)
    tc = await _start_server(server)
    try:
        resp = await tc.post(
            "/api/sync-modules/cameras/Front Door/arm",
            json={"armed": True, "camera_id": bad},
        )
        assert resp.status == 400
        assert "camera_id" in await resp.text()
        arm_camera.assert_not_awaited()
    finally:
        await tc.close()


@pytest.mark.parametrize(
    "filename",
    [
        "..%2Fsecret.txt",
        "seg_1.ts",  # wrong digit count
        "stream.m3u9",  # wrong extension
        "stream.m3u8.bak",
        "seg_00001.ts.bak",
    ],
)
async def test_liveview_hls_rejects_non_allowlisted_filenames(
    db: ClipDatabase, tmp_path: Path, filename: str
) -> None:
    (tmp_path / "stream.m3u8").write_text("#EXTM3U\n")
    live_view = _make_live_view(hls_dir=tmp_path)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.get(f"/api/liveview/hls/s1/{filename}")
        assert resp.status == 404
    finally:
        await tc.close()


async def test_liveview_hls_file_missing_on_disk_returns_404(
    db: ClipDatabase, tmp_path: Path
) -> None:
    # hls_dir exists but stream.m3u8 hasn't been written yet (still "starting").
    live_view = _make_live_view(hls_dir=tmp_path)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/liveview/hls/s1/stream.m3u8")
        assert resp.status == 404
    finally:
        await tc.close()


async def test_liveview_hls_resolve_outside_hls_dir_returns_404(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """Covers the resolve()/relative_to() belt-and-suspenders check
    (_handle_liveview_hls_file) directly. It's structurally unreachable via
    a real request — the filename allowlist regex already rejects any '/'
    or '..' before this runs — so this forces the ValueError path to
    confirm the fallback still 404s rather than assuming it does."""
    (tmp_path / "stream.m3u8").write_text("#EXTM3U\n")
    live_view = _make_live_view(hls_dir=tmp_path)
    server = MediaServer(db=db, port=0, live_view=live_view)
    tc = await _start_server(server)
    try:
        with patch.object(Path, "relative_to", side_effect=ValueError("boom")):
            resp = await tc.get("/api/liveview/hls/s1/stream.m3u8")
        assert resp.status == 404
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# Security Feed — /api/security-feed/*
# ---------------------------------------------------------------------------


async def test_security_feed_cameras_unavailable_without_manager(
    client: TestClient,
) -> None:
    resp = await client.get("/api/security-feed/cameras")
    assert resp.status == 503


async def test_security_feed_snapshot_unavailable_without_manager(
    client: TestClient,
) -> None:
    resp = await client.get("/api/security-feed/snapshot/Front%20Door")
    assert resp.status == 503


async def test_security_feed_cameras_returns_list(db: ClipDatabase) -> None:
    server = MediaServer(
        db=db, port=0, list_camera_names=lambda: ["Front Door", "Backyard"]
    )
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/security-feed/cameras")
        assert resp.status == 200
        assert (await resp.json())["cameras"] == ["Front Door", "Backyard"]
    finally:
        await tc.close()


async def test_security_feed_snapshot_returns_image(db: ClipDatabase) -> None:
    server = MediaServer(
        db=db,
        port=0,
        get_camera_snapshot=AsyncMock(return_value=b"\xff\xd8\xff fake jpeg bytes"),
    )
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/security-feed/snapshot/Front%20Door")
        assert resp.status == 200
        assert resp.headers["Content-Type"] == "image/jpeg"
        assert resp.headers["Cache-Control"] == "no-store"
        assert await resp.read() == b"\xff\xd8\xff fake jpeg bytes"
    finally:
        await tc.close()


async def test_security_feed_snapshot_not_found_returns_404(db: ClipDatabase) -> None:
    server = MediaServer(
        db=db, port=0, get_camera_snapshot=AsyncMock(return_value=None)
    )
    tc = await _start_server(server)
    try:
        resp = await tc.get("/api/security-feed/snapshot/Front%20Door")
        assert resp.status == 404
    finally:
        await tc.close()


async def test_security_feed_snapshot_passes_camera_name_from_url(
    db: ClipDatabase,
) -> None:
    get_snapshot = AsyncMock(return_value=b"jpeg-bytes")
    server = MediaServer(db=db, port=0, get_camera_snapshot=get_snapshot)
    tc = await _start_server(server)
    try:
        await tc.get("/api/security-feed/snapshot/Front%20Door")
        get_snapshot.assert_awaited_once_with("Front Door")
    finally:
        await tc.close()


async def test_security_feed_settings_get_defaults_when_no_file(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._SECURITY_FEED_SETTINGS_FILE",
            new=tmp_path / "no-such-file.json",
        ):
            resp = await tc.get("/api/security-feed/settings")
        assert resp.status == 200
        data = await resp.json()
        assert data == {"cameras": [], "columns": 2, "refresh_seconds": 15}
    finally:
        await tc.close()


async def test_security_feed_settings_get_reads_existing_file(
    db: ClipDatabase, tmp_path: Path
) -> None:
    settings_file = tmp_path / "security_feed_settings.json"
    settings_file.write_text(
        json.dumps({"cameras": ["Front Door"], "columns": 2, "refresh_seconds": 30})
    )
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._SECURITY_FEED_SETTINGS_FILE",
            new=settings_file,
        ):
            resp = await tc.get("/api/security-feed/settings")
        data = await resp.json()
        assert data == {"cameras": ["Front Door"], "columns": 2, "refresh_seconds": 30}
    finally:
        await tc.close()


async def test_security_feed_settings_get_excludes_a_camera_no_longer_on_the_account(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A camera renamed/removed without this add-on observing the rename
    (see ClipDatabase.rename_camera) has nothing to migrate this curated
    selection away from -- same bug class/fix as
    test_ai_camera_configs_get_excludes_a_stale_camera_that_has_clip_history
    and _handle_battery_status, applied here so a stale name doesn't
    silently and permanently narrow the Security Feed grid below what the
    user actually selected.
    """
    settings_file = tmp_path / "security_feed_settings.json"
    settings_file.write_text(
        json.dumps(
            {"cameras": ["Front Door", "Backyard"], "columns": 2, "refresh_seconds": 30}
        )
    )
    server = MediaServer(
        db=db, port=0, list_camera_names=lambda: ["Backyard", "Garage"]
    )
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._SECURITY_FEED_SETTINGS_FILE",
            new=settings_file,
        ):
            resp = await tc.get("/api/security-feed/settings")
        data = await resp.json()
        assert data["cameras"] == ["Backyard"]
    finally:
        await tc.close()


async def test_security_feed_settings_get_keeps_selection_when_live_list_is_empty(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A startup window before Blink has connected yet (list_camera_names()
    briefly []) must not be misread as "every selected camera is gone" and
    wipe the whole selection -- same guard as the sibling endpoints."""
    settings_file = tmp_path / "security_feed_settings.json"
    settings_file.write_text(
        json.dumps({"cameras": ["Front Door"], "columns": 2, "refresh_seconds": 30})
    )
    server = MediaServer(db=db, port=0, list_camera_names=list)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._SECURITY_FEED_SETTINGS_FILE",
            new=settings_file,
        ):
            resp = await tc.get("/api/security-feed/settings")
        data = await resp.json()
        assert data["cameras"] == ["Front Door"]
    finally:
        await tc.close()


async def test_security_feed_settings_get_unreadable_file_falls_back_to_defaults(
    db: ClipDatabase, tmp_path: Path
) -> None:
    settings_file = tmp_path / "security_feed_settings.json"
    settings_file.write_text("{not valid json")
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._SECURITY_FEED_SETTINGS_FILE",
            new=settings_file,
        ):
            resp = await tc.get("/api/security-feed/settings")
        data = await resp.json()
        assert data == {"cameras": [], "columns": 2, "refresh_seconds": 15}
    finally:
        await tc.close()


async def test_security_feed_settings_get_clamps_out_of_range_values_from_file(
    db: ClipDatabase, tmp_path: Path
) -> None:
    settings_file = tmp_path / "security_feed_settings.json"
    settings_file.write_text(
        json.dumps({"cameras": [], "columns": 99, "refresh_seconds": 1})
    )
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._SECURITY_FEED_SETTINGS_FILE",
            new=settings_file,
        ):
            resp = await tc.get("/api/security-feed/settings")
        data = await resp.json()
        assert data["columns"] == 3  # clamped to max
        assert data["refresh_seconds"] == 5  # clamped to min
    finally:
        await tc.close()


async def test_security_feed_settings_put_then_get_round_trips(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    settings_file = tmp_path / "security_feed_settings.json"
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._SECURITY_FEED_SETTINGS_FILE",
            new=settings_file,
        ):
            put_resp = await tc.put(
                "/api/security-feed/settings",
                json={
                    "cameras": ["Driveway"],
                    "columns": 3,
                    "refresh_seconds": 20,
                },
            )
            assert put_resp.status == 200
            get_resp = await tc.get("/api/security-feed/settings")
        assert (await get_resp.json()) == {
            "cameras": ["Driveway"],
            "columns": 3,
            "refresh_seconds": 20,
        }
    finally:
        await tc.close()


async def test_security_feed_settings_put_rejects_non_list_cameras(
    db: ClipDatabase,
) -> None:
    server = MediaServer(db=db, port=0)
    tc = await _start_server(server)
    try:
        resp = await tc.put("/api/security-feed/settings", json={"cameras": "oops"})
        assert resp.status == 400
    finally:
        await tc.close()


async def test_security_feed_settings_put_invalid_json(db: ClipDatabase) -> None:
    server = MediaServer(db=db, port=0)
    tc = await _start_server(server)
    try:
        resp = await tc.put(
            "/api/security-feed/settings",
            data="not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 400
    finally:
        await tc.close()


async def test_security_feed_settings_put_clamps_columns_and_refresh(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._SECURITY_FEED_SETTINGS_FILE",
            new=tmp_path / "security_feed_settings.json",
        ):
            resp = await tc.put(
                "/api/security-feed/settings",
                json={"cameras": [], "columns": 0, "refresh_seconds": 100000},
            )
        data = await resp.json()
        assert data["columns"] == 1  # clamped to min
        assert data["refresh_seconds"] == 300  # clamped to max
    finally:
        await tc.close()


async def test_security_feed_settings_put_defaults_missing_fields(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._SECURITY_FEED_SETTINGS_FILE",
            new=tmp_path / "security_feed_settings.json",
        ):
            resp = await tc.put("/api/security-feed/settings", json={})
        data = await resp.json()
        assert data == {"cameras": [], "columns": 2, "refresh_seconds": 15}
    finally:
        await tc.close()


async def test_security_feed_settings_put_write_failure_logged_and_returns_500(
    db: ClipDatabase, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings_file = tmp_path / "security_feed_settings.json"
    settings_file.write_text('{"cameras": ["Front Door"]}')
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with (
            patch(
                "blink_downloader.media_server.MediaServer._SECURITY_FEED_SETTINGS_FILE",
                new=settings_file,
            ),
            patch("os.fsync", side_effect=OSError("disk full")),
            caplog.at_level("WARNING"),
        ):
            resp = await tc.put("/api/security-feed/settings", json={"cameras": []})
        # Save failure is logged *and* surfaced as an HTTP error - the
        # caller has no other way to know its change was actually
        # discarded rather than saved.
        assert resp.status == 500
        assert "Could not save Security Feed settings" in caplog.text
        assert json.loads(settings_file.read_text()) == {"cameras": ["Front Door"]}
    finally:
        await tc.close()


async def test_security_feed_settings_put_non_numeric_columns_falls_back_to_default(
    db: ClipDatabase, tmp_path: Path
) -> None:
    server = MediaServer(db=db, port=0)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with patch(
            "blink_downloader.media_server.MediaServer._SECURITY_FEED_SETTINGS_FILE",
            new=tmp_path / "security_feed_settings.json",
        ):
            resp = await tc.put(
                "/api/security-feed/settings",
                json={
                    "cameras": [],
                    "columns": "not-a-number",
                    "refresh_seconds": "also-not",
                },
            )
        data = await resp.json()
        assert data["columns"] == 2
        assert data["refresh_seconds"] == 15
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# Security timeline API
# ---------------------------------------------------------------------------


def _sec_event(
    event_type: str = "contact_candidate",
    severity: str = "suspicious",
    confidence: float = 0.8,
) -> SecurityEvent:
    return SecurityEvent(
        event_type=SecurityEventType(event_type),
        severity=Severity(severity),
        confidence=confidence,
        detail=f"{event_type} happened",
        subject_label="person",
        asset_name="blue sedan",
        asset_type="vehicle",
        evidence={"min_gap_feet": 0.4},
    )


async def _seed_security(db: ClipDatabase) -> None:
    # Both the timeline's period filter and the stats window are measured
    # against when the clip was recorded, so these have to land inside
    # "today" — and "today" is a *local* calendar day resolved by
    # _local_day_bounds, not a rolling 24 hours.
    #
    # Anchored just after local midnight rather than at "now minus a couple
    # of hours" for exactly that reason: the now-relative version put sec1
    # in yesterday whenever the suite ran within two hours of local
    # midnight, which on a UTC CI runner is 00:00-02:00 — roughly one run in
    # twelve, failing with a bare "assert 1 == 2". Converted back to UTC
    # text because that is what the schema stores and what the bounds are
    # compared against.
    local_midnight = (
        datetime.now(UTC)
        .astimezone()
        .replace(hour=0, minute=0, second=0, microsecond=0)
    )
    start = local_midnight.astimezone(UTC)
    await db.add_clip(
        _make_clip(
            "sec1",
            camera="Front Door",
            timestamp=(start + timedelta(minutes=1)).isoformat(),
        )
    )
    await db.add_clip(
        _make_clip(
            "sec2",
            camera="Driveway",
            timestamp=(start + timedelta(minutes=2)).isoformat(),
        )
    )
    await db.save_security_events(
        "sec1", "Front Door", [_sec_event("subject_present", "routine", 0.9)]
    )
    await db.save_security_events(
        "sec2",
        "Driveway",
        [_sec_event(), _sec_event("subject_present", "routine", 0.9)],
        risk_score=78.0,
        evidence_quality=0.6,
    )


async def test_security_timeline_returns_one_row_per_clip(
    client: TestClient, db: ClipDatabase
) -> None:
    await _seed_security(db)
    resp = await client.get("/api/security/timeline")
    assert resp.status == 200
    data = await resp.json()
    assert data["total"] == 2
    assert {e["clip_id"] for e in data["events"]} == {"sec1", "sec2"}


async def test_security_timeline_filters_by_camera_and_severity(
    client: TestClient, db: ClipDatabase
) -> None:
    await _seed_security(db)
    data = await (
        await client.get("/api/security/timeline?camera=Driveway&severity=suspicious")
    ).json()
    assert [e["clip_id"] for e in data["events"]] == ["sec2"]


async def test_security_timeline_rejects_an_unknown_period(
    client: TestClient, db: ClipDatabase
) -> None:
    await _seed_security(db)
    data = await (await client.get("/api/security/timeline?period=nonsense")).json()
    assert data["total"] == 2


async def test_security_timeline_honours_a_period(
    client: TestClient, db: ClipDatabase
) -> None:
    await _seed_security(db)
    data = await (await client.get("/api/security/timeline?period=today")).json()
    assert data["total"] == 2

    # The period is the clip's own recording time, not when it was analyzed:
    # a backlog processed overnight must not file old footage under "Today".
    assert db._pool is not None
    await db._pool.execute("UPDATE clips SET timestamp='2020-01-01T00:00:00+00:00'")
    data = await (await client.get("/api/security/timeline?period=today")).json()
    assert data["total"] == 0


async def test_security_timeline_paginates(
    client: TestClient, db: ClipDatabase
) -> None:
    await _seed_security(db)
    data = await (await client.get("/api/security/timeline?limit=1&offset=0")).json()
    assert len(data["events"]) == 1
    assert data["total"] == 2


async def test_security_timeline_falls_back_on_unparseable_paging(
    client: TestClient, db: ClipDatabase
) -> None:
    await _seed_security(db)
    data = await (
        await client.get("/api/security/timeline?limit=abc&offset=xyz")
    ).json()
    assert data["total"] == 2


async def test_security_stats(client: TestClient, db: ClipDatabase) -> None:
    await _seed_security(db)
    data = await (await client.get("/api/security/stats")).json()
    assert data["days"] == 7
    assert data["by_severity"]["suspicious"] == 1


async def test_security_stats_accepts_a_window(
    client: TestClient, db: ClipDatabase
) -> None:
    await _seed_security(db)
    assert (await (await client.get("/api/security/stats?days=30")).json())[
        "days"
    ] == 30


async def test_security_stats_falls_back_on_an_unparseable_window(
    client: TestClient, db: ClipDatabase
) -> None:
    await _seed_security(db)
    assert (await (await client.get("/api/security/stats?days=abc")).json())[
        "days"
    ] == 7


async def test_security_events_for_one_clip(
    client: TestClient, db: ClipDatabase
) -> None:
    await _seed_security(db)
    data = await (await client.get("/api/security/events/sec2")).json()
    assert len(data["events"]) == 2
    assert data["events"][0]["evidence"] == {"min_gap_feet": 0.4}


async def test_security_events_for_a_clip_with_none(client: TestClient) -> None:
    assert (await (await client.get("/api/security/events/nope")).json()) == {
        "events": []
    }


async def test_ai_clip_result_includes_security_events(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("secr"))
    await db.add_analysis_result(
        {
            "clip_id": "secr",
            "camera": "Front Door",
            "model": "llava",
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "risk_score": 80.0,
            "severity": "critical",
            "event_type": "impact_candidate",
            "evidence_quality": 0.5,
        }
    )
    await db.save_security_events("secr", "Front Door", [_sec_event()])
    data = await (await client.get("/api/ai/results/secr")).json()
    assert data["risk_score"] == 80.0
    assert data["severity"] == "critical"
    assert len(data["security_events"]) == 1


async def test_ai_clip_result_says_when_a_flag_was_cleared_as_routine_door_use(
    client: TestClient, db: ClipDatabase
) -> None:
    """The clip modal's AI panel reads this to show why a flag the model
    raised is missing, so it has to arrive on the row as stored -- and be
    false, not absent, for every analysis that never needed it."""
    await db.add_clip(_make_clip("door"))
    await db.add_clip(_make_clip("plain"))
    await db.add_analysis_result(
        {
            "clip_id": "door",
            "camera": "Front Door",
            "model": "llava",
            "analyzed_at": "2024-06-01T09:00:00+00:00",
            "routine_visit_applied": True,
            "face_outcome": "no_faces",
        }
    )
    await db.add_analysis_result(
        {
            "clip_id": "plain",
            "camera": "Front Door",
            "model": "llava",
            "analyzed_at": "2024-06-01T09:00:00+00:00",
        }
    )
    door = await (await client.get("/api/ai/results/door")).json()
    plain = await (await client.get("/api/ai/results/plain")).json()
    assert door["routine_visit_applied"] is True
    assert door["face_outcome"] == "no_faces"
    assert plain["routine_visit_applied"] is False


# ---------------------------------------------------------------------------
# Learned vehicle signature API
# ---------------------------------------------------------------------------


async def test_vehicle_signature_is_absent_before_anything_is_learned(
    client: TestClient,
) -> None:
    data = await (await client.get("/api/vehicle/signature/Driveway")).json()
    assert data == {"camera": "Driveway", "learned": False, "sample_count": 0}


async def test_vehicle_signature_reports_what_was_learned(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.save_vehicle_signature(
        "Driveway",
        VehicleSignature(box=(0.1, 0.2, 0.5, 0.6), histogram=(1.0,), sample_count=6),
    )
    data = await (await client.get("/api/vehicle/signature/Driveway")).json()
    assert data["learned"] is True
    assert data["established"] is True
    assert data["sample_count"] == 6
    assert data["box"] == [0.1, 0.2, 0.5, 0.6]


async def test_vehicle_signature_can_be_reset(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.save_vehicle_signature(
        "Driveway", VehicleSignature(box=(0.1, 0.2, 0.5, 0.6), sample_count=6)
    )
    resp = await client.delete("/api/vehicle/signature/Driveway")
    assert await resp.json() == {"reset": True}
    assert await db.get_vehicle_signature("Driveway") is None


async def test_resetting_an_unlearned_vehicle_signature(client: TestClient) -> None:
    resp = await client.delete("/api/vehicle/signature/Nowhere")
    assert await resp.json() == {"reset": False}


async def test_clip_detections_endpoint_returns_normalized_boxes(
    client: TestClient, db: ClipDatabase
) -> None:
    from blink_downloader.vision import DetectedObject

    await db.add_clip(_make_clip("det1"))
    await db.save_detected_objects(
        "det1",
        [DetectedObject("person", 0.9, (64.0, 36.0, 128.0, 180.0), 1, 1)],
        times=[0.0, 2.0],
        frame_size=(640.0, 360.0),
    )
    data = await (await client.get("/api/ai/detections/det1")).json()
    assert data["objects"][0]["box"] == pytest.approx([0.1, 0.1, 0.2, 0.5])
    assert data["objects"][0]["offset_seconds"] == pytest.approx(2.0)


async def test_clip_detections_endpoint_for_a_clip_with_none(
    client: TestClient,
) -> None:
    assert await (await client.get("/api/ai/detections/nope")).json() == {"objects": []}


# ---------------------------------------------------------------------------
# Request hardening: null bytes, runaway paging, non-object JSON bodies
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/clips?camera=%00",
        "/api/clips?search=%00",
        "/api/clips/%00",
        "/api/ai/results/%00",
        "/api/security/events/%00",
        "/api/security/timeline?camera=%00",
        "/api/vehicle/signature/%00",
        "/api/storage/archives?camera=%00",
    ],
)
async def test_a_null_byte_anywhere_in_the_url_is_a_bad_request(
    client: TestClient, path: str
) -> None:
    """PostgreSQL's text type cannot hold a NUL, so any request carrying one
    into a query used to blow up inside asyncpg and surface as a bare 500.
    One middleware check covers every route, including ones added later."""
    resp = await client.get(path)
    assert resp.status == 400
    assert "null byte" in await resp.text()


async def test_a_normal_request_is_unaffected_by_the_null_byte_guard(
    client: TestClient,
) -> None:
    assert (await client.get("/api/clips?camera=Front%20Door")).status == 200


@pytest.mark.parametrize(
    "path",
    [
        "/api/clips",
        "/api/ai/suspicious",
        "/api/security/timeline",
        "/api/storage/archive-clips?archive_path=/x.zip",
    ],
)
async def test_an_offset_beyond_bigint_is_clamped_not_a_server_error(
    client: TestClient, path: str
) -> None:
    """int() parses a number far larger than PostgreSQL's bigint quite
    happily; asyncpg then fails encoding it, which used to surface as a
    500 instead of an empty page."""
    sep = "&" if "?" in path else "?"
    resp = await client.get(f"{path}{sep}offset=999999999999999999999999")
    assert resp.status == 200


async def test_a_nonsense_limit_falls_back_to_the_default(
    client: TestClient, db: ClipDatabase
) -> None:
    for i in range(3):
        await db.add_clip(_make_clip(f"page{i}"))
    resp = await client.get("/api/clips?limit=abc&offset=nonsense")
    assert resp.status == 200
    assert len(await resp.json()) == 3


@pytest.mark.parametrize(
    "path", ["/api/security-feed/settings", "/api/vehicle/settings"]
)
async def test_a_json_body_that_is_not_an_object_is_a_bad_request(
    client: TestClient, path: str
) -> None:
    """These handlers call body.get(...) straight after parsing. A body that
    is valid JSON but a list, string or number parses fine and then raises
    AttributeError — a 500 for what is plainly a bad request.

    ``/api/ai/camera-configs`` is deliberately absent: a list is its correct
    body (it is a full-array replace), and it already rejects everything
    else itself."""
    for body in ([], "a string", 5, True):
        resp = await client.put(path, json=body)
        assert resp.status == 400, f"{path} with {body!r} returned {resp.status}"


async def test_camera_configs_still_rejects_a_non_list_body(
    client: TestClient,
) -> None:
    """The one endpoint whose body is a list rather than an object."""
    for body in ({"camera": "x"}, "a string", 5):
        resp = await client.put("/api/ai/camera-configs", json=body)
        assert resp.status == 400, f"{body!r} returned {resp.status}"


# ----------------------------------------------------------------------
# Hostile-input sweep over the routes 6.0.0 adds
# ----------------------------------------------------------------------

#: Value classes that previously broke handlers on this server: a NUL byte
#: (which PostgreSQL's text type cannot hold), an offset past a bigint,
#: negatives and non-numerics where a number is expected, traversal, and
#: absurd lengths. Every new route must answer with a status rather than a
#: 500 — see the middleware and _paging() for where each is actually caught.
_HOSTILE = [
    "%00",
    "a%00b",
    "99999999999999999999999999",
    "-1",
    "not-a-number",
    "NaN",
    "../../etc/passwd",
    "'%20OR%201=1--",
    "x" * 4000,
    "\u00e9\u4e2d\u6587",
    "",
]

_V6_PATH_ROUTES = [
    "/api/security/events/{v}",
    "/api/ai/detections/{v}",
    "/api/vehicle/signature/{v}",
]

_V6_QUERY_ROUTES = {
    "/api/security/timeline": ("limit", "offset", "camera", "severity", "period"),
    "/api/security/stats": ("days",),
    "/api/ai/queue/failed": ("limit",),
}


@pytest.mark.parametrize("value", _HOSTILE)
async def test_v6_routes_survive_hostile_path_segments(
    client: TestClient, value: str
) -> None:
    for route in _V6_PATH_ROUTES:
        resp = await client.get(route.replace("{v}", value))
        assert resp.status < 500, f"GET {route} with {value!r} -> {resp.status}"


@pytest.mark.parametrize("value", _HOSTILE)
async def test_v6_routes_survive_hostile_query_values(
    client: TestClient, value: str
) -> None:
    for route, params in _V6_QUERY_ROUTES.items():
        for param in params:
            resp = await client.get(f"{route}?{param}={value}")
            assert resp.status < 500, f"GET {route}?{param}={value!r} -> {resp.status}"


@pytest.mark.parametrize("value", _HOSTILE)
async def test_v6_vehicle_signature_delete_survives_hostile_names(
    client: TestClient, value: str
) -> None:
    resp = await client.delete(f"/api/vehicle/signature/{value}")
    assert resp.status < 500, f"DELETE signature {value!r} -> {resp.status}"


# ----------------------------------------------------------------------
# Precompressed static assets
# ----------------------------------------------------------------------


async def test_assets_are_served_precompressed_when_a_gz_exists(
    client: TestClient, tmp_path: Path
) -> None:
    """frontend/scripts/gzip-static-assets.mjs writes a .gz beside each built
    asset, and aiohttp's add_static serves it with Content-Encoding: gzip.
    That is the whole mechanism — there is no server-side code for it — so
    this is what would notice an aiohttp upgrade quietly dropping the
    behaviour and doubling what every first page load transfers.
    """
    import gzip as _gzip

    assets = tmp_path / "static" / "assets"
    payload = b"// built JS bundle stand-in\n" + b"x = 1;\n" * 500
    (assets / "big.js").write_bytes(payload)
    (assets / "big.js.gz").write_bytes(_gzip.compress(payload))

    resp = await client.get("/assets/big.js", headers={"Accept-Encoding": "gzip"})
    assert resp.status == 200
    assert resp.headers.get("Content-Encoding") == "gzip"
    # aiohttp hands the compressed bytes over; the client decodes them, so
    # what the page actually receives has to be unchanged.
    assert await resp.read() == payload


async def test_assets_still_serve_without_a_precompressed_sibling(
    client: TestClient, tmp_path: Path
) -> None:
    """The .gz files are a build-time nicety. A build that never produced
    them (or an older image) must still serve the asset, uncompressed."""
    assets = tmp_path / "static" / "assets"
    payload = b"// no gz for this one\n"
    (assets / "plain.js").write_bytes(payload)

    resp = await client.get("/assets/plain.js", headers={"Accept-Encoding": "gzip"})
    assert resp.status == 200
    assert resp.headers.get("Content-Encoding") is None
    assert await resp.read() == payload


# ---------------------------------------------------------------------------
# /api/ha/config/create — "Create in Home Assistant" (see ha_config.py)
# ---------------------------------------------------------------------------


async def test_ha_config_create_without_a_writer_says_it_needs_home_assistant(
    client: TestClient,
) -> None:
    """The standalone/dev server has no Supervisor token, so the button has
    to fail with something explanatory rather than a bare 500."""
    resp = await client.post(
        "/api/ha/config/create",
        json={"kind": "automation", "object_id": "blink_x", "yaml": "alias: x"},
    )
    assert resp.status == 503
    assert "Home Assistant" in await resp.text()


async def _client_with_writer(
    db: ClipDatabase, writer: object
) -> AsyncGenerator[TestClient]:
    server = MediaServer(db=db, port=0, ha_config_writer=writer)  # type: ignore[arg-type]
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    yield tc
    await tc.close()


async def test_ha_config_create_passes_the_request_through(
    db: ClipDatabase,
) -> None:
    writer = MagicMock()
    writer.create = AsyncMock(return_value="Blink – x")
    async for tc in _client_with_writer(db, writer):
        resp = await tc.post(
            "/api/ha/config/create",
            json={"kind": "automation", "object_id": "blink_x", "yaml": "alias: x"},
        )
        assert resp.status == 200
        assert await resp.json() == {"created": True, "name": "Blink – x"}
        writer.create.assert_awaited_once_with("automation", "blink_x", "alias: x")


async def test_ha_config_create_reports_a_refusal_as_a_message_not_a_crash(
    db: ClipDatabase,
) -> None:
    """A rejected create is a normal outcome the UI shows verbatim — an
    unparseable recipe, a non-admin token, Home Assistant unreachable."""
    writer = MagicMock()
    writer.create = AsyncMock(side_effect=HAConfigError("nope, not an admin"))
    async for tc in _client_with_writer(db, writer):
        resp = await tc.post(
            "/api/ha/config/create",
            json={"kind": "automation", "object_id": "blink_x", "yaml": "alias: x"},
        )
        assert resp.status == 200
        assert await resp.json() == {"created": False, "message": "nope, not an admin"}


async def test_ha_config_create_tolerates_a_body_with_nothing_in_it(
    db: ClipDatabase,
) -> None:
    writer = MagicMock()
    writer.create = AsyncMock(side_effect=HAConfigError("An id is required"))
    async for tc in _client_with_writer(db, writer):
        resp = await tc.post("/api/ha/config/create", json={})
        assert resp.status == 200
        assert (await resp.json())["created"] is False
        writer.create.assert_awaited_once_with("", "", "")


# ---------------------------------------------------------------------------
# Where object detection runs (ai_vision_backend) -- reported, never acted on
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [({}, False), ({"remote_vision": False}, False), ({"remote_vision": True}, True)],
)
async def test_ai_status_reports_whether_detection_runs_remotely(
    db: ClipDatabase, kwargs: dict, expected: bool
) -> None:
    server = MediaServer(db=db, port=0, analyzer=_make_analyzer(), **kwargs)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/ai/status")).json()
        assert data["remote_vision"] is expected
    finally:
        await tc.close()


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [({}, False), ({"remote_vision": True}, True)],
)
async def test_faces_status_reports_whether_detection_runs_remotely(
    db: ClipDatabase, kwargs: dict, expected: bool
) -> None:
    """The Biometrics tab promises face data stays on the device; the frames
    detection runs on can contain faces, so the tab has to be told when they
    are uploaded."""
    server = MediaServer(db=db, port=0, analyzer=_make_analyzer(), **kwargs)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/ai/faces")).json()
        assert data["remote_vision"] is expected
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# Usage cost for providers that learn their own rates (Hugging Face)
# ---------------------------------------------------------------------------

_HF_CATALOG = [
    {
        "id": "Qwen/Qwen3.5-9B",
        "architecture": {
            "input_modalities": ["text", "image"],
            "output_modalities": ["text"],
        },
        "providers": [
            {
                "provider": "together",
                "status": "live",
                "throughput": 70.0,
                "pricing": {"input": 0.17, "output": 0.25},
            }
        ],
    },
    {
        "id": "Sao10K/L3-8B-Stheno-v3.2",
        "architecture": {
            "input_modalities": ["text", "image"],
            "output_modalities": ["text"],
        },
        "providers": [
            {
                "provider": "novita",
                "status": "live",
                "throughput": 10.0,
                "pricing": {"input": 0.1, "output": 0.1},
            }
        ],
    },
]


def _huggingface_analyzer_with_prices(model: str = "Qwen/Qwen3.5-9B"):
    """A real analyzer whose catalog is already loaded (so no network)."""
    import time

    from blink_downloader.analyzer import HuggingFaceAnalyzer

    analyzer = HuggingFaceAnalyzer(api_key="hf_x", model=model, prompt="p")
    analyzer._catalog = _HF_CATALOG
    analyzer._catalog_fetched_at = time.monotonic()
    return analyzer


async def _add_usage_row(
    db: ClipDatabase,
    clip_id: str,
    model: str,
    analyzed_at: str = "2024-06-01T09:00:00+00:00",
) -> None:
    await db.add_clip(_make_clip(clip_id))
    await db.add_analysis_result(
        {
            "clip_id": clip_id,
            "camera": "Front Door",
            "model": model,
            "response_text": "",
            "is_suspicious": False,
            "confidence": 0.1,
            "summary": "ok",
            "frame_count": 1,
            "analysis_duration": 1.0,
            "analyzed_at": analyzed_at,
            "tokens_prompt": 1_000_000,
            "tokens_completion": 1_000_000,
        }
    )


async def test_ai_usage_prices_huggingface_rows_from_the_routers_catalog(
    db: ClipDatabase,
) -> None:
    await _add_usage_row(db, "h1", "Qwen/Qwen3.5-9B")
    await _add_usage_row(db, "h2", "gpt-4o-mini")
    server = MediaServer(db=db, port=0, analyzer=_huggingface_analyzer_with_prices())
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/ai/usage")).json()
    finally:
        await tc.close()
    by_model = {row["model"]: row for row in data["by_model"]}
    # The catalog prices the Hugging Face row; the static tables still price
    # the OpenAI row left over from before the provider was switched.
    assert by_model["Qwen/Qwen3.5-9B"]["cost"] == pytest.approx(0.17 + 0.25)
    assert by_model["gpt-4o-mini"]["cost"] == pytest.approx(0.15 + 0.60)
    # No per-token rate on the page itself: it is a catalog estimate per model.
    assert "cost_per_1m_input" not in data


async def test_ai_usage_does_not_price_a_huggingface_id_as_an_openai_model(
    db: ClipDatabase,
) -> None:
    """With the row's model absent from the catalog there is nothing to price
    it by, and "Sao10K" contains "o1" -- it used to come out at OpenAI o1's
    $15/$60 per million tokens."""
    await _add_usage_row(db, "h3", "Sao10K/L3-8B-Stheno-v3.2")
    analyzer = _huggingface_analyzer_with_prices()
    analyzer._catalog = []
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/ai/usage")).json()
    finally:
        await tc.close()
    assert data["by_model"][0]["cost"] is None


async def test_ai_usage_asks_the_escalation_analyzer_for_its_own_rate(
    db: ClipDatabase,
) -> None:
    # The periods endpoint looks back a year from today, so the row is dated today.
    await _add_usage_row(
        db,
        "h4",
        "Sao10K/L3-8B-Stheno-v3.2",
        analyzed_at=datetime.now(UTC).isoformat(),
    )
    tier1 = _make_analyzer(
        escalation_analyzer=_huggingface_analyzer_with_prices(
            "Sao10K/L3-8B-Stheno-v3.2"
        )
    )
    server = MediaServer(db=db, port=0, analyzer=tier1)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/ai/usage/periods")).json()
    finally:
        await tc.close()
    assert data["monthly"][0]["cost"] == pytest.approx(0.2)


async def test_ai_usage_prices_replicate_rows_from_the_model_pages(
    db: ClipDatabase,
) -> None:
    """Replicate's API carries no prices; the ones for its official models
    were read off their pages, and a model nobody could price stays N/A."""
    from blink_downloader.analyzer import ReplicateAnalyzer

    await _add_usage_row(db, "r1", "openai/gpt-4o-mini")
    await _add_usage_row(db, "r2", "anthropic/claude-4.5-sonnet")
    await _add_usage_row(db, "r3", "openai/gpt-5.6-sol")
    analyzer = ReplicateAnalyzer(api_key="r8_x", model="openai/gpt-4o-mini", prompt="p")
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        data = await (await tc.get("/api/ai/usage")).json()
    finally:
        await tc.close()
    by_model = {row["model"]: row["cost"] for row in data["by_model"]}
    assert by_model["openai/gpt-4o-mini"] == pytest.approx(0.15 + 0.60)
    assert by_model["anthropic/claude-4.5-sonnet"] == pytest.approx(3.00 + 15.00)
    assert by_model["openai/gpt-5.6-sol"] is None
    assert data["provider"] == "replicate"
    assert data["total_estimated_cost"] == pytest.approx(0.75 + 18.0)


async def test_ai_usage_survives_an_analyzer_that_cannot_load_its_prices(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    """Prices are a courtesy on this page: a provider whose own price lookup
    fails must cost its rows their figure, not the whole page its answer."""
    await _add_usage_row(db, "p1", "gpt-4o-mini")
    analyzer = _make_analyzer()
    analyzer.refresh_pricing = AsyncMock(side_effect=RuntimeError("catalog down"))
    server = MediaServer(db=db, port=0, analyzer=analyzer)
    tc = TestClient(TestServer(server._build_app()))
    await tc.start_server()
    try:
        with caplog.at_level(logging.WARNING):
            resp = await tc.get("/api/ai/usage")
        data = await resp.json()
    finally:
        await tc.close()
    assert resp.status == 200
    # The static tables still price what they always priced.
    assert data["by_model"][0]["cost"] == pytest.approx(0.15 + 0.60)
    assert "Could not load" in caplog.text


@pytest.mark.parametrize(("status", "code"), [("ok", 200), ("stalled", 503)])
async def test_health_answers_with_the_poll_loop_report(
    db: ClipDatabase, tmp_path: Path, status: str, code: int
) -> None:
    report = {"status": status, "sign_in": "connected", "last_poll_age_seconds": 4}
    server = MediaServer(
        db=db, port=0, clip_storage_dir=tmp_path, health_report=lambda: report
    )
    async with TestClient(TestServer(server._build_app())) as http:
        resp = await http.get("/health")
        assert resp.status == code
        assert await resp.json() == report


async def test_delivery_status_reports_real_alerts(
    client: TestClient, db: ClipDatabase
) -> None:
    now = "2026-12-22T12:00:00+00:00"
    row = await db.add_alert_delivery("c1", "discord", "{}", None, now)
    assert row is not None
    await db.finish_alert_delivery(row, "failed", 1, now, "Timed out")

    resp = await client.get("/api/notifications/status")

    assert resp.status == 200
    assert await resp.json() == {
        "channels": {
            "discord": {
                "pending": 0,
                "last_delivered_at": "",
                "last_error": "Timed out",
                "last_error_at": now,
            }
        }
    }


async def test_the_clip_list_searches_descriptions_and_sorts_by_relevance(
    client: TestClient, db: ClipDatabase
) -> None:
    for day, (clip_id, summary) in enumerate(
        [
            ("best", "A package, another package and a third package."),
            ("newest", "Someone walks past a package."),
            ("other", "A cat sits on the fence."),
        ],
        start=1,
    ):
        await db.add_clip(
            {
                "id": clip_id,
                "camera": "Front Door",
                "path": f"/media/{clip_id}.mp4",
                "timestamp": f"2026-12-{day:02d}T08:00:00+00:00",
            }
        )
        await db.add_analysis_result(
            {
                "clip_id": clip_id,
                "camera": "Front Door",
                "model": "m",
                "summary": summary,
            }
        )

    by_date = await (await client.get("/api/clips?search=package")).json()
    assert [c["id"] for c in by_date] == ["newest", "best"]
    best_first = await (
        await client.get("/api/clips?search=package&sort=relevance")
    ).json()
    assert [c["id"] for c in best_first] == ["best", "newest"]
    assert {"text": "package", "hit": True} in best_first[0]["search_snippet"]


# ------------------------------------------------------------------
# Archives left without clips (BCD-199)
# ------------------------------------------------------------------


async def _archive_server(
    db: ClipDatabase, tmp_path: Path, *clip_ids: str
) -> tuple[TestClient, Path]:
    """A server with a real archiver, and June's ZIP holding *clip_ids*."""
    import zipfile

    archive_dir = tmp_path / "archives"
    archive_dir.mkdir()
    zip_path = archive_dir / "blink_archive_2024-06.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for clip_id in clip_ids or ("old",):
            zf.writestr(f"Front Door/{clip_id}.mp4", b"video")
    for clip_id in clip_ids:
        await db.add_clip(_make_clip(clip_id, path=str(tmp_path / f"{clip_id}.mp4")))
        await db.mark_archived(clip_id, str(zip_path))
    archiver = ClipArchiver(db, archive_dir, archive_after_days=30, enabled=False)
    server = MediaServer(db=db, port=0, archiver=archiver)
    return await _start_server(server), zip_path


async def test_deleting_the_last_clip_of_an_archive_removes_the_zip(
    db: ClipDatabase, tmp_path: Path
) -> None:
    tc, zip_path = await _archive_server(db, tmp_path, "one", "two")
    try:
        first = await tc.delete("/api/clips/one")
        assert first.status == 200
        assert zip_path.exists()
        second = await tc.delete("/api/clips/two")
        assert second.status == 200
        assert not zip_path.exists()
    finally:
        await tc.close()


async def test_bulk_deleting_every_clip_of_an_archive_removes_the_zip(
    db: ClipDatabase, tmp_path: Path
) -> None:
    tc, zip_path = await _archive_server(db, tmp_path, "one", "two")
    try:
        resp = await tc.post("/api/clips/bulk-delete", json={"ids": ["one", "two"]})
        assert resp.status == 200
        assert not zip_path.exists()
    finally:
        await tc.close()


async def test_bulk_tag_adds_the_tag_and_names_the_clips_that_are_gone(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("one"))
    await db.set_tags("one", ["night"])

    resp = await client.post(
        "/api/clips/bulk-tag", json={"ids": ["one", "gone"], "tag": " parcel "}
    )

    assert resp.status == 200
    assert await resp.json() == {"tagged": ["one"], "missing": ["gone"]}
    clip = await db.get_clip("one")
    assert clip is not None
    assert clip["tags"] == ["night", "parcel"]


@pytest.mark.parametrize(
    "body",
    [{"ids": ["one"]}, {"ids": ["one"], "tag": "  "}, {"ids": [], "tag": "parcel"}, []],
)
async def test_bulk_tag_refuses_a_request_with_nothing_to_do(
    client: TestClient, body: object
) -> None:
    resp = await client.post("/api/clips/bulk-tag", json=body)
    assert resp.status == 400


async def test_a_left_over_archive_is_listed_and_can_be_deleted(
    db: ClipDatabase, tmp_path: Path
) -> None:
    tc, zip_path = await _archive_server(db, tmp_path)
    try:
        listed = await (await tc.get("/api/storage/archives")).json()
        assert listed == [
            {
                "archive_path": str(zip_path),
                "clip_count": 0,
                "total_size": zip_path.stat().st_size,
                "latest_timestamp": "",
            }
        ]
        # It has no camera or date, so no filter can match it.
        for query in ("camera=Front+Door", "since=2024-01-01", "until=2030-01-01"):
            resp = await tc.get(f"/api/storage/archives?{query}")
            assert await resp.json() == []

        # Deleting by path alone still means "an archive with clips".
        params = {"archive_path": str(zip_path)}
        by_path = await tc.delete("/api/storage/archive", params=params)
        assert by_path.status == 404
        assert zip_path.exists()

        resp = await tc.delete(
            "/api/storage/archive", params={**params, "unrecorded": "true"}
        )
        assert resp.status == 200
        assert await resp.json() == {"deleted_clips": 0, "gdrive_deleted": 0}
        assert not zip_path.exists()
    finally:
        await tc.close()


async def test_an_archive_that_gained_clips_is_not_deleted_as_left_over(
    db: ClipDatabase, tmp_path: Path
) -> None:
    """A restore can add the records between the listing and the click."""
    tc, zip_path = await _archive_server(db, tmp_path, "one")
    try:
        resp = await tc.delete(
            "/api/storage/archive",
            params={"archive_path": str(zip_path), "unrecorded": "true"},
        )
        assert resp.status == 404
        assert zip_path.exists()
        assert await db.get_clip("one") is not None
    finally:
        await tc.close()


async def test_deleting_a_left_over_archive_reports_a_failed_unlink(
    db: ClipDatabase, tmp_path: Path
) -> None:
    tc, zip_path = await _archive_server(db, tmp_path)
    try:
        with patch.object(Path, "unlink", side_effect=PermissionError("read only")):
            resp = await tc.delete(
                "/api/storage/archive",
                params={"archive_path": str(zip_path), "unrecorded": "true"},
            )
        assert resp.status == 500
        assert zip_path.exists()
    finally:
        await tc.close()


async def test_deleting_a_left_over_archive_without_an_archiver_is_refused(
    client: TestClient,
) -> None:
    resp = await client.delete(
        "/api/storage/archive",
        params={"archive_path": "/archives/x.zip", "unrecorded": "true"},
    )
    assert resp.status == 503


async def test_dashboard_figures_are_served(client):
    resp = await client.get("/api/dashboard")

    assert resp.status == 200
    data = await resp.json()
    assert set(data) == {"days", "today", "hours", "attention", "detection"}
    assert len(data["days"]) == 7
    assert len(data["hours"]) == 24


# ---------------------------------------------------------------------------
# true/false in a request body must be a real JSON boolean
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["false", 0, 1, None, [], {}])
async def test_star_clip_refuses_what_is_not_a_boolean(
    client: TestClient, db: ClipDatabase, value: object
) -> None:
    await db.add_clip(_make_clip("sb1"))
    resp = await client.put("/api/clips/sb1/star", json={"starred": value})
    assert resp.status == 400
    assert await resp.text() == "starred must be true or false"
    clip = await db.get_clip("sb1")
    assert clip is not None
    assert clip["starred"] is False


async def test_star_clip_without_a_value_stars(
    client: TestClient, db: ClipDatabase
) -> None:
    await db.add_clip(_make_clip("sb2"))
    resp = await client.put("/api/clips/sb2/star", json={})
    assert (await resp.json())["starred"] is True


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"correct": 1},
        {"correct": "false"},
        {"correct": False, "corrected_suspicious": "no"},
    ],
)
async def test_feedback_refuses_what_is_not_a_boolean(
    client: TestClient, db: ClipDatabase, body: dict
) -> None:
    resp = await client.post("/api/ai/feedback/c1", json=body)
    assert resp.status == 400
    assert "must be true or false" in await resp.text()


@pytest.mark.parametrize("switch", ["is_car_camera", "auto_analyze"])
async def test_camera_configs_refuse_a_switch_that_is_text(
    client: TestClient, switch: str
) -> None:
    resp = await client.put(
        "/api/ai/camera-configs", json=[{"camera": "Front Door", switch: "false"}]
    )
    assert resp.status == 400
    assert await resp.text() == f"{switch} must be true or false"


async def test_camera_configs_store_a_null_text_as_empty(client: TestClient) -> None:
    resp = await client.put(
        "/api/ai/camera-configs",
        json=[{"camera": "Front Door", "description": None, "custom_prompt": None}],
    )
    assert resp.status == 200
    saved = await (await client.get("/api/ai/camera-configs")).json()
    assert saved[0]["description"] == ""
    assert saved[0]["custom_prompt"] == ""


@pytest.mark.parametrize(
    "body", [{}, {"car_description": {"a": 1}}, {"car_description": None}]
)
async def test_vehicle_settings_refuse_what_is_not_text(
    client: TestClient, body: dict
) -> None:
    resp = await client.put("/api/vehicle/settings", json=body)
    assert resp.status == 400
    assert await resp.text() == "car_description must be text"


@pytest.fixture
def halifax(monkeypatch: pytest.MonkeyPatch):
    """The add-on running four hours behind UTC."""
    monkeypatch.setenv("TZ", "America/Halifax")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("halifax")
async def test_storage_archive_dates_are_local_days(
    client: TestClient, db: ClipDatabase
) -> None:
    # 22:00 on 10 January and 00:30 on 11 January, local time.
    await db.add_clip(_make_clip("late", timestamp="2024-01-11T02:00:00+00:00"))
    await db.add_clip(_make_clip("next", timestamp="2024-01-11T04:30:00+00:00"))
    for clip_id in ("late", "next"):
        await db.mark_archived(clip_id, "/archives/2024-01.zip")
    day = {"since": "2024-01-10", "until": "2024-01-10"}

    groups = await (await client.get("/api/storage/archives", params=day)).json()
    page = await (
        await client.get(
            "/api/storage/archive-clips",
            params={**day, "archive_path": "/archives/2024-01.zip"},
        )
    ).json()

    assert [g["clip_count"] for g in groups] == [1]
    assert [c["id"] for c in page["items"]] == ["late"]


@pytest.mark.parametrize("value", ["2024-13-99", "tomorrow!!"])
async def test_storage_archive_dates_must_be_dates(
    client: TestClient, value: str
) -> None:
    resp = await client.get("/api/storage/archives", params={"until": value})
    assert resp.status == 400
