"""The incident view's endpoint and the Settings tab's incident settings."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

from blink_downloader import incidents
from blink_downloader.analyzer import AnalysisResult
from blink_downloader.database import ClipDatabase
from blink_downloader.media_server import MediaServer, security_events
from blink_downloader.media_server.access_control import TOKEN_ROUTES

SETTINGS = "/api/settings/incidents"
LIST = "/api/security/incidents"


@contextlib.asynccontextmanager
async def _client(**kwargs: Any) -> AsyncIterator[TestClient]:
    kwargs.setdefault("db", MagicMock())
    server = MediaServer(port=0, **kwargs)
    async with TestClient(TestServer(server._build_app())) as client:
        yield client


async def test_the_settings_are_shown_and_saved() -> None:
    dispatcher = MagicMock(enabled_channels=["mobile"])
    async with _client(notification_dispatcher=dispatcher) as client:
        before = await (await client.get(SETTINGS)).json()
        saved = await client.put(
            SETTINGS, json={"enabled": False, "gap_minutes": 5, "max_minutes": 60}
        )
        after = await (await client.get(SETTINGS)).json()

    assert before == {
        "settings": {"enabled": True, "gap_minutes": 3, "max_minutes": 30},
        "load_failed": False,
        "alerts_configured": True,
    }
    assert saved.status == 200
    assert after["settings"] == {
        "enabled": False,
        "gap_minutes": 5,
        "max_minutes": 60,
    }


async def test_without_alert_channels_the_settings_say_so() -> None:
    async with _client() as client:
        body = await (await client.get(SETTINGS)).json()
    assert body["alerts_configured"] is False


async def test_unusable_settings_are_refused_with_the_reason() -> None:
    async with _client() as client:
        refused = await client.put(SETTINGS, json={"gap_minutes": 99})
        text = await refused.text()
    assert refused.status == 400
    assert text.startswith("Choose whole minutes")
    assert not incidents.SETTINGS_FILE.exists()


async def test_settings_that_cannot_be_written_are_reported() -> None:
    async with _client() as client:
        with patch("os.replace", side_effect=OSError("disk full")):
            failed = await client.put(SETTINGS, json={})
    assert failed.status == 500


def test_the_access_token_opens_neither_endpoint() -> None:
    paths = {path for _method, path in TOKEN_ROUTES}
    assert SETTINGS not in paths
    assert LIST not in paths


async def _seed(db: ClipDatabase) -> None:
    clips = [
        ("a", "Front", "2026-12-26T12:00:00+00:00", True, "suspicious"),
        ("b", "Back", "2026-12-26T12:01:00+00:00", True, "critical"),
        ("c", "Front", "2026-12-26T14:00:00+00:00", True, "suspicious"),
        ("quiet", "Front", "2026-12-26T12:02:00+00:00", False, "routine"),
    ]
    for clip_id, camera, when, suspicious, severity in clips:
        await db.add_clip({"id": clip_id, "camera": camera, "timestamp": when})
        await db.save_analysis(
            AnalysisResult(
                clip_id=clip_id,
                camera=camera,
                model="test",
                response_text="",
                is_suspicious=suspicious,
                confidence=0.9,
                summary=f"{clip_id} happened",
                frame_count=1,
                analysis_duration=1.0,
                analyzed_at=when,
                severity=severity,
                risk_score=60.0,
            )
        )


async def test_suspicious_clips_are_listed_as_incidents(db: ClipDatabase) -> None:
    await _seed(db)
    async with _client(db=db) as client:
        body = await (await client.get(LIST)).json()
        second = await (await client.get(f"{LIST}?limit=1&offset=1")).json()
        back = await (await client.get(f"{LIST}?camera=Back&period=nonsense")).json()
        worst = await (await client.get(f"{LIST}?severity=critical")).json()

    assert (body["total"], body["truncated"]) == (2, False)
    newest, oldest = body["incidents"]
    assert [c["clip_id"] for c in newest["clips"]] == ["c"]
    assert [c["clip_id"] for c in oldest["clips"]] == ["a", "b"]
    assert oldest["severity"] == "critical"
    assert oldest["clips"][0]["summary"] == "a happened"
    assert [i["id"] for i in second["incidents"]] == ["a"]
    assert [i["id"] for i in back["incidents"]] == ["a"]
    assert [i["id"] for i in worst["incidents"]] == ["a"]


async def test_the_period_limits_which_clips_are_grouped(db: ClipDatabase) -> None:
    await _seed(db)
    with_period = AsyncMock(wraps=db.get_incident_clips)
    async with _client(db=db) as client:
        with patch.object(db, "get_incident_clips", with_period):
            response = await client.get(f"{LIST}?period=week")
    assert response.status == 200
    with_period.assert_awaited_once_with("week", 2001)


async def test_the_list_says_when_older_clips_were_left_out(
    db: ClipDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed(db)
    monkeypatch.setattr(security_events, "_INCIDENT_CLIP_LIMIT", 2)
    async with _client(db=db) as client:
        body = await (await client.get(LIST)).json()

    assert body["truncated"] is True
    assert [i["id"] for i in body["incidents"]] == ["c", "b"]
