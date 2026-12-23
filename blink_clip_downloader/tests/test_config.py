"""Tests for blink_downloader.config."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
import yaml

from blink_downloader.config import (
    MEDIA_SERVER_PORT,
    AppConfig,
    _bounded_int,
    _parse_config,
    _sanitize_for_log,
    load_config,
)

# ---------------------------------------------------------------------------
# Default ai_prompt content
# ---------------------------------------------------------------------------


def test_default_ai_prompt_treats_leaving_home_as_routine():
    """A resident opening the front door and stepping out to leave (work,
    trash, walking to the car) must be covered by an explicit NOT SUSPICIOUS
    carve-out, symmetric with the existing "opening it... and going inside"
    rule — otherwise only entering the house is treated as routine and
    ordinary departures get flagged as suspicious."""
    prompt = AppConfig.ai_prompt
    assert "going inside" in prompt
    assert "stepping out to leave" in prompt


def test_default_ai_prompt_distinguishes_impact_from_mere_presence():
    """Lawn equipment/wind-blown debris merely being near a vehicle is
    routine, but an object actually striking/damaging it must still be
    flagged even with no person at fault — two opposite verdicts for the
    same "object near vehicle" trigger, disambiguated by contact/impact."""
    prompt = AppConfig.ai_prompt
    assert "with no visible impact on the vehicle" in prompt
    assert "visibly strikes a vehicle with force" in prompt
    assert "risks damaging a protected asset is worth reporting" in prompt


def test_default_ai_prompt_flags_animal_contact_with_vehicle():
    prompt = AppConfig.ai_prompt
    assert "urinates/defecates on a vehicle" in prompt


def test_default_ai_prompt_matches_config_yaml_default():
    """config.yaml's options.ai_prompt (what a fresh install actually gets)
    must stay in sync with this Python-level default — a stale, weaker
    config.yaml default would silently under-detect for every new install
    that doesn't hand-edit the AI prompt before first use."""
    import yaml

    yaml_path = Path(__file__).resolve().parent.parent / "config.yaml"
    with yaml_path.open() as f:
        manifest = yaml.safe_load(f)

    assert manifest["options"]["ai_prompt"] == AppConfig.ai_prompt


# ---------------------------------------------------------------------------
# _parse_config
# ---------------------------------------------------------------------------


def test_minimal_valid_config():
    cfg = _parse_config({"username": "u@x.com", "password": "secret"})
    assert cfg.username == "u@x.com"
    assert cfg.password == "secret"
    assert cfg.poll_interval == 300
    assert cfg.retention_days == 30
    assert cfg.log_level == "info"
    assert cfg.camera_filter == []


def test_full_config(tmp_path):
    data = {
        "username": "user@example.com",
        "password": "p@ssw0rd",
        "download_path": str(tmp_path),
        "poll_interval": 120,
        "retention_days": 7,
        "max_storage_gb": 5.0,
        "camera_filter": ["Front Door", "Backyard"],
        "motion_only": True,
        "time_window_start": "22:00",
        "time_window_end": "06:00",
        "download_thumbnails": True,
        "concurrent_downloads": 4,
        "retry_attempts": 5,
        "notify_ha": False,
        "ha_notification_title": "My Title",
        "webhook_url": "https://hooks.example.com/blink",
        "create_clip_manifest": False,
        "log_level": "debug",
        "max_clips_per_poll": 200,
        "organize_by_camera": False,
        "organize_by_date": False,
        "filename_format": "{id}_{camera}",
    }
    cfg = _parse_config(data)
    assert cfg.poll_interval == 120
    assert cfg.retention_days == 7
    assert cfg.camera_filter == ["Front Door", "Backyard"]
    assert cfg.motion_only is True
    assert cfg.time_window_start == "22:00"
    assert cfg.download_thumbnails is True
    assert cfg.concurrent_downloads == 4
    assert cfg.webhook_url == "https://hooks.example.com/blink"
    assert cfg.organize_by_camera is False
    assert cfg.filename_format == "{id}_{camera}"


def test_missing_username_raises():
    with pytest.raises(ValueError, match="username"):
        _parse_config({"password": "p"})


def test_empty_username_raises():
    with pytest.raises(ValueError, match="username"):
        _parse_config({"username": "  ", "password": "p"})


def test_missing_password_raises():
    with pytest.raises(ValueError, match="password"):
        _parse_config({"username": "u"})


def test_poll_interval_too_low():
    with pytest.raises(ValueError, match="poll_interval"):
        _parse_config({"username": "u", "password": "p", "poll_interval": 5})


def test_poll_interval_too_high():
    with pytest.raises(ValueError, match="poll_interval"):
        _parse_config({"username": "u", "password": "p", "poll_interval": 9999})


def test_retention_days_negative():
    with pytest.raises(ValueError, match="retention_days"):
        _parse_config({"username": "u", "password": "p", "retention_days": -1})


def test_max_clips_out_of_range():
    with pytest.raises(ValueError, match="max_clips_per_poll"):
        _parse_config({"username": "u", "password": "p", "max_clips_per_poll": 0})


def test_unknown_log_level_defaults_to_info():
    cfg = _parse_config({"username": "u", "password": "p", "log_level": "verbose"})
    assert cfg.log_level == "info"


# ---------------------------------------------------------------------------
# _sanitize_for_log — CR/LF log injection (CWE-117)
# ---------------------------------------------------------------------------


def test_sanitize_for_log_strips_newlines_and_carriage_returns():
    assert _sanitize_for_log("evil\nfake log line\r\n") == "evilfake log line"


def test_sanitize_for_log_leaves_ordinary_values_unchanged():
    assert _sanitize_for_log("moondream_cloud") == "moondream_cloud"


