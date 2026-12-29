"""Tests for blink_downloader.live_view."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from blinkpy import api
from blinkpy.auth import LoginError, TokenRefreshFailed, UnauthorizedError
from blinkpy.camera import BlinkCamera
from blinkpy.livestream import BlinkLiveStream

from blink_downloader.live_view import (
    PUBLIC_MESSAGES,
    CameraNotFoundError,
    LiveViewError,
    LiveViewManager,
    _follow_relay_end,
    _patch_short_reads,
)

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

_SUBPROCESS_EXEC = "blink_downloader.live_view.asyncio.create_subprocess_exec"


class _FakeStderr:
    """Stand-in for the ffmpeg process's stderr StreamReader."""

    def __init__(self, lines: list[bytes] | None = None) -> None:
        self._lines = list(lines or [])

    async def readline(self) -> bytes:
        if self._lines:
            return self._lines.pop(0)
        return b""


class _RaisingStderr:
    """Stand-in stderr stream whose readline() always raises."""

    async def readline(self) -> bytes:
        raise RuntimeError("pipe broke")


class _FakeProcess:
    """Stand-in for asyncio.subprocess.Process.

    .wait() is awaitable concurrently from multiple callers, matching real
    asyncio subprocess semantics: an internal Event backs it so
    _terminate_ffmpeg's own wait() and _watch_ffmpeg's standing wait() both
    resolve together once the process "exits".
    """

    def __init__(self, stderr_lines: list[bytes] | None = None) -> None:
        self.returncode: int | None = None
        self.stderr: Any = _FakeStderr(stderr_lines)
        self._exited = asyncio.Event()
        self.terminate_called = False
        self.kill_called = False

    async def wait(self) -> int:
        await self._exited.wait()
        assert self.returncode is not None
        return self.returncode

    def terminate(self) -> None:
        self.terminate_called = True
        self._exit(0)

    def kill(self) -> None:
        self.kill_called = True
        self._exit(-9)

    def _exit(self, code: int) -> None:
        if self.returncode is None:
            self.returncode = code
        self._exited.set()

    def crash(self, code: int = 1) -> None:
        """Simulate ffmpeg exiting on its own (not via terminate/kill)."""
        self._exit(code)


class _FakeTargetReader:
    """Stand-in for the asyncio.StreamReader BlinkLiveStream.auth() creates.

    Delivers each entry of *chunks* on successive read() calls regardless
    of the requested size, matching the real short-read-prone behavior
    _patch_short_reads works around — a caller must accumulate across
    several of these to get a full frame.
    """

    def __init__(self, chunks: list[bytes] | None = None) -> None:
        self._chunks = list(chunks or [])

    async def read(self, n: int = -1) -> bytes:
        del n  # a real short read ignores how much the caller asked for
        if not self._chunks:
            return b""
        return self._chunks.pop(0)


class _FakeStream:
    """Stand-in for blinkpy's BlinkLiveStream."""

    def __init__(self, url: str = "tcp://127.0.0.1:12345") -> None:
        self.url = url
        self.started = False
        self.stopped = False
        self.start = AsyncMock(side_effect=self._do_start)
        self.auth = AsyncMock(side_effect=self._do_auth)
        self.target_reader: _FakeTargetReader | None = None
        self._feed_event = asyncio.Event()
        self.recv = AsyncMock()
        self.poll = AsyncMock()
        self.aclose = AsyncMock()

    async def _do_start(self, port: int = 0) -> None:
        del port  # required to match BlinkLiveStream.start()'s signature
        self.started = True

    async def _do_auth(self) -> None:
        self.target_reader = _FakeTargetReader()

    def stop(self) -> None:
        self.stopped = True
        self._feed_event.set()

    async def feed(self) -> None:
        # Real feed() runs until stop()/cancellation — block until stop().
        await self._feed_event.wait()


def _make_camera(stream: _FakeStream | None = None) -> MagicMock:
    camera = MagicMock()
    camera.init_livestream = AsyncMock(return_value=stream or _FakeStream())
    return camera


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def camera_registry() -> dict[str, Any]:
    return {}


def _get_camera_from(registry: dict[str, Any]):
    def get_camera(name: str):
        for cam_name, cam in registry.items():
            if cam_name.lower() == name.lower():
                return cam
        return None

    return get_camera


@pytest.fixture
def manager(camera_registry: dict[str, Any]) -> LiveViewManager:
    return LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        idle_timeout=30.0,
        max_session_duration=120.0,
        sweep_interval=0.05,
        init_timeout=0.2,
        startup_timeout=0.3,
        terminate_timeout=0.05,
        feed_shutdown_timeout=0.2,
        start_retry_delay=0,
    )


def _mock_exec(proc: _FakeProcess | list[_FakeProcess]):
    if isinstance(proc, list):
        return patch(_SUBPROCESS_EXEC, AsyncMock(side_effect=proc))
    return patch(_SUBPROCESS_EXEC, AsyncMock(return_value=proc))


# ---------------------------------------------------------------------------
# _patch_short_reads — the blinkpy short-read workaround
# ---------------------------------------------------------------------------


async def test_patch_short_reads_accumulates_fragmented_delivery() -> None:
    """A frame split across several short reads must still come back whole.

    Mirrors the real bug: blinkpy's recv() asks for e.g. 9 header bytes or
    a ~1316-byte payload in one read() call, but the underlying data can
    legitimately arrive in smaller pieces with no EOF in sight.
    """
    stream = _FakeStream()
    _patch_short_reads(stream)

    await stream.auth()
    assert stream.target_reader is not None
    stream.target_reader._chunks = [b"AAA", b"BBB", b"CC"]

    result = await stream.target_reader.read(8)

    assert result == b"AAABBBCC"


async def test_patch_short_reads_stops_at_genuine_eof() -> None:
    """Fewer bytes than requested is fine once the source is truly done."""
    stream = _FakeStream()
    _patch_short_reads(stream)

    await stream.auth()
    assert stream.target_reader is not None
    stream.target_reader._chunks = [b"AB"]  # then EOF (empty read)

    result = await stream.target_reader.read(8)

    assert result == b"AB"


