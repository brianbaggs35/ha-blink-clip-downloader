"""How the app, its settings and the downloader feed the camera entities."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from blink_downloader.app import BlinkClipDownloaderApp
from blink_downloader.config import _parse_config
from blink_downloader.downloader import BlinkDownloader
from blink_downloader.e2e_fixtures import E2EFixtures


@pytest.fixture
def app(base_config: Any) -> BlinkClipDownloaderApp:
    return BlinkClipDownloaderApp(base_config)


async def test_an_analyzed_clip_reaches_the_event_and_the_entities(
    app: BlinkClipDownloaderApp,
) -> None:
    app._ha_entities.fire_clip_analyzed = AsyncMock()
    app._camera_entities.record_analysis = AsyncMock()
    result, clip = MagicMock(), {"id": "1"}

    await app._on_clip_analyzed(result, clip)

    app._ha_entities.fire_clip_analyzed.assert_awaited_once_with(result, clip)
    app._camera_entities.record_analysis.assert_awaited_once_with(result, clip)


async def test_what_the_entities_read_comes_from_the_running_parts(
    app: BlinkClipDownloaderApp,
) -> None:
    app._downloader = MagicMock()
    app._downloader.auth_state = "connected"
    app._downloader.clip_list_ok = None
    app._downloader.list_camera_names = MagicMock(return_value=["Front Door"])
    app._config.camera_filter = ["Front Door"]
    app._db.get_queue_counts = AsyncMock(return_value={"pending": 1})
    app._db.get_effective_confidence_threshold = AsyncMock(return_value=0.7)
    app._db.get_feedback_for_clip = AsyncMock(return_value=None)
    app._db.list_face_enrollments = AsyncMock(return_value=[{"name": "Riley"}])
    sources = app._build_camera_entities(app._config)._sources

    assert sources.list_cameras() == ["Front Door"]
    assert sources.camera_filter() == ["Front Door"]
    assert sources.current_name("Porch") == "Porch"
    assert await sources.queue_counts() == {"pending": 1}
    assert await sources.confidence_threshold("Front Door", 0.5) == 0.7
    assert await sources.enrolled_names() == ["Riley"]
    assert await sources.feedback("7") is None
    app._db.get_feedback_for_clip.assert_awaited_once_with("7")


@pytest.mark.parametrize(
    ("auth_state", "clip_list_ok", "connected"),
    [
        ("connected", None, True),
        ("connected", True, True),
        ("connected", False, False),
        ("needs_2fa", True, False),
    ],
)
async def test_connected_means_signed_in_and_blink_answering(
    app: BlinkClipDownloaderApp,
    auth_state: str,
    clip_list_ok: bool | None,
    connected: bool,
) -> None:
    app._downloader = MagicMock()
    app._downloader.auth_state = auth_state
    app._downloader.clip_list_ok = clip_list_ok
    sources = app._build_camera_entities(app._config)._sources

    assert sources.connected() is connected


async def test_the_ci_fixtures_stand_in_for_blink(
    app: BlinkClipDownloaderApp,
) -> None:
    app._e2e_fixtures = E2EFixtures()
    sources = app._build_camera_entities(app._config)._sources

    assert list(sources.list_cameras()) == E2EFixtures.list_camera_names()
    assert sources.connected() is (
        app._e2e_fixtures.auth.status()["state"] == "connected"
    )


@pytest.mark.parametrize(("token", "started"), [("token", True), ("", False)])
async def test_the_entities_run_only_inside_home_assistant(
    base_config: Any, token: str, started: bool
) -> None:
    base_config.supervisor_token = token
    base_config.enable_library_db = False
    base_config.enable_media_server = False
    app = BlinkClipDownloaderApp(base_config)
    app._storage.ensure_directory = MagicMock()
    app._camera_entities.run = AsyncMock()
    # Ends run() as a shutdown during sign-in would.
    app._connect_with_retry = AsyncMock(return_value=False)
    app._shutdown = AsyncMock()

    await app.run()

    assert app._camera_entities.run.called is started
    for task in app._bg_tasks:
        await task


async def test_a_renamed_camera_renames_its_entities(
    app: BlinkClipDownloaderApp,
) -> None:
    app._db.rename_camera = AsyncMock()
    app._media_server.rename_camera = AsyncMock()
    app._live_view.rename_camera = AsyncMock()
    app._camera_entities.rename_camera = AsyncMock()

    await app._handle_camera_renamed("Porch", "Front Door")

    app._camera_entities.rename_camera.assert_awaited_once_with("Porch", "Front Door")


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({}, (True, 10, False)),
        (
            {
                "ha_camera_entities": False,
                "ha_suspicious_minutes": 30,
                "ha_entity_names": True,
            },
            (False, 30, True),
        ),
        ({"ha_suspicious_minutes": 0}, (True, 10, False)),
        ({"ha_suspicious_minutes": -5}, (True, 1, False)),
        ({"ha_suspicious_minutes": 99999}, (True, 1440, False)),
    ],
)
def test_the_entity_settings_are_read(
    data: dict[str, Any], expected: tuple[bool, int, bool]
) -> None:
    config = _parse_config({"username": "u", "password": "p", **data})

    actual = (
        config.ha_camera_entities,
        config.ha_suspicious_minutes,
        config.ha_entity_names,
    )
    assert actual == expected


@pytest.mark.parametrize("answers", [True, False])
async def test_the_downloader_says_whether_blink_answered(
    base_config: Any, answers: bool
) -> None:
    downloader = BlinkDownloader(base_config, MagicMock(), MagicMock())
    downloader._blink = MagicMock()
    assert downloader.clip_list_ok is None
    request = AsyncMock(return_value={"media": [], "pagination_key": None})
    if not answers:
        request.side_effect = RuntimeError("boom")

    with patch("blink_downloader.clip_list.blink_api.request_clips", request):
        await downloader._fetch_clip_list(datetime.now(UTC) - timedelta(hours=1))

    assert downloader.clip_list_ok is answers
