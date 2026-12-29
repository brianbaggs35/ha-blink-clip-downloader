"""Live camera streaming via blinkpy's live-view session API.

Blink's live view is not a standard video URL: blinkpy's ``BlinkLiveStream``
relays Blink's proprietary "IMMIS" binary protocol (raw H.264-in-MPEG-TS over
an authenticated TLS connection to Blink's cloud) onto a local raw-TCP
socket. HA ingress only proxies HTTP/WebSocket through this add-on's single
port, so that socket is unreachable from a browser no matter what — this
module bridges it by spawning ffmpeg to remux (not re-encode) the local TCP
stream into a short rolling HLS playlist, served as ordinary files through
media_server/'s existing aiohttp app.

Exactly one session is active at a time (module-level design: "one camera at
a time"). Starting the camera that's already active is idempotent; starting
a different camera stops the old session first. Sessions are in-memory only
— there is nothing to persist across a restart.
"""

from __future__ import annotations

import asyncio
import builtins
import contextlib
import logging
import shutil
import tempfile
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from .downloader import AUTH_FATAL_EXCEPTIONS
from .log_text import loggable
from .public_text import known_text

if TYPE_CHECKING:
    from blinkpy.camera import BlinkCamera
    from blinkpy.livestream import BlinkLiveStream

_LOGGER = logging.getLogger(__name__)

# What the browser is told when starting a session fails for a reason the add-on
# does not word itself: the kind of failure, not the library's own text.
_START_FAILED = "Could not start live view ({kind}). The add-on log has the details."

# The kinds a failure may be reported as: the built-in exception classes, which
# is what a person can look up. A library's own class name is reported as
# "Error", like a kind not listed here.
_FAILURE_KINDS: tuple[str, ...] = tuple(
    sorted(
        name
        for name, value in vars(builtins).items()
        if isinstance(value, type) and issubclass(value, Exception)
    )
)


def _start_failed(exc: BaseException) -> str:
    """What the browser is told when starting failed with *exc*."""
    return _START_FAILED.format(
        kind=known_text(type(exc).__name__, _FAILURE_KINDS, "Error")
    )


# Every sentence a LiveViewError raised by this module can carry (the one
# kind-dependent sentence once per kind): the only text media_server/ will
# show the browser for one.
_TIMEOUT = (
    "The camera did not respond to the live view request in "
    "time — check that it's online."
)
_UNSUPPORTED = "This camera does not support live view."
_NO_SESSION = (
    "Blink did not start a live view. The camera may be busy or offline; "
    "try again in a moment."
)
_NO_PORT = "Could not open a local port for the live view relay."
_NO_FFMPEG = "ffmpeg is not available on this system."
PUBLIC_MESSAGES: tuple[str, ...] = (
    _TIMEOUT,
    _UNSUPPORTED,
    _NO_SESSION,
    _NO_PORT,
    _NO_FFMPEG,
    *(_START_FAILED.format(kind=kind) for kind in (*_FAILURE_KINDS, "Error")),
)

# A stream that played and then finished: Blink limits how long a live view
# runs, so this is the usual end of one rather than a fault.
_STREAM_ENDED = "The live view stream ended. Pick the camera again to keep watching."

_HLS_SEGMENT_PATTERN = "seg_%05d.ts"
_HLS_PLAYLIST_NAME = "stream.m3u8"

# How many trailing ffmpeg stderr lines to keep for crash diagnostics (see
# _drain_stderr) — folded into the error message a crashed session reports,
# since real-hardware behavior here is otherwise unverifiable in tests.
_STDERR_TAIL_LINES = 20

# How often Blink is asked for a live view before giving up, when it refuses
# (busy with another command) or does not answer at all.
_START_ATTEMPTS = 3


class _AuthenticatingStream(Protocol):
    """The minimal shape ``_patch_short_reads`` actually depends on.

    Deliberately narrower than the full ``BlinkLiveStream`` surface — this
    is the whole contract the patch touches, matched structurally by both
    the real class and this module's tests' fakes, with neither needing to
    nominally subtype the other.
    """

    target_reader: Any

    async def auth(self) -> None:
        """Re-authenticate the stream; the shape the patch needs."""


