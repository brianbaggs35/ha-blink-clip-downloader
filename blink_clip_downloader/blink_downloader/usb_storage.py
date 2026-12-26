"""How full each Sync Module's USB drive is (BCD-215). Read only.

Blink has no documented endpoint for this; ``.../local_storage/status`` was
found by watching the Blink app, and has only been seen to answer on a Sync
Module 2 (fronzbot/blinkpy#1351). So the rule here is that a module which
does not answer with a usable figure simply has no reading: nothing is shown
or published for it, and nothing is logged above DEBUG.

That is why the request is made on blinkpy's own HTTP session rather than
through ``blinkpy.api.request_local_storage_status``: blinkpy logs an ERROR
for a 404 and can start a token refresh, and neither may happen because a
module lacks an optional figure.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import aiohttp
from blinkpy.sync_module import BlinkLotus, BlinkOwl

_LOGGER = logging.getLogger(__name__)

#: The homescreen ``local_storage_status`` a Sync Module 2 with a full USB
#: drive has been reported to give (BCD-209). blinkpy counts only "active".
USB_FULL_STATUS = "memory_full"
#: The statuses that mean a drive is there to be asked about.
_DRIVE_STATUSES = ("active", USB_FULL_STATUS)

#: A drive this full, in percent, is nearly full; it stays so until it falls
#: below the second figure, so a reading that hovers is reported once.
NEARLY_FULL_PERCENT = 90
_ROOM_AGAIN_PERCENT = 85

_READ_INTERVAL_SECONDS = 15 * 60
# How long to leave a module alone after it shows it cannot report usage.
_UNSUPPORTED_INTERVAL_SECONDS = 24 * 3600
# How long the last figure is still shown while newer requests fail.
_STALE_AFTER_SECONDS = 3600
_REQUEST_TIMEOUT_SECONDS = 10
# 4xx answers that say "not now" rather than "not here".
_PASSING_CLIENT_ERRORS = (401, 408, 425, 429)


@dataclass(frozen=True)
class UsbUsage:
    """One drive's reading."""

    percent: int
    full: bool

    @property
    def nearly_full(self) -> bool:
        return self.full or self.percent >= NEARLY_FULL_PERCENT


@dataclass(frozen=True)
class UsbWarning:
    """A drive that has become nearly full or full and is not yet announced."""

    sync_name: str
    sync_id: Any
    usage: UsbUsage


class _Unsupported(Exception):
    """This module, its firmware or Blink's region does not report usage."""


def homescreen_drive_status(blink: Any, sync: Any) -> str | None:
    """What Blink's latest homescreen says about *sync*'s USB drive.

    The homescreen is fetched again on every refresh, unlike blinkpy's own
    ``local_storage`` flag, which is set once. Sync-less devices have no
    drive, and their ids are not sync module ids.
    """
    if isinstance(sync, (BlinkOwl, BlinkLotus)):
        return None
    homescreen = getattr(blink, "homescreen", None)
    if not isinstance(homescreen, Mapping):
        return None
    for module in homescreen.get("sync_modules") or []:
        if isinstance(module, Mapping) and module.get("id") == sync.sync_id:
            status = module.get("local_storage_status")
            return status if isinstance(status, str) else None
    return None


def _parse(body: Any) -> UsbUsage:
    if not isinstance(body, Mapping):
        raise _Unsupported("the reply is not an object")
    percent = body.get("usb_storage_used")
    if isinstance(percent, bool) or not isinstance(percent, (int, float)):
        raise _Unsupported("the reply has no usb_storage_used figure")
    if not 0 <= percent <= 100:
        raise _Unsupported("usb_storage_used is not a percentage")
    return UsbUsage(int(percent), body.get("usb_storage_full") is True)


