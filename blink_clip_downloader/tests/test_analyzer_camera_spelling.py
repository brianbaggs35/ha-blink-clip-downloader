"""A camera's settings reach its clips whatever the capitals in its name.

A camera is matched by name without regard to capitals everywhere in this
add-on, but the analyzer used to look its per-camera settings up by exact
spelling. A clip recorded as "front door" against settings saved under
"Front Door" then analyzed with none of them -- and, with other cameras
marked as seeing the protected vehicle, was told its camera does not view it.
"""

from __future__ import annotations

from typing import Any

import pytest

from blink_downloader.analyzer import ClipAnalyzer
from blink_downloader.camera_names import camera_listed, camera_setting

ZONE = {"shape": "rect", "x_min": 0.1, "y_min": 0.2, "x_max": 0.5, "y_max": 0.9}
DOOR = {
    "id": "door00000001",
    "camera": "Front Door",
    "name": "Front door",
    "asset_type": "door",
    "description": "red door",
    "zone": {"shape": "rect", "x_min": 0.05, "y_min": 0.3, "x_max": 0.2, "y_max": 0.8},
    "enabled": True,
}


def _analyzer(**kwargs: Any) -> ClipAnalyzer:
    return ClipAnalyzer(
        ollama_url="http://localhost:11434", model="llava", prompt="Watch.", **kwargs
    )


def _configured() -> ClipAnalyzer:
    a = _analyzer(
        car_description="Silver Honda Civic",
        car_cameras=["Front Door", "Driveway"],
        car_zones={"Front Door": ZONE},
    )
    a.update_camera_prompts({"Front Door": "Custom watch rules."})
    a.update_camera_descriptions({"Front Door": "Faces the porch steps"})
    a.update_protected_assets([DOOR])
    return a


@pytest.mark.parametrize("camera", ["Front Door", "front door", "FRONT DOOR"])
def test_every_per_camera_setting_is_found_whatever_the_capitals(camera: str) -> None:
    a = _configured()
    assert a._car_protection_applies(camera) is True
    assert a._car_zone_for(camera) == ZONE
    assert [asset["name"] for asset in a._marked_assets_for(camera)] == ["Front door"]
    prompt = a._build_prompt(camera)
    assert prompt.startswith("Custom watch rules.")
    assert "Faces the porch steps" in prompt
    assert "PROTECTED VEHICLE: Silver Honda Civic" in prompt
    assert "does not view the protected vehicle" not in prompt
    assert "Front door" in prompt  # the marked asset


def test_a_camera_that_really_is_another_one_still_gets_none_of_them() -> None:
    a = _configured()
    assert a._car_protection_applies("Backyard") is False
    assert a._car_zone_for("Backyard") is None
    assert a._marked_assets_for("Backyard") == []
    prompt = a._build_prompt("Backyard")
    assert prompt.startswith("Watch.")
    assert "Faces the porch steps" not in prompt
    assert "This camera (Backyard) does not view the protected vehicle" in prompt


def test_a_spelling_that_already_matches_is_read_as_it_always_was() -> None:
    """An exact spelling wins over a look-alike, so nothing changes for a
    camera whose settings were saved under the name its clips carry."""
    settings = {"front door": "lower", "Front Door": "exact"}
    assert camera_setting(settings, "Front Door", "") == "exact"
    assert camera_setting(settings, "FRONT DOOR", "") == "lower"
    assert camera_setting(settings, "Porch", "none") == "none"
    assert camera_listed({"Front Door"}, "Front Door") is True
    assert camera_listed({"Front Door"}, "front door") is True
    assert camera_listed({"Front Door"}, "Porch") is False
