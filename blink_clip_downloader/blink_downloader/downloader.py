"""Blink authentication and clip downloading via blinkpy."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import math
import os
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, MutableMapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiofiles
import aiohttp
from blinkpy.auth import (
    BlinkTwoFARequiredError,
    LoginError,
    TokenRefreshFailed,
    UnauthorizedError,
)
from blinkpy.blinkpy import Blink
from blinkpy.camera import BlinkCamera
from blinkpy.sync_module import BlinkLotus, BlinkOwl

from . import clip_list, sign_in
from .atomic_write import write_atomic
from .camera_health import CAMERA, SYNC_MODULE, DeviceReading
from .clip_paths import ClipDestinations, Destination, Recording
from .clock_time import parse_hhmm
from .config import AppConfig
from .database import ClipDatabase
from .log_text import loggable
from .sign_in import BlinkUnavailable, BlinkUnavailableAfterCode, SignInAuth
from .snapshots import SnapshotKeeper
from .storage import StorageManager
from .tracker import (
    FAILURE_RECORD_TTL,
    GIVE_UP_AFTER,
    ClipTracker,
    as_utc,
)
from .usb_storage import (
    USB_FULL_STATUS,
    UsbStorageReader,
    UsbUsage,
    UsbWarning,
    homescreen_drive_status,
)

_LOGGER = logging.getLogger(__name__)

AUTH_FILE = Path("/data/auth_credentials.json")
TWO_FA_FILE = Path("/data/two_fa_code.txt")
# Every unanswered 2FA prompt ends in another password sign-in, and so another
# code. The first waits two_fa_timeout, the second this long, and the third
# until somebody answers it or asks for a new code (BCD-194).
_SECOND_TWO_FA_PROMPT_SECONDS = 3600.0
HARDWARE_ID_FILE = Path("/data/blink_hardware_id.txt")
CAMERA_IDENTITIES_FILE = Path("/data/camera_identities.json")

# Exceptions meaning Blink's session/token machinery itself is broken -- no
# amount of retrying the same call will help, only a fresh connect() can.
# _fetch_clip_list()/_refresh_local_storage_manifest() below deliberately
# re-raise these instead of swallowing them (unlike other, transient
# failures) so app.py's poll loop can detect the failure and reconnect,
# rather than silently retrying the same broken token refresh forever.
AUTH_FATAL_EXCEPTIONS = (TokenRefreshFailed, LoginError, UnauthorizedError)

# Blink answers a local-storage manifest request with "Manifest stale, please
# rerequest" (code 2102) when a newer manifest appeared in between; asking again
# a moment later gets it (BCD-64).
_MANIFEST_STALE_CODE = "'code': 2102"
_MANIFEST_RETRY_DELAY_SECONDS = 2.0


class _StaleManifestFilter(logging.Filter):
    """Lower blinkpy's ERROR for a stale manifest to INFO: it is a request to ask again.

    The add-on asks again once (``_refresh_local_storage_manifest``) and warns
    itself if that fails too, so the first answer is not an error.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if (
            record.levelno >= logging.ERROR
            and _MANIFEST_STALE_CODE in record.getMessage()
        ):
            record.levelno = logging.INFO
            record.levelname = "INFO"
        return True


logging.getLogger("blinkpy.sync_module").addFilter(_StaleManifestFilter())

# How far before the moment a clip list is requested the next request's
# since= starts. Blink lists a clip only once it has finished recording and
# uploading, some time after the created_at it carries, and its clock and
# this host's are never exactly in step, so a request made at 12:00:00 can
# miss a clip filed at 11:59:30 that appears at 12:00:20. Starting the next
# request ten minutes earlier asks for it again. The overlap costs only a
# few repeated entries, which is_downloaded() filters out, so this is
# generous rather than tight.
_LIST_CURSOR_MARGIN = timedelta(minutes=10)
# How long Blink may list no clip at all before the add-on says so (and says
# again every time as long). Cameras can be quiet for a night, but a list that
# stays empty also means Blink changed or stopped serving the clip list (as it
# did in November 2026), an expired subscription (new clips then go only to the
# Sync Module's USB storage) or a camera filter that matches nothing -- none of
# which logs anything at the default level otherwise.
_QUIET_WARNING_AFTER = timedelta(hours=12)
# Download stream chunk size (64 KiB).
_CHUNK_SIZE = 65_536
# ffprobe subprocess timeout for probe_clip_duration() below.
_PROBE_TIMEOUT = 15
# Rebuild Blink's sync-module/camera maps periodically so hardware changes made
# in the Blink app are picked up without requiring an add-on restart.  A full
# topology rebuild refreshes every camera's initial state, so it is deliberately
# less frequent than the normal per-camera refresh while still detecting
# account-side renames without requiring an add-on restart.
_TOPOLOGY_REFRESH_INTERVAL = 300

# How long an arm/disarm Blink accepted is shown in the Sync Module snapshot
# if blinkpy has still not refreshed since (see _armed_overrides). Only a
# ceiling: a completed refresh ends it much sooner.
_ARMED_OVERRIDE_TTL = 600.0

# Times a video's thumbnail is tried before the backfill passes it over. More
# than one, since ffmpeg can time out on a busy machine.
_THUMBNAIL_ATTEMPTS = 3

# Seconds until a passed-over video is tried once more: what stopped it may
# have been a full disk or an unwritable folder, not the video.
_THUMBNAIL_RETRY_SECONDS = 3600.0


def _file_version(path: str) -> tuple[int, int]:
    """What changes when the file at *path* is written again."""
    try:
        info = os.stat(path)
    except OSError:
        return (0, 0)
    return (info.st_mtime_ns, info.st_size)


async def probe_clip_duration(video_path: Path) -> int:
    """Best-effort clip duration in whole seconds, via ffprobe.

    The Blink API's own clip-list response is the normal source for
    duration (see the main download path below, which reads it straight
    off ``clip.get("duration")``) — but on some accounts/clip types that
    field is consistently null or 0 despite the clip itself being a normal
    playable video, and duration is embedded in every video file's own
    container metadata regardless, so it's always independently
    recoverable this way as a fallback. Also used by ``library_scanner.py``
    to reconstruct duration for a reconciled clip, which has no API
    response to draw from at all — only the file itself. Returns 0
    (matching the Library UI's existing "—" placeholder for a clip with no
    known duration) on any failure — a probe going wrong must never block
    a download or reconciling the rest of the library.
    """
    return int(await _probe_seconds(video_path))


async def _probe_seconds(video_path: Path) -> float:
    """:func:`probe_clip_duration` before it is cut to whole seconds."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(video_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as exc:
        _LOGGER.warning("Could not run ffprobe on %s: %s", video_path, exc)
        return 0.0

    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=_PROBE_TIMEOUT)
    except TimeoutError:
        _LOGGER.warning("ffprobe timed out probing duration for %s", video_path)
        proc.kill()
        await proc.wait()
        return 0.0

    try:
        seconds = float(stdout.decode().strip())
    except ValueError:
        seconds = math.nan
    if not math.isfinite(seconds):
        _LOGGER.warning("ffprobe gave no usable duration for %s", video_path)
        return 0.0
    return max(0.0, seconds)


def _local_item_time(item: Any) -> datetime:
    """When a Sync Module manifest item was recorded."""
    # blinkpy stores created_at as a datetime.datetime object.
    created = item.created_at
    if isinstance(created, datetime):
        return created
    try:
        return datetime.fromisoformat(created)
    except (TypeError, ValueError):
        return datetime.now(UTC)


class TwoFARequired(Exception):
    """Raised when Blink requires 2FA and no code is available within the timeout."""


class AuthenticationError(Exception):
    """Raised on unrecoverable login failure."""


class _QuotaReachedError(Exception):
    """Raised by ``_download_clip`` when the storage quota stopped it.

    A clip that was never tried is not a failed download: it holds the
    clip-list cursor back without counting towards giving up on it.
    """


def _camera_temperature_f(camera: Any) -> float | None:
    """The camera's temperature in °F, or ``None`` when it reports none.

    blinkpy keeps the camera's own sensor reading in ``temperature`` and, for
    cameras that have the sensor endpoint, a ``temperature_calibrated`` one;
    both are Fahrenheit (``BlinkCamera.temperature_c`` converts from it). The
    calibrated figure is preferred, the raw one is the fallback. Anything that
    is not a plain number (a camera that never reported one, a boolean) is
    "not reported" rather than a made-up 0.
    """
    for attr in ("temperature_calibrated", "temperature"):
        value = getattr(camera, attr, None)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return round(float(value), 1)
    return None


def _reported_online(status: Any) -> bool | None:
    """Blink's status word as online or not; ``None`` when it does not say.

    Read from the raw word because ``camera.online`` is False for a camera
    Blink reports no status for.
    """
    if not isinstance(status, str):
        return None
    return {"online": True, "done": True, "offline": False}.get(status.strip().lower())


def _connects_through_module(camera: Any) -> bool:
    """False for a Mini or doorbell, which joins the Wi-Fi by itself."""
    return camera.camera_type == ""


def _unreliably_offline(camera: Any) -> bool:
    """Whether Blink's "offline" for *camera* says nothing about it.

    Blink's older home screen lists some newer models as offline, with no
    firmware version, while they work (reported for the Mini Pan-Tilt 2K+).
    """
    return (
        _reported_online(camera.status) is False
        and not _connects_through_module(camera)
        and not camera.version
    )


def _camera_online(camera: Any) -> bool | None:
    """Whether Blink says *camera* is online; ``None`` when it cannot be told."""
    return None if _unreliably_offline(camera) else _reported_online(camera.status)


def _sync_module_state(
    sync: Any, cameras: list[dict[str, Any]]
) -> tuple[bool | None, str]:
    """A module's online flag and status word, for the Sync Module tab.

    A sync-less Mini or doorbell stands in as its own module, and blinkpy
    gives that stand-in the device's "enabled" switch for a status, which its
    ``online`` cannot read (it answered Offline for an enabled device and
    logged an error). The device itself is what Blink reports on.
    """
    if not isinstance(sync, BlinkOwl | BlinkLotus):
        return sync.online, sync.status
    states = {camera["online"] for camera in cameras}
    if True in states:
        return True, "online"
    if False in states:
        return False, "offline"
    return None, "unknown"


def _camera_reading(name: str, camera: Any, network_id: str) -> DeviceReading:
    """What blinkpy holds about one camera, for the health watch."""
    wifi = None if _unreliably_offline(camera) else camera.wifi_strength
    return DeviceReading(
        CAMERA,
        str(camera.camera_id or name),
        name,
        network_id,
        _camera_online(camera),
        (
            float(wifi)
            if isinstance(wifi, int | float) and not isinstance(wifi, bool)
            else None
        ),
        _connects_through_module(camera),
    )


def _fahrenheit_to_celsius(temperature_f: float | None) -> float | None:
    """°F to °C to one decimal place, ``None`` staying ``None``."""
    if temperature_f is None:
        return None
    return round((temperature_f - 32) / 9.0 * 5.0, 1)


class _Listing:
    """Stands in for blinkpy's manifest set while a manifest is read, keeping
    what that manifest lists. Its length counts the clips already known too, so
    blinkpy's "new clip(s)" message stays about new ones.
    """

    def __init__(self, known: Any) -> None:
        self.items: dict[Any, Any] = {}
        self._set_type: Any = type(known)
        self._known_ids = {item.id for item in known}
        self._known = len(known)

    def __len__(self) -> int:
        return self._known + len(self.items.keys() - self._known_ids)

    def add(self, item: Any) -> None:
        self.items[item.id] = item

    def listed(self) -> Any:
        """What was listed, as a set of blinkpy's own kind."""
        return self._set_type(self.items.values())