def test_unknown_log_level_with_embedded_newline_is_sanitized_in_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level("WARNING"):
        cfg = _parse_config(
            {"username": "u", "password": "p", "log_level": "verbose\nFAKE LINE"}
        )
    assert cfg.log_level == "info"
    # The embedded newline must not have survived into the log record --
    # otherwise it could forge what looks like a second, fake log line.
    # (log_level is lowercased before this warning, hence "fake line".)
    assert "'verbosefake line'" in caplog.text


def test_unknown_ai_escalation_provider_with_embedded_newline_is_sanitized(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level("WARNING"):
        cfg = _parse_config(
            {
                "username": "u",
                "password": "p",
                "ai_escalation_enabled": True,
                "ai_escalation_provider": "not-real\nFAKE LINE",
            }
        )
    assert cfg.ai_escalation_provider == ""
    # (ai_escalation_provider is lowercased before this warning, hence
    # "fake line".)
    assert "'not-realfake line'" in caplog.text


def test_camera_filter_strips_whitespace():
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "camera_filter": ["  Front Door  ", " Backyard "],
        }
    )
    assert cfg.camera_filter == ["Front Door", "Backyard"]


def test_camera_filter_skips_empty_strings():
    cfg = _parse_config(
        {"username": "u", "password": "p", "camera_filter": ["", "  ", "Cam1"]}
    )
    assert cfg.camera_filter == ["Cam1"]


def test_concurrent_downloads_clamped():
    cfg = _parse_config({"username": "u", "password": "p", "concurrent_downloads": 999})
    assert cfg.concurrent_downloads == 10


def test_retry_delay_clamped_to_upper_bound():
    """Regression test: retry_delay previously had only a floor, unlike
    every sibling numeric option (concurrent_downloads, retry_attempts,
    ai_frame_interval, smtp_port), so a typo'd huge value would stall every
    failed-download retry indefinitely."""
    cfg = _parse_config({"username": "u", "password": "p", "retry_delay": 99999})
    assert cfg.retry_delay == 300.0


def test_retry_delay_floor_still_applies():
    cfg = _parse_config({"username": "u", "password": "p", "retry_delay": -5})
    assert cfg.retry_delay == 0.0


def test_fast_poll_duration_clamped_to_upper_bound():
    """Regression test: fast_poll_duration previously had only a floor,
    unlike its sibling fast_poll_interval/post_motion_delay (and unlike its
    own config.yaml schema, which already declares int(10,3600)) — a
    typo'd huge value would leave the add-on polling Blink at the aggressive
    fast_poll_interval rate indefinitely after a single motion event."""
    cfg = _parse_config({"username": "u", "password": "p", "fast_poll_duration": 99999})
    assert cfg.fast_poll_duration == 3600


def test_fast_poll_duration_floor_still_applies():
    cfg = _parse_config({"username": "u", "password": "p", "fast_poll_duration": 1})
    assert cfg.fast_poll_duration == 10


@pytest.mark.parametrize("saved", [None, 8099, "8099"])
def test_media_server_port_is_8099_without_a_warning(caplog, saved):
    extra = {} if saved is None else {"media_server_port": saved}
    with caplog.at_level(logging.WARNING):
        cfg = _parse_config({"username": "u", "password": "p", **extra})

    assert cfg.media_server_port == MEDIA_SERVER_PORT == 8099
    assert "media_server_port" not in caplog.text


@pytest.mark.parametrize("saved", [9000, 80, "not a port\nFORGED"])
def test_a_saved_media_server_port_is_ignored_with_a_warning(caplog, saved):
    """Any other port left the sidebar panel with nothing behind it."""
    with caplog.at_level(logging.WARNING):
        cfg = _parse_config(
            {"username": "u", "password": "p", "media_server_port": saved}
        )

    assert cfg.media_server_port == 8099
    [record] = [r for r in caplog.records if "media_server_port" in r.getMessage()]
    message = record.getMessage()
    assert "deprecated and ignored" in message
    assert "under Network" in message
    assert "\n" not in message


def test_the_listening_port_is_the_one_supervisor_forwards_to():
    """Ingress uses ingress_port (8099 when unset) and the port mapping names
    the same container port; the web server has to be on it."""
    manifest = yaml.safe_load(
        (Path(__file__).parent.parent / "config.yaml").read_text(encoding="utf-8")
    )

    assert manifest.get("ingress_port", 8099) == MEDIA_SERVER_PORT
    assert f"{MEDIA_SERVER_PORT}/tcp" in manifest["ports"]
    assert "media_server_port" not in manifest["options"]
    assert manifest["schema"]["media_server_port"].endswith("?")


def test_download_path_as_path_object(tmp_path):
    cfg = _parse_config(
        {"username": "u", "password": "p", "download_path": str(tmp_path)}
    )
    assert isinstance(cfg.download_path, Path)


def _download_path(value: str) -> Path:
    data = {"username": "u", "password": "p", "download_path": value}
    return _parse_config(data).download_path


@pytest.mark.parametrize(
    "value", ["/share", "/share/", "/media", "/config", "//share", "/share/x/.."]
)
def test_download_path_that_is_a_share_root_warns(value, caplog):
    with caplog.at_level(logging.WARNING, logger="blink_downloader.config"):
        assert _download_path(value) == Path(value)
    assert "is the whole" in caplog.text


@pytest.mark.parametrize(
    "value",
    ["", "clips", "/", "//", "/data", "/etc", "/usr/share/x", "/share/../etc", "/ssl"],
)
def test_download_path_refuses_system_folders(value, caplog):
    with caplog.at_level(logging.ERROR, logger="blink_downloader.config"):
        assert _download_path(value) == Path("/share/blink-clips")
    assert "using /share/blink-clips instead" in caplog.text


@pytest.mark.parametrize("value", ["/share/blink-clips", "/media/blink", "/etcetera"])
def test_download_path_ordinary_folder_is_used_quietly(value, caplog):
    with caplog.at_level(logging.WARNING, logger="blink_downloader.config"):
        assert _download_path(value) == Path(value)
    assert "download_path" not in caplog.text