def _patch_short_reads(stream: _AuthenticatingStream) -> None:
    """Work around a blinkpy bug where ``BlinkLiveStream.recv()`` misreads
    an ordinary mid-stream buffering gap as a fatal protocol error.

    ``recv()`` reads each frame as ``target_reader.read(payload_length)``
    and treats any short read as "insufficient data" — logged, then the
    whole session is torn down. But ``asyncio.StreamReader.read(n)`` is
    documented to legitimately return *fewer* than ``n`` bytes whenever
    anything is already buffered, with no EOF in sight; it is not
    ``readexactly()``. Video payloads here are ~1316 bytes and routinely
    arrive split across more than one TLS record, so this fires on
    completely healthy streams within the first few seconds — the "ffmpeg
    exited unexpectedly (code 0)" error users saw was this, not an
    offline camera. (Verified against blinkpy 0.25.9, currently latest —
    no upstream fix to pick up instead.)

    Patched narrowly on this one stream's reader, once ``auth()`` creates
    it, rather than touching any of ``recv()``'s own protocol-parsing
    logic: giving ``.read()`` ``readexactly()``'s accumulate-until-n-or-EOF
    semantics is exactly the contract ``recv()``'s own short-read check
    already assumes, so this can't drift out of sync with blinkpy's actual
    frame parsing on a future bump.
    """
    original_auth = stream.auth

    async def _auth_then_patch_reader() -> None:
        await original_auth()
        # auth() always sets target_reader before returning without
        # raising — see blinkpy's BlinkLiveStream.auth().
        assert stream.target_reader is not None
        original_read = stream.target_reader.read

        async def _accumulated_read(n: int = -1) -> bytes:
            if n <= 0:
                return await original_read(n)
            chunks = bytearray()
            while len(chunks) < n:
                chunk = await original_read(n - len(chunks))
                if not chunk:
                    break
                chunks.extend(chunk)
            return bytes(chunks)

        stream.target_reader.read = _accumulated_read

    stream.auth = _auth_then_patch_reader


class _RelayStream(Protocol):
    """The parts of ``BlinkLiveStream`` that ``_follow_relay_end`` replaces."""

    async def recv(self) -> None:
        """Copy video from Blink to the local socket until Blink stops."""

    async def poll(self) -> None:
        """Ask Blink about the live view command until it is over."""

    async def feed(self) -> None:
        """Run the whole session: connect, then recv, send and poll."""

    async def aclose(self) -> None:
        """Close the connection and tell Blink the command is done."""


async def _release_stream(stream: _RelayStream) -> None:
    """Tell Blink this live view is over, without masking the caller's failure.

    ``aclose()`` marks the command done once and only once. Without it a relay
    that could not be reached, or never got as far as starting, leaves Blink
    believing the live view is still running, and it may refuse the next one.
    """
    try:
        await stream.aclose()
    except Exception:
        _LOGGER.debug("Live view: releasing the relay stream failed", exc_info=True)


