"""Home Assistant entities per camera, and for the add-on itself.

Where :mod:`.ha_entities` publishes storage sensors and events, this gives
automations and dashboards something to hold on to for each camera:

* ``binary_sensor.blink_<camera>_suspicious`` -- on for
  ``ha_suspicious_minutes`` after a clip that would raise an alert;
* ``sensor.blink_<camera>_last_verdict`` -- when the camera's latest clip was
  judged, with the verdict as attributes;
* ``image.blink_<camera>_last_frame`` -- that clip's key frame (MQTT only);

and for the add-on as a whole, ``binary_sensor.blink_downloader_connected``
and the number of clips waiting for, and failed by, the analysis. The entity
ids are a contract with users' automations, like those in ``ha_entities.py``.

They are MQTT discovery entities when Home Assistant has the MQTT
integration, and REST states otherwise (:mod:`.entity_backends`). What they
should show is kept in ``/data``, so a sensor that is on stays on across a
restart and switches off on time, and an entity for a camera that was renamed
or removed can be found and taken away again.

A summary can carry the name of a recognized household member, and Home
Assistant's recorder keeps entity history, so enrolled names are replaced
unless ``ha_entity_names`` says otherwise.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import time
import unicodedata
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .alert_media import key_frame as alert_key_frame
from .assistant import redact_names
from .entity_backends import NODE, Device, Entity, MqttEntities, RestEntities
from .ha_core import HACoreClient

_LOGGER = logging.getLogger(__name__)

STATE_FILE = Path("/data/ha_camera_entities.json")

CONNECTED_ID = "blink_downloader_connected"
PENDING_ID = "blink_downloader_pending_analyses"
FAILED_ID = "blink_downloader_failed_analyses"

#: How often everything is checked and, over REST, written again.
_INTERVAL_SECONDS = 60.0
#: While a camera is flagged, so that "Not a threat" clears it promptly.
_FLAGGED_INTERVAL_SECONDS = 15.0
#: How often MQTT is told everything again, in case the broker lost it.
_REFRESH_SECONDS = 600.0
#: The add-on's connection sensor goes unavailable this long after the last
#: word from it.
_CONNECTED_EXPIRE_SECONDS = 180
#: A camera missing from the account this long has been removed, not merely
#: unlisted while Blink's device list is being rebuilt.
_CAMERA_GONE_SECONDS = 300.0
#: MQTT missing from a running Home Assistant this long was removed, not
#: still loading.
_MQTT_GONE_SECONDS = 600.0
_SUMMARY_CHARS = 1000


def _fnv1a(text: str) -> str:
    """A short stable hash, the same one the Automations tab computes."""
    value = 0x811C9DC5
    for byte in text.encode():
        value = ((value ^ byte) * 0x01000193) & 0xFFFFFFFF
    return f"{value:08x}"


def camera_slug(name: str) -> str:
    """The part of an entity id that stands for camera *name*.

    A name with no Latin letters or digits (a Cyrillic or Chinese one) would
    leave nothing, so it gets a short hash of itself instead.
    """
    decomposed = unicodedata.normalize("NFKD", name)
    plain = "".join(
        c for c in decomposed if not unicodedata.category(c).startswith("M")
    )
    slug = re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_")
    return slug or f"camera_{_fnv1a(name.lower())}"


@dataclass
class EntityOptions:
    """The settings that decide what is published."""

    per_camera: bool = True
    #: Whether clips are analyzed at all: without it there are no verdicts.
    ai_enabled: bool = False
    suspicious_minutes: int = 10
    include_names: bool = False
    min_confidence: float = 0.0


@dataclass
class EntitySources:
    """Where the entities' values come from, each as a narrow callable."""

    list_cameras: Callable[[], list[str]]
    #: The cameras the add-on is limited to; empty for all of them.
    camera_filter: Callable[[], list[str]]
    connected: Callable[[], bool]
    current_name: Callable[[str], str]
    queue_counts: Callable[[], Awaitable[dict[str, int]]]
    confidence_threshold: Callable[[str, float], Awaitable[float]]
    enrolled_names: Callable[[], Awaitable[list[str]]]
    feedback: Callable[[str], Awaitable[dict[str, Any] | None]]
    #: The same picture an alert about the clip would carry.
    key_frame: Callable[[str, Any], Awaitable[bytes | None]] = alert_key_frame