# ---------------------------------------------------------------------------
# load_config
# ---------------------------------------------------------------------------


def test_load_config_from_file(options_file):
    cfg = load_config(options_file)
    assert cfg.username == "user@test.com"
    assert cfg.poll_interval == 120


def test_load_config_missing_file():
    with pytest.raises(FileNotFoundError):
        load_config(Path("/nonexistent/options.json"))


def test_load_config_invalid_json(tmp_path):
    bad_file = tmp_path / "options.json"
    bad_file.write_text("{not valid json}")
    with pytest.raises(json.JSONDecodeError):
        load_config(bad_file)


def test_post_motion_delay_default():
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.post_motion_delay == 30


def test_post_motion_delay_clamped_to_min():
    cfg = _parse_config({"username": "u", "password": "p", "post_motion_delay": 1})
    assert cfg.post_motion_delay == 5


def test_post_motion_delay_clamped_to_max():
    cfg = _parse_config({"username": "u", "password": "p", "post_motion_delay": 9999})
    assert cfg.post_motion_delay == 300


def test_post_motion_delay_custom():
    cfg = _parse_config({"username": "u", "password": "p", "post_motion_delay": 60})
    assert cfg.post_motion_delay == 60


# ---------------------------------------------------------------------------
# startup_error field
# ---------------------------------------------------------------------------


def test_startup_error_defaults_to_empty_string():
    """startup_error is empty on a successfully parsed config."""
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.startup_error == ""


def test_appconfig_startup_error_can_be_set_directly():
    """AppConfig can be constructed with startup_error for web-only mode."""
    from blink_downloader.config import AppConfig

    cfg = AppConfig(username="", password="", startup_error="options.json not found")
    assert cfg.startup_error == "options.json not found"
    assert cfg.username == ""


# ---------------------------------------------------------------------------
# download_local_storage (v2.5.5)
# ---------------------------------------------------------------------------


def test_download_local_storage_defaults_to_false():
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.download_local_storage is False


def test_download_local_storage_can_be_enabled():
    cfg = _parse_config(
        {"username": "u", "password": "p", "download_local_storage": True}
    )
    assert cfg.download_local_storage is True


def test_download_thumbnails_defaults_to_true():
    """Required for the Vehicles tab's car-zone picker and Biometrics'
    clip-browsing strip — on by default so both work out of the box."""
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.download_thumbnails is True


def test_download_thumbnails_can_be_disabled():
    cfg = _parse_config(
        {"username": "u", "password": "p", "download_thumbnails": False}
    )
    assert cfg.download_thumbnails is False


# ---------------------------------------------------------------------------
# AI Video Analysis config (v2.7.0)
# ---------------------------------------------------------------------------


def test_ai_analysis_defaults_to_disabled():
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.ai_analysis_enabled is False
    assert cfg.ollama_url == ""
    assert cfg.ollama_model == ""
    assert cfg.ai_max_frames == 5
    assert cfg.ai_frame_interval == 2.0
    assert cfg.ai_car_description == ""
    assert cfg.ai_schedule_start == ""
    assert cfg.ai_schedule_end == ""
    assert cfg.ai_batch_size == 10
    assert cfg.ai_check_interval == 60
    assert cfg.ai_min_confidence == 0.5


def test_ai_min_confidence_can_be_lowered_to_zero():
    """0.0 is a legitimate explicit override (alert on every result) and
    must not be confused with "unset" — only an absent key falls back to
    the 0.5 default."""
    cfg = _parse_config({"username": "u", "password": "p", "ai_min_confidence": 0.0})
    assert cfg.ai_min_confidence == 0.0


def test_ai_analysis_full_config():
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_analysis_enabled": True,
            "ollama_url": "http://192.168.1.100:11434",
            "ollama_model": "llava:7b",
            "ai_car_description": "Silver 2020 Honda Civic",
            "ai_max_frames": 5,
            "ai_frame_interval": 3.0,
            "ai_schedule_start": "22:00",
            "ai_schedule_end": "06:00",
            "ai_batch_size": 20,
            "ai_check_interval": 120,
        }
    )
    assert cfg.ai_analysis_enabled is True
    assert cfg.ollama_url == "http://192.168.1.100:11434"
    assert cfg.ollama_model == "llava:7b"
    assert cfg.ai_car_description == "Silver 2020 Honda Civic"
    assert cfg.ai_max_frames == 5
    assert cfg.ai_frame_interval == 3.0
    assert cfg.ai_schedule_start == "22:00"
    assert cfg.ai_schedule_end == "06:00"


def test_gdrive_defaults():
    """Client id/secret/backup_policy are NOT config.yaml options — they're
    edited from the Storage tab and live in google_drive_settings.json (see
    gdrive_client.py). Only batch_size/check_interval remain here, matching
    ai_batch_size/ai_check_interval's precedent for queue tuning."""
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.gdrive_batch_size == 5
    assert cfg.gdrive_check_interval == 300


def test_gdrive_explicit_values():
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "gdrive_batch_size": 20,
            "gdrive_check_interval": 900,
        }
    )
    assert cfg.gdrive_batch_size == 20
    assert cfg.gdrive_check_interval == 900


def test_gdrive_batch_size_clamped_to_range():
    low = _parse_config({"username": "u", "password": "p", "gdrive_batch_size": 0})
    high = _parse_config({"username": "u", "password": "p", "gdrive_batch_size": 500})
    assert low.gdrive_batch_size == 1
    assert high.gdrive_batch_size == 50


def test_gdrive_check_interval_clamped_to_range():
    low = _parse_config({"username": "u", "password": "p", "gdrive_check_interval": 1})
    high = _parse_config(
        {"username": "u", "password": "p", "gdrive_check_interval": 999999}
    )
    assert low.gdrive_check_interval == 30
    assert high.gdrive_check_interval == 3600


