"""The Biometrics page's detection settings: the stored file, the API and the
way app.py applies them."""

from __future__ import annotations

import dataclasses
import json
import logging
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

from blink_downloader import detection_settings
from blink_downloader.app import BlinkClipDownloaderApp
from blink_downloader.config import AppConfig
from blink_downloader.detection_settings import (
    DetectionControls,
    DetectionSettings,
    SettingsError,
    effective,
    parse_changes,
    read_overrides,
    save_changes,
)
from blink_downloader.media_server import MediaServer
from blink_downloader.media_server.access_control import TOKEN_ROUTES

_URL = "/api/ai/detection-settings"


def _stored() -> Any:
    return json.loads(detection_settings.SETTINGS_FILE.read_text())


def _write(text: str) -> None:
    detection_settings.SETTINGS_FILE.write_text(text)


def test_the_defaults_come_from_the_add_on_options(base_config: AppConfig) -> None:
    config = dataclasses.replace(
        base_config,
        ai_face_recognition_ignore_unclear_faces=True,
        ai_routine_door_use_enabled=True,
        ai_min_confidence=0.7,
        ai_risk_alert_threshold=60,
    )
    assert DetectionSettings.from_config(config).as_dict() == {
        "face_bypass_enabled": True,
        "strict_stranger_check": True,
        "min_face_sightings": 1,
        "ignore_unclear_faces": True,
        "name_people_in_summaries": True,
        "routine_door_use": True,
        "alert_min_confidence": 0.7,
        "risk_alert_threshold": 60,
    }


def test_a_change_request_is_checked() -> None:
    changes = {
        "face_bypass_enabled": False,
        "min_face_sightings": 5,
        "alert_min_confidence": 1,
        "risk_alert_threshold": 0,
        "routine_door_use": None,
    }
    assert parse_changes(changes) == changes


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("made_up", True),
        ("face_bypass_enabled", 1),
        ("strict_stranger_check", "false"),
        ("min_face_sightings", 0),
        ("min_face_sightings", 6),
        ("min_face_sightings", True),
        ("min_face_sightings", 1.5),
        ("alert_min_confidence", 1.01),
        ("alert_min_confidence", float("nan")),
        ("alert_min_confidence", False),
        ("alert_min_confidence", "0.5"),
        ("risk_alert_threshold", -1),
        ("risk_alert_threshold", 101),
    ],
)
def test_a_bad_change_is_refused(name: str, value: Any) -> None:
    with pytest.raises(SettingsError) as raised:
        parse_changes({name: value})
    assert raised.value.setting == name


def test_nothing_saved_means_nothing_changed() -> None:
    assert read_overrides() == {}


def test_only_what_differs_from_the_options_is_kept() -> None:
    defaults = DetectionSettings()
    assert save_changes(
        defaults, {"strict_stranger_check": False, "risk_alert_threshold": 75}
    ) == {"strict_stranger_check": False}
    assert _stored() == {"strict_stranger_check": False}
    assert effective(defaults, read_overrides()).strict_stranger_check is False
    # Both ways of going back: the default value, or following the options.
    assert save_changes(defaults, {"strict_stranger_check": True}) == {}
    save_changes(defaults, {"min_face_sightings": 3})
    assert save_changes(defaults, {"min_face_sightings": None}) == {}
    assert not detection_settings.SETTINGS_FILE.with_suffix(".tmp").exists()


@pytest.mark.parametrize("text", ["{not json", "[1, 2]"])
def test_an_unreadable_file_clears_nothing(
    text: str, caplog: pytest.LogCaptureFixture
) -> None:
    """What it said about clearing clips is unknown, so nothing is cleared."""
    _write(text)
    with caplog.at_level(logging.ERROR, logger="blink_downloader"):
        overrides = read_overrides()
    settings = effective(DetectionSettings(routine_door_use=True), overrides)

    assert settings.face_bypass_enabled is False
    assert settings.strict_stranger_check is True
    assert settings.routine_door_use is False
    assert "turn clearing back on and save" in caplog.text


def test_saving_again_repairs_an_unreadable_file() -> None:
    _write("{not json")
    defaults = DetectionSettings()
    save_changes(defaults, {"face_bypass_enabled": True})

    assert effective(defaults, read_overrides()).face_bypass_enabled is True


def test_an_unusable_value_is_left_out_and_a_clearing_one_fails_closed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    _write(
        json.dumps(
            {
                "face_bypass_enabled": "yes",
                "min_face_sightings": 99,
                "risk_alert_threshold": 30,
                "from_a_later_release": 1,
            }
        )
    )
    with caplog.at_level(logging.WARNING, logger="blink_downloader"):
        overrides = read_overrides()

    assert overrides == {"face_bypass_enabled": False, "risk_alert_threshold": 30}
    assert "Ignoring an unusable value for min_face_sightings" in caplog.text


def test_a_file_that_cannot_be_written_is_reported(tmp_path) -> None:
    missing = tmp_path / "no-such-folder" / "detection_settings.json"
    with (
        patch.object(detection_settings, "SETTINGS_FILE", missing),
        pytest.raises(OSError),
    ):
        save_changes(DetectionSettings(), {"face_bypass_enabled": False})


# ----------------------------------------------------------------------
# The API
# ----------------------------------------------------------------------


def _server(**kwargs: Any) -> MediaServer:
    return MediaServer(db=MagicMock(), port=0, **kwargs)


@pytest.fixture
async def applied() -> list[DetectionSettings]:
    return []


@pytest.fixture
async def client(applied: list[DetectionSettings]) -> AsyncIterator[TestClient]:
    controls = DetectionControls(
        DetectionSettings(risk_alert_threshold=60),
        applied.append,
        ["ai_security_events_enabled"],
        True,
    )
    server = _server(detection=controls, face_recognition_enabled=True)
    async with TestClient(TestServer(server._build_app())) as test_client:
        yield test_client


