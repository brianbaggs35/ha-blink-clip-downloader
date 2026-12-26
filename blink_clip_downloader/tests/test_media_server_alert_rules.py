"""The Settings tab's alert rule and mute endpoints."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

from blink_downloader.alert_rules import AlertRules, Person
from blink_downloader.media_server import MediaServer
from blink_downloader.media_server.access_control import TOKEN_ROUTES

RULES = "/api/settings/alert-rules"
MUTES = "/api/settings/alert-mutes"


def _db(*cameras: str) -> MagicMock:
    db = MagicMock()
    db.get_camera_stats = AsyncMock(return_value=[{"camera": c} for c in cameras])
    return db


@contextlib.asynccontextmanager
async def _client(**kwargs: Any) -> AsyncIterator[TestClient]:
    kwargs.setdefault("db", _db())
    server = MediaServer(port=0, **kwargs)
    async with TestClient(TestServer(server._build_app())) as client:
        yield client


def _service(people: list[Person] | None = None) -> AlertRules:
    return AlertRules(people=AsyncMock(return_value=people), severity_available=True)


async def test_the_view_holds_everything_the_tab_shows() -> None:
    service = _service([Person("person.sam", "Sam", "home")])
    service.mute("Porch", 60)
    dispatcher = MagicMock(enabled_channels=["mobile"], offers_phone_buttons=True)

    async with _client(
        alert_rules=service,
        notification_dispatcher=dispatcher,
        list_camera_names=lambda: ["porch", "Garage"],
    ) as client:
        body = await (await client.get(RULES)).json()

    assert body["available"] is True
    assert body["cameras"] == ["Garage", "porch"]
    assert body["people"] == [
        {"entity_id": "person.sam", "name": "Sam", "state": "home"}
    ]
    assert body["rules"]["default"]["critical_always"] is True
    assert body["load_failed"] is False
    assert [m["camera"] for m in body["mutes"]] == ["Porch"]
    assert body["held"] == []
    assert body["severity_available"] is True
    assert body["alerts_configured"] is True
    assert body["mute_button"] is True
    assert len(body["clock"]["now"]) == 5


async def test_without_live_cameras_the_library_and_the_rules_name_them() -> None:
    async with _client(alert_rules=_service(), db=_db("Yard")) as client:
        saved = await client.put(RULES, json={"cameras": {"Attic": {}}})
        body = await saved.json()

    assert body["cameras"] == ["Attic", "Yard"]
    assert body["people"] is None
    assert body["alerts_configured"] is False
    assert body["mute_button"] is False


async def test_saving_replaces_the_rules() -> None:
    service = _service()

    async with _client(alert_rules=service) as client:
        response = await client.put(
            RULES, json={"default": {"away_only": True}, "people": ["person.sam"]}
        )
        body = await response.json()

    assert response.status == 200
    assert body["rules"]["default"]["away_only"] is True
    assert service.load()[0].people == ("person.sam",)


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        ({"default": {"min_severity": "routine"}}, "Choose a minimum severity"),
        ({"people": ["light.porch"]}, "Choose people from the list"),
    ],
)
async def test_rules_it_cannot_use_are_refused(data: dict, reason: str) -> None:
    async with _client(alert_rules=_service()) as client:
        response = await client.put(RULES, json=data)

        assert response.status == 400
        assert reason in await response.text()


async def test_a_save_that_fails_says_so() -> None:
    async with _client(alert_rules=_service()) as client:
        with patch("os.replace", side_effect=OSError("full")):
            rules = await client.put(RULES, json={})
            mute = await client.put(MUTES, json={"minutes": 60})

    assert rules.status == 500
    assert mute.status == 500


async def test_muting_and_unmuting() -> None:
    async with _client(alert_rules=_service()) as client:
        muted = await (
            await client.put(MUTES, json={"camera": "Porch", "minutes": 60})
        ).json()
        everything = await (await client.put(MUTES, json={"minutes": 5})).json()
        read = await (await client.get(MUTES)).json()
        cleared = await (
            await client.put(MUTES, json={"camera": "Porch", "minutes": 0})
        ).json()

    assert [m["camera"] for m in muted["mutes"]] == ["Porch"]
    assert [m["camera"] for m in everything["mutes"]] == ["", "Porch"]
    assert read == everything
    assert [m["camera"] for m in cleared["mutes"]] == [""]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"minutes": "60"},
        {"minutes": True},
        {"minutes": -1},
        {"minutes": 1441},
        {"minutes": 1.5},
        {"minutes": 5, "camera": 3},
        {"minutes": 5, "camera": "x" * 101},
    ],
)
async def test_a_mute_it_cannot_use_is_refused(body: dict) -> None:
    async with _client(alert_rules=_service()) as client:
        response = await client.put(MUTES, json=body)

    assert response.status == 400


async def test_without_the_service_nothing_is_offered() -> None:
    async with _client() as client:
        view = await (await client.get(RULES)).json()
        mutes = await (await client.get(MUTES)).json()
        rules_put = await client.put(RULES, json={})
        mute_put = await client.put(MUTES, json={"minutes": 5})

    assert view == {"available": False}
    assert mutes == {"mutes": []}
    assert rules_put.status == 503
    assert mute_put.status == 503


def test_the_access_token_does_not_open_them() -> None:
    assert not any("/api/settings/" in str(route) for route in TOKEN_ROUTES)