def _judged_harmless(feedback: dict[str, Any] | None) -> bool:
    """Whether a person has said the clip was not a threat after all."""
    if not feedback:
        return False
    if feedback.get("corrected_suspicious") is False:
        return True
    # "Correct" on an all-clear says the same.
    return bool(feedback.get("correct")) and not feedback.get("original_suspicious")


class CameraEntities:
    """Keeps the per-camera and add-on entities in Home Assistant current."""

    def __init__(
        self,
        core: HACoreClient,
        sources: EntitySources,
        options: EntityOptions,
        state_file: Path | None = None,
    ) -> None:
        self._core = core
        self._sources = sources
        self._options = options
        self._rest = RestEntities(core)
        self._mqtt = MqttEntities(core)
        # None looks the module default up at call time, so tests can redirect it.
        self._state_file = state_file
        self._mode = ""
        self._published: set[str] = set()
        self._cameras: dict[str, dict[str, Any]] = {}
        self._frames: dict[str, bytes] = {}
        self._queue: dict[str, int] | None = None
        self._missing_since: dict[str, float] = {}
        self._mqtt_missing_since: float | None = None
        self._refreshed_at: float | None = None
        self._saved = ""
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._load()

    # ------------------------------------------------------------------
    # Persisted state
    # ------------------------------------------------------------------

    def _path(self) -> Path:
        return self._state_file if self._state_file is not None else STATE_FILE

    def _load(self) -> None:
        try:
            data = json.loads(self._path().read_text())
            self._mode = str(data.get("mode", ""))
            self._published = {str(e) for e in data.get("published", [])}
            self._cameras = {
                str(key): dict(record)
                for key, record in dict(data.get("cameras", {})).items()
                if record.get("name") and record.get("slug")
            }
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            _LOGGER.warning("Could not load the camera entity state: %s", exc)

    def _save(self) -> None:
        text = json.dumps(
            {
                "mode": self._mode,
                "published": sorted(self._published),
                "cameras": self._cameras,
            },
            sort_keys=True,
        )
        if text == self._saved:
            return
        path = self._path()
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(text)
            os.replace(tmp, path)
        except OSError as exc:
            _LOGGER.warning("Could not save the camera entity state: %s", exc)
            return
        self._saved = text

    # ------------------------------------------------------------------
    # Cameras
    # ------------------------------------------------------------------

    def _record(self, name: str) -> dict[str, Any]:
        """The record for camera *name*, created with a free slug if new."""
        record = self._cameras.get(name.lower())
        if record is None:
            taken = {r["slug"] for r in self._cameras.values()}
            slug = base = camera_slug(name)
            number = 2
            while slug in taken:
                slug = f"{base}_{number}"
                number += 1
            record = {"name": name, "slug": slug}
            self._cameras[name.lower()] = record
        record["name"] = name
        return record

    def _allowed(self, names: Iterable[str]) -> list[str]:
        wanted = {c.lower() for c in self._sources.camera_filter()}
        return [n for n in names if not wanted or n.lower() in wanted]

    def _follow_account(self) -> None:
        """Add the account's new cameras and drop the ones long gone."""
        if not self._sources.connected():
            return
        live = self._allowed(self._sources.list_cameras())
        if not live:
            return
        for name in live:
            self._record(name)
        present = {name.lower() for name in live}
        now = time.monotonic()
        for key in present:
            self._missing_since.pop(key, None)
        gone = [
            key
            for key in self._cameras
            if key not in present
            and now - self._missing_since.setdefault(key, now) >= _CAMERA_GONE_SECONDS
        ]
        for key in gone:
            del self._cameras[key]
            self._frames.pop(key, None)
            del self._missing_since[key]

    async def rename_camera(self, old_name: str, new_name: str) -> None:
        """Carry a camera's verdicts to its new name; the old ids are removed
        by the next sync."""
        async with self._lock:
            record = self._cameras.pop(old_name.lower(), None)
            if record is None:
                return
            self._cameras.pop(new_name.lower(), None)
            renamed = self._record(new_name)
            for key in ("last", "suspicious"):
                if key in record:
                    renamed[key] = record[key]
            frame = self._frames.pop(old_name.lower(), None)
            if frame is not None:
                self._frames[new_name.lower()] = frame
            self._missing_since.pop(old_name.lower(), None)
            self._save()
        self._wake.set()

    # ------------------------------------------------------------------
    # Verdicts
    # ------------------------------------------------------------------

    async def _summary(self, text: str) -> str:
        """*text* as one bounded line, with enrolled names replaced.

        Empty when the names cannot be read, rather than risk publishing one.
        """
        line = " ".join(text.split())
        if not self._options.include_names:
            try:
                line = redact_names(line, await self._sources.enrolled_names())
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("Leaving the summary out of the entity: %s", exc)
                return ""
        return line[:_SUMMARY_CHARS]

    async def _flags(self, result: Any, camera: str) -> bool:
        """Whether this verdict is one an alert would be sent for."""
        if not result.is_suspicious:
            return False
        if getattr(result, "risk_override_applied", False):
            return True
        threshold = await self._sources.confidence_threshold(
            camera, self._options.min_confidence
        )
        return result.confidence >= threshold

    def set_min_confidence(self, value: float) -> None:
        """Use a new alert threshold for the suspicious sensors."""
        self._options.min_confidence = value

    async def record_analysis(
        self, result: Any, clip: dict[str, Any] | None = None
    ) -> None:
        """Take note of one finished analysis."""
        camera = self._camera_of(result)
        if camera is None:
            return
        clip = clip or {}
        now = datetime.now(UTC)
        verdict = await self._verdict(result, clip)
        flag = await self._flags(result, camera)
        frame = None
        clip_path = str(clip.get("file_path") or clip.get("path") or "")
        if clip_path and self._mode != "rest":
            frame = await self._sources.key_frame(clip_path, result)
        async with self._lock:
            record = self._record(camera)
            record["last"] = {"at": now.isoformat(), **verdict}
            if flag:
                until = now + timedelta(minutes=self._options.suspicious_minutes)
                record["suspicious"] = {"until": until.isoformat(), **verdict}
            if frame:
                self._frames[camera.lower()] = frame
            self._save()
        self._wake.set()

    def _camera_of(self, result: Any) -> str | None:
        """The camera an analysis belongs to, under the name it has today.

        None when there is nothing to record it on.
        """
        if not (self._options.per_camera and self._options.ai_enabled):
            return None
        camera = self._sources.current_name(str(result.camera))
        if not camera or not self._allowed([camera]):
            return None
        live = {n.lower() for n in self._sources.list_cameras()}
        # A clip of a camera no longer on the account brings no entity back.
        if live and camera.lower() not in live:
            return None
        return camera

    async def _verdict(self, result: Any, clip: dict[str, Any]) -> dict[str, Any]:
        """What an entity says about one analysis, as attributes."""
        return {
            "clip_id": str(result.clip_id),
            "suspicious": bool(result.is_suspicious),
            "severity": str(getattr(result, "severity", "") or ""),
            "risk_score": round(float(getattr(result, "risk_score", 0.0) or 0.0), 1),
            "confidence": round(float(result.confidence or 0.0), 3),
            "event_type": str(getattr(result, "event_type", "") or ""),
            "summary": await self._summary(str(result.summary or "")),
            "recorded_at": str(clip.get("timestamp", "") or ""),
        }

    async def _expire(self, now: datetime) -> None:
        """Switch off what has been on long enough, or was judged harmless."""
        for record in self._cameras.values():
            flagged = record.get("suspicious")
            if not flagged:
                continue
            if _parse(flagged.get("until")) <= now:
                del record["suspicious"]
                continue
            try:
                feedback = await self._sources.feedback(str(flagged.get("clip_id", "")))
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("Could not read feedback: %s", exc)
                continue
            if _judged_harmless(feedback):
                del record["suspicious"]

    # ------------------------------------------------------------------
    # What should exist
    # ------------------------------------------------------------------

    def _addon_entities(self) -> list[Entity]:
        device = Device(NODE, "Blink Downloader")
        entities = [
            Entity(
                "binary_sensor",
                CONNECTED_ID,
                "Connected",
                device,
                state="on" if self._sources.connected() else "off",
                device_class="connectivity",
                expire_after=_CONNECTED_EXPIRE_SECONDS,
            )
        ]
        if not self._options.ai_enabled:
            return entities
        for object_id, name, status, icon in (
            (PENDING_ID, "Pending analyses", "pending", "mdi:timer-sand"),
            (FAILED_ID, "Failed analyses", "failed", "mdi:alert-circle-outline"),
        ):
            count = None
            if self._queue is not None:
                count = self._queue.get(status, 0)
                if status == "pending":
                    count += self._queue.get("processing", 0)
            entities.append(
                Entity(
                    "sensor",
                    object_id,
                    name,
                    device,
                    state=None if count is None else str(count),
                    state_class="measurement",
                    icon=icon,
                )
            )
        return entities

    def _camera_entities(self, key: str, record: dict[str, Any]) -> list[Entity]:
        slug = record["slug"]
        device = Device(f"{NODE}_camera_{slug}", f"Blink {record['name']}", via=NODE)
        flagged = record.get("suspicious")
        last = dict(record.get("last") or {})
        judged_at = last.pop("at", None)
        entities = [
            Entity(
                "binary_sensor",
                f"blink_{slug}_suspicious",
                "Suspicious",
                device,
                state="on" if flagged else "off",
                attributes={"camera": record["name"], **(flagged or {})},
                device_class="safety",
            ),
            Entity(
                "sensor",
                f"blink_{slug}_last_verdict",
                "Last verdict",
                device,
                state=judged_at,
                attributes={"camera": record["name"], **last},
                device_class="timestamp",
            ),
        ]
        if self._mode == "mqtt" and (key in self._frames or record.get("frame")):
            entities.append(
                Entity("image", f"blink_{slug}_last_frame", "Last frame", device)
            )
        return entities

    def _wanted(self) -> list[tuple[str, Entity]]:
        """Every entity that should exist, with its camera's key ('' for the
        add-on's own, which come first as the cameras' devices sit under them)."""
        wanted = [("", entity) for entity in self._addon_entities()]
        if self._options.per_camera and self._options.ai_enabled:
            for key, record in sorted(self._cameras.items()):
                wanted += [(key, e) for e in self._camera_entities(key, record)]
        return wanted

    # ------------------------------------------------------------------
    # Publishing
    # ------------------------------------------------------------------

    async def _choose_mode(self) -> bool:
        """Settle on MQTT or REST. False when nothing may be published now."""
        components = await self._core.running_components()
        if components is None:
            return False
        mode = "mqtt" if "mqtt" in components else "rest"
        if mode == "mqtt":
            self._mqtt_missing_since = None
        if mode == self._mode:
            return True
        if not await self._leave_mode():
            return False
        self._start_mode(mode)
        return True

    async def _leave_mode(self) -> bool:
        """Clear the way for the other way of publishing. False to wait."""
        if self._mode == "mqtt":
            now = time.monotonic()
            if self._mqtt_missing_since is None:
                self._mqtt_missing_since = now
            if now - self._mqtt_missing_since < _MQTT_GONE_SECONDS:
                return False
            # Its entities went with the integration.
            self._published.clear()
        elif self._mode == "rest":
            # A plain state would keep the MQTT entity from getting its id.
            for entity_id in sorted(self._published):
                if not await self._rest.remove(entity_id):
                    return False
                self._published.discard(entity_id)
        return True

    def _start_mode(self, mode: str) -> None:
        """Publish everything again, the new way."""
        self._mode = mode
        self._mqtt.forget()
        self._refreshed_at = None
        for record in self._cameras.values():
            record.pop("frame", None)
        _LOGGER.info(
            "Publishing Home Assistant entities over %s",
            "MQTT discovery" if mode == "mqtt" else "the REST API",
        )

    async def sync(self) -> None:
        """Bring Home Assistant into line with what should exist."""
        async with self._lock:
            await self._expire(datetime.now(UTC))
            self._follow_account()
            if self._options.ai_enabled:
                try:
                    self._queue = await self._sources.queue_counts()
                except Exception as exc:  # noqa: BLE001
                    _LOGGER.debug("Could not count the analysis queue: %s", exc)
            if await self._choose_mode():
                await self._publish()
            self._save()

    async def _publish(self) -> None:
        refresh = self._mode == "mqtt" and (
            self._refreshed_at is None
            or time.monotonic() - self._refreshed_at >= _REFRESH_SECONDS
        )
        if refresh:
            if not await self._mqtt.set_online(True):
                return
            self._refreshed_at = time.monotonic()

        wanted = self._wanted()
        # Removals first, so a renamed camera frees its ids before anything
        # new is announced.
        await self._remove_all_but({entity.entity_id for _, entity in wanted})
        for key, entity in wanted:
            if await self._send(key, entity, refresh):
                self._published.add(entity.entity_id)

    async def _remove_all_but(self, keep: set[str]) -> None:
        remover = self._mqtt if self._mode == "mqtt" else self._rest
        for entity_id in sorted(self._published - keep):
            if await remover.remove(entity_id):
                self._published.discard(entity_id)

    async def _send(self, key: str, entity: Entity, refresh: bool) -> bool:
        if self._mode == "rest":
            return await self._rest.publish(entity)
        sent = await self._mqtt.publish(entity, refresh)
        if sent and entity.component == "image":
            sent = await self._send_frame(key, entity)
        return sent

    async def _send_frame(self, key: str, entity: Entity) -> bool:
        frame = self._frames.get(key)
        if frame is None:
            return True
        if not await self._mqtt.publish_image(entity, frame):
            return False
        del self._frames[key]
        self._cameras[key]["frame"] = True
        return True

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def _wait_seconds(self) -> float:
        now = datetime.now(UTC)
        remaining = [
            (_parse(r["suspicious"].get("until")) - now).total_seconds()
            for r in self._cameras.values()
            if r.get("suspicious")
        ]
        if not remaining:
            return _INTERVAL_SECONDS
        return max(1.0, min(_FLAGGED_INTERVAL_SECONDS, min(remaining)))

    async def run(self) -> None:
        """Sync every minute, and at once when something changes."""
        while True:
            self._wake.clear()
            try:
                await self.sync()
            except Exception:
                _LOGGER.exception("Could not update the Home Assistant entities")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), self._wait_seconds())

    async def stop(self) -> None:
        """Say the add-on is stopping, then close. Call after cancelling run()."""
        try:
            if self._mode == "mqtt":
                await self._mqtt.set_online(False)
            elif self._mode == "rest":
                await self._withdraw_states()
        finally:
            await self._core.close()

    async def _withdraw_states(self) -> None:
        """Say nothing is being watched any more.

        A state written over the REST API has nothing to expire it, so a
        camera left "on" would keep an automation's lights on for good.
        """
        for _, entity in self._wanted():
            if entity.entity_id in self._published:
                state = "off" if entity.object_id == CONNECTED_ID else "unavailable"
                await self._rest.publish(replace(entity, state=state))


def _parse(value: object) -> datetime:
    """A stored ISO time; the distant past when unreadable."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