async def test_the_settings_can_be_read(client: TestClient) -> None:
    response = await client.get(_URL)

    assert response.status == 200
    body = await response.json()
    assert body["settings"]["risk_alert_threshold"] == 60
    assert body["defaults"] == body["settings"]
    assert body["changed"] == []
    assert body["max_face_sightings"] == 5
    assert body["face_recognition_enabled"] is True
    assert body["analysis_enabled"] is False
    assert body["object_detection_enabled"] is True
    assert body["routine_door_blockers"] == ["ai_security_events_enabled"]


async def test_a_change_is_saved_and_applied(
    client: TestClient, applied: list[DetectionSettings]
) -> None:
    response = await client.put(
        _URL, json={"face_bypass_enabled": False, "risk_alert_threshold": 80}
    )

    assert response.status == 200
    body = await response.json()
    assert body["changed"] == ["face_bypass_enabled", "risk_alert_threshold"]
    assert body["defaults"]["risk_alert_threshold"] == 60
    assert applied == [
        DetectionSettings(face_bypass_enabled=False, risk_alert_threshold=80)
    ]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"risk_alert_threshold": 200}, "risk_alert_threshold must be a whole"),
        ({"<script>": True}, "Unknown setting"),
        ([1], "Invalid JSON"),
    ],
)
async def test_a_bad_request_changes_nothing(
    client: TestClient,
    applied: list[DetectionSettings],
    body: Any,
    message: str,
) -> None:
    response = await client.put(_URL, json=body)

    assert response.status == 400
    text = await response.text()
    assert message.lower() in text.lower()
    assert "<script>" not in text
    assert applied == []
    assert read_overrides() == {}


async def test_a_failed_save_applies_nothing(
    client: TestClient, applied: list[DetectionSettings]
) -> None:
    with patch(
        "blink_downloader.media_server.detection_settings.save_changes",
        side_effect=OSError("read-only"),
    ):
        response = await client.put(_URL, json={"face_bypass_enabled": False})

    assert response.status == 500
    assert applied == []


async def test_a_server_without_controls_still_answers() -> None:
    server = _server(face_ignore_unclear=True)
    async with TestClient(TestServer(server._build_app())) as client:
        response = await client.put(_URL, json={"min_face_sightings": 2})
        body = await response.json()

    assert body["settings"]["ignore_unclear_faces"] is True
    assert body["settings"]["min_face_sightings"] == 2
    assert body["object_detection_enabled"] is False


def test_the_access_token_never_reaches_the_settings() -> None:
    assert not any("detection-settings" in str(route) for route in TOKEN_ROUTES)


# ----------------------------------------------------------------------
# app.py
# ----------------------------------------------------------------------


def _app(base_config: AppConfig, **options: Any) -> tuple[Any, MagicMock]:
    config = dataclasses.replace(
        base_config,
        ai_analysis_enabled=True,
        ollama_url="http://localhost:11434",
        **options,
    )
    analyzer = MagicMock()
    with patch("blink_downloader.app.create_analyzer", return_value=analyzer):
        return BlinkClipDownloaderApp(config), analyzer


def test_the_saved_settings_apply_from_the_start(base_config: AppConfig) -> None:
    save_changes(
        DetectionSettings.from_config(base_config),
        {"face_bypass_enabled": False, "alert_min_confidence": 0.9},
    )
    app, analyzer = _app(base_config)

    settings = analyzer.apply_detection_settings.call_args.args[0]
    assert settings.face_bypass_enabled is False
    assert app._analysis_queue.min_confidence == pytest.approx(0.9)
    assert app._camera_entities._options.min_confidence == pytest.approx(0.9)


def test_a_change_from_the_web_ui_reaches_everything_that_acts_on_it(
    base_config: AppConfig,
) -> None:
    app, analyzer = _app(base_config)
    app._media_server._detection.apply(
        DetectionSettings(strict_stranger_check=False, alert_min_confidence=0.2)
    )

    settings = analyzer.apply_detection_settings.call_args.args[0]
    assert settings.strict_stranger_check is False
    assert app._analysis_queue.min_confidence == pytest.approx(0.2)
    assert app._camera_entities._options.min_confidence == pytest.approx(0.2)


def test_a_change_without_analysis_is_still_accepted(base_config: AppConfig) -> None:
    app = BlinkClipDownloaderApp(base_config)
    app._media_server._detection.apply(DetectionSettings(alert_min_confidence=0.2))

    assert app._camera_entities._options.min_confidence == pytest.approx(0.2)


@pytest.mark.parametrize("configured", [False, True])
def test_routine_door_use_stays_off_where_it_cannot_work(
    base_config: AppConfig, configured: bool, caplog: pytest.LogCaptureFixture
) -> None:
    app, analyzer = _app(base_config, ai_routine_door_use_enabled=configured)
    with caplog.at_level(logging.WARNING, logger="blink_downloader.app"):
        app._media_server._detection.apply(DetectionSettings(routine_door_use=True))

    settings = analyzer.apply_detection_settings.call_args.args[0]
    assert settings.routine_door_use is False
    # With the option itself on, start-up already said why.
    assert ("switched on from the Biometrics page" in caplog.text) is not configured


def test_routine_door_use_can_be_switched_on_where_it_works(
    base_config: AppConfig,
) -> None:
    app, analyzer = _app(base_config, ai_enhanced_detection_enabled=True)
    app._media_server._detection.apply(DetectionSettings(routine_door_use=True))

    settings = analyzer.apply_detection_settings.call_args.args[0]
    assert settings.routine_door_use is True