class BlinkDownloader:  # pylint: disable=too-many-instance-attributes
    """Handles Blink authentication and streaming clip downloads."""

    def __init__(
        self,
        config: AppConfig,
        storage: StorageManager,
        tracker: ClipTracker,
        db: ClipDatabase | None = None,
        on_camera_renamed: Callable[[str, str], Awaitable[None]] | None = None,
        on_camera_replaced: Callable[[str], Awaitable[None]] | None = None,
        on_two_fa_required: Callable[[], Awaitable[None]] | None = None,
        on_progress: Callable[[], None] | None = None,
    ) -> None:
        self._config = config
        self._storage = storage
        self._tracker = tracker
        self._db = db
        # Keeps two clips whose file names render alike apart.
        self._destinations = ClipDestinations()
        #: Whether the storage limit stops a download. The app replaces it
        #: with ClipProtection.is_full, which may delete old clips first.
        self.storage_full: Callable[[], Awaitable[bool]] = self._over_quota
        self._on_camera_renamed = on_camera_renamed
        self._on_camera_replaced = on_camera_replaced
        self._on_two_fa_required = on_two_fa_required
        # Called after each clip of a long batch, so /health can tell a slow
        # poll cycle from a stuck one.
        self._on_progress = on_progress
        self._known_camera_identities = self._load_camera_identities()
        self._blink: Blink | None = None
        self._session: aiohttp.ClientSession | None = None
        # Start the timer at construction so tests and manually injected Blink
        # instances retain the normal refresh path until a real connection has
        # had time to establish its topology.
        self._last_topology_refresh = time.monotonic()
        self._topology_lock = asyncio.Lock()
        self._topology_fallback_cameras: Mapping[str, BlinkCamera] | None = None
        self._topology_fallback_sync: Mapping[str, Any] | None = None
        # What Blink last accepted for each sync module / camera, until
        # blinkpy's own reading catches up -- see _armed_state().
        self._armed_overrides: dict[tuple[str, str | None], tuple[bool, float]] = {}
        # Sync modules already warned about a full USB drive, by name.
        self._full_usb_drives: set[str] = set()
        self._usb = UsbStorageReader()
        self._last_refresh_started = 0.0
        self._pending_camera_renames: set[tuple[str, str]] = set()
        self._pending_camera_replacements: set[str] = set()
        self._camera_refresh_skip_warned = False
        # Which picture the Security Feed may show for each camera -- see
        # get_camera_snapshot().
        self._snapshots = SnapshotKeeper()
        # Auth state exposed to the web UI.
        self.auth_state: str = "disconnected"
        self.auth_message: str = ""
        # Set by submit_two_fa_code(); cleared after each use.
        self._two_fa_event: asyncio.Event | None = None
        self._two_fa_code: str | None = None
        # 2FA submission/result tracking, exposed to the web UI so it can
        # tell whether a *specific* submission was accepted or rejected.
        self.two_fa_seq: int = 0
        self.two_fa_result_seq: int = 0
        self.two_fa_result_ok: bool | None = None
        # Counts the prompts, so the web UI can tell a new one from the last.
        self.two_fa_prompt: int = 0
        # Codes in a row that nobody answered -- see _two_fa_prompt_seconds().
        self._two_fa_unanswered = 0
        # Videos the thumbnail backfill failed on: the file as it then was,
        # and how many times in a row.
        # Per video: the file as it was, how often it failed, and when last.
        self._thumbnail_failures: dict[str, tuple[tuple[int, int], int, float]] = {}
        self._two_fa_waiting = False
        self._new_code_wanted = False
        self._two_fa_wait_cancelled = False
        # Set once min_clip_duration has been seen to drop a clip whose
        # duration the API never reported, so that warning is logged per
        # add-on run rather than per poll cycle.
        self._unknown_duration_warned = False
        # Clips the latest clip list still owed a download that have failed
        # before and are being retried, for the Status tab
        # (download_retry_status).
        self._retrying_count = 0
        # max_clips_per_poll is shared by the cloud list and then local
        # storage, whose retrying clips are counted on each of its passes.
        self._cloud_batch_size = 0
        self._local_slots = config.max_clips_per_poll
        self._local_left = 0
        self._local_retrying = 0
        # When Blink last listed a clip we would take (or, before one is
        # seen, when this run started), and when the quiet-list warning was
        # last logged. See _note_clip_list.
        self._listing_quiet_since: datetime | None = None
        self._quiet_warned_at: datetime | None = None
        self._filtered_warned_at: datetime | None = None
        # Whole hours Blink has listed nothing for, once that passes
        # _QUIET_WARNING_AFTER, else None (download_retry_status).
        self._quiet_hours: int | None = None
        # Whether Blink answered the latest request for its clip list; None
        # before the first one. Behind the "connected" entity.
        self.clip_list_ok: bool | None = None

    # ------------------------------------------------------------------
    # Public: web-UI 2FA submission
    # ------------------------------------------------------------------

    def submit_two_fa_code(self, code: str) -> int:
        """Accept a sanitised 6-digit 2FA code from the web UI.

        Returns a sequence number the caller can compare against
        ``two_fa_result_seq``/``two_fa_result_ok`` to learn whether this
        specific submission was accepted or rejected.
        """
        self._two_fa_code = code.strip()
        self.two_fa_seq += 1
        if self._two_fa_event is not None:
            self._two_fa_event.set()
        return self.two_fa_seq

    def request_new_two_fa_code(self) -> bool:
        """Sign in again so that Blink sends another code.

        Returns False when no prompt is waiting for one, which also stops a
        second request from sending a second code.
        """
        if not self._two_fa_waiting or self._two_fa_event is None:
            return False
        self._two_fa_waiting = False
        self._new_code_wanted = True
        self.auth_message = "Asking Blink for a new code…"
        self._two_fa_event.set()
        return True

    def cancel_two_fa_wait(self) -> None:
        """Leave any 2FA prompt, so that the add-on can shut down."""
        self._two_fa_wait_cancelled = True
        if self._two_fa_event is not None:
            self._two_fa_event.set()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Authenticate with Blink, reusing cached tokens when possible.

        Raises AuthenticationError only when Blink turned the sign-in down,
        and BlinkUnavailable (keeping the cached tokens) when it could not be
        completed for a reason that may pass.
        """
        # Signing in only to send another code leaves the prompt on screen.
        resending, self._new_code_wanted = self._new_code_wanted, False
        if not resending:
            self.auth_state = "authenticating"
            self.auth_message = "Connecting to Blink…"
        session = self._get_session()

        login_data, use_cached = self._login_data()

        # blinkpy's OAuth v2 flow identifies this installation to Blink with a
        # per-device "hardware_id" and generates a random one whenever an
        # Auth() instance isn't given one. _persist_auth() only writes
        # AUTH_FILE on a *successful* login, so without this every retry
        # after a failed/expired login would present Blink with a brand new
        # "device" using the same credentials -- a pattern that can trigger
        # Blink's fraud detection and cause otherwise-valid credentials (or a
        # freshly entered 2FA code) to be rejected. Persist a stable ID so
        # retries and add-on restarts all look like the same device.
        login_data["hardware_id"] = self._get_or_create_hardware_id(
            login_data.get("hardware_id")
        )

        cached_refresh_token = login_data.get("refresh_token")
        # Blink replaces the refresh token each time it renews the access
        # token, which blinkpy does by itself. Saving only after a sign-in or a
        # download could leave a dead token on disk for the next start.
        auth = SignInAuth(
            login_data=login_data,
            no_prompt=True,
            session=session,
            callback=self._persist_auth,
        )
        self._blink = Blink(session=session)
        self._blink.auth = auth

        with sign_in.watch() as attempt:
            try:
                started = await self._blink.start()
            except BlinkTwoFARequiredError:
                await self._handle_2fa()
                started = True
            except UnauthorizedError:
                # A 401 from Blink: the session or credentials were refused.
                started = False
                attempt.refused = True
            except (aiohttp.ClientError, TimeoutError) as exc:
                raise self._unavailable(type(exc).__name__) from exc
            except Exception:
                self._unavailable(attempt.describe())
                raise

        # blinkpy >= 0.25's start() returns False (without raising) when the
        # sign-in or the account setup after it fails, for whatever reason,
        # leaving account_id unset. Only a refusal counts against the cached
        # tokens or the configured credentials: retry once with fresh
        # credentials if a cache was used, otherwise report a clear,
        # actionable authentication error.
        if not started or not self._blink.account_id:
            if not attempt.refused:
                self._keep_renewed_token(cached_refresh_token)
                raise self._unavailable(attempt.describe())
            if use_cached:
                _LOGGER.warning(
                    "Cached auth tokens invalid or expired. "
                    "Retrying with fresh username/password."
                )
                AUTH_FILE.unlink(missing_ok=True)
                # Close stale session and create fresh one
                if self._session is not None:
                    await self._session.close()
                    self._session = None
                # Retry with fresh credentials and fresh session
                await asyncio.sleep(0.5)
                await self.connect()
                return

            # No cache was used and auth still failed → credentials are wrong
            # (or Blink requires additional verification).
            self.auth_state = "error"
            self.auth_message = "Authentication failed. Check your Blink credentials."
            message = (
                "Blink rejected the configured username/password, or the "
                "login could not be completed. Verify the credentials in "
                "the add-on configuration are correct and that the Blink "
                "account does not require additional verification, then "
                "restart the add-on."
            )
            _LOGGER.error(message)
            raise AuthenticationError(message)

        self.auth_state = "connected"
        self.auth_message = ""
        self._two_fa_unanswered = 0
        self._persist_auth()
        # The next poll performs the topology reconciliation immediately,
        # including persisted identity/rename checks, before battery monitoring.
        self._last_topology_refresh = 0.0
        _LOGGER.info("Connected to Blink (account_id=%s)", self._blink.account_id)

    def _unavailable(self, reason: str) -> BlinkUnavailable:
        """Report that Blink could not be reached, and return the error for it."""
        self.auth_state = "error"
        self.auth_message = (
            "Can't reach Blink right now. The add-on keeps trying by itself; "
            "no restart is needed."
        )
        return BlinkUnavailable(reason)

    def _keep_renewed_token(self, previous_refresh_token: str | None) -> bool:
        """Save a token Blink issued during a sign-in that then failed.

        Blink replaces the refresh token each time it is used, so dropping the
        new one here could leave only a dead one on disk. Returns True when
        Blink had issued one.
        """
        issued = self._refresh_token()
        if not issued or issued == previous_refresh_token:
            return False
        self._persist_auth()
        return True

    def _refresh_token(self) -> str | None:
        """The refresh token blinkpy holds now, if any."""
        token = getattr(getattr(self._blink, "auth", None), "refresh_token", None)
        return token if isinstance(token, str) else None

    def _login_data(self) -> tuple[dict[str, Any], bool]:
        """Return what to sign in with, and whether cached tokens are in it."""
        credentials = {
            "username": self._config.username,
            "password": self._config.password,
        }
        if not AUTH_FILE.exists():
            return dict(credentials), False
        login_data: dict[str, Any] = dict(credentials)
        try:
            login_data.update(json.loads(AUTH_FILE.read_text(encoding="utf-8")))
        except (KeyError, TypeError, ValueError):
            # json.JSONDecodeError is a ValueError subclass, already covered.
            _LOGGER.warning("Cached auth file is corrupt; will re-authenticate")
            return dict(credentials), False
        # blinkpy's persisted login_attributes include the username/password
        # that were active when the token was cached. Always prefer the values
        # currently configured for the add-on so a credential change (e.g.
        # after Blink forces a password reset) takes effect immediately instead
        # of being silently overwritten by the stale cached values.
        login_data.update(credentials)
        _LOGGER.debug("Loaded cached Blink auth credentials")
        return login_data, True

    async def disconnect(self) -> None:
        """Close the local HTTP session on shutdown, without revoking the
        Blink auth token server-side.

        This deliberately does NOT call Blink's ``/client/{id}/logout``
        endpoint. Add-on restarts (Supervisor restart, watchdog, a config
        change) go through this same shutdown path, and revoking the token
        here defeats the whole point of persisting it in ``AUTH_FILE`` for
        reuse (see :meth:`connect`) — every restart would then be forced
        into a full username/password OAuth login instead of a quiet
        token-based reconnect. A full re-login is exactly the kind of
        account-wide auth event that can knock other clients on the same
        Blink account (e.g. Home Assistant's own Blink integration) into a
        temporarily unauthenticated state, surfacing as camera sensors
        (battery, etc.) going "unavailable" until that integration reloads.
        Leaving the token valid server-side means our own restarts never
        trigger that.
        """
        if self._session and not self._session.closed:
            await self._session.close()

    @property
    def account_id(self) -> str | None:
        """Return the currently authenticated Blink account ID, if any."""
        return getattr(self._blink, "account_id", None)

    # ------------------------------------------------------------------
    # Public: Live View camera access
    # ------------------------------------------------------------------

    def get_camera(self, name: str) -> BlinkCamera | None:
        """Return the live blinkpy BlinkCamera object for *name*, or None.

        Reads self._blink fresh on every call (never cached) so callers
        always see the current Blink instance even across a reconnect that
        swaps self._blink out for a new one (see connect()). Returns None
        both when nothing has connected yet (self._blink is None) and when
        *name* doesn't match any camera on the account — callers that need
        to tell those two cases apart should cross-check list_camera_names()
        first. Lookup is case-insensitive (self._blink.cameras is a
        CaseInsensitiveDict).
        """
        if self._blink is None:
            return None
        camera = self._blink.cameras.get(name)
        if camera is not None:
            return camera
        if self._topology_fallback_cameras is not None:
            return self._topology_fallback_cameras.get(name)
        return None

    def list_camera_names(self) -> list[str]:
        """Return every camera name on the currently authenticated account.

        Unlike media_server/'s /api/cameras (sourced from
        ClipDatabase.get_camera_stats(), which only lists cameras that have
        produced at least one downloaded clip), this reflects every camera
        Blink currently reports, including one that has never been
        triggered — needed so the Live View camera picker can select a
        brand-new camera immediately. Returns [] before the first
        successful connect().
        """
        if self._blink is None:
            return []
        names = list(self._blink.cameras.keys())
        if self._topology_fallback_cameras is not None:
            names.extend(
                name
                for name in self._topology_fallback_cameras
                if name not in self._blink.cameras
            )
        return names

    def get_battery_snapshot(self) -> list[dict[str, Any]]:
        """Return each camera's current battery reading, as of the last
        refresh_camera_state() call.

        blinkpy populates ``battery_state``/``battery_level``/
        ``battery_voltage`` on every ``BlinkCamera`` as part of the normal
        per-camera refresh (see refresh_camera_state's docstring) — this
        just reads what's already there, no extra Blink API calls. A
        wired camera (e.g. a plugged-in Mini or Doorbell) reports no
        battery at all (``battery_state`` stays ``None`` forever) and is
        excluded here rather than shown as a fake third state.
        ``battery_level``/``battery_voltage`` of ``0`` is a real reading
        (not "missing"), so both are passed through as-is, ``None``
        included. ``temperature_f``/``temperature_c`` are the camera's own
        temperature sensor (see :func:`_camera_temperature_f`), ``None``
        when it reports none. Returns [] before the first successful
        connect().
        """
        if self._blink is None:
            return []
        snapshot: list[dict[str, Any]] = []
        cameras = dict(self._blink.cameras)
        if self._topology_fallback_cameras is not None:
            for name, camera in self._topology_fallback_cameras.items():
                cameras.setdefault(name, camera)
        for name, camera in cameras.items():
            state = camera.battery_state
            if not state:
                continue
            temperature_f = _camera_temperature_f(camera)
            snapshot.append(
                {
                    "camera": name,
                    "battery_state": str(state).strip().lower(),
                    "battery_level": camera.battery_level,
                    "battery_voltage": camera.battery_voltage,
                    "temperature_f": temperature_f,
                    "temperature_c": _fahrenheit_to_celsius(temperature_f),
                }
            )
        return snapshot

    def get_health_snapshot(self) -> list[DeviceReading]:
        """What Blink last reported about each Sync Module and camera.

        A read of state refresh_camera_state() already fetched. A Mini or
        doorbell with no Sync Module is listed only as a camera: blinkpy gives
        its stand-in module no real status. Returns [] before the first
        successful connect().
        """
        if self._blink is None:
            return []
        statuses = self._homescreen_module_statuses()
        readings: list[DeviceReading] = []
        for name, sync in self._sync_modules().items():
            network_id = str(sync.network_id)
            if not isinstance(sync, BlinkOwl | BlinkLotus):
                readings.append(
                    DeviceReading(
                        SYNC_MODULE,
                        network_id,
                        name,
                        network_id,
                        _reported_online(statuses.get(network_id) or sync.status),
                    )
                )
            readings.extend(
                _camera_reading(name, camera, network_id)
                for name, camera in sync.cameras.items()
            )
        return readings

    def _homescreen_module_statuses(self) -> dict[str, Any]:
        """Each Sync Module's status by network id, from the home screen.

        blinkpy sets a module's own ``status`` only when it is first set up,
        but fetches the home screen on every refresh.
        """
        homescreen = getattr(self._blink, "homescreen", None)
        if not isinstance(homescreen, Mapping):
            return {}
        modules = homescreen.get("sync_modules")
        if not isinstance(modules, list):
            return {}
        return {
            str(module.get("network_id")): module.get("status")
            for module in modules
            if isinstance(module, Mapping)
        }

    def _sync_modules(self) -> Mapping[str, Any]:
        """The sync modules to read right now.

        While a topology rebuild is in flight blinkpy's own map is an empty
        container the rebuild is refilling, so -- as list_camera_names()/
        get_camera already do for cameras -- read the previous map until the
        rebuild lands or rolls back. Without this the Sync Module tab went
        blank (and arming a module 404ed) for the length of every rebuild,
        which a rename forces and which otherwise runs every five minutes.
        """
        if self._blink is None:
            return {}
        if self._topology_fallback_sync is not None:
            return self._topology_fallback_sync
        return self._blink.sync

    def _get_sync_module(self, name: str, network_id: str | None = None) -> Any | None:
        """Return the live blinkpy sync-module object for *name*, or None.

        Mirrors get_camera's None-on-either-cause contract: nothing has
        connected yet, or *name* doesn't match any sync module on the
        account. Lookup is case-insensitive (self._blink.sync is a
        CaseInsensitiveDict). The return type is Any rather than
        BlinkSyncModule because blinkpy also stores BlinkOwl/BlinkLotus
        instances (sync-less Minis/newer doorbells) in the same dict — both
        subclass BlinkSyncModule and share its arm/async_arm/attributes
        interface, so callers don't need to tell them apart.

        *network_id*, when given, is matched instead of the name: it is what
        the Sync Module tab saw, and unlike a name it does not change when
        the module is renamed (a Mini or doorbell is its own sync module,
        so renaming that camera renames its module too).
        """
        modules = self._sync_modules()
        if network_id is None:
            return modules.get(name)
        for sync in modules.values():
            if str(sync.network_id) == network_id:
                return sync
        return None

    def _find_sync_camera(
        self, name: str, camera_id: str | None, network_id: str | None
    ) -> Any | None:
        """The camera an arm request means, or None.

        With no identifiers this is the by-name lookup everything else uses.
        That is ambiguous: blinkpy keeps one flat name -> camera map across
        every sync module, so when two modules each hold a camera of the same
        name the one merged last wins, and arming the camera on screen armed
        the other. *camera_id* (and the *network_id* of its sync module)
        name exactly one camera, and they also survive a rename, which is
        what lets a tab still showing the old name arm the right camera.
        Once an identifier is given it is final: nothing matching means
        None, never "some camera with that name".
        """
        if camera_id is None and network_id is None:
            return self.get_camera(name)
        for sync in self._sync_modules().values():
            if network_id is not None and str(sync.network_id) != network_id:
                continue
            camera = self._camera_in(sync, name, camera_id)
            if camera is not None:
                return camera
        return None

    @staticmethod
    def _camera_in(sync: Any, name: str, camera_id: str | None) -> Any | None:
        """The camera of *sync* with *camera_id*, else the one named *name*."""
        if camera_id is None:
            return sync.cameras.get(name)
        return next(
            (c for c in sync.cameras.values() if str(c.camera_id) == camera_id), None
        )

    @staticmethod
    def _module_key(sync: Any) -> tuple[str, str | None]:
        return (str(sync.network_id), None)

    @staticmethod
    def _camera_key(sync: Any, camera: Any) -> tuple[str, str | None]:
        return (str(sync.network_id), str(camera.camera_id))

    def _armed_state(self, key: tuple[str, str | None], reading: Any) -> Any:
        """What the Sync Module tab shows for *key*: the arm/disarm Blink
        just accepted, until blinkpy has refreshed since, else *reading*.

        blinkpy only re-reads armed state in its own refresh, which this
        add-on runs once per poll cycle (five minutes by default). Until
        then every read of the snapshot returned the state from before the
        click, so a toggle that had worked jumped back within the tab's own
        30-second poll and stayed wrong for minutes. The override ends when
        a refresh that *started* after it has completed (that one read
        Blink's answer to the command), or after _ARMED_OVERRIDE_TTL --
        so a command that was accepted but never took effect is corrected
        by the next refresh, not remembered.
        """
        override = self._armed_overrides.get(key)
        if override is None:
            return reading
        armed, at = override
        if (
            self._last_refresh_started >= at
            or time.monotonic() - at > _ARMED_OVERRIDE_TTL
        ):
            del self._armed_overrides[key]
            return reading
        return armed

    def _remember_armed(self, sync: Any, camera: Any | None, armed: bool) -> None:
        """Record an arm/disarm Blink accepted (see _armed_state).

        A sync-less device (Mini, newer doorbell) is its own sync module
        *and* its only camera, with a single armed flag at Blink: blinkpy
        derives the Mini camera's state from its module's, so arming either
        has to show on both.
        """
        sync_less = isinstance(sync, BlinkOwl | BlinkLotus)
        keys: list[tuple[str, str | None]] = []
        if camera is None or sync_less:
            keys.append(self._module_key(sync))
        if camera is not None:
            keys.append(self._camera_key(sync, camera))
        if sync_less:
            keys.extend(self._camera_key(sync, cam) for cam in sync.cameras.values())
        now = time.monotonic()
        for key in keys:
            self._armed_overrides[key] = (armed, now)

    def get_sync_module_snapshot(self) -> list[dict[str, Any]]:
        """Return every sync module on the account, with its own info/armed
        state and each of its cameras' armed/online/battery state, as of the
        last refresh_camera_state() call (plus any arm/disarm Blink has
        accepted since — see _armed_state).

        Like get_battery_snapshot, this is a pure read of state blinkpy
        already refreshes every poll cycle (Blink.refresh() calls
        sync_module.refresh() for every entry in self._blink.sync, which
        updates network_info/arm and every camera's motion_enabled/battery)
        — no extra Blink API calls here. Every blinkpy property read below
        (a module's ``online``, ``arm``) already catches its own
        KeyError/TypeError and returns a safe False/None internally, so no
        extra try/except is needed at this layer. ``online`` is None when
        Blink does not say. Returns [] before the first successful
        connect().
        """
        if self._blink is None:
            return []
        snapshot: list[dict[str, Any]] = []
        for name, sync in self._sync_modules().items():
            cameras: list[dict[str, Any]] = []
            for camera_name, camera in sync.cameras.items():
                cameras.append(
                    {
                        "name": camera_name,
                        # Stable across a rename, unlike the name: what the
                        # tab sends back so an arm still finds this camera.
                        "id": camera.camera_id,
                        "armed": self._armed_state(
                            self._camera_key(sync, camera), camera.arm
                        ),
                        "online": _camera_online(camera),
                        "battery_state": (
                            str(camera.battery_state).strip().lower()
                            if camera.battery_state
                            else None
                        ),
                        "battery_level": camera.battery_level,
                        "wifi_strength": camera.wifi_strength,
                        "type": camera.product_type,
                    }
                )
            online, status = _sync_module_state(sync, cameras)
            usage = self._usb.usage(sync)
            usb_full = self._usb_drive_full(sync) or bool(usage and usage.full)
            snapshot.append(
                {
                    "name": name,
                    "network_id": sync.network_id,
                    "serial": sync.serial,
                    "version": sync.version,
                    "status": status,
                    "online": online,
                    "armed": self._armed_state(self._module_key(sync), sync.arm),
                    "region_id": sync.region_id,
                    "local_storage": sync.local_storage or usb_full,
                    "local_storage_full": usb_full,
                    "local_storage_nearly_full": usb_full
                    or bool(usage and usage.nearly_full),
                    # None when this module does not report it (BCD-215).
                    "usb_storage_used": usage.percent if usage else None,
                    "cameras": cameras,
                }
            )
        return snapshot

    async def set_sync_module_armed(
        self, name: str, armed: bool, *, network_id: str | None = None
    ) -> bool | None:
        """Arm or disarm the whole sync module named *name* (or, when given,
        whose network id is *network_id* — see _get_sync_module).

        Returns None (never raises) when nothing matches — this can
        legitimately happen if the module was renamed/removed between the
        web UI loading its snapshot and the user clicking arm/disarm, same
        class of race list_camera_names()/get_camera already guard against
        elsewhere. Returns False if Blink did not accept the request
        (see _set_armed; e.g. a transient Blink outage);
        media_server/'s handler maps None to 404 and False to a 502-style
        "try again" response, since those are genuinely different
        situations for a caller to react to.
        """
        sync = self._get_sync_module(name, network_id)
        if sync is None:
            return None
        if not await self._set_armed(sync, "sync module", name, armed):
            return False
        self._remember_armed(sync, None, armed)
        return True

    async def set_camera_armed(
        self,
        name: str,
        armed: bool,
        *,
        camera_id: str | None = None,
        network_id: str | None = None,
    ) -> bool | None:
        """Arm or disarm motion detection for the single camera named
        *name* (Blink's per-camera equivalent of set_sync_module_armed) —
        or, when given, the one with *camera_id* / in the sync module with
        *network_id* (see _find_sync_camera).

        Same None-vs-False contract as set_sync_module_armed.
        """
        camera = self._find_sync_camera(name, camera_id, network_id)
        if camera is None:
            return None
        if not await self._set_armed(camera, "camera", name, armed):
            return False
        self._remember_armed(camera.sync, camera, armed)
        return True

    async def _set_armed(self, obj: Any, noun: str, name: str, armed: bool) -> bool:
        """Shared arm/disarm-and-log body for set_sync_module_armed and
        set_camera_armed.

        *obj* is the already-resolved sync module or camera — both share
        blinkpy's arm/async_arm interface (see _get_sync_module's
        docstring), so one implementation covers either caller. Returns
        False (never raises) when the request did not go through: either
        blinkpy raised, or it returned None. blinkpy does not raise for a
        request that failed on the wire -- it logs the error and hands back
        None -- so treating "no exception" as success told the tab (and a
        Home Assistant automation) the system was armed when Blink had
        never been asked. The two docstrings above cover the None-vs-False
        contract this feeds into.
        """
        try:
            response = await obj.async_arm(armed)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Could not %s %s %r: %s",
                "arm" if armed else "disarm",
                noun,
                loggable(name),
                loggable(exc),
            )
            return False
        if response is None:
            _LOGGER.warning(
                "Could not %s %s %r: Blink gave no answer to the request",
                "arm" if armed else "disarm",
                noun,
                loggable(name),
            )
            return False
        return True

    async def refresh_camera_state(self) -> bool:
        """Refresh Blink's own per-camera state (images, motion, battery,
        online status, ...) from the cloud.

        This is what actually makes camera.image_from_cache (see
        get_camera_snapshot below) — and every other per-camera attribute
        blinkpy exposes — reflect anything beyond whatever was true at the
        last connect()/reconnect(); nothing else in this add-on calls
        blinkpy's refresh(). It's decorated upstream with a Throttle plus
        its own refresh_rate (30s by default), both of which already cap
        how often a call here actually does network work, so this is safe
        to call every poll cycle regardless of how poll_interval is
        configured — during a motion-triggered fast-poll window (see
        app.py's _activate_fast_poll) that also means camera state,
        including Security Feed images, refreshes at the faster cadence
        for free.
        """
        if self._blink is None:
            return False
        try:
            stale_last_records = self._has_stale_camera_last_records()
            await self._refresh_device_topology(force=stale_last_records)
            if self._has_stale_camera_last_records():
                if not self._camera_refresh_skip_warned:
                    _LOGGER.warning(
                        "Skipping Blink camera-state refresh because a camera is "
                        "missing from its sync module's last-records map; "
                        "topology refresh will be retried"
                    )
                    self._camera_refresh_skip_warned = True
                return False
            self._camera_refresh_skip_warned = False
            started = time.monotonic()
            refreshed = bool(await self._blink.refresh())
            if refreshed:
                # What _armed_state needs to know: Blink was asked for its
                # state after this moment, and answered.
                self._last_refresh_started = started
            return refreshed
        except Exception as exc:
            _LOGGER.warning("Could not refresh camera state from Blink: %s", exc)
            if isinstance(exc, AUTH_FATAL_EXCEPTIONS):
                # See AUTH_FATAL_EXCEPTIONS: propagate so the poll loop can
                # reconnect instead of quietly leaving camera state stale,
                # every cycle, until the add-on is restarted.
                raise
            return False

    def _has_stale_camera_last_records(self) -> bool:
        """Detect renamed cameras that Blink's last-records map has not caught up with."""
        if self._blink is None or not isinstance(self._blink.cameras, Mapping):
            return False
        for camera in self._blink.cameras.values():
            camera_name = getattr(camera, "name", None)
            sync = getattr(camera, "sync", None)
            last_records = getattr(sync, "last_records", None)
            if (
                not isinstance(camera_name, str)
                or not isinstance(last_records, Mapping)
                or not last_records
            ):
                continue
            if camera_name.lower() not in {str(name).lower() for name in last_records}:
                return True
        return False

    async def _refresh_device_topology(self, *, force: bool = False) -> bool:
        async with self._topology_lock:
            return await self._refresh_device_topology_locked(force=force)

    def _restore_topology(
        self,
        blink: Any,
        old_sync: Any,
        old_cameras: Any,
        old_available: Any,
    ) -> None:
        blink.sync = old_sync
        blink.cameras = old_cameras
        self._topology_fallback_cameras = None
        self._topology_fallback_sync = None
        blink.available = old_available

    def _retain_unavailable_sync_cameras(self, blink: Any, old_sync: Any) -> None:
        """Keep cameras from sync modules that blinkpy reports as unavailable."""
        for sync_name, previous_sync in old_sync.items():
            current_sync = blink.sync.get(sync_name)
            if current_sync is None:
                continue
            current_status = str(getattr(current_sync, "status", "")).lower()
            if getattr(current_sync, "available", True) is not False and (
                current_status != "offline"
            ):
                continue
            previous_cameras = getattr(previous_sync, "cameras", {})
            current_cameras = getattr(current_sync, "cameras", {})
            if not isinstance(previous_cameras, Mapping) or not isinstance(
                current_cameras, MutableMapping
            ):
                continue
            for camera_name, camera in previous_cameras.items():
                if camera_name in current_cameras:
                    continue
                # Rebind the retained camera to blinkpy's current sync object
                # so later API calls use the current network ID.
                camera.sync = current_sync
                camera.network_id = str(current_sync.network_id)
                current_cameras[camera_name] = camera
                blink.cameras[camera_name] = camera
            _LOGGER.info(
                "Keeping cameras for unavailable sync module %r until "
                "blinkpy reports it online or removed",
                sync_name,
            )

    async def _rebuild_topology(
        self,
        blink: Any,
        setup_post_verify: Any,
        old_sync: Any,
        old_cameras: Any,
        old_available: Any,
        now: float,
    ) -> bool:
        """Rebuild blinkpy's device maps, rolling back on a failed discovery."""
        try:
            # Give setup_post_verify empty containers so removed hardware cannot
            # survive the rebuild.
            blink.sync = type(old_sync)()
            blink.cameras = type(old_cameras)()
            if not await setup_post_verify():
                self._restore_topology(blink, old_sync, old_cameras, old_available)
                self._last_topology_refresh = now
                _LOGGER.warning(
                    "Blink topology refresh returned no usable device data; "
                    "keeping the previous sync-module/camera map"
                )
                return False
            self._retain_unavailable_sync_cameras(blink, old_sync)
        except AUTH_FATAL_EXCEPTIONS:
            self._restore_topology(blink, old_sync, old_cameras, old_available)
            raise
        except Exception as exc:  # noqa: BLE001
            self._restore_topology(blink, old_sync, old_cameras, old_available)
            self._last_topology_refresh = now
            _LOGGER.warning(
                "Could not refresh Blink sync-module/camera topology: %s; "
                "keeping the previous map",
                exc,
            )
            return False
        return True

    def _camera_topology_changes(
        self, old_cameras: Mapping[str, Any], new_cameras: Mapping[str, Any]
    ) -> tuple[set[tuple[str, str]], set[str], dict[str, str]]:
        renames = set(self._find_camera_renames(old_cameras, new_cameras))
        renames |= self._pending_camera_renames
        replacements = set(self._find_camera_replacements(old_cameras, new_cameras))
        replacements |= self._pending_camera_replacements
        current_identities = self._camera_identity_map(new_cameras)
        current_names = {
            identity: str(name)
            for name, camera in new_cameras.items()
            if (identity := self._camera_identity(camera)) is not None
        }
        current_by_name = {
            name.lower(): identity for name, identity in current_identities.items()
        }
        for stored_name, stored_identity in self._known_camera_identities.items():
            current_identity = current_by_name.get(stored_name.lower())
            if current_identity is not None:
                if current_identity != stored_identity:
                    replacements.add(current_names[current_identity])
            elif stored_identity in current_names:
                renames.add((stored_name, current_names[stored_identity]))
        return renames, replacements, current_identities

    async def _process_camera_renames(self, renames: set[tuple[str, str]]) -> None:
        pending = set(renames)
        ordered: list[tuple[str, str]] = []
        while pending:
            old_names = {old_name.lower() for old_name, _ in pending}
            ready = sorted(
                (rename for rename in pending if rename[1].lower() not in old_names),
                key=lambda rename: (rename[0].lower(), rename[1].lower()),
            )
            next_rename = (ready or sorted(pending))[0]
            ordered.append(next_rename)
            pending.remove(next_rename)

        for old_name, new_name in ordered:
            _LOGGER.info("Blink camera renamed from %r to %r", old_name, new_name)
            if self._on_camera_renamed is None:
                continue
            try:
                await self._on_camera_renamed(old_name, new_name)
            except Exception:
                self._pending_camera_renames.add((old_name, new_name))
                _LOGGER.exception(
                    "Could not migrate state for camera rename %r -> %r",
                    old_name,
                    new_name,
                )
            else:
                self._pending_camera_renames.discard((old_name, new_name))

    async def _process_camera_replacements(self, replacements: set[str]) -> None:
        for camera_name in replacements:
            if self._on_camera_replaced is None:
                continue
            try:
                await self._on_camera_replaced(camera_name)
            except Exception:
                self._pending_camera_replacements.add(camera_name)
                _LOGGER.exception(
                    "Could not reset state for replaced camera %r",
                    camera_name,
                )
            else:
                self._pending_camera_replacements.discard(camera_name)

    def _save_camera_identities(self, identities: dict[str, str]) -> None:
        if self._pending_camera_renames or self._pending_camera_replacements:
            return
        try:
            write_atomic(CAMERA_IDENTITIES_FILE, json.dumps(identities, indent=2))
            self._known_camera_identities = identities
        except OSError as exc:
            _LOGGER.warning("Could not save Blink camera identities: %s", exc)

    async def _refresh_device_topology_locked(self, *, force: bool = False) -> bool:
        """Reconcile sync modules and cameras after a Blink account change.

        ``blinkpy`` builds these maps during ``start()`` but its regular
        ``refresh()`` only updates the objects it already knows about.  A
        module replacement or newly onboarded camera would therefore remain
        invisible to Live View, Security Feed, and battery monitoring until a
        process restart.  The rebuild is transactional: a failed topology
        request restores the previous maps so a transient Blink error cannot
        discard a working configuration.

        Returns ``True`` when a rebuild was completed, otherwise ``False``.
        """
        blink = self._blink
        if blink is None:
            return False

        now = time.monotonic()
        if not force and now - self._last_topology_refresh < _TOPOLOGY_REFRESH_INTERVAL:
            return False

        setup_post_verify = getattr(blink, "setup_post_verify", None)
        # Avoid treating a dynamically-created mock attribute as a real
        # coroutine in tests and, more importantly, avoid invoking an
        # unexpected blinkpy implementation with an incompatible contract.
        if not inspect.iscoroutinefunction(setup_post_verify):
            _LOGGER.debug(
                "Blink topology refresh is unavailable in this blinkpy version"
            )
            self._last_topology_refresh = now
            return False

        old_sync = blink.sync
        old_cameras = blink.cameras
        old_available = blink.available
        old_sync_names = tuple(str(name) for name in old_sync)
        old_camera_names = tuple(str(name) for name in old_cameras)
        self._topology_fallback_cameras = old_cameras
        self._topology_fallback_sync = old_sync

        if not await self._rebuild_topology(
            blink, setup_post_verify, old_sync, old_cameras, old_available, now
        ):
            return False

        self._topology_fallback_cameras = None
        self._topology_fallback_sync = None
        self._last_topology_refresh = time.monotonic()
        new_sync_names = tuple(str(name) for name in blink.sync)
        new_camera_names = tuple(str(name) for name in blink.cameras)
        if old_sync_names != new_sync_names or old_camera_names != new_camera_names:
            _LOGGER.info(
                "Blink topology changed: sync modules %s -> %s; cameras %s -> %s",
                old_sync_names,
                new_sync_names,
                old_camera_names,
                new_camera_names,
            )
        else:
            _LOGGER.debug("Blink topology refreshed; no device changes detected")
        renames, replacements, current_identities = self._camera_topology_changes(
            old_cameras, blink.cameras
        )
        await self._process_camera_renames(renames)
        await self._process_camera_replacements(replacements)
        self._save_camera_identities(current_identities)
        return True

    @staticmethod
    def _camera_identity(camera: Any) -> str | None:
        """Return a stable Blink identity suitable for matching a renamed camera."""
        for attribute in ("camera_id", "serial"):
            value = getattr(camera, attribute, None)
            if isinstance(value, (str, int)) and str(value).strip():
                return f"{attribute}:{value}"
        return None

    @staticmethod
    def _camera_identity_map(cameras: Mapping[str, Any]) -> dict[str, str]:
        """Return display camera names mapped to stable Blink identities."""
        return {
            str(name): identity
            for name, camera in cameras.items()
            if (identity := BlinkDownloader._camera_identity(camera)) is not None
        }

    @staticmethod
    def _load_camera_identities() -> dict[str, str]:
        """Load the last known camera identities for restart reconciliation."""
        if not CAMERA_IDENTITIES_FILE.exists():
            return {}
        try:
            data = json.loads(CAMERA_IDENTITIES_FILE.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            _LOGGER.warning("Could not load Blink camera identities: %s", exc)
            return {}
        if not isinstance(data, dict):
            return {}
        return {
            str(name): str(identity)
            for name, identity in data.items()
            if name and identity
        }

    @classmethod
    def _find_camera_renames(
        cls,
        old_cameras: Mapping[str, Any],
        new_cameras: Mapping[str, Any],
    ) -> list[tuple[str, str]]:
        """Match old/new topology entries by Blink camera identity."""
        old_by_identity = {
            identity: str(name)
            for name, camera in old_cameras.items()
            if (identity := cls._camera_identity(camera)) is not None
        }
        new_by_identity = {
            identity: str(name)
            for name, camera in new_cameras.items()
            if (identity := cls._camera_identity(camera)) is not None
        }
        return [
            (old_name, new_by_identity[identity])
            for identity, old_name in old_by_identity.items()
            if identity in new_by_identity and old_name != new_by_identity[identity]
        ]

    @classmethod
    def _find_camera_replacements(
        cls,
        old_cameras: Mapping[str, Any],
        new_cameras: Mapping[str, Any],
    ) -> list[str]:
        """Find same-name cameras whose stable Blink identity changed."""
        old_by_name = {
            str(name).lower(): cls._camera_identity(camera)
            for name, camera in old_cameras.items()
        }
        replacements: list[str] = []
        for name, camera in new_cameras.items():
            old_identity = old_by_name.get(str(name).lower())
            new_identity = cls._camera_identity(camera)
            if (
                old_identity is not None
                and new_identity is not None
                and old_identity != new_identity
            ):
                replacements.append(str(name))
        return replacements

    async def get_camera_snapshot(self, name: str) -> bytes | None:
        """Return the most recent snapshot image for *name*, if available.

        For the Security Feed tab's "as close to live as possible" tiles.
        Deliberately reads only what Blink's own periodic sync already
        fetched — never calls camera.snap_picture(), which issues Blink a
        "take a new picture right now" *command*, the same class of
        rate-limited API call that live_view.py's session polling has
        already shown can fail under throttling (see its module docstring).
        Prefers camera.image_from_cache (populated by the normal sync
        cycle's update_images(), zero additional network calls). That cache
        is whatever bytes Blink returned, unchecked, and blinkpy never asks
        for the same thumbnail twice, so a picture Blink was still writing
        stays there until the camera's next event -- and a browser draws one
        that ends early as a tile that is black, or black below its top part
        (see snapshots.py). So nothing is served until it has decoded in
        full; a damaged one is replaced by the last whole picture, and the
        thumbnail is downloaded again, a few times and not continually. That
        same download covers nothing cached yet -- e.g. right after startup,
        before the first sync has completed. Apart from those few downloads,
        the Security Feed tab adds no Blink API load beyond what this add-on's
        existing poll cycle already does; camera images only actually change
        on whatever cadence that cycle (and event_watcher.py's faster
        motion-triggered poll) already refreshes them.
        """
        camera = self.get_camera(name)
        if camera is None:
            return None
        return await self._snapshots.latest(
            name,
            camera.image_from_cache,
            lambda: self._download_snapshot(camera, name),
        )

    @staticmethod
    async def _download_snapshot(camera: BlinkCamera, name: str) -> bytes | None:
        """Fetch *camera*'s current thumbnail from Blink, or None if that fails."""
        try:
            response = await camera.get_thumbnail()
            if response is None or response.status != 200:
                return None
            # Read inside the try: a 200 whose body is cut off mid-transfer
            # raises ClientPayloadError here, which used to escape as a 500
            # and made the tile's image fail to load.
            image = await response.read()
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Could not fetch snapshot for camera %r: %s", name, exc)
            return None
        # An empty body is no snapshot.
        return image or None

    # ------------------------------------------------------------------
    # Downloading
    # ------------------------------------------------------------------

    async def download_new_clips(self) -> list[dict[str, Any]]:
        """Fetch and download all clips not yet in the tracker.

        Returns a list of result dicts for each successfully downloaded clip.
        Afterwards the tracker's list cursor (the since= of the next clip
        list) moves up to just before this list was requested, but never
        past a clip still owed a download (see _next_list_cursor).
        """
        if self._blink is None:
            raise RuntimeError("Call connect() before download_new_clips()")

        # Determine since-time: the list cursor, or a short lookback on first
        # run/reconnect (fresh tracker — e.g. a reinstall or re-authing the
        # Blink account). Deliberately short (not e.g. 24h): a busy account
        # reconnecting after time away could otherwise have a large backlog
        # of clips all fall inside the window on the very first poll, each
        # one a real (paid) AI analysis candidate. Six hours comfortably
        # covers "what happened while I was setting this back up" without
        # risking a multi-hour, multi-token backlog; anything older is still
        # reachable manually via Analyze Now once downloaded.
        since = self._tracker.list_cursor
        if since is None:
            since = datetime.now(UTC) - timedelta(hours=6)

        # Taken before the request rather than after the downloads: a clip
        # Blink starts listing while this poll is still downloading must
        # fall inside the next poll's window, not behind it.
        listed_at = datetime.now(UTC)
        clips, complete = await self._fetch_clip_list(since)
        owed = self._owed_clips(clips)
        if not clips:
            _LOGGER.debug("No new clips from Blink API")
        elif not owed:
            _LOGGER.debug("All %d clip(s) already downloaded", len(clips))

        # A clip that failed recently waits out its backoff (see
        # ClipTracker.retry_due), and never-tried clips go first: they are
        # the newest events and the likeliest to succeed, so a clip that
        # keeps failing never takes their download slots.
        due = [c for c in owed if self._tracker.retry_due(str(c.get("id", "")))]
        due.sort(key=lambda c: self._tracker.is_retrying(str(c.get("id", ""))))
        batch = due[: self._config.max_clips_per_poll]
        self._cloud_batch_size = len(batch)
        if len(due) > len(batch):
            _LOGGER.info(
                "Backlog remains after this poll (max_clips_per_poll=%d); "
                "%d clip(s) left for the next poll",
                self._config.max_clips_per_poll,
                len(due) - len(batch),
            )

        results = await self._download_batch(batch) if batch else []

        # Whatever is still owed holds the cursor back: clips beyond the
        # cap, clips waiting out a backoff, clips the quota stopped, and
        # clips that failed just now but have not been given up on.
        held = [c for c in owed if self._is_owed(str(c.get("id", "")))]
        self._retrying_count = sum(
            1 for c in held if self._tracker.is_retrying(str(c.get("id", "")))
        )
        self._tracker.set_list_cursor(
            self._next_list_cursor(since, listed_at, complete, held)
        )
        if batch:
            # Only when something was downloaded or failed. The cursor moves
            # on every poll, and saving for that alone would rewrite a file
            # of up to 100,000 IDs every 15 seconds while fast polling. A
            # cursor on disk that lags is always safe, costing only a longer
            # first list after a crash, and a clean shutdown saves it anyway.
            self._tracker.save()
            self._persist_auth()
        return results

    def _note_clip_list(self, listed: int, kept: int, complete: bool) -> None:
        """Say so when a feed that should have clips has none, once per window.

        A poll that finds nothing is silent at the default log level, so a
        stopped feed (an expired Blink subscription, a filter that matches
        nothing) looked exactly like a quiet house until someone opened an
        empty Library. *listed* is what Blink returned and *kept* what the
        camera/motion/time/duration filters left: a clip that is listed
        restarts the quiet clock even when it was already downloaded, and a
        list in which every clip was filtered out gets its own warning. A
        list that failed says nothing either way.
        """
        now = datetime.now(UTC)
        if (
            listed
            and not kept
            and complete
            and (
                self._filtered_warned_at is None
                or now - self._filtered_warned_at >= _QUIET_WARNING_AFTER
            )
        ):
            self._filtered_warned_at = now
            _LOGGER.warning(
                "Blink listed %d clip(s) but camera_filter, motion_only, "
                "time_window_*, min_clip_duration or Blink's deleted flag "
                "excluded every one of them, so nothing will be downloaded",
                listed,
            )
        if listed or self._listing_quiet_since is None:
            self._listing_quiet_since = now
            self._quiet_warned_at = None
            self._quiet_hours = None
            return
        if not complete or now - self._listing_quiet_since < _QUIET_WARNING_AFTER:
            return
        self._quiet_hours = int(
            (now - self._listing_quiet_since).total_seconds() // 3600
        )
        if (
            self._quiet_warned_at is not None
            and now - self._quiet_warned_at < _QUIET_WARNING_AFTER
        ):
            return
        self._quiet_warned_at = now
        _LOGGER.warning(
            "Blink has listed no new clips for %d hours. If your cameras have "
            "recorded since, check that the Blink subscription is active (without "
            "one, clips go only to the Sync Module's USB storage -- see "
            "download_local_storage) and that camera_filter, motion_only and "
            "time_window_* are not excluding them",
            self._quiet_hours,
        )

    def _owed_clips(self, clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The listed clips still needing a download, each clip once.

        A clip filed while the list is being paged through can push one
        already returned onto the next page too; downloading both copies at
        once would write the same temporary file twice.
        """
        seen: set[str] = set()
        owed: list[dict[str, Any]] = []
        for clip in clips:
            clip_id = str(clip.get("id", ""))
            if clip_id in seen or not self._is_owed(clip_id):
                continue
            seen.add(clip_id)
            owed.append(clip)
        return owed

    def _is_owed(self, clip_id: str) -> bool:
        """Whether *clip_id* still needs downloading: not done, not given up."""
        return not self._tracker.is_downloaded(
            clip_id
        ) and not self._tracker.has_given_up(clip_id)

    async def _download_batch(
        self, batch: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Download *batch* concurrently and return the successful results.

        A clip that fails is recorded with the tracker, which decides when
        it is next tried and when it is given up on; a clip the storage
        quota stopped was never tried, so it is not.
        """
        _LOGGER.info("Downloading %d new clip(s)", len(batch))
        semaphore = asyncio.Semaphore(self._config.concurrent_downloads)
        tasks = [self._download_counted(clip, semaphore) for clip in batch]
        raw_results = await asyncio.gather(*tasks, return_exceptions=True)

        results: list[dict[str, Any]] = []
        for clip, result in zip(batch, raw_results):
            if isinstance(result, dict):
                results.append(result)
                continue
            if isinstance(result, _QuotaReachedError):
                continue
            if isinstance(result, Exception):
                _LOGGER.error("Failed to download clip %s: %s", clip.get("id"), result)
            clip_id = str(clip.get("id", ""))
            if self._tracker.is_downloaded(clip_id):
                # The download itself finished and something after it
                # raised (e.g. adding the library row): nothing to refetch.
                continue
            record = self._tracker.record_failed_attempt(clip_id)
            if record.given_up:
                _LOGGER.warning(
                    "Giving up on clip %s from %r recorded %s: it has kept "
                    "failing to download for over %d hours and will not be "
                    "requested again",
                    clip_id,
                    clip.get("device_name", "unknown"),
                    clip.get("created_at", "at an unknown time"),
                    int(GIVE_UP_AFTER.total_seconds() // 3600),
                )
            else:
                _LOGGER.info(
                    "Clip %s failed to download (attempt %d); trying again after %s",
                    clip_id,
                    record.attempts,
                    record.next_try.isoformat(timespec="seconds"),
                )
        return results

    async def _download_counted(
        self, clip: dict, semaphore: asyncio.Semaphore
    ) -> dict[str, Any] | None:
        """:meth:`_download_clip`, reporting that the batch moved."""
        try:
            return await self._download_clip(clip, semaphore)
        finally:
            self._note_progress()

    def _note_progress(self) -> None:
        if self._on_progress is not None:
            self._on_progress()

    @staticmethod
    def _next_list_cursor(
        since: datetime,
        listed_at: datetime,
        complete: bool,
        held: list[dict[str, Any]],
    ) -> datetime:
        """Where the next clip list starts: its start_time for request_clips.

        Normally just before this list was requested (_LIST_CURSOR_MARGIN).
        Never past a clip in *held*, one still owed a download, or the next
        list would start after it and Blink would never return it again.
        Never earlier than *since*, which returned every held clip this time
        and so will again. A list cut short by an error says nothing about
        what it failed to return, so it leaves the cursor at *since*, as
        does a held clip whose created_at cannot be read.
        """
        if not complete:
            return since
        cursor = listed_at - _LIST_CURSOR_MARGIN
        for clip in held:
            created = _parse_clip_time(clip.get("created_at"))
            if created is None:
                return since
            cursor = min(cursor, created - _LIST_CURSOR_MARGIN)
        return max(cursor, since)

    def download_retry_status(self) -> dict[str, int | None]:
        """Clips still being retried as of the latest poll, and clips given up on.

        Shown on the Status tab so a failing download is visible rather than
        only in the log.
        """
        return {
            # Local storage's share is from its latest pass.
            "retrying": self._retrying_count + self._local_retrying,
            "given_up": self._tracker.given_up_count,
            # None until Blink has listed no clip for 12 hours (BCD-61).
            "quiet_hours": self._quiet_hours,
        }

    # ------------------------------------------------------------------
    # Public: Sync Module local storage (USB drive)
    # ------------------------------------------------------------------

    async def download_local_storage_clips(self) -> list[dict[str, Any]]:
        """Download clips from every Blink Sync Module's USB local storage.

        Blink's API does not offer direct LAN access to the Sync Module's USB
        drive.  The workflow is:

        1. Refresh the manifest (list of clips on the USB drive).
        2. For each clip not yet in the tracker, call ``prepare_download()``
           which tells the Sync Module to upload the clip to Blink's cloud.
        3. Download the freshly-uploaded clip from the cloud URL.

        Returns a list of result dicts in the same format as
        :meth:`download_new_clips`, including ``"source": "local_storage"``
        so they appear correctly in the web UI and HA events.
        """
        if self._blink is None:
            return []

        results: list[dict[str, Any]] = []
        # max_clips_per_poll covers both sources, and the cloud went first.
        self._local_slots = max(
            0, self._config.max_clips_per_poll - self._cloud_batch_size
        )
        self._cloud_batch_size = 0
        self._local_left = 0
        self._local_retrying = 0

        for sync_name, sync in self._blink.sync.items():
            manifest = await self._refresh_local_storage_manifest(sync_name, sync)
            if not manifest:
                continue

            try:
                quota_hit = await self._download_local_storage_manifest(
                    manifest, results
                )
            except AUTH_FATAL_EXCEPTIONS:
                raise
            except Exception:
                # A full disk or a pulled USB drive here must not hold up
                # the clips this poll already has.
                _LOGGER.exception(
                    "Downloading local-storage clips from %r failed", sync_name
                )
                continue
            if quota_hit:
                return results

        if self._local_left:
            _LOGGER.info(
                "Backlog remains after this poll (max_clips_per_poll=%d); "
                "%d local-storage clip(s) left for the next poll",
                self._config.max_clips_per_poll,
                self._local_left,
            )
        self._tracker.save()
        return results

    def _usb_drive_full(self, sync: Any) -> bool:
        """Whether Blink's latest homescreen says *sync*'s USB drive is full.

        Read from the homescreen, not from ``sync.local_storage``, which is
        only "active or not" and is set when the module is.
        """
        return homescreen_drive_status(self._blink, sync) == USB_FULL_STATUS

    async def check_usb_drives(self) -> None:
        """Read how full each sync module's USB drive is, where Blink says."""
        if self._blink is not None:
            await self._usb.refresh(self._blink, self._sync_modules())

    def usb_drive_usage(self) -> dict[str, UsbUsage]:
        """The drives with a current reading, by sync module name."""
        readings = {
            name: self._usb.usage(sync) for name, sync in self._sync_modules().items()
        }
        return {name: usage for name, usage in readings.items() if usage is not None}

    def usb_drive_warnings(self) -> list[UsbWarning]:
        return self._usb.unannounced(self._sync_modules())

    def usb_drive_warning_sent(self, warning: UsbWarning) -> None:
        self._usb.announced(warning)

    def usb_drive_ended_warnings(self) -> set[Any]:
        return self._usb.ended()

    def usb_drive_warning_dismissed(self, sync_id: Any) -> None:
        self._usb.dismissed(sync_id)

    def _note_usb_drive(self, sync_name: str, sync: Any) -> bool:
        """Log once when a module's USB drive fills up, and when it stops."""
        full = self._usb_drive_full(sync)
        if full and sync_name not in self._full_usb_drives:
            self._full_usb_drives.add(sync_name)
            _LOGGER.warning(
                "The USB drive in sync module %r is full, so Blink may not save "
                "new clips to it. Clips already on it are still downloaded if "
                "Blink allows it. Free up space or format the drive in the Blink "
                "app",
                sync_name,
            )
        elif not full and sync_name in self._full_usb_drives:
            self._full_usb_drives.discard(sync_name)
            _LOGGER.info(
                "The USB drive in sync module %r is no longer reported full", sync_name
            )
        return full

    @staticmethod
    async def _request_manifest(sync: Any, full: bool) -> None:
        """Ask *sync* for its local-storage manifest, also when its drive is full.

        blinkpy asks nothing unless the drive is "active", so for a full one
        its flag is set for this request only and then put back. Its set of
        clips is also only ever added to, keeping removed clips and the manifest
        id each was first seen under, so it is replaced by what a fresh
        manifest lists.
        """
        storage: Any = getattr(sync, "_local_storage", {})
        known = storage.get("manifest")
        listing = None if known is None else _Listing(known)
        if listing is not None:
            storage["manifest"] = listing
        previous = storage.get("status")
        if full:
            storage["status"] = True
        fresh = False
        try:
            await sync.update_local_storage_manifest()
            # Only a manifest that was read through says what is gone.
            fresh = storage.get("manifest_stale") is False
        finally:
            if full:
                storage["status"] = previous
            if listing is not None:
                storage["manifest"] = listing.listed() if fresh else known

    async def _refresh_local_storage_manifest(
        self, sync_name: str, sync: Any
    ) -> set | None:
        """Refresh and return a sync module's local-storage manifest.

        Returns None if this sync module has no USB storage, the refresh
        failed, or the manifest came back empty — the caller should skip it.
        """
        # BlinkOwl / BlinkLotus (standalone mini cameras) don't have USB.
        full = self._note_usb_drive(sync_name, sync)
        if not full and not getattr(sync, "local_storage", False):
            _LOGGER.debug(
                "Sync module %r: local storage not active — skipping", sync_name
            )
            return None

        try:
            await self._request_manifest(sync, full)
        except Exception as exc:
            _LOGGER.warning(
                "Could not refresh local-storage manifest for %r: %s", sync_name, exc
            )
            if isinstance(exc, AUTH_FATAL_EXCEPTIONS):
                # See AUTH_FATAL_EXCEPTIONS: propagate so the poll loop can
                # reconnect instead of quietly skipping every sync module,
                # every cycle, until the add-on is restarted.
                raise
            return None

        if getattr(sync, "_local_storage", {}).get("manifest_stale") is True:
            # blinkpy has already said why (stale manifest); ask once more.
            await asyncio.sleep(_MANIFEST_RETRY_DELAY_SECONDS)
            try:
                await self._request_manifest(sync, full)
            except Exception as exc:
                if isinstance(exc, AUTH_FATAL_EXCEPTIONS):
                    raise
                _LOGGER.warning(
                    "Could not refresh local-storage manifest for %r: %s",
                    sync_name,
                    exc,
                )
                return None
            if sync._local_storage.get("manifest_stale") is True:
                _LOGGER.warning(
                    "Blink did not give a fresh local-storage manifest for %r "
                    "after asking twice; trying again next poll",
                    sync_name,
                )

        manifest = getattr(sync, "_local_storage", {}).get("manifest") or set()
        if not manifest:
            _LOGGER.debug("Sync module %r: local-storage manifest is empty", sync_name)
            return None

        _LOGGER.debug(
            "Sync module %r: %d clip(s) in local-storage manifest",
            sync_name,
            len(manifest),
        )
        return manifest

    async def _download_local_storage_manifest(
        self, manifest: set, results: list[dict[str, Any]]
    ) -> bool:
        """Download the wanted clips in *manifest*, appending to *results*.

        The same filters as the cloud clip list decide what is wanted, as far
        as a manifest can say, and no more than this poll has room for is
        tried. A clip that failed waits out its backoff and then goes after
        the ones never tried, newest first.

        Returns True if the storage quota was hit and downloading should stop.
        """
        wanted = self._wanted_local_items(manifest)
        try:
            return await self._try_local_items(wanted, results)
        finally:
            self._local_retrying += sum(
                1 for clip_id, _ in wanted if self._tracker.is_retrying(clip_id)
            )

    async def _try_local_items(
        self, wanted: list[tuple[str, Any]], results: list[dict[str, Any]]
    ) -> bool:
        """Try each due item in *wanted*; True if the quota stopped it."""
        for clip_id, item in wanted:
            if not self._is_owed(clip_id) or not self._tracker.retry_due(clip_id):
                continue

            if self._local_slots <= 0:
                self._local_left += 1
                continue

            if await self.storage_full():
                _LOGGER.warning(
                    "Storage quota reached — stopping local-storage download"
                )
                self._tracker.save()
                return True

            result = await self._try_local_item(clip_id, item)
            self._note_progress()
            if result is not None:
                results.append(result)

        return False

    async def _try_local_item(self, clip_id: str, item: Any) -> dict[str, Any] | None:
        """Download one item, counting a failure against its backoff."""
        try:
            return await self._download_local_storage_item(clip_id, item)
        except AUTH_FATAL_EXCEPTIONS:
            raise
        except Exception:
            _LOGGER.exception("Error saving local-storage clip %s", item.id)
            # Downloaded already: nothing to fetch again.
            if not self._tracker.is_downloaded(clip_id):
                self._note_local_failure(clip_id)
            # So that a fault every clip hits (a disk that cannot be
            # written) tries no more than a poll's worth of them.
            self._local_slots -= 1
            return None

    def _wanted_local_items(self, manifest: set) -> list[tuple[str, Any]]:
        """The manifest items the filters allow, in the order to try them."""
        # Prefix "local_" keeps these IDs disjoint from cloud IDs.
        items = {f"local_{item.id}": item for item in manifest}
        listed = []
        for clip_id, item in items.items():
            created = item.created_at
            if isinstance(created, datetime):
                created = created.isoformat()
            listed.append(
                {
                    "id": clip_id,
                    "device_name": item.name or "Unknown",
                    "created_at": created,
                }
            )
        wanted = [
            (c["id"], items[c["id"]])
            for c in self._apply_filters(listed, from_manifest=True)
        ]
        wanted.sort(key=lambda w: _local_item_time(w[1]).timestamp(), reverse=True)
        wanted.sort(key=lambda w: self._tracker.is_retrying(w[0]))
        return wanted

    def _note_local_failure(self, clip_id: str) -> None:
        """Count a failed local-storage download, which sets when it is retried."""
        record = self._tracker.record_failed_attempt(clip_id)
        if record.given_up:
            # The clip stays on the drive, so it is wanted again once the
            # tracker forgets the failures (FAILURE_RECORD_TTL).
            _LOGGER.warning(
                "Giving up on local-storage clip %s for now: it has kept "
                "failing to download for over %d hours. It is tried again %d "
                "days after its first failure",
                loggable(clip_id),
                int(GIVE_UP_AFTER.total_seconds() // 3600),
                FAILURE_RECORD_TTL.days,
            )
        else:
            _LOGGER.info(
                "Local-storage clip %s failed to download (attempt %d); "
                "trying again after %s",
                loggable(clip_id),
                record.attempts,
                record.next_try.isoformat(timespec="seconds"),
            )

    async def _download_local_storage_item(
        self, clip_id: str, item: Any
    ) -> dict[str, Any] | None:
        camera_name: str = item.name or "Unknown"
        ts = _local_item_time(item)

        destination = await self._destinations.claim(
            self._storage, self._db, Recording(clip_id, camera_name, ts)
        )
        dest = destination.path
        dest.parent.mkdir(parents=True, exist_ok=True)

        if destination.present:
            self._storage.note_changed(dest)
            size = dest.stat().st_size
            self._tracker.mark_downloaded(clip_id, size)
            return None

        try:
            return await self._fetch_local_item(clip_id, item, destination, ts)
        finally:
            self._storage.note_changed(dest, dest.with_suffix(dest.suffix + ".tmp"))

    async def _fetch_local_item(
        self, clip_id: str, item: Any, destination: Destination, ts: datetime
    ) -> dict[str, Any] | None:
        """Download one Sync Module clip to the path claimed for it."""
        camera_name: str = item.name or "Unknown"
        dest = destination.path
        # Download to a temp path and atomically rename over dest only after
        # a full, successful download — mirrors _stream_attempt()'s cloud-clip
        # download. blinkpy's download_video() opens the path we give it in
        # truncate mode and writes the whole response in one call; without
        # this, a process kill during that window leaves a truncated (or
        # zero-byte) file at dest, and the dest.exists() check above would
        # treat it as a completed download forever.
        tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
        # Only an actual download counts towards max_clips_per_poll, so this
        # comes after the already-on-disk case above.
        self._local_slots -= 1
        try:
            _LOGGER.info(
                "Preparing local-storage clip %s from %r (~%d KB)",
                item.id,
                camera_name,
                int(item.size or 0),  # blinkpy reports KiB
            )
            await item.prepare_download(self._blink)
            success = await item.download_video(
                self._blink,
                str(tmp_dest),
                max_retries=self._config.retry_attempts,
            )
        except Exception as exc:
            tmp_dest.unlink(missing_ok=True)
            self._destinations.release(destination)
            if isinstance(exc, AUTH_FATAL_EXCEPTIONS):
                raise
            _LOGGER.exception("Error downloading local-storage clip %s", item.id)
            self._note_local_failure(clip_id)
            return None

        if not success:
            _LOGGER.warning(
                "Local-storage clip %s download failed (retries exhausted)", item.id
            )
            tmp_dest.unlink(missing_ok=True)
            self._destinations.release(destination)
            self._note_local_failure(clip_id)
            return None

        if not tmp_dest.exists():
            _LOGGER.warning(
                "Local-storage clip %s download reported success but no file "
                "was written",
                item.id,
            )
            self._destinations.release(destination)
            self._note_local_failure(clip_id)
            return None

        # A manifest has no durations, so the minimum is applied to the file.
        seconds = None
        if self._config.min_clip_duration > 0:
            seconds = await _probe_seconds(tmp_dest)
            # Rounded as the cloud list's durations are (see clip_list).
            if not self._long_enough(round(seconds)):
                tmp_dest.unlink(missing_ok=True)
                self._destinations.release(destination)
                self._tracker.never_fetch(clip_id)
                _LOGGER.info(
                    "Local-storage clip %s from %r is %.1f s, shorter than "
                    "min_clip_duration=%ds; not keeping it",
                    item.id,
                    camera_name,
                    seconds,
                    self._config.min_clip_duration,
                )
                return None
        os.replace(tmp_dest, dest)

        size = dest.stat().st_size
        self._tracker.mark_downloaded(clip_id, size)
        if await self._destinations.drop_if_copy(destination) != dest:
            return None
        _LOGGER.info(
            "Downloaded local-storage clip %s from %r → %s (%d KB)",
            item.id,
            camera_name,
            dest,
            size // 1024,
        )

        result: dict[str, Any] = {
            "id": clip_id,
            "camera": camera_name,
            "path": str(dest),
            "timestamp": ts.isoformat(),
            "size_bytes": size,
            "network_id": 0,
            "duration": 0,
            "source": "local_storage",
        }
        # As for cloud clips: held before anything that can be interrupted.
        self._tracker.hold_for_handover(result)
        # Local-storage items never carry a duration in their own API
        # metadata (unlike the cloud clip-list path above) — probe the
        # file we just downloaded instead, same fallback used there.
        result["duration"] = (
            await probe_clip_duration(dest) if seconds is None else int(seconds)
        )
        await self._record_download(result)
        return result

    async def _record_download(self, result: dict[str, Any]) -> None:
        """Hold a just-downloaded clip for hand-over and add its library row.

        The tracker already counts it as downloaded, so nothing would ask for
        it again. It is written to the tracker's hand-over list first, so
        that a failure here or later, or a restart, leaves it to be finished
        on a later poll (see app.py's _finish_held_clips).
        """
        self._tracker.hold_for_handover(result)
        try:
            self._tracker.save()
        except OSError as exc:
            _LOGGER.warning("Could not save the download tracker: %s", exc)
        if self._db:
            try:
                await self._db.add_clip(result)
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "Could not add clip %s to the library yet: %s",
                    loggable(result["id"]),
                    exc,
                )

    # ------------------------------------------------------------------
    # Internal: clip list
    # ------------------------------------------------------------------

    async def _fetch_clip_list(
        self, since: datetime
    ) -> tuple[list[dict[str, Any]], bool]:
        """Retrieve the clip list from Blink, filtered.

        Returns the filtered clips and whether the list is complete: False
        when a page request failed or came back malformed, so the clips it
        would have held are unknown and the caller must not move its cursor
        past them. The list is blinkpy's own (``request_clips``, see
        clip_list); an expired sign-in is raised, not swallowed, so app.py's
        poll loop can reconnect instead of retrying the same broken token
        forever.
        """
        clips, complete = await clip_list.fetch_clips(
            self._blink, since, fatal=AUTH_FATAL_EXCEPTIONS
        )
        listed = self._unique_by_id(clips)
        kept = self._apply_filters(listed)
        _LOGGER.debug(
            "Blink listed %d clip(s); %d left after filters", len(listed), len(kept)
        )
        self._note_clip_list(len(listed), len(kept), complete)
        self.clip_list_ok = complete
        return kept, complete

    @staticmethod
    def _unique_by_id(clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """*clips* with a repeated id dropped, keeping the first and the order."""
        seen: set[str] = set()
        unique: list[dict[str, Any]] = []
        for clip in clips:
            clip_id = str(clip.get("id", ""))
            if clip_id in seen:
                continue
            seen.add(clip_id)
            unique.append(clip)
        return unique

    def _apply_filters(
        self, clips: list[dict], *, from_manifest: bool = False
    ) -> list[dict]:
        """Apply camera whitelist, motion-only, time-window, and deleted filters.

        A Sync Module manifest (*from_manifest*) says neither what triggered a
        clip nor how long it is, so motion_only cannot apply to it and the
        minimum duration is checked on the downloaded file instead.
        """
        # Always skip clips marked as deleted by Blink.
        clips = [c for c in clips if not c.get("deleted", False)]

        if self._config.camera_filter:
            allowed = {c.lower() for c in self._config.camera_filter}
            clips = [c for c in clips if c.get("device_name", "").lower() in allowed]

        if self._config.motion_only and not from_manifest:
            clips = [c for c in clips if c.get("source", "") == "pir"]

        if self._config.time_window_start or self._config.time_window_end:
            clips = [c for c in clips if self._in_time_window(c)]

        if self._config.min_clip_duration > 0 and not from_manifest:
            clips = [c for c in clips if self._meets_min_duration(c)]

        return clips

    def _meets_min_duration(self, clip: dict) -> bool:
        """Whether *clip* clears ``min_clip_duration``, keeping unknowns.

        A duration of 0 from the clip list means "not reported", not "zero
        seconds long": some accounts and clip types never populate the field
        at all, which ``_download_clip`` already knows — it probes the
        downloaded file with ffprobe whenever the API says 0. Filtering on
        the same unreliable field *before* downloading cannot tell the two
        apart, and dropping on it meant an account that reports 0 for
        everything downloaded nothing at all the moment this option was set
        above zero, with no error and no clip ever reaching the library. A
        clip is deleted from Blink's cloud on its own schedule, so keeping
        one whose length we cannot establish is the recoverable direction to
        be wrong in; the user can still delete it afterwards.
        """
        duration = int(clip.get("duration", 0) or 0)
        if duration <= 0:
            if not self._unknown_duration_warned:
                self._unknown_duration_warned = True
                _LOGGER.warning(
                    "min_clip_duration=%ds is set, but Blink reported no "
                    "duration for clip %s — keeping it rather than dropping "
                    "footage on a field this account may never populate. "
                    "Real durations are probed from the file after download "
                    "and shown in the library.",
                    self._config.min_clip_duration,
                    clip.get("id"),
                )
            return True
        return self._long_enough(duration)

    def _long_enough(self, duration: int) -> bool:
        """Whether *duration* clears the minimum; 0 means unknown, so it does."""
        return duration <= 0 or duration >= self._config.min_clip_duration

    def _in_time_window(self, clip: dict) -> bool:
        """Return True if the clip's creation time falls in the configured window.

        ``time_window_start > time_window_end`` denotes an overnight window
        that wraps past midnight (e.g. "22:00"-"06:00" for nighttime-only
        downloads).
        """
        raw = clip.get("created_at", "")
        try:
            ts = datetime.fromisoformat(raw)
            # time_window_start/end are documented as local HH:MM; the Blink
            # API returns created_at in UTC, so convert before comparing or
            # the window silently anchors to UTC instead of local wall-clock.
            clip_time = ts.astimezone().time().replace(second=0, microsecond=0)
        except (ValueError, AttributeError, TypeError):
            return True  # Keep clip if we can't parse the time.

        # Compared as times, never as text: "7:00" sorts after "22:00".
        start = parse_hhmm(self._config.time_window_start)
        end = parse_hhmm(self._config.time_window_end)

        if start and end:
            if start <= end:
                return start <= clip_time <= end
            return clip_time >= start or clip_time <= end
        if start:
            return clip_time >= start
        if end:
            return clip_time <= end
        return True

    # ------------------------------------------------------------------
    # Internal: single clip download
    # ------------------------------------------------------------------

    async def _download_clip(
        self, clip: dict, semaphore: asyncio.Semaphore
    ) -> dict[str, Any] | None:
        async with semaphore:
            clip_id = str(clip.get("id", ""))
            camera_name = clip.get("device_name", "unknown")
            # Blink API returns the video URL in the "media" field.
            url = clip.get("media", "")
            created_str = clip.get("created_at", "")

            try:
                timestamp = datetime.fromisoformat(created_str)
            except (ValueError, AttributeError):
                timestamp = datetime.now(UTC)

            if not url:
                _LOGGER.warning("Clip %s has no media URL, skipping", clip_id)
                return None

            if await self.storage_full():
                _LOGGER.warning("Storage quota reached, skipping clip %s", clip_id)
                raise _QuotaReachedError(clip_id)

            # The path is filed under the *local* day and time (see
            # ClipDestinations.claim), but the DB/result "timestamp" below
            # stays the original UTC instant, unconverted.
            destination = await self._destinations.claim(
                self._storage,
                self._db,
                Recording(
                    clip_id,
                    camera_name,
                    timestamp,
                    int(clip.get("network_id") or 0),
                ),
            )
            dest = destination.path
            dest.parent.mkdir(parents=True, exist_ok=True)

            # Already on disk but not in tracker (e.g. tracker was reset).
            if destination.present:
                return self._already_on_disk(clip_id, camera_name, dest, timestamp)

            full_url = self._resolve_url(url)
            size = await self._stream_to_file(full_url, dest)
            if size is None:
                self._destinations.release(destination)
                return None
            kept = await self._destinations.drop_if_copy(destination)
            if kept != dest:
                self._storage.note_changed(dest)
                return self._already_on_disk(clip_id, camera_name, kept, timestamp)

            self._tracker.mark_downloaded(clip_id, size)
            _LOGGER.info(
                "Downloaded %s from %r → %s (%d KB)",
                clip_id,
                camera_name,
                dest,
                size // 1024,
            )

            # Normalise nullable Blink API fields before storing — the API
            # returns null (→ Python None) for duration/network_id on some
            # clip types (live-view, certain cameras).  Coerce to safe types
            # so downstream consumers (database, notifier, sensor) never see
            # NoneType where they expect int/str.
            result = {
                "id": clip_id,
                "camera": camera_name,
                "path": str(dest),
                "timestamp": timestamp.isoformat(),
                "size_bytes": size,
                "network_id": int(clip.get("network_id") or 0),
                "duration": int(clip.get("duration") or 0),
                "source": str(clip.get("source") or ""),
            }
            # Held with no await since mark_downloaded, so that a restart or
            # a failure in the steps below still leaves it to be finished.
            self._tracker.hold_for_handover(result)

            if self._config.download_thumbnails:
                await self._generate_thumbnail(dest, dest.with_suffix(".jpg"))

            if result["duration"] <= 0:
                # Some accounts/clip types never populate the API's own
                # duration field at all (confirmed against a real account:
                # every clip came back 0 despite downloading and playing
                # fine) — fall back to probing the file we just downloaded,
                # same technique library_scanner.py already relies on for
                # reconciled clips that have no API response to draw from.
                result["duration"] = await probe_clip_duration(dest)
            await self._record_download(result)
            return result

    async def _over_quota(self) -> bool:
        return await asyncio.to_thread(self._storage.is_over_quota)

    def _already_on_disk(
        self, clip_id: str, camera_name: str, path: Path, timestamp: datetime
    ) -> dict[str, Any]:
        """Record a clip whose video is on disk already, and say it was skipped."""
        self._storage.note_changed(path)
        size = path.stat().st_size
        self._tracker.mark_downloaded(clip_id, size)
        return {
            "id": clip_id,
            "camera": camera_name,
            "path": str(path),
            "timestamp": timestamp.isoformat(),
            "size_bytes": size,
            "skipped": True,
        }

    def _resolve_url(self, url: str) -> str:
        """Prepend the Blink base URL to relative paths."""
        if url.startswith("http"):
            return url
        if self._blink is not None:
            try:
                blink_urls = getattr(self._blink, "urls", None)
                if blink_urls:
                    base = getattr(blink_urls, "base_url", None)
                    if base:
                        return f"{base}{url}"
            except (AttributeError, TypeError):
                # A client without the expected URL attributes, or one whose
                # value cannot even be tested: use the default host.
                pass
        return f"https://rest-prod.immedia-semi.com{url}"

    async def _stream_to_file(self, url: str, dest: Path) -> int | None:
        """Stream *url* to *dest*, retrying up to *retry_attempts* times.

        Returns the number of bytes written, or None on failure.
        """
        tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
        try:
            return await self._stream_with_retries(url, dest, tmp_dest)
        finally:
            self._storage.note_changed(dest, tmp_dest)

    async def _stream_with_retries(
        self, url: str, dest: Path, tmp_dest: Path
    ) -> int | None:
        headers = getattr(getattr(self._blink, "auth", None), "header", {}) or {}
        session = self._get_session()

        for attempt in range(1, self._config.retry_attempts + 1):
            try:
                size = await self._stream_attempt(
                    session, url, dest, tmp_dest, headers, attempt
                )
                if size is not None:
                    return size

            except (aiohttp.ClientError, OSError) as exc:
                # aiohttp raises asyncio.TimeoutError (not a ClientError
                # subclass) when the ClientTimeout(total=...) above expires,
                # so it must be caught alongside ClientError or a slow/hung
                # server would skip retries entirely and leave a partial file
                # behind (only the loop-exit cleanup below removes it).
                # OSError (e.g. disk full, permission error) from the aiofiles
                # write must be caught the same way — otherwise a partial file
                # is left on disk and a later poll's `dest.exists()` pre-check
                # in _download_clip treats that truncated file as a completed
                # download, permanently.
                _LOGGER.warning(
                    "Download attempt %d/%d failed for %s: %s",
                    attempt,
                    self._config.retry_attempts,
                    url,
                    exc,
                )
                if tmp_dest.exists():
                    tmp_dest.unlink()

            if attempt < self._config.retry_attempts:
                await asyncio.sleep(self._config.retry_delay * attempt)

        # All attempts exhausted — clean up partial file.
        if tmp_dest.exists():
            tmp_dest.unlink()
        return None

    async def _stream_attempt(
        self,
        session: aiohttp.ClientSession,
        url: str,
        dest: Path,
        tmp_dest: Path,
        headers: dict[str, str],
        attempt: int,
    ) -> int | None:
        """Try a single download attempt; returns bytes written, or None on non-200."""
        async with session.get(
            url,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=120),
        ) as resp:
            if resp.status != 200:
                _LOGGER.warning(
                    "HTTP %d for %s (attempt %d/%d)",
                    resp.status,
                    url,
                    attempt,
                    self._config.retry_attempts,
                )
                # Non-200 gets the same retry treatment as a ClientError
                # instead of giving up immediately - a transient 5xx/429 from
                # Blink's API is exactly the kind of failure retry_attempts
                # exists to ride out.
                return None

            size = 0
            # Stream to a temp file and atomically rename over dest only
            # after a full, successful download — mirrors _persist_auth().
            # Without this, a process kill mid-download (container restart,
            # OOM-kill) leaves a truncated file directly at dest, and since
            # dest.exists() is what _download_clip uses to decide "already
            # downloaded, skip", that truncated file would be treated as a
            # complete download forever.
            async with aiofiles.open(tmp_dest, "wb") as fh:
                async for chunk in resp.content.iter_chunked(_CHUNK_SIZE):
                    await fh.write(chunk)
                    size += len(chunk)
            os.replace(tmp_dest, dest)
            return size

    async def _generate_thumbnail(self, video_path: Path, thumb_path: Path) -> bool:
        """Extract the first frame of *video_path* as a JPEG thumbnail.

        Blink's media API doesn't reliably provide a per-clip thumbnail URL,
        so thumbnails are generated locally with ffmpeg instead. Returns True
        if *thumb_path* was created.
        """
        if thumb_path.exists() or not video_path.exists():
            return False

        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-q:v",
                "5",
                str(thumb_path),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError as exc:
            _LOGGER.warning("Could not run ffmpeg to generate thumbnail: %s", exc)
            return False

        try:
            await asyncio.wait_for(proc.wait(), timeout=30)
        except TimeoutError:
            _LOGGER.warning("ffmpeg timed out generating thumbnail for %s", video_path)
            # Timing out leaves the child process running; kill it and reap
            # it so it doesn't linger as a zombie/orphan.
            proc.kill()
            await proc.wait()
            self._discard_thumbnail(thumb_path)
            return False

        # A write that failed part way, on a full disk for one, leaves a file
        # that would otherwise be taken for the thumbnail from then on.
        if proc.returncode != 0 or not _file_version(str(thumb_path))[1]:
            _LOGGER.warning("ffmpeg did not produce a thumbnail for %s", video_path)
            self._discard_thumbnail(thumb_path)
            return False
        self._storage.note_changed(thumb_path)
        return True

    def _discard_thumbnail(self, thumb_path: Path) -> None:
        """Remove what a failed run left at *thumb_path*."""
        with contextlib.suppress(OSError):
            thumb_path.unlink(missing_ok=True)
        self._storage.note_changed(thumb_path)

    #: Gives the paths of library clips whose files are not the add-on's (app.py).
    leave_alone: Callable[[], Awaitable[set[str]]] | None = None

    async def backfill_thumbnails(self, limit: int) -> int:
        """Generate missing ``.jpg`` thumbnails for already-downloaded clips.

        Used to fill in thumbnails for clips downloaded before
        ``download_thumbnails`` was enabled, and for clips re-imported by
        :func:`library_scanner.import_existing_clips` after a reinstall.
        Processes at most *limit* clips per call so a large backlog is
        filled in gradually across poll cycles rather than all at once.
        Nothing is written beside the paths :attr:`leave_alone` gives.

        Returns the number of thumbnails generated.
        """
        if not self._config.download_thumbnails or self._db is None:
            return 0

        # Every clip in the library is checked each poll cycle, and on a fully
        # thumbnailed library (the steady state) none of them reaches an
        # await, so the check runs off the loop, not just the ffmpeg runs.
        paths = await self._db.get_all_file_paths()
        if self.leave_alone is not None:
            paths -= await self.leave_alone()
        # A video ffmpeg cannot read would otherwise be tried on every poll,
        # and enough of them would fill the batch for good.
        now = time.monotonic()
        paths -= {
            path
            for path, (version, failures, at) in self._thumbnail_failures.items()
            if failures >= _THUMBNAIL_ATTEMPTS
            and now - at < _THUMBNAIL_RETRY_SECONDS
            and version == _file_version(path)
        }
        pending = await asyncio.to_thread(
            self._storage.missing_thumbnails, sorted(paths), limit
        )

        generated = 0
        for video_path in pending:
            if await self._generate_thumbnail(
                video_path, video_path.with_suffix(".jpg")
            ):
                generated += 1
                self._thumbnail_failures.pop(str(video_path), None)
            else:
                self._note_thumbnail_failure(str(video_path))
        return generated

    def _note_thumbnail_failure(self, path: str) -> None:
        """Count a failed thumbnail against the file as it is now, so one that
        is downloaded again gets fresh attempts."""
        version = _file_version(path)
        previous, failures, _ = self._thumbnail_failures.get(path, (version, 0, 0.0))
        failures = failures + 1 if previous == version else 1
        self._thumbnail_failures[path] = (version, failures, time.monotonic())
        if failures == _THUMBNAIL_ATTEMPTS:
            _LOGGER.warning(
                "No thumbnail could be made for %s in %d tries; trying again "
                "once an hour",
                loggable(path),
                failures,
            )

    # ------------------------------------------------------------------
    # Internal: auth helpers
    # ------------------------------------------------------------------

    def _two_fa_prompt_seconds(self) -> float | None:
        """How long to keep this prompt open before sending another code.

        None means until it is answered: two codes have gone unanswered, and
        more would only flood the owner and risk Blink locking the account.
        """
        waits = (
            self._config.two_fa_timeout,
            max(self._config.two_fa_timeout, _SECOND_TWO_FA_PROMPT_SECONDS),
        )
        unanswered = self._two_fa_unanswered
        return waits[unanswered] if unanswered < len(waits) else None

    async def _handle_2fa(self) -> None:
        """Wait for a 2FA code from the web UI or the fallback file.

        Raises TwoFARequired when it is time to sign in again for another
        code: one was asked for, or the prompt went unanswered long enough.
        """
        self.auth_state = "needs_2fa"
        self.auth_message = (
            "Enter the 6-digit verification code sent to your registered device."
        )
        _LOGGER.warning(
            "Blink requires 2FA. Enter the code in the web UI or write it to: %s",
            TWO_FA_FILE,
        )
        wait_seconds = self._two_fa_prompt_seconds()
        if wait_seconds is None:
            _LOGGER.warning(
                "No more 2FA codes will be sent until you ask for one in the web UI "
                "or restart the add-on."
            )

        # Fresh event for this authentication attempt.
        self._two_fa_event = asyncio.Event()
        self._two_fa_code = None
        self._new_code_wanted = False
        self.two_fa_result_seq = self.two_fa_seq
        self.two_fa_result_ok = None
        self.two_fa_prompt += 1
        self._two_fa_waiting = True
        try:
            if self._on_two_fa_required is not None:
                await self._on_two_fa_required()
            await self._wait_for_two_fa_code(self._two_fa_event, wait_seconds)
        finally:
            self._two_fa_waiting = False

    async def _wait_for_two_fa_code(
        self, event: asyncio.Event, wait_seconds: float | None
    ) -> None:
        """Try each code entered at this prompt until Blink accepts one."""
        loop = asyncio.get_running_loop()
        deadline = math.inf if wait_seconds is None else loop.time() + wait_seconds
        while loop.time() < deadline and not self._two_fa_wait_cancelled:
            if self._new_code_wanted:
                self._two_fa_unanswered = 0
                raise TwoFARequired("A new 2FA code was asked for.")

            seq = self.two_fa_seq
            code = self._take_two_fa_code(event)
            if code and self._blink:
                # Somebody is there, so the waits start over.
                self._two_fa_unanswered = 0
                if await self._try_2fa_code(code, seq):
                    self._new_code_wanted = False
                    return
                continue

            # --- Wait for the event or poll timeout ---
            remaining = deadline - loop.time()
            try:
                await asyncio.wait_for(
                    event.wait(), timeout=min(2.0, max(0.01, remaining))
                )
            except TimeoutError:
                # No answer in this slice; the loop checks the deadline and waits again.
                pass

        if self._two_fa_wait_cancelled:
            raise TwoFARequired("Stopped waiting for a 2FA code.")
        self._two_fa_unanswered += 1
        self._new_code_wanted = True
        raise TwoFARequired("No 2FA code was entered.")

    def _take_two_fa_code(self, event: asyncio.Event) -> str | None:
        """The code entered since the last look, if any."""
        # The web UI's first: it is stored before the event is set.
        if event.is_set():
            code = self._two_fa_code or ""
            event.clear()
            self._two_fa_code = None
            return code
        # File fallback (CLI / backwards compat).
        if TWO_FA_FILE.exists():
            code = TWO_FA_FILE.read_text(encoding="utf-8").strip()
            TWO_FA_FILE.unlink(missing_ok=True)
            return code
        return None

    async def _try_2fa_code(self, code: str, seq: int) -> bool:
        """Submit one code and record for the web UI what came of it.

        True means signed in. False means keep waiting, so the user can enter
        a code again. Raises BlinkUnavailableAfterCode when Blink accepted the
        code but the rest of the sign-in then failed: the code is used up, and
        the saved token is what the next attempt needs.
        """
        previous_token = self._refresh_token()
        with sign_in.watch() as attempt:
            signed_in = await self._submit_2fa_code(code)

        self.two_fa_result_seq = seq
        if signed_in:
            self.two_fa_result_ok = True
            self.auth_message = ""
            return True

        # blinkpy answers False for a wrong code and for a setup that failed
        # after a right one. Only the second leaves a new token behind.
        if self._keep_renewed_token(previous_token):
            self.two_fa_result_ok = True
            self.auth_state = "error"
            self.auth_message = (
                "Your code was accepted, but Blink can't be reached right now. "
                "The add-on keeps trying by itself; no restart is needed."
            )
            raise BlinkUnavailableAfterCode(attempt.describe())

        self.two_fa_result_ok = False
        if attempt.problem:
            self.auth_message = (
                "Blink could not be reached, so sign-in was not completed. "
                "Please enter the code again."
            )
            _LOGGER.warning(
                "Could not complete 2FA (%s); awaiting retry.", attempt.problem
            )
        else:
            self.auth_message = "Incorrect verification code. Please try again."
            _LOGGER.warning("Blink rejected the submitted 2FA code; awaiting retry.")
        return False

    async def _submit_2fa_code(self, code: str) -> bool:
        """Submit *code* to blinkpy.

        blinkpy >= 0.25 completes the OAuth v2 2FA flow (and full account
        setup) inside ``send_2fa_code()`` and returns ``True``/``False`` --
        a wrong or expired code returns ``False`` without raising, and so does
        a setup that fails after a right one (see ``_try_2fa_code``). Calling
        ``start()`` again afterwards is unnecessary and would re-run the whole
        login flow, so we rely on this return value directly.
        """
        assert self._blink is not None
        try:
            return bool(await self._blink.send_2fa_code(code))
        except BlinkTwoFARequiredError:
            return False
        except Exception as exc:  # noqa: BLE001 pylint: disable=broad-exception-caught
            _LOGGER.warning("2FA sign-in failed: %s", exc)
            return False

    def _persist_auth(self) -> None:
        """Save the current auth token to disk for next startup."""
        if self._blink and self._blink.auth:
            try:
                attrs = self._blink.auth.login_attributes
                # It holds the password and tokens: readable by the add-on only.
                write_atomic(AUTH_FILE, json.dumps(attrs, indent=2), mode=0o600)
            except Exception as exc:  # noqa: BLE001 pylint: disable=broad-exception-caught
                _LOGGER.warning("Could not persist auth credentials: %s", exc)

    @staticmethod
    def _get_or_create_hardware_id(cached_hardware_id: str | None) -> str:
        """Return a stable per-installation hardware ID for blinkpy's OAuth flow.

        Falls back to *cached_hardware_id* (from a previously persisted
        ``AUTH_FILE``) when ``HARDWARE_ID_FILE`` doesn't exist yet, and
        otherwise generates a fresh UUID. The chosen value is (re)written to
        ``HARDWARE_ID_FILE`` so it survives ``AUTH_FILE`` being deleted on a
        failed/expired login.
        """
        try:
            existing = HARDWARE_ID_FILE.read_text(encoding="utf-8").strip()
        except OSError:
            existing = ""

        hardware_id = existing or cached_hardware_id or str(uuid.uuid4()).upper()

        if hardware_id != existing:
            try:
                write_atomic(HARDWARE_ID_FILE, hardware_id)
            except OSError as exc:
                _LOGGER.warning("Could not persist Blink hardware ID: %s", exc)

        return hardware_id

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            # blinkpy's OAuth v2 / PKCE login flow makes several chained
            # requests to api.oauth.blink.com (authorize -> signin page ->
            # signin -> authorization code) and relies on cookies set by the
            # earlier steps being sent back on the later ones. aiohttp's
            # default CookieJar runs in "safe" mode and can silently refuse
            # to store/return some of those cookies, which makes the signin
            # POST fail validation -- blinkpy then logs "Login failed" with
            # no further detail, even with correct credentials (see
            # fronzbot/blinkpy#1229). An "unsafe" cookie jar matches a real
            # browser/app client and lets the whole OAuth flow share cookies
            # as intended.
            self._session = aiohttp.ClientSession(
                cookie_jar=aiohttp.CookieJar(unsafe=True),
                trace_configs=[sign_in.trace_config()],
            )
        return self._session


def _parse_clip_time(raw: Any) -> datetime | None:
    """Parse a clip-list ``created_at`` as UTC, or None when it cannot be read."""
    try:
        return as_utc(datetime.fromisoformat(str(raw)))
    except ValueError:
        return None