def test_openai_escalation_model_defaults_empty():
    """Empty means escalation is disabled — unlike openai_model, there is no
    fallback default."""
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.openai_escalation_model == ""


def test_openai_escalation_model_parsed_and_stripped():
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "openai_model": "gpt-4o-mini",
            "openai_escalation_model": "  gpt-4o  ",
        }
    )
    assert cfg.openai_model == "gpt-4o-mini"
    assert cfg.openai_escalation_model == "gpt-4o"


# ---------------------------------------------------------------------------
# Cross-provider escalation (v4.0.0) + legacy openai_escalation_model migration
# ---------------------------------------------------------------------------


def test_ai_escalation_provider_and_model_parsed_and_stripped():
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_provider": "openai",
            "ai_escalation_enabled": True,
            "ai_escalation_provider": "  Moondream_Cloud  ",
            "ai_escalation_model": "  moondream3-preview/abc@50  ",
        }
    )
    assert cfg.ai_escalation_enabled is True
    assert cfg.ai_escalation_provider == "moondream_cloud"
    assert cfg.ai_escalation_model == "moondream3-preview/abc@50"


def test_ai_escalation_provider_defaults_empty():
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.ai_escalation_enabled is False
    assert cfg.ai_escalation_provider == ""
    assert cfg.ai_escalation_model == ""


def test_ai_escalation_disabled_ignores_provider_and_model_even_when_set():
    """The toggle is the sole on/off switch — a real provider/model sitting
    in options.json (e.g. left over from before the user turned the toggle
    off, or the schema's own "ollama" default the dropdown always shows)
    must not leak into an active escalation when ai_escalation_enabled is
    False."""
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_provider": "openai",
            "ai_escalation_enabled": False,
            "ai_escalation_provider": "anthropic",
            "ai_escalation_model": "claude-opus-4-5",
        }
    )
    assert cfg.ai_escalation_enabled is False
    assert cfg.ai_escalation_provider == ""
    assert cfg.ai_escalation_model == ""


def test_ai_escalation_enabled_with_different_provider_than_tier_one():
    """Tier 2 must be able to use a completely different provider than
    tier 1 — this is the whole point of cross-provider escalation."""
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_provider": "openai",
            "openai_model": "gpt-5.4-nano",
            "ai_escalation_enabled": True,
            "ai_escalation_provider": "anthropic",
            "ai_escalation_model": "claude-opus-4-5",
        }
    )
    assert cfg.ai_provider == "openai"
    assert cfg.openai_model == "gpt-5.4-nano"
    assert cfg.ai_escalation_enabled is True
    assert cfg.ai_escalation_provider == "anthropic"
    assert cfg.ai_escalation_model == "claude-opus-4-5"


def test_legacy_openai_escalation_model_migrates_when_provider_is_openai():
    """Upgrading an existing install with openai_escalation_model set (and no
    new ai_escalation_provider/model) must keep working without editing YAML."""
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_provider": "openai",
            "openai_escalation_model": "gpt-4o",
        }
    )
    assert cfg.ai_escalation_provider == "openai"
    assert cfg.ai_escalation_model == "gpt-4o"
    assert cfg.openai_escalation_model == "gpt-4o"


def test_legacy_openai_escalation_model_not_migrated_for_other_providers():
    """The legacy field only ever meant something for ai_provider='openai' —
    migrating it for a different provider would silently enable escalation
    to a provider the user never configured."""
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_provider": "anthropic",
            "anthropic_api_key": "key",
            "openai_escalation_model": "gpt-4o",
        }
    )
    assert cfg.ai_escalation_provider == ""
    assert cfg.ai_escalation_model == ""
    assert cfg.openai_escalation_model == "gpt-4o"


def test_explicit_escalation_provider_takes_precedence_over_legacy():
    """With ai_escalation_enabled explicitly on, the legacy migration path
    (keyed off "not enabled") must not fire and clobber an explicit
    provider/model choice with the stale legacy field."""
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_provider": "openai",
            "openai_escalation_model": "gpt-4o",
            "ai_escalation_enabled": True,
            "ai_escalation_provider": "anthropic",
            "ai_escalation_model": "claude-opus-4-5",
        }
    )
    assert cfg.ai_escalation_provider == "anthropic"
    assert cfg.ai_escalation_model == "claude-opus-4-5"


def test_unknown_ai_escalation_provider_disables_escalation():
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_escalation_provider": "not-a-real-provider",
            "ai_escalation_model": "some-model",
        }
    )
    assert cfg.ai_escalation_provider == ""
    assert cfg.ai_escalation_model == ""


def test_moondream_finetune_model_defaults_empty():
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.moondream_finetune_model == ""


def test_moondream_finetune_model_parsed_and_stripped():
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "moondream_finetune_model": "  moondream3-preview/abc123@50  ",
        }
    )
    assert cfg.moondream_finetune_model == "moondream3-preview/abc123@50"


def test_ai_prompt_debug_enabled_defaults_false():
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.ai_prompt_debug_enabled is False


def test_ai_prompt_debug_enabled_can_be_turned_on():
    cfg = _parse_config(
        {"username": "u", "password": "p", "ai_prompt_debug_enabled": True}
    )
    assert cfg.ai_prompt_debug_enabled is True


def test_cv_pipeline_options_default_disabled():
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.ai_enhanced_detection_enabled is False
    assert cfg.ai_object_detection_model == "yolo26n.pt"
    assert cfg.ai_depth_estimation_model == "depth-anything/Depth-Anything-V2-Small-hf"
    assert cfg.ai_face_recognition_enabled is False
    assert cfg.hf_token == ""


