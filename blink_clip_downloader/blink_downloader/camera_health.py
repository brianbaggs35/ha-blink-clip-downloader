"""Saying when a camera or Sync Module goes offline or has weak Wi-Fi.

A camera that stops recording is otherwise noticed too late: the Sync Module
tab says Offline, but only to whoever opens it. Each poll cycle this looks at
what Blink last reported, and once a problem has lasted the configured wait it
raises one notice for that device, and takes it down again once the device has
been well for as long.

Blink does not report everything for every model. A reading that is not there
is "not reported", never a problem: nothing is raised and nothing is cleared.

The confirmed problems are kept in ``/data``, so a restart does not announce a
camera a second time.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .log_text import loggable

_LOGGER = logging.getLogger(__name__)

STATE_FILE = Path("/data/camera_health.json")
NOTIFICATION_PREFIX = "blink_camera_health_"

CAMERA = "camera"
SYNC_MODULE = "sync_module"

HEALTHY = "healthy"
OFFLINE = "offline"
WEAK_WIFI = "weak_wifi"
#: A camera that connects through a Sync Module which is itself offline, so
#: what Blink last said about the camera is stale.
MODULE_OFFLINE = "module_offline"
UNKNOWN = "unknown"

# Blink reports Wi-Fi as dBm (negative) or as 0 to 5 bars, depending on the
# endpoint and model. Both pairs are judgement calls, not measurements, and the
# gap between weak and good keeps a signal on the line from flapping.
_WEAK_DBM = -75.0
_GOOD_DBM = -70.0
_WEAK_BARS = 1.0
_GOOD_BARS = 2.0
_MAX_BARS = 5.0

#: A device missing from the account this long has been removed, not merely
#: unlisted while Blink's device list is being rebuilt.
_GONE_AFTER = timedelta(hours=1)


@dataclass(frozen=True)
class DeviceReading:
    """What Blink last reported about one camera or Sync Module."""

    kind: str
    device_id: str
    name: str
    network_id: str
    #: None when Blink does not say.
    online: bool | None
    #: None when Blink does not say, or for a Sync Module.
    wifi: float | None = None
    #: A camera that only reaches Blink through its network's Sync Module.
    via_module: bool = False

    @property
    def key(self) -> str:
        """Stable across a rename, unlike the name."""
        return f"{self.kind}:{self.device_id}"


@dataclass
class _Problem:
    """A problem that has lasted the wait, and what has been said about it."""

    kind: str
    name: str
    problem: str
    since: str
    #: The Home Assistant notice is up.
    notified: bool = False
    #: The phone, email and Discord channels have had it.
    sent: bool = False


def wifi_is_weak(value: float | None, was_weak: bool) -> bool | None:
    """Whether *value* is a weak signal; None when it cannot be told.

    Between the weak and the good mark the answer stays what it was. Zero is
    taken as a placeholder: a camera with no signal at all shows as offline.
    """
    if value is None or value == 0 or value > _MAX_BARS:
        return None
    weak_at, good_at = (_WEAK_DBM, _GOOD_DBM) if value < 0 else (_WEAK_BARS, _GOOD_BARS)
    if value <= weak_at:
        return True
    if value >= good_at:
        return False
    return was_weak


def describe_wifi(value: float) -> str:
    """*value* in the unit it was reported in."""
    return f"{value:g} dBm" if value < 0 else f"{value:g} of 5 bars"


def device_status(
    reading: DeviceReading, offline_networks: set[str], problem: str | None
) -> str:
    """How *reading* looks now; *problem* is the one already confirmed."""
    if reading.via_module and reading.network_id in offline_networks:
        return MODULE_OFFLINE
    if reading.online is False:
        return OFFLINE
    # Only an explicit "online" ends an offline spell.
    if reading.online is None and problem == OFFLINE:
        return UNKNOWN
    weak = wifi_is_weak(reading.wifi, problem == WEAK_WIFI)
    # A signal that stops being reported does not clear a weak one.
    if weak is None and problem == WEAK_WIFI:
        return UNKNOWN
    if weak:
        return WEAK_WIFI
    if reading.online or weak is False:
        return HEALTHY
    return UNKNOWN


def _offline_networks(readings: list[DeviceReading]) -> set[str]:
    return {
        r.network_id for r in readings if r.kind == SYNC_MODULE and r.online is False
    }


def sensor_state(problems: list[_Problem]) -> tuple[str, dict[str, Any]]:
    """State and attributes of ``sensor.blink_camera_health``."""

    def names(kind: str, problem: str) -> list[str]:
        return sorted(
            p.name for p in problems if p.kind == kind and p.problem == problem
        )

    return str(len(problems)), {
        "friendly_name": "Blink Camera Health",
        "icon": "mdi:cctv-off" if problems else "mdi:cctv",
        "state_class": "measurement",
        "offline": names(CAMERA, OFFLINE),
        "weak_wifi": names(CAMERA, WEAK_WIFI),
        "sync_modules_offline": names(SYNC_MODULE, OFFLINE),
    }


class CameraHealthMonitor:
    """Watches every camera and Sync Module once per poll cycle.

    Nothing here raises: telling someone about a camera must never stop the
    poll loop that downloads its clips.
    """

    def __init__(
        self,
        snapshot: Callable[[], list[DeviceReading]],
        announce: Callable[[str, str, str], Awaitable[bool]],
        dismiss: Callable[[str], Awaitable[bool]],
        send_to_channels: Callable[[str, str], Awaitable[None]],
        publish: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None,
        camera_filter: Callable[[], list[str]] | None = None,
        alerts_enabled: bool = False,
        wait_minutes: int = 15,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._snapshot = snapshot
        self._announce = announce
        self._dismiss = dismiss
        self._send_to_channels = send_to_channels
        self._publish = publish
        self._camera_filter = camera_filter
        self._alerts_enabled = alerts_enabled
        self._wait = timedelta(minutes=wait_minutes)
        self._wait_minutes = wait_minutes
        self._clock = clock
        self._problems: dict[str, _Problem] = {}
        # Not yet confirmed, when it was first seen, and since when a confirmed
        # one has looked well. Kept in memory: a restart starts the wait again.
        self._pending: dict[str, tuple[str, datetime]] = {}
        self._clearing: dict[str, datetime] = {}
        self._missing: dict[str, datetime] = {}
        self._saved = ""
        self._load()

    # ------------------------------------------------------------------
    # Persisted state
    # ------------------------------------------------------------------

    def _load(self) -> None:
        try:
            data = json.loads(STATE_FILE.read_text())
            self._problems = {
                str(key): _Problem(**record) for key, record in data["problems"].items()
            }
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            _LOGGER.warning("Could not load the camera health state: %s", exc)

    def _save(self) -> None:
        text = json.dumps(
            {"problems": {k: asdict(p) for k, p in self._problems.items()}},
            sort_keys=True,
        )
        if text == self._saved:
            return
        try:
            tmp = STATE_FILE.with_suffix(".tmp")
            tmp.write_text(text)
            os.replace(tmp, STATE_FILE)
        except OSError as exc:
            _LOGGER.warning("Could not save the camera health state: %s", exc)
            return
        self._saved = text

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    def _readings(self) -> list[DeviceReading]:
        """The snapshot, without cameras the add-on has been told to ignore."""
        wanted = {
            name.lower()
            for name in (self._camera_filter() if self._camera_filter else [])
        }
        return [
            r
            for r in self._snapshot()
            if r.kind != CAMERA or not wanted or r.name.lower() in wanted
        ]

    def report(self) -> dict[str, Any]:
        """Every device as it looks now, for the Status tab."""
        readings = self._readings()
        offline = _offline_networks(readings)
        devices = []
        for reading in readings:
            confirmed = self._problems.get(reading.key)
            status = device_status(
                reading, offline, confirmed.problem if confirmed else None
            )
            devices.append(
                {
                    "kind": reading.kind,
                    "name": reading.name,
                    "status": status,
                    "since": self._since(reading.key, status),
                    "wifi": (
                        describe_wifi(reading.wifi)
                        if reading.wifi is not None
                        else None
                    ),
                }
            )
        return {
            "alerts_enabled": self._alerts_enabled,
            "wait_minutes": self._wait_minutes,
            "devices": devices,
        }

    def _since(self, key: str, status: str) -> str | None:
        """When *status* was first seen, for a problem still showing."""
        confirmed = self._problems.get(key)
        if confirmed and confirmed.problem == status:
            return confirmed.since
        pending = self._pending.get(key)
        if pending and pending[0] == status:
            return pending[1].isoformat()
        return None

    # ------------------------------------------------------------------
    # Checking
    # ------------------------------------------------------------------

    async def check(self) -> None:
        """Take in the latest readings. Call after a successful refresh."""
        try:
            readings = self._readings()
            # Nothing listed is a list being rebuilt, not an empty account.
            if not readings:
                return
            offline = _offline_networks(readings)
            now = self._clock()
            for reading in readings:
                await self._observe(reading, readings, offline, now)
            await self._forget_removed(readings, now)
            self._save()
            if self._publish is not None:
                await self._publish(*sensor_state(list(self._problems.values())))
        except Exception:
            _LOGGER.exception("Could not check camera health")

    async def _observe(
        self,
        reading: DeviceReading,
        readings: list[DeviceReading],
        offline: set[str],
        now: datetime,
    ) -> None:
        key = reading.key
        confirmed = self._problems.get(key)
        status = device_status(
            reading, offline, confirmed.problem if confirmed else None
        )
        self._missing.pop(key, None)
        if confirmed:
            confirmed.name = reading.name
        if status in (UNKNOWN, MODULE_OFFLINE):
            # Nothing was learned: hold what is known, restart the waits.
            self._pending.pop(key, None)
            self._clearing.pop(key, None)
            return
        if status == HEALTHY:
            self._pending.pop(key, None)
            if confirmed and now - self._clearing.setdefault(key, now) >= self._wait:
                await self._resolve(key, confirmed)
                return
        else:
            self._clearing.pop(key, None)
            confirmed = self._confirm(reading, status, now)
        if confirmed:
            await self._deliver(key, confirmed, reading, readings)

    def _confirm(
        self, reading: DeviceReading, status: str, now: datetime
    ) -> _Problem | None:
        """The confirmed problem, once *status* may have lasted long enough."""
        key = reading.key
        confirmed = self._problems.get(key)
        if confirmed and confirmed.problem == status:
            self._pending.pop(key, None)
            return confirmed
        pending = self._pending.get(key)
        if pending is None or pending[0] != status:
            self._pending[key] = pending = (status, now)
        if now - pending[1] < self._wait:
            return confirmed
        del self._pending[key]
        _LOGGER.warning("%s: %s", loggable(reading.name), status.replace("_", " "))
        self._problems[key] = _Problem(
            reading.kind, reading.name, status, pending[1].isoformat()
        )
        return self._problems[key]

    async def _forget_removed(
        self, readings: list[DeviceReading], now: datetime
    ) -> None:
        """Drop the problems of devices that have left the account."""
        # An offline Sync Module can leave its cameras out of the list.
        if any(r.kind == SYNC_MODULE and r.online is not True for r in readings):
            self._missing.clear()
            return
        present = {r.key for r in readings}
        for key, problem in list(self._problems.items()):
            if key in present:
                continue
            if now - self._missing.setdefault(key, now) < _GONE_AFTER:
                continue
            if problem.notified and not await self._dismiss(_notification_id(key)):
                continue
            del self._problems[key]
            del self._missing[key]

    # ------------------------------------------------------------------
    # Telling someone
    # ------------------------------------------------------------------

    async def _deliver(
        self,
        key: str,
        problem: _Problem,
        reading: DeviceReading,
        readings: list[DeviceReading],
    ) -> None:
        """Say that *problem* is happening, once; retried until HA takes it."""
        if not self._alerts_enabled or (problem.notified and problem.sent):
            return
        title, body = self._message(problem, reading, readings)
        if not problem.notified:
            problem.notified = await self._announce(body, title, _notification_id(key))
        if not problem.sent:
            problem.sent = True
            # Saved first: a restart part way through must not send it twice.
            self._save()
            await self._send(title, body)

    async def _resolve(self, key: str, problem: _Problem) -> None:
        if problem.notified:
            if not await self._dismiss(_notification_id(key)):
                return
            problem.notified = False
        del self._problems[key]
        del self._clearing[key]
        _LOGGER.info("%s has recovered", loggable(problem.name))
        if problem.sent and self._alerts_enabled:
            after = "is back online" if problem.problem == OFFLINE else "has good Wi-Fi"
            await self._send(
                f"Blink Downloader: {problem.name} {after}",
                f"{problem.name} {after} again.",
            )

    async def _send(self, title: str, body: str) -> None:
        try:
            await self._send_to_channels(title, body)
        except Exception:  # noqa: BLE001 pylint: disable=broad-exception-caught
            _LOGGER.warning("Could not send %s to the alert channels", loggable(title))

    def _message(
        self,
        problem: _Problem,
        reading: DeviceReading,
        readings: list[DeviceReading],
    ) -> tuple[str, str]:
        name = problem.name
        lasted = f"for {self._wait_minutes} minutes or more"
        if problem.kind == SYNC_MODULE:
            title = f"Blink Downloader: Sync Module {name} is offline"
            body = (
                f"Blink has reported the Sync Module {name} offline {lasted}. "
                "Check its power and internet connection."
            )
            behind = ", ".join(
                r.name
                for r in readings
                if r.via_module and r.network_id == reading.network_id
            )
            if behind:
                body += f" Cameras that connect through it: {behind}."
        elif problem.problem == OFFLINE:
            title = f"Blink Downloader: {name} is offline"
            body = (
                f"Blink has reported the camera {name} offline {lasted}, so do not "
                "expect clips from it. Check its batteries, power and Wi-Fi."
            )
        else:
            signal = (
                f" ({describe_wifi(reading.wifi)})" if reading.wifi is not None else ""
            )
            title = f"Blink Downloader: {name} has weak Wi-Fi"
            body = (
                f"The camera {name} has had a weak Wi-Fi signal{signal} {lasted}. "
                "Clips may be missed or fail to upload. Moving the router or the "
                "camera closer may help."
            )
        return title, body


def _notification_id(key: str) -> str:
    return NOTIFICATION_PREFIX + key.replace(":", "_")