def _follow_relay_end(stream: _RelayStream) -> None:
    """Make ``feed()`` finish as soon as the relay does, and release Blink.

    blinkpy gathers ``recv()``, ``send()`` and ``poll()``, and ``poll()``
    sleeps for Blink's polling interval (15s) between questions. So after the
    video has stopped, nothing here or in ffmpeg heard of it until that sleep
    ended. Ending ``poll()`` with ``recv()`` leaves blinkpy's own cleanup to
    run at once: its ``finally`` still marks the command done, and ``feed()``
    then closes the local socket. ``feed()`` logs a failure, including a
    connection that never happened, and returns, so releasing afterwards
    covers that too.
    """
    original_recv = stream.recv
    original_poll = stream.poll
    original_feed = stream.feed
    relay_ended = asyncio.Event()

    async def _recv() -> None:
        try:
            await original_recv()
        finally:
            relay_ended.set()

    async def _poll() -> None:
        polling = asyncio.ensure_future(original_poll())
        ended = asyncio.ensure_future(relay_ended.wait())
        try:
            await asyncio.wait({polling, ended}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            ended.cancel()
            polling.cancel()  # does nothing if polling already finished
            # wait(), not await: its cancellation must not look like ours.
            await asyncio.wait({polling})
        if not polling.cancelled():
            polling.result()

    async def _feed() -> None:
        try:
            await original_feed()
        finally:
            await _release_stream(stream)

    stream.recv = _recv
    stream.poll = _poll
    stream.feed = _feed


def _stop_stream_quietly(stream: Any) -> None:
    """Close a live-view relay without letting its failure mask the caller's.

    Every call site is already on a failure or teardown path where the
    stream must be released whatever happens next: blinkpy's ``stop()``
    closes sockets and cancels its own tasks, and any complaint it makes
    about doing so is strictly less important than finishing the cleanup
    around it.
    """
    try:
        stream.stop()
    except Exception:
        _LOGGER.debug("Live view: stopping the relay stream failed", exc_info=True)


class LiveViewError(Exception):
    """A live-view operation failed in a way that should reach the caller as
    a clean message, not a raw traceback — ffmpeg missing/crashed, the
    camera not responding in time, an unsupported camera type, or a
    malformed Blink response.

    Deliberately never raised for AUTH_FATAL_EXCEPTIONS (downloader.py) —
    those propagate through this module untouched so app.py's reconnect
    logic can see them; only media_server/'s HTTP handlers catch
    AUTH_FATAL_EXCEPTIONS directly, turning them into a 503.
    """


class CameraNotFoundError(LiveViewError):
    """*camera_name* isn't on the currently authenticated Blink account.

    Also raised when Blink isn't connected yet — every name looks "not
    found" in that case, since list_camera_names() returns [] either way.
    """


@dataclass
class LiveViewStatus:
    """Public, JSON-serializable snapshot of the current session, if any."""

    active: bool
    session_id: str | None = None
    camera: str | None = None
    state: str | None = None  # "starting" | "live" | "error"
    error: str | None = None


@dataclass
class _LiveViewSession:
    """Internal session state — never returned from a public method."""

    session_id: str
    camera_name: str
    stream: BlinkLiveStream
    hls_dir: Path
    ffmpeg_proc: asyncio.subprocess.Process
    started_at: float
    last_heartbeat: float
    feed_task: asyncio.Task | None = None
    watcher_task: asyncio.Task | None = None
    stderr_task: asyncio.Task | None = None
    error: str | None = None
    stderr_tail: str = ""
    # Set before an intentional kill (explicit stop / idle-timeout / hard-cap
    # / camera switch) so _watch_ffmpeg can tell that apart from a genuine
    # crash instead of recording a spurious error during a clean shutdown.
    stopping: bool = False
    # True once one _sweep_once tick has already observed `error` set —
    # see _sweep_once for why a session isn't torn down the very first tick
    # that notices its error.
    error_seen_by_sweep: bool = False


class LiveViewManager:
    """Starts/stops/monitors the single active Blink live-view session.

    ``get_camera``/``list_camera_names`` are narrow callables (matching the
    ``trigger_download``/``two_fa_callback`` injection idiom already used by
    ``MediaServer``) rather than a reference to ``BlinkDownloader``/``Blink``
    itself — they're called fresh on every invocation so this manager always
    sees the current Blink session even after a reconnect replaces it.
    """

    def __init__(
        self,
        get_camera: Callable[[str], BlinkCamera | None],
        list_camera_names: Callable[[], list[str]],
        idle_timeout: float = 45.0,
        max_session_duration: float = 1800.0,
        sweep_interval: float = 10.0,
        init_timeout: float = 25.0,
        startup_timeout: float = 20.0,
        terminate_timeout: float = 5.0,
        feed_shutdown_timeout: float = 3.0,
        start_retry_delay: float = 2.0,
    ) -> None:
        self._get_camera = get_camera
        self._list_camera_names = list_camera_names
        self._idle_timeout = idle_timeout
        self._max_session_duration = max_session_duration
        self._sweep_interval = sweep_interval
        self._init_timeout = init_timeout
        self._startup_timeout = startup_timeout
        self._terminate_timeout = terminate_timeout
        self._feed_shutdown_timeout = feed_shutdown_timeout
        self._start_retry_delay = start_retry_delay
        self._session: _LiveViewSession | None = None
        self._lock = asyncio.Lock()
        self._running = False

    # ------------------------------------------------------------------
    # HTTP-facing
    # ------------------------------------------------------------------

    def list_cameras(self) -> list[str]:
        """Every camera name on the currently authenticated account."""
        return self._list_camera_names()

    async def rename_camera(self, old_name: str, new_name: str) -> None:
        """Keep an active session's display name aligned with Blink."""
        async with self._lock:
            if (
                self._session is not None
                and self._session.camera_name.lower() == old_name.lower()
            ):
                self._session.camera_name = new_name

    async def start_session(self, camera_name: str) -> LiveViewStatus:
        """Start (or join) a live-view session for *camera_name*.

        Idempotent when a healthy session for the same camera (case
        insensitive) is already active — returns that session's status
        rather than starting a second one, so a second browser tab can join
        the same stream for free. Starting a different camera cleanly stops
        whatever was active first, enforcing "one camera at a time".
        """
        async with self._lock:
            existing = self._session
            if (
                existing is not None
                and existing.error is None
                and existing.camera_name.lower() == camera_name.lower()
            ):
                return self._build_status(existing)

            if existing is not None:
                await self._teardown_locked(existing)

            camera = self._get_camera(camera_name)
            if camera is None:
                raise CameraNotFoundError(camera_name)

            session = await self._create_session(camera_name, camera)
            self._session = session
            return self._build_status(session)

    async def stop_session(self, session_id: str | None = None) -> bool:
        """Stop the active session, if any.

        Returns False (not an error) when nothing is active or *session_id*
        doesn't match the active session — the frontend's stop call arriving
        just after the session already ended on its own (idle timeout, hard
        cap, or another tab switching cameras) is an expected, routine race,
        not a failure.
        """
        async with self._lock:
            session = self._session
            if session is None:
                return False
            if session_id is not None and session.session_id != session_id:
                return False
            await self._teardown_locked(session)
            return True

    def heartbeat(self, session_id: str) -> bool:
        """Record that *session_id* is still being watched.

        Synchronous and lock-free by design: a pure attribute read/write
        with no ``await`` inside can't be interleaved with a concurrent
        mutation under asyncio's cooperative scheduling, and this is the hot
        ~15s-interval path — no reason to make it wait on a lock that might
        be held for the many-second duration of a session start/stop.
        """
        session = self._session
        if session is None or session.session_id != session_id:
            return False
        session.last_heartbeat = time.monotonic()
        return True

    def get_status(self) -> LiveViewStatus:
        """Current session snapshot, or an inactive status if none."""
        session = self._session
        if session is None:
            return LiveViewStatus(active=False)
        return self._build_status(session)

    def get_hls_dir(self, session_id: str) -> Path | None:
        """The HLS output directory for *session_id*, if it's the active one."""
        session = self._session
        if session is None or session.session_id != session_id:
            return None
        return session.hls_dir

    # ------------------------------------------------------------------
    # Manager lifecycle — named to match AnalysisQueue.start()/stop() so
    # app.py's background-task wiring reads the same way for every manager.
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Run the idle/hard-cap/crash sweep loop (blocks until stopped)."""
        self._running = True
        _LOGGER.info(
            "Live view sweep loop started (check every %.0fs)", self._sweep_interval
        )
        while self._running:
            try:
                await self._sweep_once()
            except asyncio.CancelledError:
                _LOGGER.info("Live view sweep loop stopped")
                raise
            except Exception:
                _LOGGER.exception("Live view sweep loop error")

            remaining = self._sweep_interval
            while remaining > 0 and self._running:
                step = min(1.0, remaining)
                await asyncio.sleep(step)
                remaining -= step

        _LOGGER.info("Live view sweep loop stopped")

    def stop(self) -> None:
        self._running = False

    async def close(self) -> None:
        """Stop the sweep loop and tear down any active session."""
        self.stop()
        async with self._lock:
            session = self._session
            if session is not None:
                await self._teardown_locked(session)

    # ------------------------------------------------------------------
    # Session creation
    # ------------------------------------------------------------------

    async def _create_session(
        self, camera_name: str, camera: BlinkCamera
    ) -> _LiveViewSession:
        try:
            stream = await self._request_stream(camera_name, camera)
        except TimeoutError as exc:
            raise LiveViewError(_TIMEOUT) from exc
        except NotImplementedError as exc:
            # blinkpy raises this when the liveview response isn't an
            # immis:// URL — see BlinkCamera.init_livestream().
            raise LiveViewError(_UNSUPPORTED) from exc
        except (KeyError, TypeError, ValueError) as exc:
            _LOGGER.warning(
                "Live view: Blink did not start a live view for %r",
                loggable(camera_name),
                exc_info=True,
            )
            raise LiveViewError(_NO_SESSION) from exc
        except AUTH_FATAL_EXCEPTIONS:
            # Let TokenRefreshFailed/LoginError/UnauthorizedError through
            # untouched so app.py's reconnect logic can see them — only the
            # HTTP handler layer (media_server/) catches these.
            raise
        except Exception as exc:
            _LOGGER.exception(
                "Live view: could not start live view for %r", loggable(camera_name)
            )
            raise LiveViewError(_start_failed(exc)) from exc

        _patch_short_reads(stream)
        _follow_relay_end(stream)

        try:
            await stream.start(port=0)
        except Exception as exc:
            # init_livestream() has already opened an authenticated session
            # against Blink's cloud. Leaking it would hold a live view open
            # on the camera itself — which on battery-powered hardware is
            # not merely untidy — and can block the next attempt from
            # starting at all, so it is stopped before this failure
            # propagates, exactly as the ffmpeg failure below does.
            _stop_stream_quietly(stream)
            await _release_stream(stream)
            if isinstance(exc, OSError):
                raise LiveViewError(_NO_PORT) from exc
            _LOGGER.error(
                "Live view: could not open the relay for %r",
                loggable(camera_name),
                exc_info=exc,
            )
            raise LiveViewError(_start_failed(exc)) from exc

        hls_dir = Path(tempfile.mkdtemp(prefix="blink-liveview-"))
        try:
            ffmpeg_proc = await self._spawn_ffmpeg(hls_dir, stream.url)
        except Exception:
            _stop_stream_quietly(stream)
            await _release_stream(stream)
            await asyncio.to_thread(shutil.rmtree, hls_dir, ignore_errors=True)
            raise

        now = time.monotonic()
        session = _LiveViewSession(
            session_id=uuid.uuid4().hex,
            camera_name=camera_name,
            stream=stream,
            hls_dir=hls_dir,
            ffmpeg_proc=ffmpeg_proc,
            started_at=now,
            last_heartbeat=now,
        )
        # feed() relays bytes/keepalives/command-polling for the session's
        # entire life and must run concurrently — see BlinkLiveStream.feed().
        session.feed_task = asyncio.create_task(
            stream.feed(), name=f"liveview-feed-{session.session_id}"
        )
        session.feed_task.add_done_callback(
            lambda task: self._handle_feed_done(session, task)
        )
        session.watcher_task = asyncio.create_task(
            self._watch_ffmpeg(session), name=f"liveview-watch-{session.session_id}"
        )
        session.stderr_task = asyncio.create_task(
            self._drain_stderr(session), name=f"liveview-stderr-{session.session_id}"
        )
        return session

    async def _request_stream(
        self, camera_name: str, camera: BlinkCamera
    ) -> BlinkLiveStream:
        """Ask Blink for a live view, again if it refuses or says nothing.

        A refusal such as code 307, "System is busy", and a request that got
        no answer both carry no ``server``, for which blinkpy raises
        ``ValueError`` (``KeyError`` or ``TypeError`` for an answer of an
        unexpected shape). Both usually pass within seconds. Attempts stop
        once they have used up the time one request is allowed, so a Blink
        that is down does not keep the tab (and this manager's lock) waiting.
        """
        deadline = time.monotonic() + self._init_timeout
        for attempt in range(1, _START_ATTEMPTS):
            try:
                return await asyncio.wait_for(
                    camera.init_livestream(), timeout=self._init_timeout
                )
            except (KeyError, TypeError, ValueError):
                if time.monotonic() + self._start_retry_delay >= deadline:
                    raise
                _LOGGER.info(
                    "Live view: Blink did not start a live view for %r; "
                    "trying again (attempt %d of %d)",
                    loggable(camera_name),
                    attempt + 1,
                    _START_ATTEMPTS,
                )
                await asyncio.sleep(self._start_retry_delay)
        return await asyncio.wait_for(
            camera.init_livestream(), timeout=self._init_timeout
        )

    async def _spawn_ffmpeg(
        self, hls_dir: Path, source_url: str
    ) -> asyncio.subprocess.Process:
        # -c copy: stream copy, no re-encode — near-zero CPU, matching this
        # add-on's existing "cheap on a Raspberry Pi" performance bar.
        # delete_segments is load-bearing (without it, segments pile up in
        # /tmp for the whole session); omit_endlist is what makes the player
        # treat the manifest as genuinely live. Relative output paths (not
        # absolute) are required, not cosmetic: cwd=hls_dir is what makes
        # ffmpeg write bare relative segment names into the manifest, which
        # a browser can resolve against the .m3u8's own request URL —
        # absolute paths would end up nonsensical there.
        cmd = [
            "ffmpeg",
            "-y",
            "-nostdin",
            "-loglevel",
            "error",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            # ffmpeg's defaults here are 5s/5MB, and it spends the whole
            # window inspecting the stream before writing anything. On a
            # realtime feed that is seconds of a ~30s Blink session gone
            # before the first segment even starts. Measured against a
            # 720p h264+aac MPEG-TS fed over a socket at realtime pace,
            # time to a playable playlist: 8.62s at the default, 4.55s at
            # 0.5s. analyzeduration is what binds (probesize measured
            # identically anywhere from 256KB to 1MB, and below 1s the
            # keyframe interval takes over as the limit); the roomier
            # probesize costs nothing and leaves margin for a stream that
            # needs more bytes to describe itself.
            #
            # 0.5s rather than lower because this has a floor with teeth:
            # at "-analyzeduration 0 -probesize 32" ffmpeg is no faster
            # (4.55s) and **silently drops the audio stream** — the first
            # HLS segment comes out video-only. 0.3s and 0.1s still found
            # both streams and bought nothing over 0.5s, so 0.5s is the
            # setting with margin rather than the one on the edge. Any
            # change here should re-check that the first segment still
            # carries audio *and* video, not just that it is quick.
            "-analyzeduration",
            "500000",
            "-probesize",
            "1000000",
            "-f",
            "mpegts",
            "-i",
            source_url,
            "-c",
            "copy",
            "-f",
            "hls",
            # 1s segments, with the list lengthened to keep the live
            # window the same ~12s it was at 6x2s. Under "-c copy" ffmpeg
            # can only cut at a keyframe, so this is a ceiling, not a
            # promise: a camera sending a keyframe every 2s still produces
            # 2s segments and this changes nothing for it. When the
            # keyframe interval *is* short it is worth a further 1.1s off
            # the time to first picture (3.62s -> 2.53s measured on a feed
            # with 1s keyframes), because the first segment can close
            # sooner.
            "-hls_time",
            "1",
            "-hls_list_size",
            "12",
            "-hls_flags",
            "delete_segments+omit_endlist+independent_segments+temp_file",
            "-hls_delete_threshold",
            "2",
            "-hls_segment_type",
            "mpegts",
            "-hls_segment_filename",
            _HLS_SEGMENT_PATTERN,
            _HLS_PLAYLIST_NAME,
        ]
        try:
            return await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(hls_dir),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise LiveViewError(_NO_FFMPEG) from exc

    async def _drain_stderr(self, session: _LiveViewSession) -> None:
        """Actively drain ffmpeg's stderr pipe for the session's whole life.

        Every *other* ffmpeg call in this codebase is short-lived (one-shot
        ``communicate()`` or ``DEVNULL``) — none are long-running. With a
        long-running process and ``stderr=PIPE``, an undrained pipe
        eventually fills its OS buffer and ffmpeg blocks on its own stderr
        write, stalling the whole stream. This also captures a short
        crash-diagnostic tail, folded into the error message a crashed
        session reports.
        """
        tail: deque[str] = deque(maxlen=_STDERR_TAIL_LINES)
        stderr = session.ffmpeg_proc.stderr
        if stderr is None:
            return
        try:
            while True:
                line = await stderr.readline()
                if not line:
                    break
                tail.append(line.decode(errors="replace").rstrip())
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug(
                "Live view: stderr drain for session %s ended: %s",
                session.session_id,
                exc,
            )
        finally:
            session.stderr_tail = "\n".join(tail)

    def _handle_feed_done(self, session: _LiveViewSession, task: asyncio.Task) -> None:
        """Record an unexpected end of blinkpy's upstream relay.

        blinkpy currently catches most relay exceptions inside
        ``BlinkLiveStream.feed()`` and then returns normally, so watching only
        ffmpeg can leave the UI in a misleading "starting" or "live" state
        until a process timeout. The callback is intentionally synchronous:
        it only records the error and asks ffmpeg to stop; the normal sweep
        loop performs the complete asynchronous teardown.
        """
        if session.stopping or self._session is not session or task.cancelled():
            return
        exception = task.exception()
        detail = f": {exception}" if exception is not None else ""
        if session.error is None:
            if self._playlist_is_ready(session.hls_dir):
                session.error = (
                    f"The Blink live stream relay failed{detail}."
                    if detail
                    else _STREAM_ENDED
                )
            else:
                session.error = (
                    "The Blink live stream ended before a playable video was "
                    f"received{detail}."
                )
        proc = session.ffmpeg_proc
        if proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                # ffmpeg already exited, which is what terminating it was for.
                pass

    async def _watch_ffmpeg(self, session: _LiveViewSession) -> None:
        """Detect ffmpeg exiting on its own (a crash, not a requested stop)."""
        returncode = await session.ffmpeg_proc.wait()
        if session.stopping:
            return  # We killed it ourselves — not a crash.
        _LOGGER.warning(
            "Live view: ffmpeg for session %s (camera %r) exited "
            "unexpectedly (code %s)",
            session.session_id,
            session.camera_name,
            returncode,
        )
        if session.error is None:
            if returncode == 0:
                session.error = (
                    _STREAM_ENDED
                    if self._playlist_is_ready(session.hls_dir)
                    else "The live view stream ended before a playable video "
                    "was received — the camera may have gone offline."
                )
            else:
                session.error = (
                    f"ffmpeg exited unexpectedly (code {returncode}) — the "
                    "camera may have gone offline or the stream ended."
                )
        # ffmpeg has now fully exited (we're past its own .wait() above), so
        # it can never rewrite the manifest again — safe to permanently mark
        # it finished. See _finalize_playlist's own docstring for why this
        # matters; it must not run any earlier than this, or ffmpeg's own
        # next periodic manifest rewrite would silently clobber it.
        await self._finalize_playlist(session.hls_dir)
        # No reason to keep the upstream Blink connection open once ffmpeg
        # can no longer consume it.
        session.stream.stop()
        await self._await_feed_shutdown(session.feed_task)

    @staticmethod
    async def _finalize_playlist(hls_dir: Path) -> None:
        """Mark the HLS manifest as finished once ffmpeg has exited.

        ffmpeg is run with ``omit_endlist`` (see ``_spawn_ffmpeg``) so
        the player treats a *healthy* session as genuinely live — but that
        means the manifest never gains a terminal ``#EXT-X-ENDLIST`` tag on
        its own, including when the session ends for a completely mundane
        reason (Blink's own live-view sessions run for a limited duration
        regardless of anything this add-on controls; blinkpy's relay just
        stops delivering bytes once Blink's side closes the connection,
        which surfaces here as an "unexpected" ffmpeg exit even though
        nothing actually crashed). Without this, a browser still watching
        has no way to distinguish "buffering, more is coming" from "this is
        over" — it just keeps re-requesting a next segment that will never
        arrive until the player gives up and raises a generic, unhelpful
        "the media could not be loaded" error instead of cleanly finishing
        playback of what was actually a complete, successful recording.
        Appending the end marker to whatever ffmpeg last published lets any
        currently-buffering player finish normally instead.

        Best-effort: the manifest may not exist yet if ffmpeg crashed
        before writing anything, in which case there is nothing to
        finalize and nothing here can help regardless.
        """
        playlist = hls_dir / _HLS_PLAYLIST_NAME

        def _append() -> None:
            try:
                text = playlist.read_text(errors="ignore")
            except OSError:
                return
            if "#EXT-X-ENDLIST" in text:
                return
            if not text.endswith("\n"):
                text += "\n"
            text += "#EXT-X-ENDLIST\n"
            try:
                playlist.write_text(text)
            except OSError:
                # The playlist is only being marked finished; the session ends either way.
                pass

        await asyncio.to_thread(_append)

    # ------------------------------------------------------------------
    # Sweep loop
    # ------------------------------------------------------------------

    async def _sweep_once(self) -> None:
        async with self._lock:
            session = self._session
            if session is None:
                return

            if session.error is not None:
                # Give the frontend's status poll (every 4s, see
                # LiveViewPage.vue's STATUS_POLL_INTERVAL_MS) at least one
                # full sweep_interval to observe the error via
                # /api/liveview/status before the session disappears out
                # from under it — tearing down on the very same tick that
                # first notices the error is a race a slow/unlucky poll can
                # lose outright, showing nothing but "Starting live view…"
                # forever instead of the actual error.
                if not session.error_seen_by_sweep:
                    session.error_seen_by_sweep = True
                    return
                await self._teardown_locked(session)
                return

            now = time.monotonic()
            if (
                self._derive_state(session) == "starting"
                and now - session.started_at > self._startup_timeout
            ):
                session.error = (
                    "Live view did not start streaming in time — the "
                    "camera may be offline or slow to respond."
                )
                return

            # Kept as two branches rather than combined with "or" (despite
            # the identical action) so the log line always says which real
            # -world condition actually fired — worth knowing when someone
            # asks "why did my live view stop".
            if now - session.last_heartbeat > self._idle_timeout:
                _LOGGER.info(
                    "Live view: session %s idle-timed-out (no heartbeat for "
                    "over %.0fs)",
                    session.session_id,
                    self._idle_timeout,
                )
                await self._teardown_locked(session)
            elif now - session.started_at > self._max_session_duration:
                _LOGGER.info(
                    "Live view: session %s hit the %.0fs max session duration",
                    session.session_id,
                    self._max_session_duration,
                )
                await self._teardown_locked(session)

    def _derive_state(self, session: _LiveViewSession) -> str:
        """State derived from the filesystem — one source of truth, nothing
        to keep in sync by hand."""
        if session.error is not None:
            return "error"
        if self._playlist_is_ready(session.hls_dir):
            return "live"
        return "starting"

    @staticmethod
    def _playlist_is_ready(hls_dir: Path) -> bool:
        """Return whether ffmpeg has published a complete, playable playlist.

        The manifest merely existing isn't enough to call the session "live":
        ffmpeg creates it before writing a segment, and the player can fatally
        error if it is sourced against an empty or partially-written manifest.
        ``temp_file`` makes ffmpeg's final rename atomic, while checking the
        referenced segment here also protects against an incomplete or stale
        playlist if the process exits during startup.
        """
        playlist = hls_dir / _HLS_PLAYLIST_NAME
        try:
            lines = playlist.read_text(errors="ignore").splitlines()
        except OSError:
            return False
        if not lines or lines[0].strip() != "#EXTM3U":
            return False

        segment_names = [
            line.strip()
            for line in lines
            if line.strip() and not line.startswith("#") and line.endswith(".ts")
        ]
        return any(
            segment_name == Path(segment_name).name
            and (hls_dir / segment_name).is_file()
            for segment_name in segment_names
        )

    def _build_status(self, session: _LiveViewSession) -> LiveViewStatus:
        error = session.error
        if error and session.stderr_tail:
            error = f"{error}\n{session.stderr_tail}"
        return LiveViewStatus(
            active=True,
            session_id=session.session_id,
            camera=session.camera_name,
            state=self._derive_state(session),
            error=error,
        )

    # ------------------------------------------------------------------
    # Teardown
    # ------------------------------------------------------------------

    async def _teardown_locked(self, session: _LiveViewSession) -> None:
        """Tear down *session* completely. Caller must hold ``self._lock``."""
        self._session = None
        # Must be set BEFORE terminating ffmpeg: asyncio subprocess .wait()
        # can be awaited concurrently from both _terminate_ffmpeg below and
        # the standing _watch_ffmpeg task, and both resolve together once
        # the process exits — without this flag, _watch_ffmpeg would
        # misread this intentional kill as a crash.
        session.stopping = True
        await self._terminate_ffmpeg(session)
        # Quietly: self._session is already None, so anything raised here
        # would strand this session's three background tasks and its temp
        # directory with nothing left holding a reference to clean them up.
        _stop_stream_quietly(session.stream)
        await self._await_feed_shutdown(session.feed_task)
        await self._cancel_task(session.watcher_task)
        await self._cancel_task(session.stderr_task)
        await asyncio.to_thread(shutil.rmtree, session.hls_dir, ignore_errors=True)

    async def _terminate_ffmpeg(self, session: _LiveViewSession) -> None:
        proc = session.ffmpeg_proc
        if proc.returncode is not None:
            return
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=self._terminate_timeout)
        except TimeoutError:
            # Timing out leaves the child process running; kill it and reap
            # it so it doesn't linger as a zombie/orphan — mirrors
            # downloader.py's _generate_thumbnail kill-then-reap handling.
            proc.kill()
            await proc.wait()

    async def _await_feed_shutdown(self, task: asyncio.Task | None) -> None:
        """Let blinkpy's relay task run its own cleanup before cancelling it.

        ``BlinkLiveStream.poll()`` ends with a ``finally`` that tells Blink
        the live-view command is finished — an HTTP round trip that only
        begins once the relay has already been stopped. Cancelling the task
        the instant the sockets close kills that request mid-flight, and
        Blink is left believing the live view is still running: the camera
        keeps streaming (and recording) for a session nobody is watching,
        and the next attempt can come back throttled. So the task gets a
        brief grace period to finish on its own, and is only cancelled if
        it overstays it — bounded, because the caller holds ``_lock`` and a
        camera switch must not wait on Blink's cloud.

        ``asyncio.wait`` rather than ``wait_for``: it neither cancels the
        task on timeout nor re-raises whatever the task itself raised,
        leaving both decisions here where the surrounding teardown can keep
        going regardless.
        """
        if task is None or task.done():
            return
        await asyncio.wait({task}, timeout=self._feed_shutdown_timeout)
        if not task.done():
            _LOGGER.debug(
                "Live view: relay task did not finish within %.0fs; cancelling",
                self._feed_shutdown_timeout,
            )
        await self._cancel_task(task)

    @staticmethod
    async def _cancel_task(task: asyncio.Task | None) -> None:
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            _ = await task