def test_cv_pipeline_options_can_all_be_enabled():
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_enhanced_detection_enabled": True,
            "ai_object_detection_model": "yolo11s.pt",
            "ai_depth_estimation_model": "depth-anything/Depth-Anything-V2-Base-hf",
            "ai_face_recognition_enabled": True,
        }
    )
    assert cfg.ai_enhanced_detection_enabled is True
    assert cfg.ai_object_detection_model == "yolo11s.pt"
    assert cfg.ai_depth_estimation_model == "depth-anything/Depth-Anything-V2-Base-hf"
    assert cfg.ai_face_recognition_enabled is True


def test_face_recognition_resolution_defaults_to_standard():
    """Standard is the width every enrollment made before the option existed
    was captured at, so it is also where anything unrecognised lands."""
    for data in (
        {},
        {"ai_face_recognition_resolution": "ultra"},
        {"ai_face_recognition_resolution": None},
    ):
        cfg = _parse_config({"username": "u", "password": "p", **data})
        assert cfg.ai_face_recognition_resolution == "standard"


def test_face_recognition_resolution_accepts_every_listed_value():
    for value in ("standard", "high", "very_high", " HIGH "):
        cfg = _parse_config(
            {"username": "u", "password": "p", "ai_face_recognition_resolution": value}
        )
        assert cfg.ai_face_recognition_resolution == value.strip().lower()


def test_face_recognition_resolutions_agree_everywhere():
    """config.py validates the option, vision/faces.py maps it to a width,
    config.yaml offers it in the Configuration tab: a value any one of them
    lacks is either unselectable or a KeyError at startup."""
    from blink_downloader.config import FACE_RECOGNITION_RESOLUTIONS
    from blink_downloader.vision import FACE_RESOLUTION_WIDTHS

    manifest = yaml.safe_load(
        (Path(__file__).resolve().parent.parent / "config.yaml").read_text()
    )
    offered = manifest["schema"]["ai_face_recognition_resolution"]
    assert offered == "list(" + "|".join(FACE_RECOGNITION_RESOLUTIONS) + ")"
    assert set(FACE_RESOLUTION_WIDTHS) == set(FACE_RECOGNITION_RESOLUTIONS)
    assert manifest["options"]["ai_face_recognition_resolution"] == "standard"
    assert FACE_RESOLUTION_WIDTHS["standard"] == 640


def test_face_recognition_backend_defaults_to_facenet():
    """FaceNet is what every enrollment made before the option existed came
    from, so it is also where anything unrecognised lands."""
    for data in (
        {},
        {"ai_face_recognition_backend": "dlib"},
        {"ai_face_recognition_backend": None},
    ):
        cfg = _parse_config({"username": "u", "password": "p", **data})
        assert cfg.ai_face_recognition_backend == "facenet"


def test_face_recognition_backend_accepts_every_listed_value():
    for value in ("facenet", "opencv", " OpenCV "):
        cfg = _parse_config(
            {"username": "u", "password": "p", "ai_face_recognition_backend": value}
        )
        assert cfg.ai_face_recognition_backend == value.strip().lower()


def test_face_recognition_backends_agree_everywhere():
    """config.py validates the option, vision/face_models.py names the backends,
    config.yaml offers it and every translation describes it."""
    from blink_downloader.config import FACE_RECOGNITION_BACKENDS
    from blink_downloader.vision import FACE_BACKENDS

    root = Path(__file__).resolve().parent.parent
    manifest = yaml.safe_load((root / "config.yaml").read_text())
    offered = manifest["schema"]["ai_face_recognition_backend"]
    assert offered == "list(" + "|".join(FACE_RECOGNITION_BACKENDS) + ")"
    assert set(FACE_BACKENDS) == set(FACE_RECOGNITION_BACKENDS)
    assert manifest["options"]["ai_face_recognition_backend"] == "facenet"
    for translation in (root / "translations").glob("*.yaml"):
        described = yaml.safe_load(translation.read_text())["configuration"]
        assert described["ai_face_recognition_backend"]["name"], translation.name
        assert described["ai_face_recognition_backend"]["description"], translation.name


def test_ignore_unclear_faces_is_off_unless_asked_for():
    """Off is the strict rule every install has always had, so an options.json
    written before the option existed (or one that says nothing) keeps it."""
    base = {"username": "u", "password": "p"}
    assert _parse_config(base).ai_face_recognition_ignore_unclear_faces is False
    on = _parse_config({**base, "ai_face_recognition_ignore_unclear_faces": True})
    assert on.ai_face_recognition_ignore_unclear_faces is True


def test_ignore_unclear_faces_ships_off_in_the_manifest():
    """config.yaml is what a fresh install's options.json is written from, so
    its default is the one that matters; the schema has to offer a switch."""
    manifest = yaml.safe_load(
        (Path(__file__).resolve().parent.parent / "config.yaml").read_text()
    )
    assert manifest["options"]["ai_face_recognition_ignore_unclear_faces"] is False
    assert manifest["schema"]["ai_face_recognition_ignore_unclear_faces"] == "bool"


def test_ignore_unclear_faces_sits_right_below_the_recognition_switch():
    """Home Assistant draws the Configuration tab in the manifest's order, so
    the setting that changes what recognition counts as a stranger belongs
    directly under the switch that turns recognition on, ahead of the
    resolution it is tuned alongside."""
    manifest = yaml.safe_load(
        (Path(__file__).resolve().parent.parent / "config.yaml").read_text()
    )
    for block in ("options", "schema"):
        keys = list(manifest[block])
        switch = keys.index("ai_face_recognition_enabled")
        assert keys[switch + 1] == "ai_face_recognition_ignore_unclear_faces", block
        assert keys[switch + 2] == "ai_face_recognition_resolution", block


