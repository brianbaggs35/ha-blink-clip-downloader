"""Home Assistant's people, as the alert rules read them."""

from __future__ import annotations

from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer

from blink_downloader.alert_rules import Person
from blink_downloader.ha_core import HACoreClient


async def _people(body: Any, status: int = 200) -> list[Person] | None:
    async def states(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer token"
        return web.json_response(body, status=status)

    app = web.Application()
    app.router.add_get("/states", states)
    async with TestServer(app) as server:
        client = HACoreClient("token", str(server.make_url("")).rstrip("/"))
        try:
            return await client.people()
        finally:
            await client.close()


async def test_only_people_are_read_sorted_by_name() -> None:
    people = await _people(
        [
            {"entity_id": "light.porch", "state": "on"},
            {
                "entity_id": "person.zed",
                "state": "not_home",
                "attributes": {"friendly_name": "zed"},
            },
            {
                "entity_id": "person.ann",
                "state": "home",
                "attributes": {"friendly_name": "Ann"},
            },
            {"entity_id": "person.max", "state": "Work", "attributes": None},
            "noise",
        ]
    )

    assert people == [
        Person("person.ann", "Ann", "home"),
        Person("person.max", "person.max", "Work"),
        Person("person.zed", "zed", "not_home"),
    ]


async def test_no_answer_is_not_an_empty_list() -> None:
    assert await _people([], status=500) is None
    assert await _people({"message": "nope"}) is None
    assert await HACoreClient("").people() is None
