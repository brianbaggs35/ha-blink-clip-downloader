"""The per-camera Home Assistant entities, against a stand-in for Core's API.

The client, both publishing backends and the manager are real; only the HTTP
server answering as Home Assistant is made up. Its rules (a state can be
deleted once, ``mqtt.publish`` takes an empty retained payload) match what a
real Core with a broker did when this was written.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from blink_downloader import camera_entities
from blink_downloader.camera_entities import (
    CameraEntities,
    EntityOptions,
    EntitySources,
    camera_slug,
)
from blink_downloader.entity_backends import Device, Entity, discovery_config
from blink_downloader.ha_core import HACoreClient

SUSPICIOUS = "binary_sensor.blink_front_door_suspicious"
LAST = "sensor.blink_front_door_last_verdict"
IMAGE = "image.blink_front_door_last_frame"
CONNECTED = "binary_sensor.blink_downloader_connected"
PENDING = "sensor.blink_downloader_pending_analyses"
FAILED = "sensor.blink_downloader_failed_analyses"
BASE = "blink_clip_downloader"


class FakeHA:
    """Core's REST API, as far as the entities use it."""

    def __init__(self) -> None:
        self.state = "RUNNING"
        self.components = ["api"]
        self.states: dict[str, dict[str, Any]] = {}
        self.published: list[tuple[str, str, bool]] = []
        self.retained: dict[str, str] = {}
        #: Path prefixes that answer 500.
        self.failing: set[str] = set()
        app = web.Application()
        app.router.add_get("/config", self._config)
        app.router.add_post("/states/{entity_id}", self._set)
        app.router.add_delete("/states/{entity_id}", self._delete)
        app.router.add_post("/services/mqtt/publish", self._publish)
        self.server = TestServer(app)

    def _check(self, request: web.Request) -> None:
        assert request.headers["Authorization"] == "Bearer token"
        if any(request.path.startswith(prefix) for prefix in self.failing):
            raise web.HTTPInternalServerError

    async def _config(self, request: web.Request) -> web.Response:
        self._check(request)
        return web.json_response({"state": self.state, "components": self.components})

    async def _set(self, request: web.Request) -> web.Response:
        self._check(request)
        body = await request.json()
        self.states[request.match_info["entity_id"]] = body
        return web.json_response(body)

    async def _delete(self, request: web.Request) -> web.Response:
        self._check(request)
        if self.states.pop(request.match_info["entity_id"], None) is None:
            return web.json_response({"message": "Entity not found."}, status=404)
        return web.json_response({"message": "Entity removed."})

    async def _publish(self, request: web.Request) -> web.Response:
        self._check(request)
        body = await request.json()
        assert body["qos"] == 1
        self.published.append((body["topic"], body["payload"], body["retain"]))
        self.retained[body["topic"]] = body["payload"]
        return web.json_response([])

    # -- what a broker's subscriber would now know ---------------------

    def config(self, entity_id: str) -> dict[str, Any] | None:
        component, _, object_id = entity_id.partition(".")
        payload = self.retained.get(
            f"homeassistant/{component}/{BASE}/{object_id}/config"
        )
        return json.loads(payload) if payload else None

    def mqtt_state(self, entity_id: str) -> str:
        return self.retained[f"{BASE}/{entity_id.partition('.')[2]}/state"]

    def mqtt_attributes(self, entity_id: str) -> dict[str, Any]:
        key = f"{BASE}/{entity_id.partition('.')[2]}/attributes"
        return json.loads(self.retained[key])


