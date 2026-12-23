"""The detection and alert settings changed from the Biometrics page.

How a recognized face may clear a clip, and when a flag or an alert is raised.
They are edited in the web UI's *Detection settings* window and saved in
:data:`SETTINGS_FILE`.

Four of them are new and have no add-on option. The other four
(``ignore_unclear_faces``, ``routine_door_use``, ``alert_min_confidence``,
``risk_alert_threshold``) also exist as add-on options, which stay the default:
the file holds **only what differs** from them, so a setting nobody changed in
the web UI still follows the Configuration page.

Stdlib only.
"""

from __future__ import annotations

import json
import logging
import math
import os
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .config import AppConfig

_LOGGER = logging.getLogger(__name__)

SETTINGS_FILE = Path("/data/detection_settings.json")

#: The most frames ``min_face_sightings`` may ask for. A clip sends a few dozen
#: frames at most to face recognition, and a face is clear in only some.
MAX_FACE_SIGHTINGS = 5


@dataclass(frozen=True)
class DetectionSettings:
    """Every setting in the window, with the value it has when unchanged."""

    #: Whether a recognized, approved face may change a verdict at all: clear a
    #: suspicious flag, lower the security score, or tell the AI that a
    #: household member is present.
    face_bypass_enabled: bool = True
    #: Whether everyone seen needs a recognized face in the same stretch of the
    #: clip, not just somewhere in it (see ``analyzer/people_check.py``).
    strict_stranger_check: bool = True
    #: Sampled frames an approved face must be matched in before it clears.
    min_face_sightings: int = 1
    #: ``ai_face_recognition_ignore_unclear_faces``.
    ignore_unclear_faces: bool = False
    #: Whether a summary says "Alex" rather than "A person".
    name_people_in_summaries: bool = True
    #: ``ai_routine_door_use_enabled``.
    routine_door_use: bool = False
    #: ``ai_min_confidence``.
    alert_min_confidence: float = 0.5
    #: ``ai_risk_alert_threshold``; 0 is off.
    risk_alert_threshold: int = 75

    @classmethod
    def from_config(cls, config: AppConfig) -> DetectionSettings:
        """The values the add-on configuration gives."""
        return cls(
            ignore_unclear_faces=config.ai_face_recognition_ignore_unclear_faces,
            routine_door_use=config.ai_routine_door_use_enabled,
            alert_min_confidence=config.ai_min_confidence,
            risk_alert_threshold=config.ai_risk_alert_threshold,
        )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def without_routine_door_use(self) -> DetectionSettings:
        """These settings with routine door use off, where it cannot work."""
        return DetectionSettings(**(self.as_dict() | {"routine_door_use": False}))


def _ignore(_settings: DetectionSettings) -> None:
    """Nothing to apply the settings to (no analyzer)."""


@dataclass
class DetectionControls:
    """What the web UI needs to read and apply the settings."""

    #: The values the add-on configuration gives.
    defaults: DetectionSettings = field(default_factory=DetectionSettings)
    #: Hands the settings in effect to the running analysis.
    apply: Callable[[DetectionSettings], None] = _ignore
    #: What routine door use needs that the configuration does not give it.
    routine_door_blockers: list[str] = field(default_factory=list)
    #: Whether people are detected at all, which the stranger check needs.
    object_detection_enabled: bool = False


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_int_between(low: int, high: int) -> Callable[[Any], bool]:
    def check(value: Any) -> bool:
        return isinstance(value, int) and not _is_bool(value) and low <= value <= high

    return check


def _is_confidence(value: Any) -> bool:
    return (
        isinstance(value, int | float)
        and not _is_bool(value)
        and math.isfinite(value)
        and 0 <= value <= 1
    )


_BOOL = (_is_bool, "true or false")

#: Each setting's check, and what it accepts, for the message a bad value gets.
_RULES: dict[str, tuple[Callable[[Any], bool], str]] = {
    "face_bypass_enabled": _BOOL,
    "strict_stranger_check": _BOOL,
    "min_face_sightings": (
        _is_int_between(1, MAX_FACE_SIGHTINGS),
        f"a whole number from 1 to {MAX_FACE_SIGHTINGS}",
    ),
    "ignore_unclear_faces": _BOOL,
    "name_people_in_summaries": _BOOL,
    "routine_door_use": _BOOL,
    "alert_min_confidence": (_is_confidence, "a number from 0 to 1"),
    "risk_alert_threshold": (_is_int_between(0, 100), "a whole number from 0 to 100"),
}

#: What applies when the file exists but cannot be read: whatever it said about
#: clearing clips is unknown, so nothing is cleared until someone turns
#: clearing back on in the window and saves.
_KEEP_FLAGS: dict[str, Any] = {
    "face_bypass_enabled": False,
    "strict_stranger_check": True,
    "routine_door_use": False,
}


class SettingsError(ValueError):
    """A change request naming an unknown setting or an unusable value."""

    def __init__(self, setting: str) -> None:
        super().__init__(setting)
        self.setting = setting


#: What the person is told for each setting given an unusable value.
PROBLEM_TEXT = {key: f"{key} must be {wanted}" for key, (_, wanted) in _RULES.items()}


def parse_changes(body: Mapping[str, Any]) -> dict[str, Any]:
    """Check a change request: setting name to new value, or ``None`` to follow
    the add-on configuration again. Raises :class:`SettingsError`."""
    changes: dict[str, Any] = {}
    for key, value in body.items():
        rule = _RULES.get(key)
        if rule is None:
            raise SettingsError(key)
        if value is not None and not rule[0](value):
            raise SettingsError(key)
        changes[key] = value
    return changes


def _unreadable(reason: object) -> dict[str, Any]:
    _LOGGER.error(
        "Could not read %s (%s): no clip is cleared by a face or a door visit. "
        "Open Detection settings on the Biometrics tab, turn clearing back on "
        "and save.",
        SETTINGS_FILE,
        reason,
    )
    return dict(_KEEP_FLAGS)


def read_overrides() -> dict[str, Any]:
    """What the file says, keeping only settings with usable values."""
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        return _unreadable(exc)
    if not isinstance(data, dict):
        return _unreadable("not a JSON object")
    overrides: dict[str, Any] = {}
    for key, value in data.items():
        rule = _RULES.get(key)
        if rule is None:
            continue
        if rule[0](value):
            overrides[key] = value
        else:
            _LOGGER.warning(
                "Ignoring an unusable value for %s in %s", key, SETTINGS_FILE
            )
            if key in _KEEP_FLAGS:
                overrides[key] = _KEEP_FLAGS[key]
    return overrides


def effective(
    defaults: DetectionSettings, overrides: Mapping[str, Any]
) -> DetectionSettings:
    """*defaults* with the saved changes applied."""
    return DetectionSettings(**(defaults.as_dict() | dict(overrides)))


def save_changes(
    defaults: DetectionSettings, changes: Mapping[str, Any]
) -> dict[str, Any]:
    """Apply *changes* to the file and return what it now holds.

    A value equal to the default is not kept, so that setting follows the
    add-on configuration again. Written to a temporary file first, so a power
    cut cannot leave half a file. Raises ``OSError`` if it could not be saved.
    """
    overrides = read_overrides()
    for key, value in changes.items():
        if value is None or value == getattr(defaults, key):
            overrides.pop(key, None)
        else:
            overrides[key] = value
    temporary = SETTINGS_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(overrides, indent=2), encoding="utf-8")
    os.replace(temporary, SETTINGS_FILE)
    return overrides
