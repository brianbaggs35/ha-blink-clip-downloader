"""Tests for picking the Blink motion sensors out of the registry's answers."""

from __future__ import annotations

import pytest

from blink_downloader.ha_motion_sensors import (
    MotionSensor,
    blink_binary_sensors,
    camera_for_entity,
    motion_sensors,
)


def _entry(entity_id: str, platform: str = "blink", **extra: object) -> dict:
    return {
        "entity_id": entity_id,
        "platform": platform,
        "device_id": "d1",
        "disabled_by": None,
        **extra,
    }


def test_only_enabled_blink_binary_sensors_are_candidates() -> None:
    entries = [
        _entry("binary_sensor.front_door_motion"),
        _entry("binary_sensor.hallway_motion", platform="hue"),
        _entry("camera.front_door"),
        _entry("binary_sensor.off_motion", disabled_by="user"),
        _entry("binary_sensor.no_device", device_id=None),
        "not an entry",
    ]
    assert blink_binary_sensors(entries) == {
        "binary_sensor.front_door_motion": "d1",
        "binary_sensor.no_device": "",
    }


@pytest.mark.parametrize("answer", [None, {}, "nonsense"])
def test_an_unexpected_entry_list_yields_nothing(answer: object) -> None:
    assert blink_binary_sensors(answer) == {}
    assert motion_sensors({"binary_sensor.a_motion": "d1"}, answer, answer) == {}


def test_motion_class_decides_and_camera_names_come_from_the_device() -> None:
    candidates = {
        "binary_sensor.porch": "d1",
        "binary_sensor.porch_battery": "d1",
        "binary_sensor.shown_as_motion": "d2",
        "binary_sensor.shown_as_occupancy": "d2",
        "binary_sensor.gone": "d1",
    }
    details = {
        "binary_sensor.porch": {"original_device_class": "motion"},
        "binary_sensor.porch_battery": {"original_device_class": "battery"},
        "binary_sensor.shown_as_motion": {"device_class": "motion"},
        "binary_sensor.shown_as_occupancy": {
            "original_device_class": "motion",
            "device_class": "occupancy",
        },
        "binary_sensor.gone": None,
    }
    devices = [
        {"id": "d1", "name": "Front Door", "name_by_user": "Porch"},
        {"id": "d2", "name": "Garage", "name_by_user": None},
        "not a device",
    ]
    assert motion_sensors(candidates, details, devices) == {
        "binary_sensor.porch": MotionSensor("d1", ("Front Door", "Porch")),
        "binary_sensor.shown_as_motion": MotionSensor("d2", ("Garage",)),
        "binary_sensor.shown_as_occupancy": MotionSensor("d2", ("Garage",)),
    }


def test_a_sensor_with_no_named_device_is_named_from_its_entity_id() -> None:
    found = motion_sensors(
        {"binary_sensor.back_yard_motion": "d9"},
        {"binary_sensor.back_yard_motion": {"original_device_class": "motion"}},
        [],
    )
    assert found["binary_sensor.back_yard_motion"].camera_names == ("back yard",)


@pytest.mark.parametrize(
    "entity_id,expected",
    [
        ("binary_sensor.front_door_motion", "Front Door"),
        ("binary_sensor.brian_s_cam_motion", "Brian's cam"),
        ("binary_sensor.entree_motion", "Entrée"),
        ("binary_sensor.front_motion", None),
        ("binary_sensor.front_door", None),
        # A name with nothing an entity id can hold matches nothing.
        ("binary_sensor._motion", None),
    ],
)
def test_camera_for_entity(entity_id: str, expected: str | None) -> None:
    cameras = ["Front Door", "Brian's cam", "Entrée", "玄関"]
    assert camera_for_entity(entity_id, cameras) == expected