class World:
    """Everything outside the manager that it reads."""

    def __init__(self) -> None:
        self.cameras = ["Front Door"]
        self.camera_filter: list[str] = []
        self.connected = True
        self.aliases: dict[str, str] = {}
        self.queue = {"pending": 2, "processing": 1, "completed": 9, "failed": 3}
        self.threshold = 0.5
        self.names = ["Riley"]
        self.feedback: dict[str, dict[str, Any]] = {}
        self.frame: bytes | None = b"\xff\xd8jpeg"
        self.frames_asked: list[str] = []
        self.broken: set[str] = set()

    def _check(self, what: str) -> None:
        if what in self.broken:
            raise RuntimeError(f"{what} is down")

    async def queue_counts(self) -> dict[str, int]:
        self._check("queue")
        return dict(self.queue)

    async def confidence_threshold(self, camera: str, base: float) -> float:
        return max(self.threshold, base)

    async def names_to_redact(self) -> list[str]:
        self._check("names")
        return list(self.names)

    async def get_feedback(self, clip_id: str) -> dict[str, Any] | None:
        self._check("feedback")
        return self.feedback.get(clip_id)

    async def key_frame(self, path: str, result: Any) -> bytes | None:
        self.frames_asked.append(path)
        return self.frame

    def sources(self) -> EntitySources:
        return EntitySources(
            list_cameras=lambda: list(self.cameras),
            camera_filter=lambda: self.camera_filter,
            connected=lambda: self.connected,
            current_name=lambda name: self.aliases.get(name, name),
            queue_counts=self.queue_counts,
            confidence_threshold=self.confidence_threshold,
            names_to_redact=self.names_to_redact,
            feedback=self.get_feedback,
            key_frame=self.key_frame,
        )


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


def verdict(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "clip_id": "clip-1",
        "camera": "Front Door",
        "is_suspicious": True,
        "confidence": 0.91,
        "summary": "Riley  is at the\ndoor",
        "severity": "suspicious",
        "risk_score": 62.04,
        "event_type": "loitering",
        "risk_override_applied": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


CLIP = {"file_path": "/share/clip-1.mp4", "timestamp": "2026-12-22T10:00:00+00:00"}


@pytest.fixture
async def ha() -> AsyncIterator[FakeHA]:
    fake = FakeHA()
    await fake.server.start_server()
    yield fake
    await fake.server.close()


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(camera_entities, "time", fake)
    return fake


@pytest.fixture
async def make(ha: FakeHA, world: World, tmp_path: Path) -> AsyncIterator[Any]:
    clients: list[HACoreClient] = []

    def build(**options: Any) -> CameraEntities:
        options.setdefault("ai_enabled", True)
        client = HACoreClient("token", str(ha.server.make_url("")).rstrip("/"))
        clients.append(client)
        return CameraEntities(
            client,
            world.sources(),
            EntityOptions(**options),
            tmp_path / "entities.json",
        )

    yield build
    for client in clients:
        await client.close()


# ----------------------------------------------------------------------
# Entity ids
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("Front Door", "front_door"),
        ("  Back-yard!! ", "back_yard"),
        ("Entrée", "entree"),
        # No Latin letters at all: a hash the Automations tab computes too.
        ("Дверь", "camera_" + camera_entities._fnv1a("дверь")),
    ],
)
def test_camera_slug(name: str, slug: str) -> None:
    assert camera_slug(name) == slug


def test_the_hash_is_fnv_1a() -> None:
    assert camera_entities._fnv1a("") == "811c9dc5"
    assert camera_entities._fnv1a("a") == "e40c292c"


async def test_cameras_with_the_same_slug_get_different_ids(
    make: Any, ha: FakeHA, world: World
) -> None:
    world.cameras = ["Front Door", "front-door", "Front.Door"]
    await make().sync()
    assert {
        SUSPICIOUS,
        "binary_sensor.blink_front_door_2_suspicious",
        "binary_sensor.blink_front_door_3_suspicious",
    } <= set(ha.states)


# ----------------------------------------------------------------------
# Over the REST API
# ----------------------------------------------------------------------


async def test_rest_publishes_the_add_on_and_each_camera(
    make: Any, ha: FakeHA, world: World
) -> None:
    await make().sync()

    assert set(ha.states) == {CONNECTED, PENDING, FAILED, SUSPICIOUS, LAST}
    assert ha.states[CONNECTED] == {
        "state": "on",
        "attributes": {
            "device_class": "connectivity",
            "friendly_name": "Blink Downloader Connected",
        },
    }
    assert ha.states[PENDING]["state"] == "3"
    assert ha.states[PENDING]["attributes"]["state_class"] == "measurement"
    assert ha.states[FAILED]["state"] == "3"
    assert ha.states[SUSPICIOUS]["state"] == "off"
    assert ha.states[SUSPICIOUS]["attributes"] == {
        "camera": "Front Door",
        "device_class": "safety",
        "friendly_name": "Blink Front Door Suspicious",
    }
    assert ha.states[LAST]["state"] == "unknown"
    assert not ha.published