async def test_patch_short_reads_passes_through_non_positive_n() -> None:
    """read() with no size (or 0) is passed straight through, unaccumulated."""
    stream = _FakeStream()
    _patch_short_reads(stream)

    await stream.auth()
    assert stream.target_reader is not None
    stream.target_reader._chunks = [b"whatever"]

    result = await stream.target_reader.read(-1)

    assert result == b"whatever"


async def test_patch_short_reads_leaves_original_auth_behavior_intact() -> None:
    """The wrapper must still actually perform the real auth()."""
    stream = _FakeStream()
    _patch_short_reads(stream)

    assert stream.target_reader is None
    await stream.auth()
    assert stream.target_reader is not None


# ---------------------------------------------------------------------------
# start_session
# ---------------------------------------------------------------------------


async def test_start_session_happy_path(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    stream = _FakeStream(url="tcp://127.0.0.1:9999")
    camera_registry["Front Door"] = _make_camera(stream)
    proc = _FakeProcess()

    with _mock_exec(proc) as mock_exec:
        status = await manager.start_session("Front Door")

    try:
        assert status.active is True
        assert status.camera == "Front Door"
        assert status.state == "starting"
        assert status.session_id
        assert stream.started is True

        args, kwargs = mock_exec.call_args
        assert args[0] == "ffmpeg"
        assert args[args.index("-c") + 1] == "copy"
        assert args[args.index("-f", args.index("-i")) + 1] == "hls"
        assert args[args.index("-i") + 1] == "tcp://127.0.0.1:9999"
        assert "delete_segments" in args[args.index("-hls_flags") + 1]
        assert "omit_endlist" in args[args.index("-hls_flags") + 1]

        hls_dir = manager.get_hls_dir(status.session_id)
        assert hls_dir is not None
        assert hls_dir.is_dir()
        assert kwargs["cwd"] == str(hls_dir)
        assert kwargs["stderr"] == asyncio.subprocess.PIPE
        assert args[args.index("-f") + 1] == "mpegts"
        assert "temp_file" in args[args.index("-hls_flags") + 1]
        assert args[args.index("-hls_delete_threshold") + 1] == "2"
    finally:
        await manager.stop_session(status.session_id)


async def test_ffmpeg_is_told_not_to_spend_the_session_probing(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    """The startup-latency settings, pinned because nothing else notices.

    A Blink live view runs about 30 seconds, and ffmpeg's default probe
    window is 5 of them — measured 8.62s to a playable playlist at the
    default versus 4.55s capped. Dropping these back to ffmpeg's defaults
    would not fail any other test; it would just quietly hand the user a
    loading spinner for a third of the session. The lower bound matters
    too: at ``-analyzeduration 0`` ffmpeg is no quicker and silently
    produces video-only segments, so this asserts a real value rather
    than merely "an override is present".
    """
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()

    with _mock_exec(proc) as mock_exec:
        status = await manager.start_session("Front Door")

    try:
        args, _kwargs = mock_exec.call_args
        analyze = int(args[args.index("-analyzeduration") + 1])
        assert 0 < analyze <= 1_000_000
        assert int(args[args.index("-probesize") + 1]) > 0
        # Both must precede -i: ffmpeg applies them to the input, and
        # after -i they would silently apply to nothing.
        assert args.index("-analyzeduration") < args.index("-i")
        assert args.index("-probesize") < args.index("-i")
        # A shorter target segment lets the first one close sooner; the
        # list grows to keep the live window the same length.
        assert int(args[args.index("-hls_time") + 1]) <= 2
        assert int(args[args.index("-hls_list_size") + 1]) >= 12
    finally:
        await manager.stop_session(status.session_id)


async def test_start_session_idempotent_same_camera_case_insensitive(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera = _make_camera()
    camera_registry["Front Door"] = camera
    proc = _FakeProcess()

    with _mock_exec(proc) as mock_exec:
        first = await manager.start_session("Front Door")
        second = await manager.start_session("front door")

    try:
        assert first.session_id == second.session_id
        camera.init_livestream.assert_awaited_once()
        assert mock_exec.call_count == 1
    finally:
        await manager.stop_session(first.session_id)


async def test_start_session_concurrent_calls_serialize_via_lock(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera = _make_camera()
    camera_registry["Front Door"] = camera
    proc = _FakeProcess()

    with _mock_exec(proc) as mock_exec:
        results = await asyncio.gather(
            manager.start_session("Front Door"),
            manager.start_session("Front Door"),
        )

    try:
        assert results[0].session_id == results[1].session_id
        assert mock_exec.call_count == 1
        camera.init_livestream.assert_awaited_once()
    finally:
        await manager.stop_session(results[0].session_id)


async def test_start_session_switching_camera_tears_down_old(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    stream_a = _FakeStream()
    stream_b = _FakeStream()
    camera_registry["Front Door"] = _make_camera(stream_a)
    camera_registry["Backyard"] = _make_camera(stream_b)
    proc_a, proc_b = _FakeProcess(), _FakeProcess()

    with _mock_exec([proc_a, proc_b]):
        status_a = await manager.start_session("Front Door")
        status_b = await manager.start_session("Backyard")

    try:
        assert status_a.session_id != status_b.session_id
        assert stream_a.stopped is True
        assert proc_a.terminate_called is True
        assert stream_b.stopped is False
        current = manager.get_status()
        assert current.camera == "Backyard"
        assert current.session_id == status_b.session_id
    finally:
        await manager.stop_session(status_b.session_id)


async def test_start_session_camera_not_found(manager: LiveViewManager) -> None:
    with pytest.raises(CameraNotFoundError):
        await manager.start_session("Nonexistent")
    assert manager.get_status().active is False


async def test_start_session_init_livestream_timeout(
    camera_registry: dict[str, Any],
) -> None:
    async def _never_returns(*_args: Any, **_kwargs: Any) -> None:
        await asyncio.sleep(1)

    camera = MagicMock()
    camera.init_livestream = AsyncMock(side_effect=_never_returns)
    camera_registry["Front Door"] = camera
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        init_timeout=0.05,
    )

    with pytest.raises(LiveViewError, match="did not respond"):
        await mgr.start_session("Front Door")
    assert mgr.get_status().active is False


async def test_start_session_unsupported_camera(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera = MagicMock()
    camera.init_livestream = AsyncMock(side_effect=NotImplementedError("rtsp://x"))
    camera_registry["Front Door"] = camera

    with pytest.raises(LiveViewError, match="does not support live view"):
        await manager.start_session("Front Door")


async def test_start_session_malformed_blink_response(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera = MagicMock()
    camera.init_livestream = AsyncMock(side_effect=KeyError("server"))
    camera_registry["Front Door"] = camera

    with pytest.raises(LiveViewError, match="did not start a live view"):
        await manager.start_session("Front Door")
    assert camera.init_livestream.await_count == 3


@pytest.mark.parametrize(
    "refusal",
    [
        ValueError("Liveview response missing server"),
        KeyError("server"),
        TypeError("'NoneType' is not subscriptable"),
    ],
)
async def test_a_live_view_blink_refused_is_asked_for_again(
    manager: LiveViewManager,
    camera_registry: dict[str, Any],
    refusal: Exception,
) -> None:
    camera = MagicMock()
    camera.init_livestream = AsyncMock(side_effect=[refusal, _FakeStream()])
    camera_registry["Front Door"] = camera

    with _mock_exec(_FakeProcess()):
        status = await manager.start_session("Front Door")

    assert status.active
    assert camera.init_livestream.await_count == 2
    await manager.stop_session()


@pytest.mark.parametrize("answer", [{"code": 307, "message": "System is busy"}, None])
async def test_a_busy_or_silent_blink_is_asked_again_by_a_real_camera(
    monkeypatch: pytest.MonkeyPatch,
    camera_registry: dict[str, Any],
    answer: dict[str, Any] | None,
) -> None:
    """What blinkpy itself raises for these, so a new release cannot quietly
    change it: only the request on the wire is faked."""
    post = AsyncMock(return_value=answer)
    monkeypatch.setattr(api, "http_post", post)
    sync = MagicMock()
    sync.network_id = 1
    sync.blink.account_id = 2
    sync.blink.urls.base_url = "https://rest-test.immedia-semi.com"
    camera_registry["Front Door"] = BlinkCamera(sync)
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        start_retry_delay=0.0,
    )

    with pytest.raises(LiveViewError, match="did not start a live view"):
        await mgr.start_session("Front Door")

    assert post.await_count == 3


async def test_refusals_stop_being_retried_once_the_time_is_used_up(
    camera_registry: dict[str, Any],
) -> None:
    camera = MagicMock()
    camera.init_livestream = AsyncMock(side_effect=KeyError("server"))
    camera_registry["Front Door"] = camera
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        init_timeout=1.0,
        start_retry_delay=2.0,
    )

    with pytest.raises(LiveViewError, match="did not start a live view"):
        await mgr.start_session("Front Door")

    camera.init_livestream.assert_awaited_once()


@pytest.mark.parametrize(
    "exc", [TokenRefreshFailed("x"), LoginError("x"), UnauthorizedError("x")]
)
async def test_start_session_auth_fatal_exceptions_propagate_unwrapped(
    manager: LiveViewManager, camera_registry: dict[str, Any], exc: Exception
) -> None:
    camera = MagicMock()
    camera.init_livestream = AsyncMock(side_effect=exc)
    camera_registry["Front Door"] = camera

    with pytest.raises(type(exc)):
        await manager.start_session("Front Door")


async def test_start_session_generic_exception_wrapped(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera = MagicMock()
    camera.init_livestream = AsyncMock(side_effect=RuntimeError("boom"))
    camera_registry["Front Door"] = camera

    with pytest.raises(LiveViewError, match="Could not start live view") as caught:
        await manager.start_session("Front Door")
    # The kind of failure reaches the browser; the library's own text does not.
    assert "RuntimeError" in str(caught.value)
    assert "boom" not in str(caught.value)
    assert str(caught.value) in PUBLIC_MESSAGES


async def test_a_library_exception_class_is_reported_only_as_an_error(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    """Only a built-in exception's name is passed on as the kind of failure;
    a library's own class name is not something a person can look up."""

    class BlinkWhateverError(Exception):
        pass

    camera = MagicMock()
    camera.init_livestream = AsyncMock(side_effect=BlinkWhateverError("boom"))
    camera_registry["Front Door"] = camera

    with pytest.raises(LiveViewError) as caught:
        await manager.start_session("Front Door")
    assert str(caught.value) == (
        "Could not start live view (Error). The add-on log has the details."
    )
    assert str(caught.value) in PUBLIC_MESSAGES


def test_every_sentence_the_module_raises_can_be_shown() -> None:
    for sentence in (
        (
            "The camera did not respond to the live view request in "
            "time — check that it's online."
        ),
        "This camera does not support live view.",
        (
            "Blink did not start a live view. The camera may be busy or offline; "
            "try again in a moment."
        ),
        "Could not open a local port for the live view relay.",
        "ffmpeg is not available on this system.",
    ):
        assert sentence in PUBLIC_MESSAGES


async def test_start_session_ffmpeg_missing_cleans_up_stream(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    stream = _FakeStream()
    camera_registry["Front Door"] = _make_camera(stream)

    with (
        patch(_SUBPROCESS_EXEC, AsyncMock(side_effect=FileNotFoundError("no ffmpeg"))),
        pytest.raises(LiveViewError, match="ffmpeg is not available"),
    ):
        await manager.start_session("Front Door")

    assert stream.stopped is True
    assert manager.get_status().active is False


async def test_start_session_port_bind_failure(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    stream = _FakeStream()
    stream.start = AsyncMock(side_effect=OSError("address already in use"))
    camera_registry["Front Door"] = _make_camera(stream)

    with pytest.raises(LiveViewError, match="Could not open a local port"):
        await manager.start_session("Front Door")
    # init_livestream() already opened an authenticated session against
    # Blink's cloud, which holds a live view open on the camera itself —
    # leaking it on a battery-powered camera is not merely untidy.
    assert stream.stopped is True


async def test_start_session_relay_failure_releases_the_stream(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    """Any relay start failure, not just a port bind, has to release it."""
    stream = _FakeStream()
    stream.start = AsyncMock(side_effect=RuntimeError("relay refused"))
    camera_registry["Front Door"] = _make_camera(stream)

    with pytest.raises(LiveViewError, match="Could not start live view") as caught:
        await manager.start_session("Front Door")
    assert "relay refused" not in str(caught.value)
    assert stream.stopped is True


async def test_teardown_completes_even_if_stopping_the_stream_raises(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    """self._session is already cleared by then, so a raise here would
    strand the session's background tasks and its temp directory with
    nothing left holding a reference to clean them up."""
    stream = _FakeStream()
    stream.stop = MagicMock(side_effect=RuntimeError("already closed"))
    camera_registry["Front Door"] = _make_camera(stream)

    # Starting a session spawns ffmpeg — mocked here like every other
    # session test in this file, so the suite stays hermetic rather than
    # depending on ffmpeg being installed wherever it runs.
    with _mock_exec(_FakeProcess()):
        status = await manager.start_session("Front Door")
    assert status.session_id is not None
    hls_dir = manager.get_hls_dir(status.session_id)
    assert hls_dir is not None

    assert await manager.stop_session() is True
    assert manager.get_status().active is False
    assert not hls_dir.exists()


# ---------------------------------------------------------------------------
# stop_session / heartbeat
# ---------------------------------------------------------------------------


async def test_stop_session_active(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")
    assert status.session_id
    hls_dir = manager.get_hls_dir(status.session_id)
    assert hls_dir is not None
    assert hls_dir.is_dir()

    stopped = await manager.stop_session(status.session_id)

    assert stopped is True
    assert manager.get_status().active is False
    assert proc.terminate_called is True
    assert not hls_dir.exists()


async def test_stop_session_nothing_active(manager: LiveViewManager) -> None:
    assert await manager.stop_session() is False
    assert await manager.stop_session("some-id") is False


async def test_stop_session_stale_id_leaves_real_session_untouched(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")

    try:
        assert await manager.stop_session("not-the-real-id") is False
        current = manager.get_status()
        assert current.active is True
        assert current.session_id == status.session_id
    finally:
        await manager.stop_session(status.session_id)


async def test_stop_session_omitted_id_stops_whatever_is_active(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        await manager.start_session("Front Door")

    assert await manager.stop_session() is True
    assert manager.get_status().active is False


async def test_stop_session_does_not_record_ffmpeg_exit_as_crash(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    """Validates the `stopping` flag: intentional termination must not be
    misread by _watch_ffmpeg as an unexpected crash."""
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")
    internal_session = manager._session
    assert internal_session is not None

    await manager.stop_session(status.session_id)

    assert proc.terminate_called is True
    assert internal_session.error is None


async def test_heartbeat_matching_session_advances_last_heartbeat(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")
    assert status.session_id

    try:
        internal_session = manager._session
        assert internal_session is not None
        before = internal_session.last_heartbeat
        await asyncio.sleep(0.01)

        assert manager.heartbeat(status.session_id) is True
        assert internal_session.last_heartbeat > before
    finally:
        await manager.stop_session(status.session_id)


async def test_heartbeat_unknown_session_returns_false(
    manager: LiveViewManager,
) -> None:
    assert manager.heartbeat("nope") is False


async def test_heartbeat_stale_id_with_active_session_returns_false(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")

    try:
        assert manager.heartbeat("stale-id") is False
    finally:
        await manager.stop_session(status.session_id)


# ---------------------------------------------------------------------------
# Status / list_cameras
# ---------------------------------------------------------------------------


def test_get_status_inactive(manager: LiveViewManager) -> None:
    status = manager.get_status()
    assert status.active is False
    assert status.session_id is None
    assert status.camera is None


async def test_status_transitions_starting_to_live(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")
    assert status.session_id

    try:
        assert manager.get_status().state == "starting"
        hls_dir = manager.get_hls_dir(status.session_id)
        assert hls_dir is not None
        (hls_dir / "seg_00000.ts").write_bytes(b"segment")
        (hls_dir / "stream.m3u8").write_text("#EXTM3U\n#EXTINF:2.0,\nseg_00000.ts\n")
        assert manager.get_status().state == "live"
    finally:
        await manager.stop_session(status.session_id)


async def test_status_stays_starting_when_playlist_exists_with_no_segment_yet(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    """ffmpeg creates the manifest file before it has written any segment
    into it — state must not flip to "live" (and the frontend must not
    source the player) against a manifest with nothing playable in it yet,
    or Video.js fatally errors with no retry."""
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")
    assert status.session_id

    try:
        hls_dir = manager.get_hls_dir(status.session_id)
        assert hls_dir is not None
        (hls_dir / "stream.m3u8").write_text("#EXTM3U\n#EXT-X-VERSION:3\n")
        assert manager.get_status().state == "starting"
    finally:
        await manager.stop_session(status.session_id)


async def test_status_stays_starting_when_playlist_references_missing_segment(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    """A manifest is not playable until its referenced segment is present."""
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")
    assert status.session_id

    try:
        hls_dir = manager.get_hls_dir(status.session_id)
        assert hls_dir is not None
        (hls_dir / "stream.m3u8").write_text("#EXTM3U\n#EXTINF:2.0,\nseg_00000.ts\n")
        assert manager.get_status().state == "starting"
        (hls_dir / "stream.m3u8").write_text("not an HLS playlist\n")
        assert manager.get_status().state == "starting"
    finally:
        await manager.stop_session(status.session_id)


async def test_status_error_state_includes_stderr_tail(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")

    try:
        internal_session = manager._session
        assert internal_session is not None
        internal_session.error = "ffmpeg exited unexpectedly (code 1)"
        internal_session.stderr_tail = "Connection refused"
        s = manager.get_status()
        assert s.state == "error"
        assert "exited unexpectedly" in (s.error or "")
        assert "Connection refused" in (s.error or "")
    finally:
        await manager.stop_session(status.session_id)


def test_get_hls_dir_unknown_session_returns_none(manager: LiveViewManager) -> None:
    assert manager.get_hls_dir("nope") is None


def test_list_cameras_delegates_to_injected_callable(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    camera_registry["Backyard"] = _make_camera()
    assert set(manager.list_cameras()) == {"Front Door", "Backyard"}


async def test_rename_camera_updates_active_session_status(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")

    try:
        await manager.rename_camera("Front Door", "Entryway")
        assert manager.get_status().camera == "Entryway"
    finally:
        await manager.stop_session(status.session_id)


# ---------------------------------------------------------------------------
# Sweep loop — idle timeout / hard cap / crash detection
# ---------------------------------------------------------------------------


async def test_sweep_tears_down_idle_session(camera_registry: dict[str, Any]) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        idle_timeout=0.05,
        max_session_duration=999,
        startup_timeout=999,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")
    assert status.session_id
    hls_dir = mgr.get_hls_dir(status.session_id)
    assert hls_dir is not None

    await asyncio.sleep(0.1)
    await mgr._sweep_once()

    assert mgr.get_status().active is False
    assert not hls_dir.exists()


async def test_sweep_leaves_recently_heartbeated_session(
    camera_registry: dict[str, Any],
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        idle_timeout=10.0,
        max_session_duration=999,
        startup_timeout=999,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")
    assert status.session_id

    try:
        mgr.heartbeat(status.session_id)
        await mgr._sweep_once()
        assert mgr.get_status().active is True
    finally:
        await mgr.stop_session(status.session_id)


async def test_sweep_tears_down_past_max_duration_regardless_of_heartbeat(
    camera_registry: dict[str, Any],
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        idle_timeout=999,
        max_session_duration=0.05,
        startup_timeout=999,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")
    assert status.session_id
    mgr.heartbeat(status.session_id)

    await asyncio.sleep(0.1)
    await mgr._sweep_once()

    assert mgr.get_status().active is False


async def test_sweep_never_went_live_grace_window_then_teardown(
    camera_registry: dict[str, Any],
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        idle_timeout=999,
        max_session_duration=999,
        startup_timeout=0.05,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")
    # Never write stream.m3u8 to disk -> state stays "starting" forever.

    await asyncio.sleep(0.1)
    await mgr._sweep_once()
    first = mgr.get_status()
    assert first.active is True
    assert first.state == "error"
    assert status.session_id == first.session_id

    # One full extra tick of grace before teardown (see
    # test_ffmpeg_crash_error_survives_one_full_sweep_tick_before_teardown
    # for why) — the session must still be visible, error and all, right
    # after the tick that first notices the timeout.
    await mgr._sweep_once()
    still_visible = mgr.get_status()
    assert still_visible.active is True
    assert still_visible.state == "error"

    await mgr._sweep_once()
    assert mgr.get_status().active is False


async def test_upstream_feed_ending_reports_error_and_stops_ffmpeg(
    camera_registry: dict[str, Any],
) -> None:
    """A blinkpy relay ending must not leave the UI in a permanent live state."""
    stream = _FakeStream()
    camera_registry["Front Door"] = _make_camera(stream)
    proc = _FakeProcess()
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        idle_timeout=999,
        max_session_duration=999,
        startup_timeout=999,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")
    assert status.session_id

    stream.stop()
    await asyncio.sleep(0.05)

    current = mgr.get_status()
    assert current.state == "error"
    assert "before a playable video was received" in (current.error or "")
    assert proc.terminate_called is True

    await mgr.stop_session(status.session_id)


async def test_upstream_feed_ending_after_video_reports_relay_error(
    camera_registry: dict[str, Any],
) -> None:
    """A relay that ends after producing video reports the right failure."""
    stream = _FakeStream()
    camera_registry["Front Door"] = _make_camera(stream)
    proc = _FakeProcess()
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        idle_timeout=999,
        max_session_duration=999,
        startup_timeout=999,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")
    assert status.session_id

    hls_dir = mgr.get_hls_dir(status.session_id)
    assert hls_dir is not None
    (hls_dir / "seg_00000.ts").write_bytes(b"segment")
    (hls_dir / "stream.m3u8").write_text("#EXTM3U\n#EXTINF:2.0,\nseg_00000.ts\n")
    stream.stop()
    await asyncio.sleep(0.05)

    current = mgr.get_status()
    assert current.state == "error"
    assert "live view stream ended. Pick the camera again" in (current.error or "")

    await mgr.stop_session(status.session_id)


async def test_upstream_feed_error_ignores_ffmpeg_process_race(
    camera_registry: dict[str, Any],
) -> None:
    """A feed failure remains visible if ffmpeg exits during cleanup."""
    stream = _FakeStream()
    camera_registry["Front Door"] = _make_camera(stream)
    proc = _FakeProcess()
    proc.terminate = MagicMock(side_effect=ProcessLookupError)
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        idle_timeout=999,
        max_session_duration=999,
        startup_timeout=999,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")
    assert status.session_id

    async def _fail_feed() -> None:
        raise RuntimeError("relay failed")

    feed_task = asyncio.create_task(_fail_feed())
    with pytest.raises(RuntimeError, match="relay failed"):
        _ = await feed_task

    internal_session = mgr._session
    assert internal_session is not None
    mgr._handle_feed_done(internal_session, feed_task)

    current = mgr.get_status()
    assert current.state == "error"
    assert "relay failed" in (current.error or "")
    proc.terminate.assert_called_once_with()

    # Mark the fake process as already gone so teardown does not race the
    # deliberately-raising terminate() mock a second time.
    proc._exit(0)
    await mgr.stop_session(status.session_id)


async def test_upstream_feed_done_preserves_existing_error_and_exited_ffmpeg(
    camera_registry: dict[str, Any],
) -> None:
    """A later feed callback must not overwrite an earlier process error."""
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        idle_timeout=999,
        max_session_duration=999,
        startup_timeout=999,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")
    assert status.session_id

    internal_session = mgr._session
    assert internal_session is not None
    internal_session.error = "ffmpeg already failed"
    proc._exit(1)

    async def _done_feed() -> None:
        return None

    feed_task = asyncio.create_task(_done_feed())
    _ = await feed_task
    mgr._handle_feed_done(internal_session, feed_task)

    assert mgr.get_status().error == "ffmpeg already failed"
    await mgr.stop_session(status.session_id)


async def test_ffmpeg_crash_error_survives_one_full_sweep_tick_before_teardown(
    camera_registry: dict[str, Any],
) -> None:
    """Regression test: a session whose error was set by _watch_ffmpeg (not
    by _sweep_once itself) must still survive the *next* sweep tick with its
    error intact, not disappear on it — otherwise a status poll unlucky
    enough to land between that tick and the frontend's next check never
    sees why live view stopped, and the UI just looks like it's stuck
    loading forever. Regression coverage for that exact bug."""
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        idle_timeout=999,
        max_session_duration=999,
        startup_timeout=999,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")
    assert status.session_id
    hls_dir = mgr.get_hls_dir(status.session_id)
    assert hls_dir is not None

    proc.crash(code=137)
    await asyncio.sleep(0.05)  # let _watch_ffmpeg's task observe the exit

    first = mgr.get_status()
    assert first.active is True
    assert first.state == "error"
    assert "code 137" in (first.error or "")

    # First sweep tick to see the error: must NOT tear down yet.
    await mgr._sweep_once()
    still_visible = mgr.get_status()
    assert still_visible.active is True
    assert still_visible.state == "error"
    assert "code 137" in (still_visible.error or "")
    assert hls_dir.exists()

    # Second tick: now it's had its one full tick of visibility.
    await mgr._sweep_once()
    assert mgr.get_status().active is False
    assert not hls_dir.exists()


async def test_ffmpeg_exit_finalizes_the_playlist_for_a_still_buffering_player(
    camera_registry: dict[str, Any],
) -> None:
    """Regression test: when ffmpeg exits (crash or a clean, expected end --
    Blink's own live-view sessions run for a limited duration regardless of
    anything this add-on controls, so an "unexpected" exit here is the
    normal way a healthy session ends too), the manifest it left behind
    must gain a terminal #EXT-X-ENDLIST. Without it, a browser player still
    watching has no way to tell "buffering, more is coming" from "this is
    over" -- it keeps re-requesting a next segment that will never arrive
    until Video.js gives up and raises a generic "the media could not be
    loaded" error, even though the recording itself completed successfully
    (see _finalize_playlist's own docstring for the full mechanism)."""
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        idle_timeout=999,
        max_session_duration=999,
        startup_timeout=999,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")
    assert status.session_id
    hls_dir = mgr.get_hls_dir(status.session_id)
    assert hls_dir is not None

    # A live, healthy manifest -- omit_endlist means ffmpeg never writes
    # this tag itself while the session is still healthy.
    (hls_dir / "seg_00000.ts").write_bytes(b"segment")
    (hls_dir / "stream.m3u8").write_text("#EXTM3U\n#EXTINF:2.0,\nseg_00000.ts\n")

    proc.crash(code=0)  # a clean exit code -- Blink's side just stopped sending
    await asyncio.sleep(0.05)  # let _watch_ffmpeg observe the exit

    manifest_text = (hls_dir / "stream.m3u8").read_text()
    assert "#EXT-X-ENDLIST" in manifest_text
    # The original content is preserved (appended to), not replaced.
    assert "seg_00000.ts" in manifest_text

    await mgr.stop_session(status.session_id)


@pytest.mark.parametrize(
    ("playable", "expected"),
    [(True, "live view stream ended. Pick"), (False, "before a playable video")],
)
async def test_a_clean_ffmpeg_exit_says_whether_anything_had_played(
    manager: LiveViewManager,
    camera_registry: dict[str, Any],
    playable: bool,
    expected: str,
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")
    assert status.session_id
    hls_dir = manager.get_hls_dir(status.session_id)
    assert hls_dir is not None
    if playable:
        (hls_dir / "seg_00000.ts").write_bytes(b"segment")
        (hls_dir / "stream.m3u8").write_text("#EXTM3U\n#EXTINF:2.0,\nseg_00000.ts\n")

    proc.crash(code=0)
    await asyncio.sleep(0.05)

    assert expected in (manager.get_status().error or "")
    await manager.stop_session(status.session_id)


async def test_a_relay_that_raises_after_video_is_reported_as_failed(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    with _mock_exec(_FakeProcess()):
        status = await manager.start_session("Front Door")
    assert status.session_id
    hls_dir = manager.get_hls_dir(status.session_id)
    assert hls_dir is not None
    (hls_dir / "seg_00000.ts").write_bytes(b"segment")
    (hls_dir / "stream.m3u8").write_text("#EXTM3U\n#EXTINF:2.0,\nseg_00000.ts\n")

    async def _fail_feed() -> None:
        raise RuntimeError("connection reset")

    feed_task = asyncio.create_task(_fail_feed())
    with pytest.raises(RuntimeError):
        _ = await feed_task
    session = manager._session
    assert session is not None
    manager._handle_feed_done(session, feed_task)

    assert "relay failed: connection reset" in (manager.get_status().error or "")
    await manager.stop_session(status.session_id)


async def test_finalize_playlist_is_idempotent_and_tolerates_a_missing_manifest(
    tmp_path: Path,
) -> None:
    """Calling it twice must not duplicate the tag, and a manifest that was
    never written (ffmpeg crashed before producing anything) must not
    raise -- both real paths _watch_ffmpeg can reach it from."""
    await LiveViewManager._finalize_playlist(tmp_path)  # no manifest at all
    assert not (tmp_path / "stream.m3u8").exists()

    (tmp_path / "stream.m3u8").write_text("#EXTM3U\n#EXTINF:2.0,\nseg_00000.ts\n")
    await LiveViewManager._finalize_playlist(tmp_path)
    await LiveViewManager._finalize_playlist(tmp_path)

    text = (tmp_path / "stream.m3u8").read_text()
    assert text.count("#EXT-X-ENDLIST") == 1


async def test_finalize_playlist_adds_a_newline_before_the_tag_if_missing(
    tmp_path: Path,
) -> None:
    """ffmpeg always writes a trailing newline in practice, but the append
    must not glue the tag onto the same line as whatever came before it if
    it ever doesn't."""
    (tmp_path / "stream.m3u8").write_text("#EXTM3U\n#EXTINF:2.0,\nseg_00000.ts")

    await LiveViewManager._finalize_playlist(tmp_path)

    lines = (tmp_path / "stream.m3u8").read_text().splitlines()
    assert lines[-2] == "seg_00000.ts"
    assert lines[-1] == "#EXT-X-ENDLIST"


async def test_finalize_playlist_tolerates_a_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A permission error (or anything else) writing the finalized manifest
    back out must not raise -- this runs from _watch_ffmpeg, which has
    nothing useful to do with that failure beyond leaving the stream as
    still-technically-live, no worse than before this fix existed.

    Mocks Path.write_text directly rather than chmod-ing the file
    read-only: chmod-based failure injection is silently bypassed when the
    test process runs as root (e.g. act's Docker containers default to
    root, unlike real GitHub Actions' non-root runner) -- root ignores
    standard Unix permission bits, so the "failure" would never actually
    happen and this test would pass for the wrong reason."""
    playlist = tmp_path / "stream.m3u8"
    playlist.write_text("#EXTM3U\n#EXTINF:2.0,\nseg_00000.ts\n")
    monkeypatch.setattr(
        Path, "write_text", MagicMock(side_effect=PermissionError("read-only"))
    )

    await LiveViewManager._finalize_playlist(tmp_path)

    assert "#EXT-X-ENDLIST" not in playlist.read_text()


async def test_sweep_once_noop_when_nothing_active(manager: LiveViewManager) -> None:
    await manager._sweep_once()
    assert manager.get_status().active is False


# ---------------------------------------------------------------------------
# Manager lifecycle: start()/stop()/close()
# ---------------------------------------------------------------------------


def test_stop_sets_running_false(manager: LiveViewManager) -> None:
    manager._running = True
    manager.stop()
    assert manager._running is False


async def test_start_runs_loop_and_exits_on_stop(manager: LiveViewManager) -> None:
    task = asyncio.create_task(manager.start())
    await asyncio.sleep(0.05)
    assert manager._running is True

    manager.stop()
    await asyncio.wait_for(task, timeout=2)

    assert manager._running is False


async def test_start_exits_on_cancelled_error(manager: LiveViewManager) -> None:
    task = asyncio.create_task(manager.start())
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        _ = await task


async def test_start_logs_and_reraises_cancellation_during_sweep(
    manager: LiveViewManager,
) -> None:
    """Cancellation while _sweep_once() itself is running (not just during
    the interruptible sleep) must still propagate out of start()."""
    hang = asyncio.Event()

    async def _hang() -> None:
        await hang.wait()

    with patch.object(manager, "_sweep_once", AsyncMock(side_effect=_hang)):
        task = asyncio.create_task(manager.start())
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            _ = await task


async def test_start_logs_exception_and_continues(manager: LiveViewManager) -> None:
    with patch.object(
        manager, "_sweep_once", AsyncMock(side_effect=RuntimeError("boom"))
    ) as mock_sweep:
        task = asyncio.create_task(manager.start())
        await asyncio.sleep(0.1)
        manager.stop()
        await asyncio.wait_for(task, timeout=2)

    assert mock_sweep.await_count >= 1


async def test_stop_during_sleep_returns_promptly(manager: LiveViewManager) -> None:
    """start()'s wait between sweeps is chunked so stop() takes effect within
    one chunk (1s) rather than a whole sweep interval.

    The timeout has to sit between those two: above the 1s chunk the loop is
    already sleeping in when stop() lands, and well below the 5s interval a
    non-interruptible sleep would take. It used to be 1.0, which is the chunk
    length itself — leaving ~20ms of margin and failing roughly one run in
    six.
    """
    manager._sweep_interval = 5.0  # would time out below if not interruptible
    task = asyncio.create_task(manager.start())
    await asyncio.sleep(0.02)

    manager.stop()
    await asyncio.wait_for(task, timeout=3.0)


async def test_close_stops_loop_and_tears_down_active_session(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        await manager.start_session("Front Door")
    manager._running = True

    await manager.close()

    assert manager._running is False
    assert manager.get_status().active is False
    assert proc.terminate_called is True


async def test_close_noop_when_nothing_active(manager: LiveViewManager) -> None:
    await manager.close()
    assert manager.get_status().active is False


# ---------------------------------------------------------------------------
# ffmpeg terminate/kill escalation
# ---------------------------------------------------------------------------


async def test_teardown_kills_ffmpeg_if_it_ignores_terminate(
    camera_registry: dict[str, Any],
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    # Make terminate() a no-op so the manager's terminate_timeout must elapse
    # and escalate to kill().
    proc.terminate = MagicMock(
        side_effect=lambda: setattr(proc, "terminate_called", True)
    )
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        terminate_timeout=0.02,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")

    await mgr.stop_session(status.session_id)

    assert proc.terminate_called is True
    assert proc.kill_called is True


async def test_teardown_skips_terminate_if_already_exited(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")
    proc.crash(code=0)  # already exited before stop_session runs
    await asyncio.sleep(0.02)  # let _watch_ffmpeg observe it (harmless here)

    await manager.stop_session(status.session_id)

    assert proc.terminate_called is False


# ---------------------------------------------------------------------------
# _drain_stderr
# ---------------------------------------------------------------------------


async def test_drain_stderr_returns_immediately_when_stderr_is_none(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    proc.stderr = None
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")
    assert status.session_id

    try:
        internal_session = manager._session
        assert internal_session is not None
        assert internal_session.stderr_task is not None
        await asyncio.wait_for(internal_session.stderr_task, timeout=1)
        assert internal_session.stderr_tail == ""
    finally:
        await manager.stop_session(status.session_id)


async def test_drain_stderr_captures_lines_into_tail(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess(stderr_lines=[b"Connection refused\n", b"retrying...\n"])
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")
    assert status.session_id

    try:
        internal_session = manager._session
        assert internal_session is not None
        assert internal_session.stderr_task is not None
        await asyncio.wait_for(internal_session.stderr_task, timeout=1)
        assert "Connection refused" in internal_session.stderr_tail
        assert "retrying..." in internal_session.stderr_tail
    finally:
        await manager.stop_session(status.session_id)


async def test_drain_stderr_handles_readline_exception(
    manager: LiveViewManager, camera_registry: dict[str, Any]
) -> None:
    camera_registry["Front Door"] = _make_camera()
    proc = _FakeProcess()
    proc.stderr = _RaisingStderr()
    with _mock_exec(proc):
        status = await manager.start_session("Front Door")
    assert status.session_id

    try:
        internal_session = manager._session
        assert internal_session is not None
        assert internal_session.stderr_task is not None
        # No crash -- the exception is caught and logged, not propagated.
        await asyncio.wait_for(internal_session.stderr_task, timeout=1)
        assert internal_session.stderr_tail == ""
    finally:
        await manager.stop_session(status.session_id)


async def test_teardown_lets_the_relay_finish_telling_blink_it_is_done(
    camera_registry: dict[str, Any],
) -> None:
    """Stopping must not cancel blinkpy's relay mid-cleanup.

    BlinkLiveStream.poll()'s finally clause is what tells Blink the
    live-view command is finished, and it only runs once the relay has been
    stopped. Cancelling the task the instant the sockets close killed that
    request, leaving Blink believing the live view was still running.
    """
    finished_cleanly = asyncio.Event()

    class _CleanupStream(_FakeStream):
        async def feed(self) -> None:
            try:
                await self._feed_event.wait()
            finally:
                # Stands in for blinkpy's request_command_done() round trip.
                await asyncio.sleep(0)
                finished_cleanly.set()

    stream = _CleanupStream()
    camera_registry["Front Door"] = _make_camera(stream)
    proc = _FakeProcess()
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        terminate_timeout=0.05,
        feed_shutdown_timeout=0.5,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")

    assert await mgr.stop_session(status.session_id) is True
    assert finished_cleanly.is_set()


async def test_teardown_cancels_a_relay_that_overstays_its_grace_period(
    camera_registry: dict[str, Any],
) -> None:
    """A relay that will not finish must not block the manager's lock.

    The grace period above is bounded on purpose: _teardown_locked holds
    _lock, and switching cameras must never wait on Blink's cloud.
    """

    class _HangingStream(_FakeStream):
        async def feed(self) -> None:
            await asyncio.Event().wait()  # never set, even by stop()

    stream = _HangingStream()
    camera_registry["Front Door"] = _make_camera(stream)
    proc = _FakeProcess()
    mgr = LiveViewManager(
        get_camera=_get_camera_from(camera_registry),
        list_camera_names=lambda: list(camera_registry),
        terminate_timeout=0.05,
        feed_shutdown_timeout=0.05,
    )
    with _mock_exec(proc):
        status = await mgr.start_session("Front Door")
    feed_task = mgr._session.feed_task if mgr._session else None

    assert await mgr.stop_session(status.session_id) is True
    assert feed_task is not None
    assert feed_task.cancelled()


# ---------------------------------------------------------------------------
# _follow_relay_end — a real BlinkLiveStream, with only Blink's cloud faked
# ---------------------------------------------------------------------------


class _Relay:
    """A real BlinkLiveStream whose relay is a plain reader we feed by hand."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, *, command_state: str = "running"
    ) -> None:
        self.done: list[int] = []
        self.polls = 0

        async def _status(blink: Any, network: Any, command_id: int) -> dict:
            self.polls += 1
            command = {"id": command_id, "state_condition": command_state}
            return {"status_code": 908, "commands": [command]}

        async def _done(blink: Any, network: Any, command_id: int) -> None:
            self.done.append(command_id)

        monkeypatch.setattr(api, "request_command_status", _status)
        monkeypatch.setattr(api, "request_command_done", _done)
        self.stream = BlinkLiveStream(
            MagicMock(),
            {
                "server": "immis://relay.invalid:443/abc__IMDS?client_id=1",
                "command_id": 7,
                "polling_interval": 15,
            },
        )
        self.reader = asyncio.StreamReader()

        async def _auth() -> None:
            self.stream.target_reader = self.reader
            writer = MagicMock()
            writer.drain = AsyncMock()
            writer.is_closing = MagicMock(side_effect=lambda: writer.close.called)
            self.stream.target_writer = writer

        monkeypatch.setattr(self.stream, "auth", _auth)


async def test_feed_finishes_when_the_relay_does_not_after_the_next_poll(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay = _Relay(monkeypatch)
    _follow_relay_end(relay.stream)
    feed = asyncio.create_task(relay.stream.feed())
    await asyncio.sleep(0.05)  # recv is reading, poll is in its 15s sleep
    assert relay.polls == 1

    relay.reader.feed_eof()
    await asyncio.wait_for(feed, timeout=3)

    assert relay.done == [7]


async def test_the_video_keeps_coming_after_blink_calls_the_command_finished(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay = _Relay(monkeypatch, command_state="done")
    _follow_relay_end(relay.stream)
    feed = asyncio.create_task(relay.stream.feed())
    await asyncio.sleep(0.05)

    assert relay.done == [7]
    assert not feed.done()

    relay.reader.feed_eof()
    await asyncio.wait_for(feed, timeout=3)
    assert relay.done == [7]


async def test_a_relay_that_cannot_be_reached_is_still_marked_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay = _Relay(monkeypatch)
    monkeypatch.setattr(
        relay.stream, "auth", AsyncMock(side_effect=ConnectionRefusedError)
    )
    _follow_relay_end(relay.stream)

    # blinkpy logs the failure and returns; Blink must still be told.
    await asyncio.wait_for(relay.stream.feed(), timeout=3)

    assert relay.done == [7]


async def test_cancelling_feed_stops_the_poll_and_marks_the_command_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay = _Relay(monkeypatch)
    _follow_relay_end(relay.stream)
    feed = asyncio.create_task(relay.stream.feed())
    await asyncio.sleep(0.05)

    feed.cancel()
    with pytest.raises(asyncio.CancelledError):
        await feed
    await asyncio.sleep(0.05)

    assert relay.done == [7]
    assert relay.polls == 1


@pytest.mark.parametrize("fails", ["relay", "ffmpeg"])
async def test_a_start_that_fails_tells_blink_the_live_view_is_over(
    manager: LiveViewManager, camera_registry: dict[str, Any], fails: str
) -> None:
    stream = _FakeStream()
    if fails == "relay":
        stream.start = AsyncMock(side_effect=OSError("no port"))
    # Releasing is best effort: its own failure must not replace the real one.
    stream.aclose.side_effect = RuntimeError("Blink unreachable")
    camera_registry["Front Door"] = _make_camera(stream)

    with (
        patch(_SUBPROCESS_EXEC, AsyncMock(side_effect=OSError("no ffmpeg"))),
        pytest.raises(LiveViewError),
    ):
        await manager.start_session("Front Door")

    stream.aclose.assert_awaited_once()
    assert stream.stopped
