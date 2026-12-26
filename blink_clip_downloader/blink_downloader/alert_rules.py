"""Quiet hours, home/away and mute rules for suspicious-activity alerts.

``/data/alert_rules.json`` holds what the Settings tab saves: one rule for all
cameras, a rule of its own for any camera that has one (it replaces the general
rule, it does not add to it), and which Home Assistant people count as being at
home. ``/data/alert_rules_state.json`` holds what changes by itself: the mutes
that are running and the last alerts the rules held back.

A rule only decides whether an alert is *sent*. The clip is still analyzed and
listed, its verdict is unchanged, and the Home Assistant events and entities
still follow it. Problem, battery and camera health alerts are not affected.

Holding an alert back can hide a real intrusion, so everything here leans
towards sending:

* every rule is off until it is turned on;
* a critical alert gets through unless that is turned off for the camera;
* "only when nobody is home" sends when the add-on cannot tell whether anyone
  is (no people, Home Assistant not answering, a person it knows nothing about);
* a minimum severity is ignored for a clip the security layer did not assess;
* rules that cannot be read hold nothing, and a failure while deciding sends.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

from .atomic_write import write_atomic
from .clock_time import parse_hhmm
from .log_text import loggable
from .security.events import Severity, severity_rank

_LOGGER = logging.getLogger(__name__)

RULES_FILE = Path("/data/alert_rules.json")
STATE_FILE = Path("/data/alert_rules_state.json")

#: The lowest severity that still alerts; empty means any.
MIN_SEVERITIES = (
    "",
    str(Severity.NOTEWORTHY),
    str(Severity.SUSPICIOUS),
    str(Severity.CRITICAL),
)
#: The camera name that means every camera in a mute.
ALL_CAMERAS = ""
MAX_MUTE_MINUTES = 24 * 60
#: How long the phone alert's mute button silences its camera.
PHONE_MUTE_MINUTES = 60
MAX_HELD = 50
MAX_CAMERA_RULES = 100
MAX_PEOPLE = 50
_MAX_NAME_LENGTH = 100

REASON_MUTED = "muted"
REASON_QUIET_HOURS = "quiet_hours"
REASON_SEVERITY = "severity"
REASON_SOMEONE_HOME = "someone_home"

_REASON_TEXT = {
    REASON_MUTED: "muted",
    REASON_QUIET_HOURS: "quiet hours",
    REASON_SEVERITY: "below the minimum severity",
    REASON_SOMEONE_HOME: "someone is home",
}

PRESENCE_HOME = "home"
PRESENCE_AWAY = "away"
PRESENCE_UNKNOWN = "unknown"

_TIME_PATTERN = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d", re.ASCII)
_PERSON_PATTERN = re.compile(r"person\.[a-z0-9_]{1,200}", re.ASCII)


class RulesError(ValueError):
    """Submitted rules are not usable; ``reason`` says why.

    ``reason`` is always one of this module's own fixed sentences, safe to show
    the person who submitted them.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Rule:
    """When a camera's alerts are held back."""

    quiet_enabled: bool = False
    quiet_start: str = "22:00"
    quiet_end: str = "07:00"
    away_only: bool = False
    min_severity: str = ""
    critical_always: bool = True


@dataclass(frozen=True)
class RuleSet:
    """Everything the Settings tab saves."""

    default: Rule = field(default_factory=Rule)
    #: Cameras with a rule of their own, by name.
    cameras: Mapping[str, Rule] = field(default_factory=dict)
    #: ``person`` entities that count as home; empty means every one of them.
    people: tuple[str, ...] = ()

    def for_camera(self, camera: str) -> Rule:
        """*camera*'s own rule, else the rule for all cameras."""
        wanted = camera.casefold()
        for name, rule in self.cameras.items():
            if name.casefold() == wanted:
                return rule
        return self.default

    def to_dict(self) -> dict[str, Any]:
        return {
            "default": asdict(self.default),
            "cameras": {name: asdict(rule) for name, rule in self.cameras.items()},
            "people": list(self.people),
        }


@dataclass(frozen=True)
class Person:
    """One Home Assistant ``person`` entity."""

    entity_id: str
    name: str
    state: str