async def test_a_suspicious_clip_turns_the_camera_on_with_its_details(
    make: Any, ha: FakeHA, world: World
) -> None:
    entities = make(suspicious_minutes=10)
    await entities.sync()
    before = datetime.now(UTC)

    await entities.record_analysis(verdict(), CLIP)
    await entities.sync()

    state = ha.states[SUSPICIOUS]
    assert state["state"] == "on"
    attributes = state["attributes"]
    assert attributes["clip_id"] == "clip-1"
    assert attributes["severity"] == "suspicious"
    assert attributes["risk_score"] == 62.0
    assert attributes["confidence"] == 0.91
    assert attributes["event_type"] == "loitering"
    assert attributes["recorded_at"] == CLIP["timestamp"]
    # The enrolled name is replaced, and the summary is one line.
    assert attributes["summary"] == "a household member is at the door"
    until = datetime.fromisoformat(attributes["until"])
    assert timedelta(minutes=10) <= until - before < timedelta(minutes=11)
    last = ha.states[LAST]
    assert datetime.fromisoformat(last["state"]) >= before
    assert last["attributes"]["suspicious"] is True
    # Over REST there is nowhere to put a picture, so none is made.
    assert not world.frames_asked


async def test_names_are_kept_when_the_owner_asks(make: Any, ha: FakeHA) -> None:
    entities = make(include_names=True)
    await entities.record_analysis(verdict(), CLIP)
    await entities.sync()
    assert ha.states[SUSPICIOUS]["attributes"]["summary"] == "Riley is at the door"


async def test_no_summary_is_published_when_the_names_cannot_be_read(
    make: Any, ha: FakeHA, world: World
) -> None:
    world.broken.add("names")
    entities = make()
    await entities.record_analysis(verdict(), CLIP)
    await entities.sync()
    assert ha.states[SUSPICIOUS]["attributes"]["summary"] == ""


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"is_suspicious": False}, "off"),
        # Below the alert threshold: no alert, so no sensor either.
        ({"confidence": 0.4}, "off"),
        # The risk layer's override alerts whatever the confidence.
        ({"confidence": 0.1, "risk_override_applied": True}, "on"),
    ],
)
async def test_the_sensor_follows_what_would_be_alerted(
    make: Any, ha: FakeHA, overrides: dict[str, Any], expected: str
) -> None:
    entities = make()
    await entities.record_analysis(verdict(**overrides), CLIP)
    await entities.sync()
    assert ha.states[SUSPICIOUS]["state"] == expected
    assert ha.states[LAST]["state"] != "unknown"


async def test_the_configured_minimum_confidence_applies(make: Any, ha: FakeHA) -> None:
    entities = make(min_confidence=0.95)
    await entities.record_analysis(verdict(), CLIP)
    await entities.sync()
    assert ha.states[SUSPICIOUS]["state"] == "off"


async def test_the_sensor_goes_off_after_its_time(make: Any, ha: FakeHA) -> None:
    entities = make()
    await entities.record_analysis(verdict(), CLIP)
    record = entities._cameras["front door"]
    record["suspicious"]["until"] = (
        datetime.now(UTC) - timedelta(seconds=1)
    ).isoformat()
    await entities.sync()
    assert ha.states[SUSPICIOUS]["state"] == "off"
    assert "clip_id" not in ha.states[SUSPICIOUS]["attributes"]
    # The verdict itself stays.
    assert ha.states[LAST]["attributes"]["clip_id"] == "clip-1"


@pytest.mark.parametrize("until", ["nonsense", None, "2000-01-01T00:00:00"])
async def test_an_unreadable_or_naive_end_time_counts_as_over(
    make: Any, ha: FakeHA, until: str | None
) -> None:
    entities = make()
    await entities.record_analysis(verdict(), CLIP)
    entities._cameras["front door"]["suspicious"]["until"] = until
    await entities.sync()
    assert ha.states[SUSPICIOUS]["state"] == "off"