def test_routine_door_use_is_off_unless_asked_for():
    """It lowers a verdict without knowing who the person was, so an
    options.json written before the option existed, or one that says nothing,
    keeps every flag the model raised."""
    base = {"username": "u", "password": "p"}
    assert _parse_config(base).ai_routine_door_use_enabled is False
    on = _parse_config({**base, "ai_routine_door_use_enabled": True})
    assert on.ai_routine_door_use_enabled is True
    off = _parse_config({**base, "ai_routine_door_use_enabled": False})
    assert off.ai_routine_door_use_enabled is False


def test_routine_door_use_ships_off_in_the_manifest():
    manifest = yaml.safe_load(
        (Path(__file__).resolve().parent.parent / "config.yaml").read_text()
    )
    assert manifest["options"]["ai_routine_door_use_enabled"] is False
    assert manifest["schema"]["ai_routine_door_use_enabled"] == "bool"


def test_huggingface_token_is_trimmed():
    cfg = _parse_config(
        {"username": "u", "password": "p", "hf_token": "  hf_test_token  "}
    )
    assert cfg.hf_token == "hf_test_token"


def test_ai_object_detection_model_blank_falls_back_to_default():
    cfg = _parse_config(
        {"username": "u", "password": "p", "ai_object_detection_model": ""}
    )
    assert cfg.ai_object_detection_model == "yolo26n.pt"


def test_ai_depth_estimation_model_blank_falls_back_to_default():
    cfg = _parse_config(
        {"username": "u", "password": "p", "ai_depth_estimation_model": ""}
    )
    assert cfg.ai_depth_estimation_model == "depth-anything/Depth-Anything-V2-Small-hf"


def test_ai_max_frames_clamped():
    cfg = _parse_config({"username": "u", "password": "p", "ai_max_frames": 150})
    assert cfg.ai_max_frames == 100
    cfg2 = _parse_config({"username": "u", "password": "p", "ai_max_frames": 0})
    assert cfg2.ai_max_frames == 1


def test_ollama_url_trailing_slash_stripped():
    cfg = _parse_config(
        {"username": "u", "password": "p", "ollama_url": "http://host:11434/"}
    )
    assert cfg.ollama_url == "http://host:11434"


def test_ai_suspicious_keywords_filters_empty():
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_suspicious_keywords": ["", "  ", "theft"],
        }
    )
    assert cfg.ai_suspicious_keywords == ["theft"]


# ---------------------------------------------------------------------------
# Extended Notifications config (v2.7.0)
# ---------------------------------------------------------------------------


def test_notification_channels_default_disabled():
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.mobile_app_enabled is False
    assert cfg.mobile_app_target == ""
    assert cfg.smtp_enabled is False
    assert cfg.smtp_host == ""
    assert cfg.smtp_port == 587
    assert cfg.smtp_recipients == []
    assert cfg.discord_enabled is False
    assert cfg.discord_webhook_url == ""
    assert cfg.notify_ha_suspicious is False


def test_alert_pictures_are_on_unless_turned_off():
    """An upgrading install's options.json has no such key, and gets them."""
    assert _parse_config({"username": "u", "password": "p"}).alert_include_image
    cfg = _parse_config(
        {"username": "u", "password": "p", "alert_include_image": False}
    )
    assert cfg.alert_include_image is False
    shipped = yaml.safe_load(
        (Path(__file__).resolve().parent.parent / "config.yaml").read_text()
    )
    assert shipped["options"]["alert_include_image"] is True


def test_the_media_folder_is_mapped_for_alert_pictures():
    """The companion app fetches an alert's picture from Home Assistant's
    media folder; without the map, AlertImageStore finds no mount and every
    phone alert goes out with no picture."""
    shipped = yaml.safe_load(
        (Path(__file__).resolve().parent.parent / "config.yaml").read_text()
    )
    assert {"type": "media", "read_only": False} in shipped["map"]


def test_notify_ha_suspicious_enabled():
    """Independent of notify_ha — see notification_channels.py's dispatch()."""
    cfg = _parse_config(
        {"username": "u", "password": "p", "notify_ha_suspicious": True}
    )
    assert cfg.notify_ha_suspicious is True


def test_battery_alerts_disabled_by_default():
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.battery_alerts_enabled is False


def test_battery_alerts_enabled():
    """Independent of notify_ha_suspicious — see battery_monitor.py."""
    cfg = _parse_config(
        {"username": "u", "password": "p", "battery_alerts_enabled": True}
    )
    assert cfg.battery_alerts_enabled is True


def test_smtp_port_clamped():
    cfg = _parse_config({"username": "u", "password": "p", "smtp_port": 10})
    assert cfg.smtp_port == 25
    cfg2 = _parse_config({"username": "u", "password": "p", "smtp_port": 99999})
    assert cfg2.smtp_port == 65535


# ---------------------------------------------------------------------------
# AI provider config (v2.8.0)
# ---------------------------------------------------------------------------


def test_ai_provider_defaults_to_ollama():
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.ai_provider == "ollama"


def test_ai_provider_moondream_cloud():
    cfg = _parse_config(
        {"username": "u", "password": "p", "ai_provider": "moondream_cloud"}
    )
    assert cfg.ai_provider == "moondream_cloud"


def test_ai_provider_moondream_local():
    cfg = _parse_config(
        {"username": "u", "password": "p", "ai_provider": "moondream_local"}
    )
    assert cfg.ai_provider == "moondream_local"


def test_ai_provider_normalised_lowercase():
    cfg = _parse_config({"username": "u", "password": "p", "ai_provider": "OLLAMA"})
    assert cfg.ai_provider == "ollama"


def test_moondream_api_key_defaults_to_empty():
    cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.moondream_api_key == ""


def test_moondream_api_key_parsed():
    cfg = _parse_config(
        {"username": "u", "password": "p", "moondream_api_key": "  sk-abc123  "}
    )
    assert cfg.moondream_api_key == "sk-abc123"


