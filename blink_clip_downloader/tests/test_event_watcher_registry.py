"""The event watcher against a stand-in for Home Assistant's WebSocket API."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from blink_downloader import event_watcher
from blink_downloader.event_watcher import HAEventWatcher


def _entry(entity_id: str, platform: str = "blink", device: str = "d1") -> dict:
    return {
        "entity_id": entity_id,
        "platform": platform,
        "device_id": device,
        "disabled_by": None,
        "device_class": "motion",
    }


class _HomeAssistant:
    """Enough of Core's WebSocket API: auth, subscriptions and both registries."""

    def __init__(self) -> None:
        self.entries: list[dict] = []
        self.devices: list[dict] = []
        self.fail: str | None = None
        self.silent: str | None = None
        self.commands: list[str] = []
        self.ws: web.WebSocketResponse | None = None

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=0)
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required"})
        await ws.receive_json()
        await ws.send_json({"type": "auth_ok"})
        self.ws = ws
        async for msg in ws:
            data = msg.json()
            command = data["type"]
            self.commands.append(command)
            if command == self.silent:
                continue
            reply = {"id": data["id"], "type": "result", "success": True}
            if command == self.fail:
                reply |= {"success": False, "error": {"message": "nope\nforged"}}
            elif command == "config/entity_registry/list":
                reply["result"] = self.entries
            elif command == "config/entity_registry/get_entries":
                by_id = {e["entity_id"]: e for e in self.entries}
                reply["result"] = {
                    i: {"original_device_class": by_id[i]["device_class"]}
                    for i in data["entity_ids"]
                }
            elif command == "config/device_registry/list":
                reply["result"] = self.devices
            await ws.send_json(reply)
        return ws

    async def event(self, event_type: str, data: dict) -> None:
        assert self.ws is not None
        await self.ws.send_json(
            {"type": "event", "event": {"event_type": event_type, "data": data}}
        )

    async def motion(self, entity_id: str, state: str = "on") -> None:
        await self.event(
            "state_changed", {"entity_id": entity_id, "new_state": {"state": state}}
        )