def _flag(data: Mapping[str, Any], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise RulesError("Each switch must be on or off")
    return value


def _clock(data: Mapping[str, Any], key: str, default: str) -> str:
    value = data.get(key, default)
    if not isinstance(value, str) or not _TIME_PATTERN.fullmatch(value):
        raise RulesError("Quiet hours need a start and an end time (HH:MM)")
    return value


def parse_rule(data: object) -> Rule:
    """One rule from JSON, refusing anything it does not understand."""
    if not isinstance(data, Mapping):
        raise RulesError("Each rule must be an object")
    defaults = Rule()
    severity = data.get("min_severity", defaults.min_severity)
    if severity not in MIN_SEVERITIES:
        raise RulesError("Choose a minimum severity from the list")
    rule = Rule(
        quiet_enabled=_flag(data, "quiet_enabled", defaults.quiet_enabled),
        quiet_start=_clock(data, "quiet_start", defaults.quiet_start),
        quiet_end=_clock(data, "quiet_end", defaults.quiet_end),
        away_only=_flag(data, "away_only", defaults.away_only),
        min_severity=str(severity),
        critical_always=_flag(data, "critical_always", defaults.critical_always),
    )
    if rule.quiet_enabled and rule.quiet_start == rule.quiet_end:
        raise RulesError("Quiet hours need different start and end times")
    return rule


def _camera_rules(data: object) -> dict[str, Rule]:
    if not isinstance(data, Mapping):
        raise RulesError("Camera rules must be listed by camera name")
    if len(data) > MAX_CAMERA_RULES:
        raise RulesError("Too many camera rules")
    rules: dict[str, Rule] = {}
    seen: set[str] = set()
    for name, rule in data.items():
        if not isinstance(name, str) or not 0 < len(name) <= _MAX_NAME_LENGTH:
            raise RulesError("A camera rule needs the camera's name")
        if name.casefold() in seen:
            raise RulesError("A camera has two rules")
        seen.add(name.casefold())
        rules[name] = parse_rule(rule)
    return rules


def parse_rules(data: object) -> RuleSet:
    """The whole rule set from JSON."""
    if not isinstance(data, Mapping):
        raise RulesError("The rules must be an object")
    people = data.get("people", [])
    if (
        not isinstance(people, list)
        or len(people) > MAX_PEOPLE
        or not all(isinstance(p, str) and _PERSON_PATTERN.fullmatch(p) for p in people)
    ):
        raise RulesError("Choose people from the list")
    return RuleSet(
        default=parse_rule(data.get("default", {})),
        cameras=_camera_rules(data.get("cameras", {})),
        people=tuple(dict.fromkeys(people)),
    )


def in_quiet_hours(rule: Rule, now: time) -> bool:
    """Whether local time *now* falls in the rule's quiet hours.

    The start is inside them and the end is not; an end before the start runs
    past midnight.
    """
    start, end = parse_hhmm(rule.quiet_start), parse_hhmm(rule.quiet_end)
    if not rule.quiet_enabled or start is None or end is None or start == end:
        return False
    if start < end:
        return start <= now < end
    return now >= start or now < end


def presence(people: list[Person] | None, chosen: tuple[str, ...]) -> str:
    """Whether someone who counts is home, everyone is away, or it is unclear."""
    if people is None:
        return PRESENCE_UNKNOWN
    counted = [p for p in people if not chosen or p.entity_id in chosen]
    if any(p.state == "home" for p in counted):
        return PRESENCE_HOME
    missing = set(chosen) - {p.entity_id for p in counted}
    unclear = any(p.state in ("", "unknown", "unavailable") for p in counted)
    if not counted or missing or unclear:
        return PRESENCE_UNKNOWN
    return PRESENCE_AWAY


class AlertRules:
    """Reads and keeps the rules, and says which alerts they hold back."""

    def __init__(
        self,
        *,
        people: Callable[[], Awaitable[list[Person] | None]] | None = None,
        current_name: Callable[[str], str] = lambda name: name,
        severity_available: bool = False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._people = people
        self._current_name = current_name
        #: Whether clips are given a severity at all (the security layer).
        self.severity_available = severity_available
        self._clock = clock

    def now(self) -> datetime:
        """The add-on's local wall clock, which quiet hours are read on."""
        return self._clock().astimezone()

    # ------------------------------------------------------------------
    # Rules
    # ------------------------------------------------------------------

    def load(self) -> tuple[RuleSet, bool]:
        """The saved rules, and whether a saved file could not be read."""
        try:
            return parse_rules(json.loads(RULES_FILE.read_text())), False
        except FileNotFoundError:
            return RuleSet(), False
        except (OSError, ValueError) as exc:
            _LOGGER.warning(
                "Could not read the alert rules, so every alert is sent: %s", exc
            )
            return RuleSet(), True

    def save(self, rules: RuleSet) -> None:
        """Replace the saved rules. Raises OSError when they cannot be written."""
        write_atomic(RULES_FILE, json.dumps(rules.to_dict(), indent=2))

    async def people(self) -> list[Person] | None:
        """Home Assistant's people, or None when they cannot be read."""
        if self._people is None:
            return None
        return await self._people()

    # ------------------------------------------------------------------
    # Mutes and held alerts
    # ------------------------------------------------------------------

    def _read_state(self) -> tuple[dict[str, dict[str, str]], list[dict[str, str]]]:
        """The running mutes (by casefolded camera) and the held alerts."""
        try:
            data = json.loads(STATE_FILE.read_text())
            mutes = {
                str(mute["camera"]).casefold(): {
                    "camera": str(mute["camera"]),
                    "until": str(mute["until"]),
                }
                for mute in data.get("mutes", [])
                if datetime.fromisoformat(mute["until"]) > self._clock()
            }
            held = [dict(entry) for entry in data.get("held", [])][:MAX_HELD]
        except FileNotFoundError:
            return {}, []
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            _LOGGER.warning("Could not read the alert mutes: %s", exc)
            return {}, []
        return mutes, held

    def _write_state(
        self, mutes: dict[str, dict[str, str]], held: list[dict[str, str]]
    ) -> None:
        write_atomic(
            STATE_FILE,
            json.dumps({"mutes": list(mutes.values()), "held": held[:MAX_HELD]}),
        )

    def mutes(self) -> list[dict[str, str]]:
        """The mutes still running, the one for every camera first."""
        return sorted(
            self._read_state()[0].values(), key=lambda m: m["camera"].casefold()
        )

    def held(self) -> list[dict[str, str]]:
        """The last alerts the rules held back, newest first."""
        return self._read_state()[1]

    def mute(self, camera: str, minutes: int) -> None:
        """Mute *camera* (:data:`ALL_CAMERAS` for all) for *minutes*; 0 unmutes.

        Raises OSError when it cannot be saved, so nobody is told an alert is
        muted when it is not.
        """
        if camera:
            camera = self._current_name(camera)
        mutes, held = self._read_state()
        if minutes <= 0:
            mutes.pop(camera.casefold(), None)
        else:
            until = self._clock() + timedelta(minutes=min(minutes, MAX_MUTE_MINUTES))
            mutes[camera.casefold()] = {"camera": camera, "until": until.isoformat()}
            _LOGGER.info(
                "Alerts from %s muted for %s minutes",
                loggable(camera) or "all cameras",
                loggable(minutes),
            )
        self._write_state(mutes, held)

    # ------------------------------------------------------------------
    # Deciding
    # ------------------------------------------------------------------

    async def hold_reason(self, camera: str, severity: str | None) -> str | None:
        """Why an alert from *camera* is held back, or None to send it.

        *severity* is None for a clip the security layer did not assess.
        """
        camera = self._current_name(camera)
        rules, _failed = self.load()
        rule = rules.for_camera(camera)
        if severity == Severity.CRITICAL and rule.critical_always:
            return None
        mutes = self._read_state()[0]
        if ALL_CAMERAS in mutes or camera.casefold() in mutes:
            return REASON_MUTED
        if in_quiet_hours(rule, self.now().time()):
            return REASON_QUIET_HOURS
        if (
            severity is not None
            and rule.min_severity
            and severity_rank(severity) < severity_rank(rule.min_severity)
        ):
            return REASON_SEVERITY
        if (
            rule.away_only
            and presence(await self.people(), rules.people) == PRESENCE_HOME
        ):
            return REASON_SOMEONE_HOME
        return None

    async def holds(self, camera: str, severity: str | None, clip_id: str) -> bool:
        """Whether to hold this alert back, noting it when so. Never raises:
        anything that goes wrong sends the alert."""
        try:
            reason = await self.hold_reason(camera, severity)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Sending the alert; the alert rules failed: %s", exc)
            return False
        if reason is None:
            return False
        _LOGGER.info(
            "Alert for clip %s from %s held back: %s",
            loggable(clip_id),
            loggable(camera),
            _REASON_TEXT[reason],
        )
        self._note_held(camera, severity, clip_id, reason)
        return True

    def _note_held(
        self, camera: str, severity: str | None, clip_id: str, reason: str
    ) -> None:
        mutes, held = self._read_state()
        entry = {
            "at": self._clock().isoformat(),
            "camera": camera,
            "clip_id": clip_id,
            "reason": reason,
            "severity": severity or "",
        }
        try:
            self._write_state(mutes, [entry, *held])
        except OSError as exc:
            _LOGGER.warning("Could not record a held alert: %s", exc)

    # ------------------------------------------------------------------
    # Renames
    # ------------------------------------------------------------------

    def rename_camera(self, old_name: str, new_name: str) -> None:
        """Carry a camera's own rule and mute over to its new name.

        Whatever was left under the new name belonged to some other camera, so
        it is dropped rather than applied to this one. The held alerts keep the
        name the camera had, like the rest of a clip's history.
        """
        old_key, new_key = old_name.casefold(), new_name.casefold()
        rules, failed = self.load()
        if not failed:
            own = next(
                (r for n, r in rules.cameras.items() if n.casefold() == old_key), None
            )
            cameras = {
                n: r
                for n, r in rules.cameras.items()
                if n.casefold() not in (old_key, new_key)
            }
            if own is not None:
                cameras[new_name] = own
            if cameras != rules.cameras:
                try:
                    self.save(RuleSet(rules.default, cameras, rules.people))
                except OSError as exc:
                    _LOGGER.warning("Could not rename a camera's alert rule: %s", exc)
        mutes, held = self._read_state()
        mute = mutes.pop(old_key, None)
        dropped = mutes.pop(new_key, None)
        if mute is None and dropped is None:
            return
        if mute is not None:
            mutes[new_key] = {**mute, "camera": new_name}
        try:
            self._write_state(mutes, held)
        except OSError as exc:
            _LOGGER.warning("Could not rename a camera's mute: %s", exc)