def test_bounded_int_clamps_into_range() -> None:
    assert _bounded_int({"n": 99}, "n", default=5, low=1, high=8) == 8
    assert _bounded_int({"n": -3}, "n", default=5, low=1, high=8) == 1
    assert _bounded_int({"n": 4}, "n", default=5, low=1, high=8) == 4


def test_bounded_int_falls_back_on_a_non_numeric_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Refusing to start over a typo in a resource dial would be worse than
    quietly using the default."""
    with caplog.at_level(logging.WARNING, logger="blink_downloader.config"):
        assert _bounded_int({"n": "lots"}, "n", default=5, low=1, high=8) == 5
    assert "Invalid n=" in caplog.text


def test_bounded_int_uses_the_default_when_the_key_is_absent() -> None:
    assert _bounded_int({}, "n", default=5, low=1, high=8) == 5


# ---------------------------------------------------------------------------
# Translated option labels
# ---------------------------------------------------------------------------

_TRANSLATIONS = Path(__file__).resolve().parent.parent / "translations"


@pytest.mark.parametrize(
    "translation", sorted(_TRANSLATIONS.glob("*.yaml")), ids=lambda p: p.stem
)
def test_every_option_has_a_translated_label(translation: Path) -> None:
    """Home Assistant renders the Configuration tab from these files. An
    option missing from one shows up there as its raw key with no
    description at all, in that language only — nothing else in this suite
    looks at them, so the drift is otherwise invisible until a user in that
    locale opens the tab."""
    config = yaml.safe_load(
        (Path(__file__).resolve().parent.parent / "config.yaml").read_text()
    )
    declared = set(config["schema"])
    entries = yaml.safe_load(translation.read_text())["configuration"]

    missing = sorted(declared - set(entries))
    assert not missing, f"{translation.name} has no label for: {missing}"
    stale = sorted(set(entries) - declared)
    assert not stale, f"{translation.name} labels options that no longer exist: {stale}"
    unlabelled = sorted(
        key for key, value in entries.items() if not (value or {}).get("name")
    )
    assert not unlabelled, f"{translation.name} entries with no name: {unlabelled}"


@pytest.mark.parametrize(
    "translation", sorted(_TRANSLATIONS.glob("*.yaml")), ids=lambda p: p.stem
)
def test_translated_labels_keep_the_manifest_order_for_the_face_options(
    translation: Path,
) -> None:
    entries = list(yaml.safe_load(translation.read_text())["configuration"])
    switch = entries.index("ai_face_recognition_enabled")
    assert entries[switch + 1 : switch + 3] == [
        "ai_face_recognition_ignore_unclear_faces",
        "ai_face_recognition_resolution",
    ]


def test_the_shipped_frame_strategy_default_is_the_best_measured_one() -> None:
    """Both halves have to agree, and neither is obvious from the other:
    config.yaml's value is what a fresh install gets written into its
    options.json, while the parser's is what applies when the key is
    absent entirely. See tests/test_analyzer.py for the measurements
    behind the choice."""
    yaml_default = yaml.safe_load(
        (Path(__file__).resolve().parent.parent / "config.yaml").read_text()
    )["options"]["ai_frame_strategy"]

    assert yaml_default == "adaptive"
    assert _parse_config({"username": "u", "password": "p"}).ai_frame_strategy == (
        "adaptive"
    )


def test_an_upgrading_install_keeps_the_strategy_it_already_had() -> None:
    """Changing the default must not change behaviour under anyone who
    already chose — their options.json still says what it said."""
    for stored in ("smart", "sequential", "uniform"):
        config = _parse_config(
            {"username": "u", "password": "p", "ai_frame_strategy": stored}
        )
        assert config.ai_frame_strategy == stored


def test_direct_access_login_defaults_on_and_can_be_turned_off():
    """On unless the user says otherwise — including for an options.json
    written before the option existed."""
    assert _parse_config({"username": "u", "password": "p"}).direct_access_login
    off = _parse_config(
        {"username": "u", "password": "p", "direct_access_login": False}
    )
    assert off.direct_access_login is False


def test_https_is_off_by_default_and_reads_the_certificate_names():
    """Off, because it needs a certificate; and an options.json written
    before the options existed still has to parse."""
    config = _parse_config({"username": "u", "password": "p"})
    assert config.ssl is False
    assert (config.certfile, config.keyfile) == ("fullchain.pem", "privkey.pem")

    on = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ssl": True,
            "certfile": "my.crt",
            "keyfile": "my.key",
        }
    )
    assert on.ssl is True
    assert (on.certfile, on.keyfile) == ("my.crt", "my.key")


def test_a_blank_certificate_name_falls_back_to_the_default():
    """Clearing the field in the Configuration tab must not leave the
    listener looking for a file called ''."""
    config = _parse_config(
        {"username": "u", "password": "p", "certfile": "", "keyfile": None}
    )
    assert (config.certfile, config.keyfile) == ("fullchain.pem", "privkey.pem")


# ---------------------------------------------------------------------------
# Hugging Face and Replicate (6.1.2)
# ---------------------------------------------------------------------------

_MANIFEST = yaml.safe_load(
    (Path(__file__).resolve().parent.parent / "config.yaml").read_text()
)


def _provider_choices(schema_entry: str) -> set[str]:
    assert schema_entry.startswith("list(")
    assert schema_entry.endswith(")")
    return set(schema_entry[len("list(") : -1].split("|"))


def test_the_provider_dropdowns_offer_exactly_the_providers_the_parser_accepts():
    """The Configuration tab's dropdowns come from config.yaml and the
    escalation check from _VALID_AI_PROVIDERS; a provider in one and not the
    other is either unselectable or silently dropped."""
    from blink_downloader.config import _VALID_AI_PROVIDERS

    assert _provider_choices(_MANIFEST["schema"]["ai_provider"]) == _VALID_AI_PROVIDERS
    assert (
        _provider_choices(_MANIFEST["schema"]["ai_escalation_provider"])
        == _VALID_AI_PROVIDERS
    )
    assert {"huggingface", "replicate"} <= _VALID_AI_PROVIDERS


def test_the_new_options_are_declared_with_safe_defaults():
    options, schema = _MANIFEST["options"], _MANIFEST["schema"]
    # Secrets are masked in the Configuration tab and empty by default.
    for key in ("huggingface_api_key", "replicate_api_key"):
        assert options[key] == ""
        assert schema[key] == "password?"
    assert schema["huggingface_model"] == schema["replicate_model"] == "str?"
    # Nothing is uploaded unless the user opts in.
    assert options["ai_vision_backend"] == "local"
    assert _provider_choices(schema["ai_vision_backend"]) == {"local", "huggingface"}
    assert schema["ai_remote_detection_model"] == "str?"


def test_huggingface_and_replicate_credentials_are_trimmed_and_models_defaulted():
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "huggingface_api_key": "  hf_abc  ",
            "huggingface_model": "  Qwen/Qwen3.5-9B:cheapest ",
            "replicate_api_key": " r8_abc ",
            "replicate_model": " google/gemini-2.5-flash ",
        }
    )
    assert cfg.huggingface_api_key == "hf_abc"
    assert cfg.huggingface_model == "Qwen/Qwen3.5-9B:cheapest"
    assert cfg.replicate_api_key == "r8_abc"
    assert cfg.replicate_model == "google/gemini-2.5-flash"

    blank = _parse_config({"username": "u", "password": "p"})
    assert blank.huggingface_api_key == ""
    assert blank.replicate_api_key == ""
    assert blank.huggingface_model == "google/gemma-4-26B-A4B-it"
    assert blank.replicate_model == "openai/gpt-4o-mini"


@pytest.mark.parametrize("provider", ["huggingface", "replicate"])
def test_the_new_providers_can_be_the_escalation_tier(provider: str):
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_escalation_enabled": True,
            "ai_escalation_provider": provider,
            "ai_escalation_model": "org/model",
        }
    )
    assert (cfg.ai_escalation_provider, cfg.ai_escalation_model) == (
        provider,
        "org/model",
    )


@pytest.mark.parametrize(
    ("api_key", "hf_token", "expected"),
    [
        ("", "", ""),
        ("", "hf_download", "hf_download"),
        ("hf_dedicated", "", "hf_dedicated"),
        ("hf_dedicated", "hf_download", "hf_dedicated"),
    ],
)
def test_the_dedicated_huggingface_key_wins_and_hf_token_is_the_fallback(
    api_key: str, hf_token: str, expected: str
):
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "huggingface_api_key": api_key,
            "hf_token": hf_token,
        }
    )
    assert cfg.huggingface_inference_key() == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("huggingface", "huggingface"),
        (" HuggingFace ", "huggingface"),
        ("local", "local"),
        ("", "local"),
        (None, "local"),
    ],
)
def test_ai_vision_backend_is_read_case_insensitively(raw: object, expected: str):
    cfg = _parse_config({"username": "u", "password": "p", "ai_vision_backend": raw})
    assert cfg.ai_vision_backend == expected


def test_an_unknown_ai_vision_backend_falls_back_to_local_and_says_so(
    caplog: pytest.LogCaptureFixture,
):
    """A typo must never start uploading clips."""
    with caplog.at_level(logging.WARNING, logger="blink_downloader.config"):
        cfg = _parse_config(
            {"username": "u", "password": "p", "ai_vision_backend": "hugginface"}
        )
    assert cfg.ai_vision_backend == "local"
    assert "hugginface" in caplog.text
    assert "Using 'local'" in caplog.text


def test_an_empty_ai_vision_backend_is_local_without_a_warning(
    caplog: pytest.LogCaptureFixture,
):
    with caplog.at_level(logging.WARNING, logger="blink_downloader.config"):
        cfg = _parse_config({"username": "u", "password": "p"})
    assert cfg.ai_vision_backend == "local"
    assert "ai_vision_backend" not in caplog.text


def test_ai_remote_detection_model_is_trimmed_and_defaulted():
    cfg = _parse_config(
        {
            "username": "u",
            "password": "p",
            "ai_remote_detection_model": " facebook/detr-resnet-101 ",
        }
    )
    assert cfg.ai_remote_detection_model == "facebook/detr-resnet-101"
    blank = _parse_config(
        {"username": "u", "password": "p", "ai_remote_detection_model": ""}
    )
    assert blank.ai_remote_detection_model == "facebook/detr-resnet-50"


@pytest.mark.parametrize(
    ("raw", "action"),
    [
        (None, "stop"),
        ("", "stop"),
        ("stop", "stop"),
        (" Delete_Oldest ", "delete_oldest"),
        ("delete everything", "stop"),
    ],
)
def test_storage_full_action_only_deletes_when_clearly_asked(raw, action):
    data = {"username": "u", "password": "p"}
    if raw is not None:
        data["storage_full_action"] = raw

    assert _parse_config(data).storage_full_action == action


def test_an_unknown_storage_full_action_is_warned_about(caplog):
    _parse_config({"username": "u", "password": "p", "storage_full_action": "wipe"})

    assert "Unknown storage_full_action 'wipe'" in caplog.text


def test_cleanup_protection_ships_cautious():
    """Nothing is deleted at the limit unless someone turns it on."""
    base = {"username": "u", "password": "p"}
    assert _parse_config(base).retention_keep_suspicious is False
    on = _parse_config({**base, "retention_keep_suspicious": True})
    assert on.retention_keep_suspicious is True
    manifest = yaml.safe_load(
        (Path(__file__).resolve().parent.parent / "config.yaml").read_text()
    )
    assert manifest["options"]["storage_full_action"] == "stop"
    assert manifest["options"]["retention_keep_suspicious"] is False