async def _until(condition: Callable[[], object]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


@pytest.fixture
async def ha(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_HomeAssistant]:
    fake = _HomeAssistant()
    app = web.Application()
    app.router.add_get("/core/websocket", fake.handle)
    server = TestServer(app)
    await server.start_server()
    monkeypatch.setattr(
        event_watcher, "_WS_URL", str(server.make_url("/core/websocket"))
    )
    monkeypatch.setattr(event_watcher, "_REFRESH_DELAY", 0.01)
    yield fake
    await server.close()


@contextlib.asynccontextmanager
async def _watching(**kwargs: object) -> AsyncIterator[tuple[HAEventWatcher, list]]:
    heard: list[str] = []
    watcher = HAEventWatcher("tok", on_motion=heard.append, **kwargs)  # type: ignore[arg-type]
    task = asyncio.create_task(watcher.start())
    try:
        yield watcher, heard
    finally:
        await watcher.stop()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def _front_door(ha: _HomeAssistant) -> None:
    ha.entries = [
        _entry("binary_sensor.front_door_motion"),
        _entry("binary_sensor.hallway_motion", platform="hue", device="d2"),
    ]
    ha.devices = [{"id": "d1", "name": "Front Door"}]


async def test_motion_from_the_blink_integration_only(
    ha: _HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    _front_door(ha)
    with caplog.at_level(logging.INFO):
        async with _watching() as (watcher, heard):
            await _until(lambda: watcher._sensors)
            await ha.motion("binary_sensor.hallway_motion")
            await ha.motion("binary_sensor.front_door_motion")
            await ha.motion("binary_sensor.blink_back_yard_motion")
            await _until(lambda: len(heard) == 2)
    assert heard == ["Front Door", "back yard"]
    assert "Watching 1 Blink motion sensor(s) in Home Assistant: Front Door" in (
        caplog.text
    )


async def test_a_renamed_entity_is_picked_up(ha: _HomeAssistant) -> None:
    _front_door(ha)
    async with _watching(event_cameras=["front door"]) as (watcher, heard):
        await _until(lambda: watcher._sensors)
        ha.entries = [_entry("binary_sensor.porch_pir")]
        await ha.event(
            "entity_registry_updated",
            {
                "action": "update",
                "entity_id": "binary_sensor.porch_pir",
                "old_entity_id": "binary_sensor.front_door_motion",
            },
        )
        await _until(lambda: "binary_sensor.porch_pir" in watcher._sensors)
        await ha.motion("binary_sensor.porch_pir")
        await _until(lambda: heard)
    assert heard == ["Front Door"]


async def test_only_relevant_registry_changes_read_it_again(
    ha: _HomeAssistant,
) -> None:
    _front_door(ha)
    async with _watching() as (watcher, _):
        await _until(lambda: watcher._sensors)

        def reads() -> int:
            return ha.commands.count("config/entity_registry/list")

        await ha.event("entity_registry_updated", {"entity_id": "light.kitchen"})
        await ha.event("device_registry_updated", {"device_id": "d2"})
        await asyncio.sleep(0.05)
        assert reads() == 1
        await ha.event("device_registry_updated", {"device_id": "d1"})
        await _until(lambda: reads() == 2)


async def test_the_allowlist_matches_the_users_device_name_and_a_renamed_camera(
    ha: _HomeAssistant,
) -> None:
    ha.entries = [_entry("binary_sensor.a"), _entry("binary_sensor.b", device="d2")]
    ha.devices = [
        {"id": "d1", "name": "Front Door", "name_by_user": "Porch"},
        {"id": "d2", "name": "Old Shed"},
    ]
    renamed = {"Old Shed": "Shed"}
    async with _watching(
        event_cameras=["porch", "shed"],
        current_camera_name=lambda name: renamed.get(name, name),
    ) as (watcher, heard):
        await _until(lambda: watcher._sensors)
        await ha.motion("binary_sensor.a")
        await ha.motion("binary_sensor.b")
        await _until(lambda: len(heard) == 2)
    assert heard == ["Front Door", "Shed"]


async def test_the_allowlist_still_matches_a_name_taken_from_the_old_entity_id(
    ha: _HomeAssistant,
) -> None:
    """What the list had to hold before the registry was read (BCD-272)."""
    ha.entries = [
        _entry("binary_sensor.blink_kid_s_room_motion"),
        _entry("binary_sensor.blink_garage_motion", device="d2"),
    ]
    ha.devices = [{"id": "d1", "name": "Kid's Room"}, {"id": "d2", "name": "Garage"}]
    async with _watching(event_cameras=["Kid s Room"]) as (watcher, heard):
        await _until(lambda: watcher._sensors)
        await ha.motion("binary_sensor.blink_garage_motion")
        await ha.motion("binary_sensor.blink_kid_s_room_motion")
        await _until(lambda: heard)
    assert heard == ["Kid's Room"]


async def test_no_sensors_is_a_warning_logged_once(
    ha: _HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    async with _watching() as (watcher, _):
        await _until(lambda: watcher._reported_sensors == 0)
        await ha.event("entity_registry_updated", {"entity_id": "binary_sensor.x"})
        await _until(lambda: ha.commands.count("config/entity_registry/list") == 2)
        await asyncio.sleep(0.05)
    assert caplog.text.count("No Blink motion sensors found") == 1
    # Nothing to ask about when the integration has no binary sensors.
    assert "config/entity_registry/get_entries" not in ha.commands


async def test_a_registry_that_cannot_be_read_falls_back_to_camera_names(
    ha: _HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ha.fail = "config/entity_registry/list"
    monkeypatch.setattr(event_watcher, "_RETRY_DELAY", 0.05)
    async with _watching(list_camera_names=lambda: ["Front Door"]) as (
        watcher,
        heard,
    ):
        await _until(lambda: watcher._registry_unavailable)
        await ha.motion("binary_sensor.hallway_motion")
        await ha.motion("binary_sensor.front_door_motion")
        await _until(lambda: heard)
        assert heard == ["Front Door"]
        # It asks again, and the registry then takes over.
        ha.fail = None
        _front_door(ha)
        await _until(lambda: watcher._sensors)
        assert watcher._registry_unavailable is False
    assert "entity registry (nope\\nforged)" in caplog.text


async def test_a_later_failed_read_keeps_the_sensors_already_known(
    ha: _HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    _front_door(ha)
    async with _watching(list_camera_names=lambda: ["Hallway"]) as (watcher, heard):
        await _until(lambda: watcher._sensors)
        ha.fail = "config/entity_registry/list"
        await ha.event(
            "entity_registry_updated", {"entity_id": "binary_sensor.front_door_motion"}
        )
        await _until(lambda: "keeping the motion sensors" in caplog.text)
        await ha.motion("binary_sensor.hallway_motion")
        await ha.motion("binary_sensor.front_door_motion")
        await _until(lambda: heard)
    assert heard == ["Front Door"]


async def test_an_unanswered_command_is_reported_and_forgotten(
    ha: _HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ha.silent = "config/entity_registry/list"
    monkeypatch.setattr(event_watcher, "_COMMAND_TIMEOUT", 0.01)
    async with _watching() as (watcher, heard):
        await _until(lambda: watcher._registry_unavailable)
        assert not watcher._replies
        # With no camera list to match, only the blink_ shape is left.
        await ha.motion("binary_sensor.front_door_motion")
        await ha.motion("binary_sensor.blink_garage_motion")
        await _until(lambda: heard)
    assert heard == ["garage"]
    assert "(TimeoutError)" in caplog.text


async def test_a_registry_past_four_megabytes_is_still_read(
    ha: _HomeAssistant,
) -> None:
    _front_door(ha)
    ha.entries.append(_entry("sensor.big", platform="x" * (5 * 1024 * 1024)))
    async with _watching() as (watcher, _):
        await _until(lambda: watcher._sensors)


async def test_the_button_alone_never_reads_the_registry(ha: _HomeAssistant) -> None:
    tapped: list[str] = []

    async def handle(action: str) -> None:
        tapped.append(action)

    async with _watching(watch_motion=False, on_notification_action=handle):
        await _until(lambda: "subscribe_events" in ha.commands)
        await ha.event("mobile_app_notification_action", {"action": "A"})
        await _until(lambda: tapped)
    assert ha.commands == ["subscribe_events"]


def test_a_late_or_unknown_result_is_ignored() -> None:
    watcher = HAEventWatcher("tok", on_motion=lambda _: None)
    loop = asyncio.new_event_loop()
    try:
        done: asyncio.Future[object] = loop.create_future()
        done.set_result(1)
        watcher._replies[1] = done
        watcher._handle_result({"id": 1, "success": False})
        watcher._handle_result({"id": 2, "success": True})
        assert done.result() == 1
    finally:
        loop.close()
