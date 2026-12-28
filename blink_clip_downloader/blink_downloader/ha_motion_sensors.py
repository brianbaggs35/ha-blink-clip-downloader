"""Which Home Assistant entities are the Blink integration's motion sensors.

Home Assistant names an entity after its device, so a camera's motion sensor
is ``binary_sensor.<camera>_motion`` on a current install and whatever the
owner renamed it to after that: the entity id alone says nothing. The entity
registry does say which integration made it. These are the pure steps from
the registry's answers to a map of motion sensors; ``event_watcher.py`` asks
the questions. Stdlib only.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

# The integration (entity registry "platform") that Home Assistant's own Blink
# support registers its entities under.
BLINK_PLATFORM = "blink"
MOTION_DEVICE_CLASS = "motion"

_LEGACY_PREFIX = "binary_sensor.blink_"
_ENTITY_PREFIX = "binary_sensor."
_MOTION_SUFFIX = "_motion"


@dataclass(frozen=True)
class MotionSensor:
    """One Blink motion sensor in Home Assistant."""

    device_id: str
    # The names its camera goes by: Blink's own first, then the name the
    # owner gave the device in Home Assistant, if different.
    camera_names: tuple[str, ...]


def blink_binary_sensors(entries: object) -> dict[str, str]:
    """``{entity_id: device_id}`` for the Blink integration's enabled binary
    sensors, from ``config/entity_registry/list``.

    A disabled entity never changes state, so it is not one to watch.
    """
    found: dict[str, str] = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or entry.get("platform") != BLINK_PLATFORM:
            continue
        entity_id = str(entry.get("entity_id") or "")
        if entity_id.startswith(_ENTITY_PREFIX) and not entry.get("disabled_by"):
            found[entity_id] = str(entry.get("device_id") or "")
    return found


def motion_sensors(
    candidates: Mapping[str, str], details: object, devices: object
) -> dict[str, MotionSensor]:
    """The *candidates* that are motion sensors, with their camera's names.

    *details* is ``config/entity_registry/get_entries`` for them (only it
    carries the device class) and *devices* is
    ``config/device_registry/list``.
    """
    entries = details if isinstance(details, dict) else {}
    names = {
        str(device.get("id")): _device_names(device)
        for device in (devices if isinstance(devices, list) else [])
        if isinstance(device, dict)
    }
    found: dict[str, MotionSensor] = {}
    for entity_id, device_id in candidates.items():
        entry = entries.get(entity_id)
        if not isinstance(entry, dict):
            continue
        # The owner can change what an entity is "shown as"; either the class
        # the integration gave it or the owner's choice makes it motion.
        classes = (entry.get("original_device_class"), entry.get("device_class"))
        if MOTION_DEVICE_CLASS not in classes:
            continue
        found[entity_id] = MotionSensor(
            device_id, names.get(device_id) or (_name_from_entity_id(entity_id),)
        )
    return found


def legacy_camera_name(entity_id: str) -> str | None:
    """The camera in an entity id shaped ``binary_sensor.blink_<camera>_motion``.

    ``binary_sensor.blink_front_door_motion`` → ``"front door"``. None for any
    other shape.
    """
    if not (
        entity_id.startswith(_LEGACY_PREFIX) and entity_id.endswith(_MOTION_SUFFIX)
    ):
        return None
    slug = entity_id[len(_LEGACY_PREFIX) : -len(_MOTION_SUFFIX)]
    return slug.replace("_", " ") if slug else None


def camera_for_entity(entity_id: str, cameras: Iterable[str]) -> str | None:
    """The camera whose default motion sensor id *entity_id* would be.

    Only for when the entity registry cannot be read: it cannot tell the Blink
    integration's sensor from another integration's of the same name.
    """
    for camera in cameras:
        slug = _slug(camera)
        if slug and entity_id == f"{_ENTITY_PREFIX}{slug}{_MOTION_SUFFIX}":
            return camera
    return None


def _device_names(device: dict) -> tuple[str, ...]:
    names = (str(device.get(key) or "") for key in ("name", "name_by_user"))
    return tuple(dict.fromkeys(name for name in names if name))


def _name_from_entity_id(entity_id: str) -> str:
    object_id = entity_id.removeprefix(_ENTITY_PREFIX)
    return object_id.removesuffix(_MOTION_SUFFIX).replace("_", " ")


def _slug(name: str) -> str:
    """Roughly how Home Assistant turns a name into an entity id."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_")
