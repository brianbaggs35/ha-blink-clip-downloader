"""The two ways of putting an entity into Home Assistant.

With the MQTT integration set up, entities are announced through MQTT
discovery: they have unique ids and devices, can be renamed in the UI and
come back by themselves when Home Assistant restarts. Without it, they are
written as plain states over the REST API, which has none of that, so they are
written again regularly. :mod:`.camera_entities` decides what should exist;
this module only knows how to say it.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .ha_core import HACoreClient

DISCOVERY_PREFIX = "homeassistant"
#: The add-on's own branch of the broker's topic tree, its MQTT node id and
#: the identifier of the device its own sensors sit on.
NODE = "blink_clip_downloader"
AVAILABILITY_TOPIC = f"{NODE}/status"


@dataclass(frozen=True)
class Device:
    """The device an entity is grouped under (MQTT only)."""

    identifier: str
    name: str
    via: str = ""


@dataclass(frozen=True)
class Entity:
    """One entity as it should currently look.

    *state* is None both for a value nobody knows yet and for an image, whose
    content is a picture rather than a state.
    """

    component: str
    object_id: str
    name: str
    device: Device
    state: str | None = None
    attributes: Mapping[str, Any] = field(default_factory=dict)
    device_class: str = ""
    icon: str = ""
    state_class: str = ""
    # MQTT only: seconds without a message before Home Assistant calls the
    # entity unavailable, which also covers an add-on that died.
    expire_after: int = 0

    @property
    def entity_id(self) -> str:
        return f"{self.component}.{self.object_id}"


def _presentation(entity: Entity) -> dict[str, str]:
    """The optional settings an entity carries, leaving out the empty ones."""
    values = {
        "device_class": entity.device_class,
        "icon": entity.icon,
        "state_class": entity.state_class,
    }
    return {key: value for key, value in values.items() if value}


class RestEntities:
    """Entities written as states through the REST API."""

    def __init__(self, core: HACoreClient) -> None:
        self._core = core

    async def publish(self, entity: Entity) -> bool:
        attributes = {
            **entity.attributes,
            **_presentation(entity),
            "friendly_name": f"{entity.device.name} {entity.name}",
        }
        return await self._core.set_state(
            entity.entity_id,
            "unknown" if entity.state is None else entity.state,
            attributes,
        )

    async def remove(self, entity_id: str) -> bool:
        return await self._core.delete_state(entity_id)


def _topic(object_id: str, leaf: str) -> str:
    return f"{NODE}/{object_id}/{leaf}"


def _config_topic(component: str, object_id: str) -> str:
    return f"{DISCOVERY_PREFIX}/{component}/{NODE}/{object_id}/config"


def discovery_config(entity: Entity) -> dict[str, Any]:
    """The MQTT discovery message announcing *entity*."""
    unique_id = f"{NODE}_{entity.object_id}"
    device: dict[str, Any] = {
        "identifiers": [entity.device.identifier],
        "name": entity.device.name,
        "manufacturer": "Blink Clip Downloader",
    }
    if entity.device.via:
        device["via_device"] = entity.device.via
    config: dict[str, Any] = {
        "name": entity.name,
        "unique_id": unique_id,
        "default_entity_id": entity.entity_id,
        "device": device,
        "availability_topic": AVAILABILITY_TOPIC,
        **_presentation(entity),
    }
    if entity.component == "image":
        config["image_topic"] = _topic(entity.object_id, "image")
        config["image_encoding"] = "b64"
        config["content_type"] = "image/jpeg"
        return config
    config["state_topic"] = _topic(entity.object_id, "state")
    config["json_attributes_topic"] = _topic(entity.object_id, "attributes")
    if entity.component == "binary_sensor":
        config["payload_on"] = "on"
        config["payload_off"] = "off"
    if entity.expire_after:
        config["expire_after"] = entity.expire_after
    return config


class MqttEntities:
    """Entities announced through MQTT discovery, published by Home Assistant.

    Remembers what it last said, so an unchanged entity is not published
    again every minute; *refresh* says it all again, for a broker that lost
    its retained messages.
    """

    def __init__(self, core: HACoreClient) -> None:
        self._core = core
        self._sent: dict[str, str] = {}

    def forget(self) -> None:
        self._sent.clear()

    async def set_online(self, online: bool) -> bool:
        return await self._core.mqtt_publish(
            AVAILABILITY_TOPIC, "online" if online else "offline"
        )

    async def publish(self, entity: Entity, refresh: bool = False) -> bool:
        config = json.dumps(discovery_config(entity), sort_keys=True)
        messages = [(_config_topic(entity.component, entity.object_id), config)]
        if entity.component != "image":
            # "None" is what an MQTT sensor reads as unknown.
            state = "None" if entity.state is None else entity.state
            messages.append((_topic(entity.object_id, "state"), state))
            attributes = json.dumps(dict(entity.attributes), sort_keys=True)
            messages.append((_topic(entity.object_id, "attributes"), attributes))
        sent = True
        for topic, payload in messages:
            # An entity that expires has to be told it is still so.
            repeat = refresh or (entity.expire_after and topic.endswith("/state"))
            if not repeat and self._sent.get(topic) == payload:
                continue
            if await self._core.mqtt_publish(topic, payload):
                self._sent[topic] = payload
            else:
                sent = False
        return sent

    async def publish_image(self, entity: Entity, jpeg: bytes) -> bool:
        return await self._core.mqtt_publish(
            _topic(entity.object_id, "image"), base64.b64encode(jpeg).decode("ascii")
        )

    async def remove(self, entity_id: str) -> bool:
        """Retract the entity and clear the retained messages behind it."""
        component, _, object_id = entity_id.partition(".")
        config_topic = _config_topic(component, object_id)
        leaves = ("image",) if component == "image" else ("state", "attributes")
        gone = True
        for topic in (config_topic, *(_topic(object_id, leaf) for leaf in leaves)):
            self._sent.pop(topic, None)
            gone = await self._core.mqtt_publish(topic, "") and gone
        return gone