class UsbStorageReader:
    """Reads and remembers each sync module's USB drive usage."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        # All three keyed by sync module id, which survives a rename.
        self._readings: dict[Any, tuple[UsbUsage, float]] = {}
        self._next_read: dict[Any, float] = {}
        # Announced drives (the value says "as full"), and those among them
        # that have room again but whose notice is still up.
        self._warned: dict[Any, bool] = {}
        self._ended: set[Any] = set()

    def usage(self, sync: Any) -> UsbUsage | None:
        """The current reading for *sync*, or None when there is none."""
        held = self._readings.get(getattr(sync, "sync_id", None))
        if held is None or self._clock() - held[1] > _STALE_AFTER_SECONDS:
            return None
        return held[0]

    async def refresh(self, blink: Any, modules: Mapping[str, Any]) -> None:
        """Read every drive that is due.

        Never raises: nothing else the add-on does may depend on this figure.
        """
        # A copy: the module list can change while a drive is being read.
        for name, sync in dict(modules).items():
            try:
                await self._refresh_one(blink, name, sync)
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug(
                    "Could not read USB drive usage for %r: %s",
                    name,
                    type(exc).__name__,
                )

    def unannounced(self, modules: Mapping[str, Any]) -> list[UsbWarning]:
        """The drives that need a notice: newly nearly full, or newly full."""
        warnings: list[UsbWarning] = []
        for name, sync in modules.items():
            usage = self.usage(sync)
            if usage is None or not usage.nearly_full:
                continue
            announced_full = self._warned.get(sync.sync_id)
            if announced_full is None or (usage.full and not announced_full):
                warnings.append(UsbWarning(name, sync.sync_id, usage))
        return warnings

    def announced(self, warning: UsbWarning) -> None:
        """Remember that *warning* reached the user, so it is not repeated."""
        self._warned[warning.sync_id] = warning.usage.full

    def ended(self) -> set[Any]:
        """The sync ids whose notice can be taken down."""
        return set(self._ended)

    def dismissed(self, sync_id: Any) -> None:
        self._ended.discard(sync_id)
        self._warned.pop(sync_id, None)

    async def _refresh_one(self, blink: Any, name: str, sync: Any) -> None:
        sync_id = getattr(sync, "sync_id", None)
        if homescreen_drive_status(blink, sync) not in _DRIVE_STATUSES:
            # No drive (any more): forget the figure, and ask at once when
            # one appears.
            self._readings.pop(sync_id, None)
            self._next_read.pop(sync_id, None)
            return
        now = self._clock()
        if now < self._next_read.get(sync_id, now):
            return
        self._next_read[sync_id] = now + _READ_INTERVAL_SECONDS
        try:
            usage = await self._request(blink, sync)
        except _Unsupported as exc:
            _LOGGER.debug("Sync module %r reports no USB drive usage: %s", name, exc)
            self._readings.pop(sync_id, None)
            self._next_read[sync_id] = now + _UNSUPPORTED_INTERVAL_SECONDS
            return
        self._readings[sync_id] = (usage, now)
        if usage.nearly_full:
            self._ended.discard(sync_id)
        elif usage.percent < _ROOM_AGAIN_PERCENT and sync_id in self._warned:
            self._ended.add(sync_id)

    async def _request(self, blink: Any, sync: Any) -> UsbUsage:
        headers = blink.auth.header
        if headers is None:
            raise ConnectionError("not signed in")
        url = (
            f"{blink.urls.base_url}/api/v1/accounts/{blink.account_id}"
            f"/networks/{sync.network_id}/sync_modules/{sync.sync_id}"
            "/local_storage/status"
        )
        async with blink.auth.session.get(
            url,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=_REQUEST_TIMEOUT_SECONDS),
            # The request carries the Blink token; it goes nowhere else.
            allow_redirects=False,
        ) as response:
            status = response.status
            if status != 200:
                if 400 <= status < 500 and status not in _PASSING_CLIENT_ERRORS:
                    raise _Unsupported(f"HTTP {status}")
                raise ConnectionError(f"HTTP {status}")
            return _parse(await response.json(content_type=None))