@pytest.mark.parametrize(
    ("feedback", "expected"),
    [
        (None, "on"),
        ({"correct": False, "corrected_suspicious": False}, "off"),
        ({"correct": True, "original_suspicious": False}, "off"),
        # A thumbs up on the flagged verdict confirms it.
        ({"correct": True, "original_suspicious": True}, "on"),
    ],
)
async def test_not_a_threat_switches_the_sensor_off(
    make: Any,
    ha: FakeHA,
    world: World,
    feedback: dict[str, Any] | None,
    expected: str,
) -> None:
    entities = make()
    await entities.record_analysis(verdict(), CLIP)
    if feedback:
        world.feedback["clip-1"] = feedback
    await entities.sync()
    assert ha.states[SUSPICIOUS]["state"] == expected


async def test_unreadable_feedback_leaves_the_sensor_on(
    make: Any, ha: FakeHA, world: World
) -> None:
    world.broken.add("feedback")
    entities = make()
    await entities.record_analysis(verdict(), CLIP)
    await entities.sync()
    assert ha.states[SUSPICIOUS]["state"] == "on"


async def test_a_flagged_sensor_survives_a_restart(make: Any, ha: FakeHA) -> None:
    first = make()
    await first.sync()
    await first.record_analysis(verdict(), CLIP)
    await first.sync()
    ha.states.clear()

    second = make()
    await second.sync()

    assert ha.states[SUSPICIOUS]["state"] == "on"
    assert ha.states[SUSPICIOUS]["attributes"]["clip_id"] == "clip-1"


async def test_a_restart_before_blink_signs_in_keeps_the_cameras(
    make: Any, ha: FakeHA, world: World
) -> None:
    await make().sync()
    ha.states.clear()
    world.connected = False
    world.cameras = []

    await make().sync()

    assert ha.states[CONNECTED]["state"] == "off"
    assert ha.states[SUSPICIOUS]["state"] == "off"


async def test_a_camera_removed_from_the_account_loses_its_entities(
    make: Any, ha: FakeHA, world: World, clock: Clock
) -> None:
    world.cameras = ["Front Door", "Garage"]
    entities = make()
    await entities.sync()
    assert "binary_sensor.blink_garage_suspicious" in ha.states

    world.cameras = ["Front Door"]
    await entities.sync()
    clock.now += 299
    await entities.sync()
    # Not yet: it may only be missing while the device list is rebuilt.
    assert "binary_sensor.blink_garage_suspicious" in ha.states

    clock.now += 1
    await entities.sync()

    assert "binary_sensor.blink_garage_suspicious" not in ha.states
    assert "sensor.blink_garage_last_verdict" not in ha.states
    assert SUSPICIOUS in ha.states


async def test_a_camera_that_comes_back_is_not_removed(
    make: Any, ha: FakeHA, world: World, clock: Clock
) -> None:
    world.cameras = ["Front Door", "Garage"]
    entities = make()
    await entities.sync()
    world.cameras = ["Front Door"]
    await entities.sync()
    world.cameras = ["Front Door", "Garage"]
    await entities.sync()
    world.cameras = ["Front Door"]
    clock.now += 600
    await entities.sync()
    assert "binary_sensor.blink_garage_suspicious" in ha.states


async def test_a_renamed_camera_leaves_no_stale_entity(
    make: Any, ha: FakeHA, world: World
) -> None:
    entities = make()
    await entities.record_analysis(verdict(), CLIP)
    await entities.sync()

    world.cameras = ["Porch"]
    await entities.rename_camera("Front Door", "Porch")
    await entities.sync()

    assert SUSPICIOUS not in ha.states
    assert LAST not in ha.states
    porch = ha.states["binary_sensor.blink_porch_suspicious"]
    assert porch["state"] == "on"
    assert porch["attributes"]["camera"] == "Porch"


async def test_renaming_an_unknown_camera_does_nothing(
    make: Any, ha: FakeHA, world: World
) -> None:
    entities = make()
    await entities.sync()
    before = dict(ha.states)
    await entities.rename_camera("Nobody", "Porch")
    await entities.sync()
    assert ha.states == before


