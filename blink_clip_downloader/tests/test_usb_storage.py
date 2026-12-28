"""USB drive usage (BCD-215): real blinkpy objects against a fake Blink server."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from typing import Any
from unittest.mock import MagicMock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from blinkpy.auth import Auth
from blinkpy.blinkpy import Blink
from blinkpy.sync_module import BlinkLotus, BlinkOwl, BlinkSyncModule

from blink_downloader.usb_storage import (
    UsbStorageReader,
    UsbUsage,
    UsbWarning,
    homescreen_drive_status,
)

SYNC_ID = 77


class FakeBlinkCloud:
    """The one endpoint the reader calls; replies are set by the test."""

    def __init__(self) -> None:
        self.status = 200
        self.body: Any = {"usb_storage_used": 42, "usb_storage_full": False}
        self.requests: list[tuple[str, str | None]] = []
        self.during_request: Callable[[], object] = lambda: None

    async def usage(self, request: web.Request) -> web.StreamResponse:  # NOSONAR
        self.requests.append((request.path, request.headers.get("Authorization")))
        self.during_request()
        if 300 <= self.status < 400:
            raise web.HTTPFound("/elsewhere")
        if isinstance(self.body, str):
            return web.Response(status=self.status, text=self.body)
        return web.json_response(self.body, status=self.status)

    async def elsewhere(self, request: web.Request) -> web.Response:  # NOSONAR
        self.requests.append((request.path, request.headers.get("Authorization")))
        return web.json_response({"usb_storage_used": 1})


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class World:
    """A real Blink with one sync module, pointed at the fake cloud."""

    def __init__(self, blink: Blink, cloud: FakeBlinkCloud, clock: Clock) -> None:
        self.blink = blink
        self.cloud = cloud
        self.clock = clock
        self.reader = UsbStorageReader(clock)
        self.sync = BlinkSyncModule(blink, "Home", "100", [])
        self.sync.sync_id = SYNC_ID
        self.drive_status("active")

    def drive_status(self, status: str | None) -> None:
        self.blink.homescreen = {
            "sync_modules": [{"id": SYNC_ID, "local_storage_status": status}]
        }

    async def read(self, *, after: float = 0) -> None:
        self.clock.now += after
        await self.reader.refresh(self.blink, {"Home": self.sync})

    def unannounced(self) -> list[UsbWarning]:
        return self.reader.unannounced({"Home": self.sync})

    def usage(self) -> UsbUsage | None:
        return self.reader.usage(self.sync)


@pytest.fixture
async def world() -> AsyncIterator[World]:
    cloud = FakeBlinkCloud()
    app = web.Application()
    app.router.add_get(
        "/api/v1/accounts/{a}/networks/{n}/sync_modules/{s}/local_storage/status",
        cloud.usage,
    )
    app.router.add_get("/elsewhere", cloud.elsewhere)
    server = TestServer(app)
    await server.start_server()
    async with aiohttp.ClientSession() as session:
        blink = Blink(session=session)
        blink.auth = Auth(
            {"token": "secret-token", "account_id": 5}, no_prompt=True, session=session
        )
        blink.urls = MagicMock(base_url=str(server.make_url("")).rstrip("/"))
        yield World(blink, cloud, Clock())
    await server.close()


async def test_reads_the_drive_with_the_blink_token(world):
    await world.read()
    assert world.usage() == UsbUsage(42, False)
    assert world.cloud.requests == [
        (
            "/api/v1/accounts/5/networks/100/sync_modules/77/local_storage/status",
            "Bearer secret-token",
        )
    ]


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (404, {"message": "not found", "code": 404}),
        (400, {"code": 700}),
        (403, "no"),
        (200, {}),
        (200, ["usb_storage_used"]),
        (200, {"usb_storage_used": None}),
        (200, {"usb_storage_used": "42"}),
        (200, {"usb_storage_used": True}),
        (200, {"usb_storage_used": -1}),
        (200, {"usb_storage_used": 101}),
    ],
)
async def test_a_module_that_cannot_report_usage_is_left_alone(
    world, caplog, status, body
):
    caplog.set_level(logging.INFO)
    world.cloud.status, world.cloud.body = status, body
    await world.read()
    assert world.usage() is None
    await world.read(after=23 * 3600)
    assert len(world.cloud.requests) == 1
    await world.read(after=2 * 3600)
    assert len(world.cloud.requests) == 2
    assert [r.name for r in caplog.records if "blink" in r.name] == []


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (401, {}),
        (408, {}),
        (425, {}),
        (429, {}),
        (500, {}),
        (503, "down"),
        (302, {}),
        (200, "<html>maintenance</html>"),
    ],
)
async def test_a_passing_failure_keeps_the_last_figure_for_an_hour(
    world, caplog, status, body
):
    caplog.set_level(logging.INFO)
    await world.read()
    world.cloud.status, world.cloud.body = status, body
    await world.read(after=20 * 60)
    assert world.usage() == UsbUsage(42, False)
    await world.read(after=41 * 60)
    assert world.usage() is None
    assert len(world.cloud.requests) == 3
    assert [r.name for r in caplog.records if "blink" in r.name] == []


async def test_a_redirect_is_not_followed(world):
    world.cloud.status = 302
    await world.read()
    assert [path for path, _ in world.cloud.requests if path == "/elsewhere"] == []


async def test_an_unreachable_server_does_not_raise(world):
    world.blink.urls.base_url = "http://127.0.0.1:1"
    await world.read()
    assert world.usage() is None


async def test_nothing_is_asked_without_a_token(world):
    world.blink.auth.token = None
    await world.read()
    assert world.cloud.requests == []


async def test_a_drive_is_read_again_after_fifteen_minutes(world):
    await world.read()
    world.cloud.body = {"usb_storage_used": 50}
    await world.read(after=14 * 60)
    assert world.usage() == UsbUsage(42, False)
    await world.read(after=60)
    assert world.usage() == UsbUsage(50, False)


@pytest.mark.parametrize("status", ["unavailable", "inactive", None, 3])
async def test_a_module_with_no_drive_is_never_asked(world, status):
    world.drive_status(status)
    await world.read()
    assert world.cloud.requests == []


async def test_removing_the_drive_drops_its_figure_at_once(world):
    await world.read()
    world.drive_status("unavailable")
    await world.read(after=60)
    assert world.usage() is None
    world.drive_status("active")
    await world.read(after=60)
    assert world.usage() == UsbUsage(42, False)


async def test_a_drive_reported_full_is_still_read(world):
    world.drive_status("memory_full")
    world.cloud.body = {"usb_storage_used": 100, "usb_storage_full": True}
    await world.read()
    assert world.usage() == UsbUsage(100, True)


@pytest.mark.parametrize("kind", [BlinkOwl, BlinkLotus])
def test_a_device_without_a_sync_module_has_no_drive(world, kind):
    device = kind(
        world.blink, "Mini", "200", {"id": SYNC_ID, "serial": "S1", "enabled": True}
    )
    device.sync_id = SYNC_ID
    assert homescreen_drive_status(world.blink, device) is None


@pytest.mark.parametrize(
    "homescreen",
    [None, {}, {"sync_modules": None}, {"sync_modules": ["x", {"id": 1}]}],
)
def test_a_homescreen_that_says_nothing_about_the_module(world, homescreen):
    world.blink.homescreen = homescreen
    assert homescreen_drive_status(world.blink, world.sync) is None


@pytest.mark.parametrize(
    ("body", "nearly_full"),
    [
        ({"usb_storage_used": 89.9}, False),
        ({"usb_storage_used": 90}, True),
        ({"usb_storage_used": 60, "usb_storage_full": True}, True),
        ({"usb_storage_used": 60, "usb_storage_full": "false"}, False),
    ],
)
async def test_what_counts_as_nearly_full(world, body, nearly_full):
    world.cloud.body = body
    await world.read()
    assert bool(world.unannounced()) is nearly_full
    assert world.usage().nearly_full is nearly_full


class Notices:
    """Acts as the app does: announce what is due, take down what has ended."""

    def __init__(self, world: World) -> None:
        self.world = world

    async def at(self, percent: int, *, full: bool = False) -> tuple[int, int]:
        world = self.world
        world.cloud.body = {"usb_storage_used": percent, "usb_storage_full": full}
        await world.read(after=15 * 60)
        warnings = world.unannounced()
        for warning in warnings:
            world.reader.announced(warning)
        ended = world.reader.ended()
        for sync_id in ended:
            world.reader.dismissed(sync_id)
        return len(warnings), len(ended)


async def test_each_episode_is_announced_once(world):
    notices = Notices(world)
    assert await notices.at(91) == (1, 0)
    assert await notices.at(97) == (0, 0)
    assert await notices.at(86) == (0, 0)
    assert await notices.at(92) == (0, 0)
    assert await notices.at(84) == (0, 1)
    assert await notices.at(84) == (0, 0)
    assert await notices.at(90) == (1, 0)


async def test_a_drive_that_fills_up_is_announced_again(world):
    notices = Notices(world)
    assert await notices.at(92) == (1, 0)
    assert await notices.at(100, full=True) == (1, 0)
    assert await notices.at(95) == (0, 0)
    assert await notices.at(100, full=True) == (0, 0)


async def test_a_notice_that_did_not_arrive_is_due_again(world):
    world.cloud.body = {"usb_storage_used": 95}
    await world.read()
    first = world.unannounced()
    [warning] = world.unannounced()
    assert first == [warning]
    assert warning == UsbWarning("Home", SYNC_ID, UsbUsage(95, False))


async def test_a_drive_that_fills_again_keeps_its_notice(world):
    world.cloud.body = {"usb_storage_used": 95}
    await world.read()
    [warning] = world.unannounced()
    world.reader.announced(warning)
    world.cloud.body = {"usb_storage_used": 10}
    await world.read(after=15 * 60)
    world.cloud.body = {"usb_storage_used": 96}
    await world.read(after=15 * 60)
    assert world.reader.ended() == set()


async def test_a_module_list_that_changes_during_a_read_does_not_raise(world):
    modules = {"Home": world.sync}
    world.cloud.during_request = lambda: modules.update(Shed=world.sync)
    await world.reader.refresh(world.blink, modules)
    assert world.usage() == UsbUsage(42, False)


async def test_one_broken_module_does_not_stop_the_others(world):
    broken = type("Broken", (), {"sync_id": SYNC_ID + 1})()
    world.blink.homescreen["sync_modules"].append(
        {"id": SYNC_ID + 1, "local_storage_status": "active"}
    )
    await world.reader.refresh(world.blink, {"Broken": broken, "Home": world.sync})
    assert world.usage() == UsbUsage(42, False)
