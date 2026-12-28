"""Everything a suspicious-activity alert carries beyond its text.

The key frame, where to open the clip, the "Not a threat" and mute buttons,
and the local time the clip was recorded — gathered once per alert here and handed
to each channel in ``notification_channels.py``, which uses what it can:
Discord and email embed the picture and link to the clip, the companion app
shows the picture, opens the clip on tap and offers the buttons, and Home
Assistant's persistent notification stays text.

Every part is optional and fails on its own. An alert is the one message
that must go out, so a picture that cannot be extracted, a link that cannot
be resolved or a key that cannot be read each just leave that part out —
nothing here raises into the dispatcher.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from . import alert_media

if TYPE_CHECKING:
    from .alert_actions import AlertActionSigner
    from .alert_media import AlertImageStore
    from .analyzer import AnalysisResult
    from .ha_links import HALinkResolver

_LOGGER = logging.getLogger(__name__)

# 24-hour and with the zone, so it cannot be misread whoever gets it.
_LOCAL_TIME_FORMAT = "%a %d %b %Y, %H:%M:%S %Z"


def parse_instant(value: str) -> datetime | None:
    """An ISO timestamp as an aware datetime (naive = UTC); None if unparseable."""
    try:
        instant = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=UTC)
    return instant


def format_local_time(instant: datetime) -> str:
    """*instant* in the add-on's time zone — Home Assistant's, via ``TZ``."""
    return instant.astimezone().strftime(_LOCAL_TIME_FORMAT).strip()


def _recorded_times(clip: dict[str, Any]) -> dict[str, str]:
    """When *clip* was recorded, local and ISO; empty when it doesn't say."""
    recorded = parse_instant(str(clip.get("timestamp") or ""))
    if recorded is None:
        return {}
    return {
        "recorded_local": format_local_time(recorded),
        "recorded_iso": recorded.isoformat(),
    }


@dataclass(frozen=True)
class AlertExtras:
    """What an alert carries besides its text; every field may be empty."""

    clip_id: str = ""
    # When the clip was recorded, for the alert's text and Discord's timestamp.
    recorded_local: str = ""
    recorded_iso: str = ""
    # The key frame as JPEG bytes (Discord and email attach it)...
    image: bytes | None = None
    # ...and as a Home-Assistant-relative URL the companion app fetches.
    image_url: str | None = None
    # Where the clip opens: relative for the companion app, absolute for
    # channels outside Home Assistant.
    open_path: str | None = None
    open_url: str | None = None
    # The action string behind the phone alert's "Not a threat" button.
    not_a_threat_action: str | None = None
    # ...and behind its "Mute 1 hour" button.
    mute_action: str | None = None
    # The incident this alert belongs to (incidents.py): its notification is
    # replaced by later ones of the same incident.
    incident_id: str = ""
    # Replace that notification without a sound.
    quiet: bool = False


class RichAlertBuilder:
    """Gathers an alert's extras from the clip, its verdict and Home Assistant."""

    def __init__(
        self,
        *,
        links: HALinkResolver | None = None,
        image_store: AlertImageStore | None = None,
        signer: AlertActionSigner | None = None,
        include_image: bool = True,
        key_frame: Callable[[str, AnalysisResult], Awaitable[bytes | None]]
        | None = None,
    ) -> None:
        self._links = links
        self._image_store = image_store
        self._signer = signer
        self._include_image = include_image
        self._key_frame = key_frame or alert_media.key_frame

    async def close(self) -> None:
        if self._links is not None:
            await self._links.close()

    async def build(
        self,
        result: AnalysisResult,
        clip: dict[str, Any],
        *,
        attach_image: bool,
        phone: bool,
        external_link: bool,
    ) -> AlertExtras:
        """Extras for one alert about *clip*.

        *attach_image*: a channel will carry the picture itself (Discord,
        email). *phone*: the companion app will get the picture URL, the tap
        target and the button. *external_link*: a channel outside Home
        Assistant wants an absolute link. Nothing is fetched for a part no
        enabled channel will use.
        """
        clip_id = str(clip.get("id") or result.clip_id or "")
        extras: dict[str, Any] = {"clip_id": clip_id, **_recorded_times(clip)}
        extras.update(
            await self._picture_extras(
                result, clip, clip_id, attach_image=attach_image, phone=phone
            )
        )
        extras.update(
            await self._link_extras(clip_id, phone=phone, external_link=external_link)
        )
        if phone and self._signer is not None:
            camera = str(result.camera or clip.get("camera") or "")
            extras["mute_action"] = self._signer.mute_action_for(camera)
        return AlertExtras(**extras)

    async def _picture_extras(
        self,
        result: AnalysisResult,
        clip: dict[str, Any],
        clip_id: str,
        *,
        attach_image: bool,
        phone: bool,
    ) -> dict[str, Any]:
        """The key frame, as bytes to attach and/or a stored copy's URL."""
        store = self._image_store if phone else None
        clip_path = str(clip.get("path") or "")
        wanted = attach_image or store is not None
        if not self._include_image or not wanted or not clip_path:
            return {}
        image = await self._guard("the key frame", self._key_frame(clip_path, result))
        if image is None:
            return {}
        extras: dict[str, Any] = {}
        if attach_image:
            extras["image"] = image
        if store is not None:
            extras["image_url"] = await self._guard(
                "the phone picture", asyncio.to_thread(store.save, clip_id, image)
            )
        return extras

    async def _link_extras(
        self, clip_id: str, *, phone: bool, external_link: bool
    ) -> dict[str, Any]:
        """Where the clip opens, and the phone's "Not a threat" button."""
        if not clip_id:
            return {}
        extras: dict[str, Any] = {}
        if self._links is not None:
            if phone:
                extras["open_path"] = await self._guard(
                    "the clip link", self._links.clip_path(clip_id)
                )
            if external_link:
                extras["open_url"] = await self._guard(
                    "the clip link", self._links.clip_url(clip_id)
                )
        if phone and self._signer is not None:
            extras["not_a_threat_action"] = self._signer.action_for(clip_id)
        return extras

    @staticmethod
    async def _guard[T](what: str, pending: Awaitable[T | None]) -> T | None:
        """Await *pending*; log and return None instead of raising."""
        try:
            return await pending
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Alert sent without %s: %s", what, exc)
            return None