async def test_only_the_filtered_cameras_get_entities(
    make: Any, ha: FakeHA, world: World
) -> None:
    world.cameras = ["Front Door", "Garage"]
    world.camera_filter = ["front door"]
    entities = make()
    await entities.record_analysis(verdict(camera="Garage"), CLIP)
    await entities.sync()
    assert SUSPICIOUS in ha.states
    assert "binary_sensor.blink_garage_suspicious" not in ha.states


async def test_a_verdict_is_filed_under_the_cameras_current_name(
    make: Any, ha: FakeHA, world: World
) -> None:
    world.aliases = {"Old Door": "Front Door"}
    entities = make()
    await entities.record_analysis(verdict(camera="Old Door"), CLIP)
    await entities.sync()
    assert ha.states[SUSPICIOUS]["state"] == "on"


@pytest.mark.parametrize("camera", ["", "Gone Camera"])
async def test_a_clip_of_no_current_camera_creates_nothing(
    make: Any, ha: FakeHA, camera: str
) -> None:
    entities = make()
    await entities.record_analysis(verdict(camera=camera), CLIP)
    await entities.sync()
    assert set(ha.states) == {CONNECTED, PENDING, FAILED, SUSPICIOUS, LAST}
    assert ha.states[LAST]["state"] == "unknown"


async def test_turning_camera_entities_off_takes_them_away(
    make: Any, ha: FakeHA
) -> None:
    await make().sync()
    entities = make(per_camera=False)
    await entities.record_analysis(verdict(), CLIP)
    await entities.sync()
    assert set(ha.states) == {CONNECTED, PENDING, FAILED}


async def test_without_ai_only_the_connection_is_published(
    make: Any, ha: FakeHA
) -> None:
    await make().sync()
    entities = make(ai_enabled=False)
    await entities.record_analysis(verdict(), CLIP)
    await entities.sync()
    assert set(ha.states) == {CONNECTED}


async def test_queue_counts_are_unknown_until_read_and_kept_afterwards(
    make: Any, ha: FakeHA, world: World
) -> None:
    world.broken.add("queue")
    entities = make()
    await entities.sync()
    assert ha.states[FAILED]["state"] == "unknown"

    world.broken.clear()
    await entities.sync()
    world.broken.add("queue")
    await entities.sync()

    assert ha.states[FAILED]["state"] == "3"


async def test_nothing_is_written_while_home_assistant_is_starting(
    make: Any, ha: FakeHA
) -> None:
    ha.state = "STARTING"
    entities = make()
    await entities.sync()
    assert not ha.states
    assert not ha.published
    ha.state = "RUNNING"
    ha.failing = {"/config"}
    await entities.sync()
    assert not ha.states
    ha.failing = set()
    await entities.sync()
    assert ha.states


async def test_a_failed_removal_is_tried_again(
    make: Any, ha: FakeHA, world: World
) -> None:
    await make().sync()
    entities = make(per_camera=False)
    ha.failing = {f"/states/{SUSPICIOUS}"}
    await entities.sync()
    assert SUSPICIOUS in ha.states
    ha.failing = set()
    await entities.sync()
    assert SUSPICIOUS not in ha.states


@pytest.mark.parametrize(
    "content",
    ["{broken", '{"cameras": 3}', '{"cameras": {"x": {"name": "no slug"}}}'],
)
async def test_an_unreadable_state_file_starts_afresh(
    make: Any, ha: FakeHA, tmp_path: Path, content: str
) -> None:
    (tmp_path / "entities.json").write_text(content)
    await make().sync()
    assert ha.states[CONNECTED]["state"] == "on"


