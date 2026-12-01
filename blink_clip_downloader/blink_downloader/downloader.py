"""Blink authentication and clip downloading via blinkpy."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, MutableMapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiofiles
import aiohttp
from blinkpy import api as blink_api
from blinkpy.auth import (
    Auth,
    BlinkTwoFARequiredError,
    LoginError,
    TokenRefreshFailed,
    UnauthorizedError,
)
from blinkpy.blinkpy import Blink
from blinkpy.camera import BlinkCamera
from blinkpy.sync_module import BlinkLotus, BlinkOwl

from . import (
    clip_list_v4,
)  # BLINKPY-1354: temporary, see clip_list_v4's removal checklist
from .config import AppConfig
from .database import ClipDatabase
from .log_text import loggable
from .snapshots import SnapshotKeeper
from .storage import StorageManager
from .tracker import GIVE_UP_AFTER, ClipTracker, as_utc

_LOGGER = logging.getLogger(__name__)

AUTH_FILE = Path("/data/auth_credentials.json")
TWO_FA_FILE = Path("/data/two_fa_code.txt")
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

# Blink returns up to 25 clips per page by default.
_PAGE_SIZE = 25
# Defensive cap on pagination (~10k clips) — guards against a pathological
# API response that never returns a partial/empty page, which would
# otherwise loop forever. Far beyond any realistic single-poll backlog
# (max_clips_per_poll itself caps at 500).
_MAX_PAGES = 400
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
# How long after Blink's v4 clip list proved unusable the old one is used
# without asking v4 again.
_V4_RETRY_AFTER = timedelta(hours=1)
# The furthest back the first v4 poll goes to fetch clips the old list stopped
# returning (BCD-61).
_V4_BACKFILL_MAX_AGE = timedelta(days=30)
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
        return 0

    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=_PROBE_TIMEOUT)
    except TimeoutError:
        _LOGGER.warning("ffprobe timed out probing duration for %s", video_path)
        proc.kill()
        await proc.wait()
        return 0

    try:
        return max(0, int(float(stdout.decode().strip())))
    except ValueError:
        _LOGGER.warning("ffprobe gave no usable duration for %s", video_path)
        return 0


class TwoFARequired(Exception):
    """Raised when Blink requires 2FA and no code is available within the timeout."""


class AuthenticationError(Exception):
    """Raised on unrecoverable login failure."""


class _QuotaReachedError(Exception):
    """Raised by ``_download_clip`` when the storage quota stopped it.

    A clip that was never tried is not a failed download: it holds the
    clip-list cursor back without counting towards giving up on it.
    """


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
    ) -> None:
        self._config = config
        self._storage = storage
        self._tracker = tracker
        self._db = db
        self._on_camera_renamed = on_camera_renamed
        self._on_camera_replaced = on_camera_replaced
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
        # Set once min_clip_duration has been seen to drop a clip whose
        # duration the API never reported, so that warning is logged per
        # add-on run rather than per poll cycle.
        self._unknown_duration_warned = False
        # Clips the latest clip list still owed a download that have failed
        # before and are being retried, for the Status tab
        # (download_retry_status).
        self._retrying_count = 0
        # When Blink last listed a clip we would take (or, before one is
        # seen, when this run started), and when the quiet-list warning was
        # last logged. See _note_clip_list.
        self._listing_quiet_since: datetime | None = None
        self._quiet_warned_at: datetime | None = None
        self._filtered_warned_at: datetime | None = None
        # Whole hours Blink has listed nothing for, once that passes
        # _QUIET_WARNING_AFTER, else None (download_retry_status).
        self._quiet_hours: int | None = None
        # The clip list of Blink's current API (clip_list_v4): which request
        # works (None until one has), when to ask again after neither did, and
        # whether it has ever returned a clip -- until then an empty answer
        # does not rule out an account that only the old list serves.
        self._v4_method: str | None = None
        self._v4_retry_at: datetime | None = None
        self._v4_confirmed = False
        self._list_api_in_use = ""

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

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Authenticate with Blink, reusing cached tokens when possible."""
        self.auth_state = "authenticating"
        self.auth_message = "Connecting to Blink…"
        session = self._get_session()

        login_data: dict[str, Any] = {
            "username": self._config.username,
            "password": self._config.password,
        }
        # Try with cached auth first
        use_cached = False
        if AUTH_FILE.exists():
            try:
                cached = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
                login_data.update(cached)
                # blinkpy's persisted login_attributes include the
                # username/password that were active when the token was
                # cached. Always prefer the values currently configured for
                # the add-on so a credential change (e.g. after Blink forces
                # a password reset) takes effect immediately instead of being
                # silently overwritten by the stale cached values.
                login_data["username"] = self._config.username
                login_data["password"] = self._config.password
                use_cached = True
                _LOGGER.debug("Loaded cached Blink auth credentials")
            except (KeyError, TypeError, ValueError):
                # json.JSONDecodeError is a ValueError subclass, already covered.
                _LOGGER.warning("Cached auth file is corrupt; will re-authenticate")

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

        auth = Auth(login_data=login_data, no_prompt=True, session=session)
        self._blink = Blink(session=session)
        self._blink.auth = auth

        try:
            started = await self._blink.start()
        except BlinkTwoFARequiredError:
            await self._handle_2fa()
            started = True
        except UnauthorizedError:
            # blinkpy >= 0.25's OAuth v2 flow doesn't raise this for bad
            # credentials (start() returns False instead) but handle it the
            # same way in case an older/newer blinkpy raises it directly.
            started = False
        except Exception:
            self.auth_state = "error"
            self.auth_message = "Authentication failed. Check your Blink credentials."
            _LOGGER.exception("Authentication error")
            # Delete cached auth to force fresh login on next retry
            AUTH_FILE.unlink(missing_ok=True)
            raise

        # blinkpy >= 0.25's start() returns False (without raising) when the
        # OAuth login/refresh flow fails, leaving account_id unset. Treat
        # that the same as an invalid-credentials error: retry once with
        # fresh credentials if a cache was used, otherwise report a clear,
        # actionable authentication error.
        if not started or not self._blink.account_id:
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
        self._persist_auth()
        # The next poll performs the topology reconciliation immediately,
        # including persisted identity/rename checks, before battery monitoring.
        self._last_topology_refresh = 0.0
        _LOGGER.info("Connected to Blink (account_id=%s)", self._blink.account_id)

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
        included. Returns [] before the first successful connect().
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
            snapshot.append(
                {
                    "camera": name,
                    "battery_state": str(state).strip().lower(),
                    "battery_level": camera.battery_level,
                    "battery_voltage": camera.battery_voltage,
                }
            )
        return snapshot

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
        (``online``, ``arm``) already catches its own KeyError/TypeError and
        returns a safe False/None internally, so no extra try/except is
        needed at this layer. Returns [] before the first successful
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
                        "online": camera.online,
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
            snapshot.append(
                {
                    "name": name,
                    "network_id": sync.network_id,
                    "serial": sync.serial,
                    "version": sync.version,
                    "status": sync.status,
                    "online": sync.online,
                    "armed": self._armed_state(self._module_key(sync), sync.arm),
                    "region_id": sync.region_id,
                    "local_storage": sync.local_storage,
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
            CAMERA_IDENTITIES_FILE.write_text(json.dumps(identities, indent=2))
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
        since = await self._v4_backfill_since(since)

        # Taken before the request rather than after the downloads: a clip
        # Blink starts listing while this poll is still downloading must
        # fall inside the next poll's window, not behind it.
        listed_at = datetime.now(UTC)
        clips, complete = await self._fetch_clip_list(since)
        if complete and self._list_api_in_use == "v4":
            self._tracker.set_list_api("v4")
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
        tasks = [self._download_clip(clip, semaphore) for clip in batch]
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

    @staticmethod
    def _next_list_cursor(
        since: datetime,
        listed_at: datetime,
        complete: bool,
        held: list[dict[str, Any]],
    ) -> datetime:
        """Where the next clip list starts: its since= for request_videos.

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
            "retrying": self._retrying_count,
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

        for sync_name, sync in self._blink.sync.items():
            manifest = await self._refresh_local_storage_manifest(sync_name, sync)
            if not manifest:
                continue

            quota_hit = await self._download_local_storage_manifest(manifest, results)
            if quota_hit:
                return results

        self._tracker.save()
        return results

    async def _refresh_local_storage_manifest(
        self, sync_name: str, sync: Any
    ) -> set | None:
        """Refresh and return a sync module's local-storage manifest.

        Returns None if this sync module has no USB storage, the refresh
        failed, or the manifest came back empty — the caller should skip it.
        """
        # BlinkOwl / BlinkLotus (standalone mini cameras) don't have USB.
        if not getattr(sync, "local_storage", False):
            _LOGGER.debug(
                "Sync module %r: local storage not active — skipping", sync_name
            )
            return None

        try:
            await sync.update_local_storage_manifest()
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
                await sync.update_local_storage_manifest()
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
        """Download each not-yet-tracked clip in *manifest*, appending to *results*.

        Returns True if the storage quota was hit and downloading should stop.
        """
        for item in manifest:
            # Prefix "local_" keeps these IDs disjoint from cloud IDs.
            clip_id = f"local_{item.id}"

            if self._tracker.is_downloaded(clip_id):
                continue

            if await asyncio.to_thread(self._storage.is_over_quota):
                _LOGGER.warning(
                    "Storage quota reached — stopping local-storage download"
                )
                self._tracker.save()
                return True

            result = await self._download_local_storage_item(clip_id, item)
            if result is not None:
                results.append(result)

        return False

    async def _download_local_storage_item(
        self, clip_id: str, item: Any
    ) -> dict[str, Any] | None:
        camera_name: str = item.name or "Unknown"

        # blinkpy stores created_at as a datetime.datetime object.
        ts = item.created_at
        if isinstance(ts, str):
            try:
                ts = datetime.fromisoformat(ts)
            except (ValueError, AttributeError):
                ts = datetime.now(UTC)

        # See the identical .astimezone() call (and its comment) in
        # _download_clip above — local-storage clips need the same local-day
        # folder/filename treatment, not raw UTC.
        dest = self._storage.resolve_path(camera_name, ts.astimezone(), clip_id)
        dest.parent.mkdir(parents=True, exist_ok=True)

        if dest.exists():
            size = dest.stat().st_size
            self._tracker.mark_downloaded(clip_id, size)
            return None

        # Download to a temp path and atomically rename over dest only after
        # a full, successful download — mirrors _stream_attempt()'s cloud-clip
        # download. blinkpy's download_video() opens the path we give it in
        # truncate mode and writes the whole response in one call; without
        # this, a process kill during that window leaves a truncated (or
        # zero-byte) file at dest, and the dest.exists() check above would
        # treat it as a completed download forever.
        tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
        try:
            _LOGGER.info(
                "Preparing local-storage clip %s from %r (~%.1f KB)",
                item.id,
                camera_name,
                int(item.size or 0) / 1024,
            )
            await item.prepare_download(self._blink)
            success = await item.download_video(
                self._blink,
                str(tmp_dest),
                max_retries=self._config.retry_attempts,
            )
        except Exception:
            _LOGGER.exception("Error downloading local-storage clip %s", item.id)
            if tmp_dest.exists():
                tmp_dest.unlink(missing_ok=True)
            return None

        if not success:
            _LOGGER.warning(
                "Local-storage clip %s download failed (retries exhausted)", item.id
            )
            if tmp_dest.exists():
                tmp_dest.unlink(missing_ok=True)
            return None

        if not tmp_dest.exists():
            _LOGGER.warning(
                "Local-storage clip %s download reported success but no file "
                "was written",
                item.id,
            )
            return None
        os.replace(tmp_dest, dest)

        size = dest.stat().st_size
        self._tracker.mark_downloaded(clip_id, size)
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
            # Local-storage items never carry a duration in their own API
            # metadata (unlike the cloud clip-list path above) — probe the
            # file we just downloaded instead, same fallback used there.
            "duration": await probe_clip_duration(dest),
            "source": "local_storage",
        }
        if self._db:
            await self._db.add_clip(result)
        return result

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
        past them.

        Blink's current list (clip_list_v4) is asked first; the older
        ``media/changed`` list that blinkpy reads is used when that is not
        available, and also while v4 has never returned a clip, since an
        empty v4 list does not rule out an account that only the old one
        serves.
        """
        v4 = await self._fetch_v4_clips(since)
        page_sizes: list[int] = []
        if v4 is not None and (v4[0] or self._v4_confirmed or not v4[1]):
            clips, complete = v4
            self._list_api_in_use = "v4"
        else:
            clips, complete, page_sizes = await self._fetch_legacy_clips(since)
            self._list_api_in_use = "v1"

        listed = self._unique_by_id(clips)
        kept = self._apply_filters(listed)
        _LOGGER.debug(
            "Blink listed %d clip(s) (%s list, page sizes %s); %d left after filters",
            len(listed),
            self._list_api_in_use,
            page_sizes,
            len(kept),
        )
        self._note_clip_list(len(listed), len(kept), complete)
        return kept, complete

    async def _fetch_v4_clips(
        self, since: datetime
    ) -> tuple[list[dict[str, Any]], bool] | None:
        """Clips from Blink's current list, or None when it cannot be used.

        TEMPORARY (BCD-61, BLINKPY-1354), see clip_list_v4. The request the Blink app makes
        is a POST; a GET of the same path is reported to work too, so each is
        tried until one answers, and the one that did is kept.
        """
        now = datetime.now(UTC)
        if self._v4_retry_at is not None and now < self._v4_retry_at:
            return None
        methods = [self._v4_method] if self._v4_method else ["post", "get"]
        for method in methods:
            result = await clip_list_v4.fetch_clips(
                self._blink, since, method, fatal=AUTH_FATAL_EXCEPTIONS
            )
            if result is None:
                continue
            if self._v4_method != method or self._v4_retry_at is not None:
                _LOGGER.info("Reading Blink's current clip list (v4, %s)", method)
            self._v4_method = method
            self._v4_retry_at = None
            if result[0]:
                self._v4_confirmed = True
            return result
        self._v4_method = None
        self._v4_retry_at = now + _V4_RETRY_AFTER
        _LOGGER.info(
            "Blink's current clip list (v4) is not available for this account; "
            "using the older one and asking again in an hour"
        )
        return None

    async def _v4_backfill_since(self, since: datetime) -> datetime:
        """Take *since* back to the newest stored clip until v4 has been read.

        Blink's old list returned nothing new for days before the add-on began
        reading v4, and the cursor had moved on to the present each poll, so
        the clips of that gap would never be asked for. The first polls of v4
        start at the newest clip the library holds instead, at most
        ``_V4_BACKFILL_MAX_AGE`` back, once. A clip filed under both lists'
        different ids is stored once: a clip's file name carries its id, so
        starting one second after the newest stored clip avoids repeating it.
        """
        if self._tracker.list_api == "v4" or self._db is None:
            return since
        newest = _parse_clip_time(await self._db.get_newest_clip_timestamp())
        if newest is None:
            return since
        start = max(
            newest + timedelta(seconds=1), datetime.now(UTC) - _V4_BACKFILL_MAX_AGE
        )
        return min(since, start)

    async def _fetch_legacy_clips(
        self, since: datetime
    ) -> tuple[list[dict[str, Any]], bool, list[int]]:
        """The clips of blinkpy's ``media/changed`` list, unfiltered.

        Returns them with whether the list is complete and each page's size.
        blinkpy >= 0.22 returns the parsed JSON dict directly from
        request_videos() (via auth.query → validate_response with
        json_resp=True).  Non-200 responses raise exceptions rather than
        returning an error response object.
        """
        clips: list[dict[str, Any]] = []
        since_epoch = since.timestamp()
        page = 0
        complete = True
        page_sizes: list[int] = []

        while True:
            try:
                data = await blink_api.request_videos(
                    self._blink, time=since_epoch, page=page
                )
            except Exception as exc:
                _LOGGER.warning("request_videos failed (page %d): %s", page, exc)
                if isinstance(exc, AUTH_FATAL_EXCEPTIONS):
                    # Not a transient/page-specific problem -- every other
                    # Blink call this cycle (and every future cycle) will
                    # fail the same way until a fresh connect(). Propagate
                    # so app.py's poll loop can reconnect instead of
                    # silently retrying the same broken refresh forever.
                    raise
                complete = False
                break

            if not isinstance(data, dict):
                _LOGGER.warning(
                    "request_videos returned unexpected type %s; stopping pagination",
                    type(data).__name__,
                )
                complete = False
                break

            media: list[dict] = data.get("media") or []
            page_sizes.append(len(media))
            clips.extend(media)
            # Stop paginating when we get a partial page.
            if len(media) < _PAGE_SIZE:
                break
            page += 1
            if page >= _MAX_PAGES:
                # Still counted as complete. This cap exists for an API that
                # never ends a list, and holding the cursor would only ask
                # for the same capped list again on every poll, forever.
                _LOGGER.warning(
                    "request_videos pagination hit the %d-page safety cap; "
                    "stopping early with %d clip(s) collected so far",
                    _MAX_PAGES,
                    len(clips),
                )
                break

        return clips, complete, page_sizes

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

    def _apply_filters(self, clips: list[dict]) -> list[dict]:
        """Apply camera whitelist, motion-only, time-window, and deleted filters."""
        # Always skip clips marked as deleted by Blink.
        clips = [c for c in clips if not c.get("deleted", False)]

        if self._config.camera_filter:
            allowed = {c.lower() for c in self._config.camera_filter}
            clips = [c for c in clips if c.get("device_name", "").lower() in allowed]

        if self._config.motion_only:
            clips = [c for c in clips if c.get("source", "") == "pir"]

        if self._config.time_window_start or self._config.time_window_end:
            clips = [c for c in clips if self._in_time_window(c)]

        if self._config.min_clip_duration > 0:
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
        return duration >= self._config.min_clip_duration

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
            clip_time = ts.astimezone().strftime("%H:%M")
        except (ValueError, AttributeError):
            return True  # Keep clip if we can't parse the time.

        start = self._config.time_window_start
        end = self._config.time_window_end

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

            if await asyncio.to_thread(self._storage.is_over_quota):
                _LOGGER.warning("Storage quota reached, skipping clip %s", clip_id)
                raise _QuotaReachedError(clip_id)

            # The on-disk date folder/filename must reflect the *local*
            # calendar day, not raw UTC (Blink's created_at is always UTC,
            # confirmed by _in_time_window's identical conversion below) —
            # same reasoning as gdrive_queue.py's _local_date_str. Using the
            # UTC day here instead used to file a clip that happened at, say,
            # 9:30pm local under the *next* day's folder for any timezone
            # behind UTC — mismatching the Google Drive backup folder (which
            # already converts to local), so the same clip could show up in
            # two different "day" folders depending on which one you looked
            # at. Only the path changes; the DB/result "timestamp" below
            # stays the original UTC instant, unconverted.
            dest = self._storage.resolve_path(
                camera_name, timestamp.astimezone(), clip_id
            )
            dest.parent.mkdir(parents=True, exist_ok=True)

            # Already on disk but not in tracker (e.g. tracker was reset).
            if dest.exists():
                size = dest.stat().st_size
                self._tracker.mark_downloaded(clip_id, size)
                return {
                    "id": clip_id,
                    "camera": camera_name,
                    "path": str(dest),
                    "timestamp": timestamp.isoformat(),
                    "size_bytes": size,
                    "skipped": True,
                }

            full_url = self._resolve_url(url)
            size = await self._stream_to_file(full_url, dest)
            if size is None:
                return None

            self._tracker.mark_downloaded(clip_id, size)
            _LOGGER.info(
                "Downloaded %s from %r → %s (%d KB)",
                clip_id,
                camera_name,
                dest,
                size // 1024,
            )

            if self._config.download_thumbnails:
                await self._generate_thumbnail(dest, dest.with_suffix(".jpg"))

            # Normalise nullable Blink API fields before storing — the API
            # returns null (→ Python None) for duration/network_id on some
            # clip types (live-view, certain cameras).  Coerce to safe types
            # so downstream consumers (database, notifier, sensor) never see
            # NoneType where they expect int/str.
            duration = int(clip.get("duration") or 0)
            if duration <= 0:
                # Some accounts/clip types never populate the API's own
                # duration field at all (confirmed against a real account:
                # every clip came back 0 despite downloading and playing
                # fine) — fall back to probing the file we just downloaded,
                # same technique library_scanner.py already relies on for
                # reconciled clips that have no API response to draw from.
                duration = await probe_clip_duration(dest)
            result = {
                "id": clip_id,
                "camera": camera_name,
                "path": str(dest),
                "timestamp": timestamp.isoformat(),
                "size_bytes": size,
                "network_id": int(clip.get("network_id") or 0),
                "duration": duration,
                "source": str(clip.get("source") or ""),
            }
            if self._db:
                await self._db.add_clip(result)
            return result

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
        headers = getattr(getattr(self._blink, "auth", None), "header", {}) or {}
        session = self._get_session()
        tmp_dest = dest.with_suffix(dest.suffix + ".tmp")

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
            return False

        if not thumb_path.exists():
            _LOGGER.warning("ffmpeg did not produce a thumbnail for %s", video_path)
            return False
        return True

    async def backfill_thumbnails(self, limit: int) -> int:
        """Generate missing ``.jpg`` thumbnails for already-downloaded clips.

        Used to fill in thumbnails for clips downloaded before
        ``download_thumbnails`` was enabled, and for clips re-imported by
        :func:`library_scanner.import_existing_clips` after a reinstall.
        Processes at most *limit* clips per call so a large backlog is
        filled in gradually across poll cycles rather than all at once.

        Returns the number of thumbnails generated.
        """
        if not self._config.download_thumbnails or self._db is None:
            return 0

        # Two stat() calls per clip in the whole library, every poll cycle,
        # and on a library that is already fully thumbnailed (the steady
        # state) not one of them reaches an await — so the scan itself has
        # to happen off the loop, not just the ffmpeg runs it feeds.
        paths = sorted(await self._db.get_all_file_paths())
        pending = await asyncio.to_thread(self._thumbnails_missing, paths, limit)

        generated = 0
        for video_path in pending:
            if await self._generate_thumbnail(
                video_path, video_path.with_suffix(".jpg")
            ):
                generated += 1
        return generated

    @staticmethod
    def _thumbnails_missing(paths: list[str], limit: int) -> list[Path]:
        """Up to *limit* clip paths that exist but have no thumbnail yet.

        Pure filesystem probing, so it runs in a worker thread — see
        :meth:`backfill_thumbnails`.
        """
        missing: list[Path] = []
        for path_str in paths:
            if len(missing) >= limit:
                break
            video_path = Path(path_str)
            if video_path.with_suffix(".jpg").exists() or not video_path.exists():
                continue
            missing.append(video_path)
        return missing

    # ------------------------------------------------------------------
    # Internal: auth helpers
    # ------------------------------------------------------------------

    async def _handle_2fa(self) -> None:
        """Wait for a 2FA code from the web UI or the fallback file."""
        self.auth_state = "needs_2fa"
        self.auth_message = (
            "Enter the 6-digit verification code sent to your registered device."
        )
        _LOGGER.warning(
            "Blink requires 2FA. Enter the code in the web UI or write it to: %s",
            TWO_FA_FILE,
        )

        # Fresh event for this authentication attempt.
        self._two_fa_event = asyncio.Event()
        self._two_fa_code = None
        self.two_fa_result_seq = self.two_fa_seq
        self.two_fa_result_ok = None

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._config.two_fa_timeout
        while loop.time() < deadline:
            code: str | None = None
            seq = self.two_fa_seq

            # --- Check web-UI submission first (code already set before event) ---
            if self._two_fa_event.is_set():
                code = self._two_fa_code or ""
                self._two_fa_event.clear()
                self._two_fa_code = None

            # --- File fallback (CLI / backwards compat) ---
            elif TWO_FA_FILE.exists():
                code = TWO_FA_FILE.read_text(encoding="utf-8").strip()
                TWO_FA_FILE.unlink(missing_ok=True)

            if code and self._blink:
                if await self._submit_2fa_code(code):
                    self.two_fa_result_seq = seq
                    self.two_fa_result_ok = True
                    self.auth_message = ""
                    return

                # Wrong/expired code — record the failure for the web UI and
                # keep waiting so the user can retry before the timeout.
                self.two_fa_result_seq = seq
                self.two_fa_result_ok = False
                self.auth_message = "Incorrect verification code. Please try again."
                _LOGGER.warning(
                    "Blink rejected the submitted 2FA code; awaiting retry."
                )
                continue

            # --- Wait for the event or poll timeout ---
            remaining = deadline - loop.time()
            try:
                await asyncio.wait_for(
                    self._two_fa_event.wait(),
                    timeout=min(2.0, max(0.01, remaining)),
                )
            except TimeoutError:
                # No answer in this slice; the loop checks the deadline and waits again.
                pass

        self.auth_state = "error"
        self.auth_message = (
            f"Verification code not provided within {self._config.two_fa_timeout:.0f}s."
        )
        raise TwoFARequired(
            f"2FA code was not provided within {self._config.two_fa_timeout:.0f}s. "
            f"Write the code to {TWO_FA_FILE} and restart the add-on."
        )

    async def _submit_2fa_code(self, code: str) -> bool:
        """Submit *code* to blinkpy.

        blinkpy >= 0.25 completes the OAuth v2 2FA flow (and full account
        setup) inside ``send_2fa_code()`` and returns ``True``/``False`` to
        indicate whether the code was accepted — a wrong or expired code
        returns ``False`` without raising. Calling ``start()`` again
        afterwards is unnecessary and would re-run the whole login flow, so
        we rely on this return value directly.
        """
        assert self._blink is not None
        try:
            return bool(await self._blink.send_2fa_code(code))
        except BlinkTwoFARequiredError:
            return False
        except Exception as exc:  # noqa: BLE001 pylint: disable=broad-exception-caught
            _LOGGER.warning("2FA verification failed: %s", exc)
            return False

    def _persist_auth(self) -> None:
        """Save the current auth token to disk for next startup."""
        if self._blink and self._blink.auth:
            try:
                attrs = self._blink.auth.login_attributes
                # Write to a temp file and rename over the target so a crash
                # mid-write can't leave a truncated/corrupt AUTH_FILE behind —
                # os.replace() is atomic on the same filesystem.
                tmp_path = AUTH_FILE.with_suffix(AUTH_FILE.suffix + ".tmp")
                tmp_path.write_text(json.dumps(attrs, indent=2))
                os.replace(tmp_path, AUTH_FILE)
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
                HARDWARE_ID_FILE.write_text(hardware_id, encoding="utf-8")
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
                cookie_jar=aiohttp.CookieJar(unsafe=True)
            )
        return self._session


def _parse_clip_time(raw: Any) -> datetime | None:
    """Parse a clip-list ``created_at`` as UTC, or None when it cannot be read."""
    try:
        return as_utc(datetime.fromisoformat(str(raw)))
    except ValueError:
        return None