async def test_an_unwritable_state_file_does_not_stop_publishing(
    make: Any, ha: FakeHA, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    entities = make()
    entities._state_file = tmp_path / "missing" / "entities.json"
    await entities.sync()
    assert ha.states
    assert "Could not save the camera entity state" in caplog.text


async def test_the_default_state_file_is_in_data(ha: FakeHA, world: World) -> None:
    client = HACoreClient("token", str(ha.server.make_url("")).rstrip("/"))
    try:
        # conftest's data_dir fixture points /data somewhere private.
        entities = CameraEntities(client, world.sources(), EntityOptions())
        await entities.sync()
        assert camera_entities.STATE_FILE.exists()
    finally:
        await client.close()


# ----------------------------------------------------------------------
# Over MQTT
# ----------------------------------------------------------------------


@pytest.fixture
def mqtt(ha: FakeHA) -> FakeHA:
    ha.components = ["api", "mqtt"]
    return ha


async def test_mqtt_announces_devices_and_states(
    make: Any, mqtt: FakeHA, world: World
) -> None:
    await make().sync()

    assert mqtt.retained[f"{BASE}/status"] == "online"
    config = mqtt.config(SUSPICIOUS)
    assert config is not None
    assert config["unique_id"] == f"{BASE}_blink_front_door_suspicious"
    assert config["default_entity_id"] == SUSPICIOUS
    assert config["device"] == {
        "identifiers": [f"{BASE}_camera_front_door"],
        "name": "Blink Front Door",
        "manufacturer": "Blink Clip Downloader",
        "via_device": BASE,
    }
    assert (config["payload_on"], config["payload_off"]) == ("on", "off")
    assert config["availability_topic"] == f"{BASE}/status"
    assert mqtt.mqtt_state(SUSPICIOUS) == "off"
    assert mqtt.mqtt_attributes(SUSPICIOUS) == {"camera": "Front Door"}
    connected = mqtt.config(CONNECTED)
    assert connected is not None
    assert connected["expire_after"] == 180
    assert "via_device" not in connected["device"]
    # "None" is how an MQTT sensor is told it is unknown.
    assert mqtt.mqtt_state(LAST) == "None"
    # No picture yet, so no image entity that would only be empty.
    assert mqtt.config(IMAGE) is None
    assert not mqtt.states
    assert all(retain for _, _, retain in mqtt.published)


async def test_the_key_frame_becomes_an_image_entity(
    make: Any, mqtt: FakeHA, world: World
) -> None:
    entities = make()
    await entities.sync()
    await entities.record_analysis(verdict(), CLIP)
    await entities.sync()

    assert world.frames_asked == [CLIP["file_path"]]
    config = mqtt.config(IMAGE)
    assert config is not None
    assert config["image_encoding"] == "b64"
    assert config["content_type"] == "image/jpeg"
    assert "state_topic" not in config
    topic = f"{BASE}/blink_front_door_last_frame/image"
    assert base64.b64decode(mqtt.retained[topic]) == world.frame

    mqtt.published.clear()
    await entities.sync()
    assert topic not in [t for t, _, _ in mqtt.published]


async def test_an_image_entity_stays_after_a_restart_without_resending(
    make: Any, mqtt: FakeHA, world: World
) -> None:
    first = make()
    await first.record_analysis(verdict(), {"path": "/share/clip-1.mp4"})
    await first.sync()
    mqtt.published.clear()

    await make().sync()

    topics = [topic for topic, _, _ in mqtt.published]
    assert f"homeassistant/image/{BASE}/blink_front_door_last_frame/config" in topics
    assert f"{BASE}/blink_front_door_last_frame/image" not in topics


async def test_a_picture_that_could_not_be_sent_is_sent_later(
    make: Any, mqtt: FakeHA, world: World
) -> None:
    entities = make()
    await entities.sync()
    await entities.record_analysis(verdict(), CLIP)
    topic = f"{BASE}/blink_front_door_last_frame/image"
    original = entities._mqtt.publish_image

    async def refuse(entity: Entity, jpeg: bytes) -> bool:
        return False

    entities._mqtt.publish_image = refuse  # type: ignore[method-assign]
    await entities.sync()
    assert topic not in mqtt.retained
    entities._mqtt.publish_image = original  # type: ignore[method-assign]
    await entities.sync()
    assert topic in mqtt.retained


async def test_a_clip_without_a_frame_or_a_file_adds_no_image(
    make: Any, mqtt: FakeHA, world: World
) -> None:
    entities = make()
    await entities.record_analysis(verdict(), None)
    world.frame = None
    await entities.record_analysis(verdict(clip_id="clip-2"), CLIP)
    await entities.sync()
    assert mqtt.config(IMAGE) is None
    assert mqtt.mqtt_state(SUSPICIOUS) == "on"


async def test_renaming_retracts_the_old_topics_and_keeps_the_picture(
    make: Any, mqtt: FakeHA, world: World
) -> None:
    entities = make()
    await entities.sync()
    await entities.record_analysis(verdict(), CLIP)
    world.cameras = ["Porch"]
    await entities.rename_camera("Front Door", "Porch")
    await entities.sync()

    assert mqtt.config(SUSPICIOUS) is None
    assert mqtt.retained[f"{BASE}/blink_front_door_suspicious/state"] == ""
    assert mqtt.retained[f"{BASE}/blink_front_door_suspicious/attributes"] == ""
    assert mqtt.config("image.blink_porch_last_frame") is not None
    assert mqtt.mqtt_state("binary_sensor.blink_porch_suspicious") == "on"


async def test_a_removed_image_clears_its_picture(
    make: Any, mqtt: FakeHA, world: World
) -> None:
    entities = make()
    await entities.record_analysis(verdict(), CLIP)
    await entities.sync()
    off = make(per_camera=False)
    await off.sync()
    assert mqtt.config(IMAGE) is None
    assert mqtt.retained[f"{BASE}/blink_front_door_last_frame/image"] == ""


async def test_unchanged_entities_are_not_published_again_until_the_refresh(
    make: Any, mqtt: FakeHA, clock: Clock
) -> None:
    entities = make()
    await entities.sync()
    mqtt.published.clear()

    await entities.sync()
    # Only the connection, which expires unless it is told again.
    assert mqtt.published == [(f"{BASE}/blink_downloader_connected/state", "on", True)]

    mqtt.published.clear()
    clock.now += 600
    await entities.sync()
    topics = [topic for topic, _, _ in mqtt.published]
    assert f"{BASE}/status" in topics
    assert f"homeassistant/binary_sensor/{BASE}/blink_front_door_suspicious/config" in (
        topics
    )


async def test_a_failing_broker_is_tried_again(
    make: Any, mqtt: FakeHA, caplog: pytest.LogCaptureFixture
) -> None:
    mqtt.failing = {"/services"}
    entities = make()
    with caplog.at_level(logging.DEBUG):
        await entities.sync()
        await entities.sync()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert not mqtt.published

    mqtt.failing = set()
    await entities.sync()
    assert mqtt.config(SUSPICIOUS) is not None


async def test_an_entity_is_only_recorded_once_it_was_published(
    make: Any, mqtt: FakeHA
) -> None:
    entities = make()
    await entities.sync()
    entities._published.clear()
    entities._mqtt.forget()
    mqtt.failing = {"/services"}
    await entities.sync()
    assert not entities._published


async def test_switching_to_mqtt_first_removes_the_plain_states(
    make: Any, ha: FakeHA
) -> None:
    entities = make()
    await entities.sync()
    assert ha.states

    ha.components = ["mqtt"]
    ha.failing = {"/states"}
    await entities.sync()
    # A state still there would take the entity id, so nothing is announced.
    assert not ha.published

    ha.failing = set()
    await entities.sync()
    assert not ha.states
    assert ha.config(SUSPICIOUS) is not None


async def test_mqtt_is_only_given_up_after_a_while(
    make: Any, mqtt: FakeHA, clock: Clock
) -> None:
    entities = make()
    await entities.sync()

    mqtt.components = ["api"]
    mqtt.published.clear()
    await entities.sync()
    clock.now += 599
    await entities.sync()
    assert not mqtt.states
    assert not mqtt.published

    clock.now += 1
    await entities.sync()
    assert mqtt.states[SUSPICIOUS]["state"] == "off"


async def test_stopping_says_the_add_on_is_offline(make: Any, mqtt: FakeHA) -> None:
    entities = make()
    await entities.sync()
    await entities.stop()
    assert mqtt.retained[f"{BASE}/status"] == "offline"


async def test_stopping_over_rest_leaves_nothing_looking_live(
    make: Any, ha: FakeHA
) -> None:
    entities = make()
    await entities.sync()
    await entities.stop()
    assert ha.states[CONNECTED]["state"] == "off"
    assert ha.states[CONNECTED]["attributes"]["device_class"] == "connectivity"
    # Nothing would ever switch a state written over REST off again.
    assert ha.states[SUSPICIOUS]["state"] == "unavailable"


async def test_stopping_before_anything_was_published_writes_nothing(
    make: Any, ha: FakeHA
) -> None:
    await make().stop()
    assert not ha.states
    assert not ha.published


# ----------------------------------------------------------------------
# The loop
# ----------------------------------------------------------------------


async def test_the_loop_publishes_and_a_verdict_wakes_it(make: Any, ha: FakeHA) -> None:
    entities = make()
    task = asyncio.create_task(entities.run())
    try:
        async with asyncio.timeout(10):
            while SUSPICIOUS not in ha.states:
                await asyncio.sleep(0.01)
            await entities.record_analysis(verdict(), CLIP)
            while ha.states[SUSPICIOUS]["state"] != "on":
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def test_the_loop_wakes_in_time_to_switch_a_sensor_off(make: Any) -> None:
    entities = make()
    assert entities._wait_seconds() == 60
    await entities.record_analysis(verdict(), CLIP)
    assert entities._wait_seconds() == 15
    entities._cameras["front door"]["suspicious"]["until"] = (
        datetime.now(UTC) + timedelta(seconds=5)
    ).isoformat()
    assert 1 <= entities._wait_seconds() <= 5


async def test_a_failing_sync_does_not_end_the_loop(
    make: Any, caplog: pytest.LogCaptureFixture
) -> None:
    entities = make()
    calls = 0

    async def broken() -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("boom")

    entities.sync = broken  # type: ignore[method-assign]
    task = asyncio.create_task(entities.run())
    try:
        async with asyncio.timeout(10):
            while calls < 2:
                entities._wake.set()
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    assert "Could not update the Home Assistant entities" in caplog.text


# ----------------------------------------------------------------------
# The client and the discovery message on their own
# ----------------------------------------------------------------------


async def test_without_a_token_nothing_is_sent() -> None:
    client = HACoreClient("")
    assert await client.running_components() is None
    assert not await client.set_state("sensor.x", "1", {})
    await client.close()


async def test_an_unreachable_home_assistant_is_not_an_error() -> None:
    client = HACoreClient("token", "http://127.0.0.1:1")
    assert await client.running_components() is None
    assert not await client.delete_state("sensor.x")
    await client.close()


async def test_deleting_a_state_that_is_not_there_counts_as_done(
    ha: FakeHA,
) -> None:
    client = HACoreClient("token", str(ha.server.make_url("")).rstrip("/"))
    assert await client.delete_state("sensor.never_there")
    await client.close()


def test_discovery_leaves_out_empty_settings() -> None:
    entity = Entity("sensor", "x", "X", Device("d", "D"))
    config = discovery_config(entity)
    assert not {"device_class", "icon", "state_class", "expire_after"} & set(config)


async def test_an_account_that_lists_no_camera_removes_nothing(
    make: Any, ha: FakeHA, world: World, clock: Clock
) -> None:
    entities = make()
    await entities.sync()
    before = dict(ha.states)

    world.cameras = []
    await entities.sync()
    clock.now += 3600
    await entities.sync()
    assert set(ha.states) == set(before)


async def test_renaming_a_camera_with_no_verdict_yet(
    make: Any, ha: FakeHA, world: World
) -> None:
    entities = make()
    await entities.sync()

    await entities.rename_camera("Front Door", "Porch")
    world.cameras = ["Porch"]
    await entities.sync()

    assert ha.states["binary_sensor.blink_porch_suspicious"]["state"] == "off"
    assert SUSPICIOUS not in ha.states


async def test_stopping_over_rest_writes_nothing_that_was_never_published(
    make: Any, ha: FakeHA
) -> None:
    ha.failing = {f"/states/{SUSPICIOUS}"}
    entities = make()
    await entities.sync()
    ha.failing = set()

    await entities.stop()

    assert SUSPICIOUS not in ha.states
    assert ha.states[CONNECTED]["state"] == "off"
