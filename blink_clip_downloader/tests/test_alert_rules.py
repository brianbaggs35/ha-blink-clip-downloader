"""Tests for alert_rules: quiet hours, home/away and mutes."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime, time, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from blink_downloader import alert_rules
from blink_downloader.alert_rules import (
    MAX_CAMERA_RULES,
    MAX_HELD,
    MAX_MUTE_MINUTES,
    MAX_PEOPLE,
    AlertRules,
    Person,
    Rule,
    RulesError,
    RuleSet,
    in_quiet_hours,
    parse_rule,
    parse_rules,
    presence,
)


class Clock:
    """A wall clock on the machine's own time zone that a test can move."""

    def __init__(self, hour: int = 12, minute: int = 0) -> None:
        self.at = datetime(2026, 12, 26, hour, minute).astimezone()

    def __call__(self) -> datetime:
        return self.at


def _service(clock: Callable[[], datetime] | None = None, **kwargs: Any) -> AlertRules:
    return AlertRules(clock=clock or Clock(), **kwargs)


def _home(*states: str) -> list[Person]:
    return [Person(f"person.p{i}", f"P{i}", state) for i, state in enumerate(states)]


# ----------------------------------------------------------------------
# Reading rules
# ----------------------------------------------------------------------


def test_every_rule_starts_off_and_critical_gets_through() -> None:
    rules, failed = _service().load()

    assert failed is False
    assert rules == RuleSet()
    assert rules.default == Rule(
        quiet_enabled=False, away_only=False, min_severity="", critical_always=True
    )


def test_saved_rules_are_read_back() -> None:
    service = _service()
    saved = parse_rules(
        {
            "default": {"quiet_enabled": True},
            "cameras": {"Porch": {"away_only": True, "min_severity": "critical"}},
            "people": ["person.sam", "person.sam"],
        }
    )

    service.save(saved)

    loaded, failed = service.load()
    assert failed is False
    assert loaded == saved
    assert loaded.people == ("person.sam",)
    assert loaded.for_camera("porch").away_only is True
    assert loaded.for_camera("Garage").quiet_enabled is True


@pytest.mark.parametrize("content", ["not json", '{"default": []}', "[]"])
def test_a_file_that_cannot_be_used_holds_nothing(content: str, caplog) -> None:
    alert_rules.RULES_FILE.write_text(content)

    rules, failed = _service().load()

    assert (rules, failed) == (RuleSet(), True)
    assert "every alert is sent" in caplog.text


@pytest.mark.parametrize(
    "data",
    [
        "rules",
        {"default": "rule"},
        {"default": {"quiet_enabled": "yes"}},
        {"default": {"away_only": 1}},
        {"default": {"critical_always": None}},
        {"default": {"quiet_start": "24:00"}},
        {"default": {"quiet_end": "7:00"}},
        {"default": {"quiet_start": 2200}},
        {"default": {"quiet_end": "07:00\n"}},
        {"default": {"min_severity": "routine"}},
        {
            "default": {
                "quiet_enabled": True,
                "quiet_start": "08:00",
                "quiet_end": "08:00",
            }
        },
        {"cameras": []},
        {"cameras": {"": {}}},
        {"cameras": {"x" * 101: {}}},
        {"cameras": {"Porch": {}, "porch": {}}},
        {"cameras": {f"c{i}": {} for i in range(MAX_CAMERA_RULES + 1)}},
        {"people": "person.sam"},
        {"people": ["light.porch"]},
        {"people": [5]},
        {"people": [f"person.p{i}" for i in range(MAX_PEOPLE + 1)]},
    ],
)
def test_rules_it_does_not_understand_are_refused(data: object) -> None:
    with pytest.raises(RulesError) as refused:
        parse_rules(data)

    assert refused.value.reason


def test_equal_times_are_accepted_while_quiet_hours_are_off() -> None:
    rule = parse_rule({"quiet_start": "08:00", "quiet_end": "08:00"})

    assert rule.quiet_enabled is False


# ----------------------------------------------------------------------
# Quiet hours and presence
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end", "now", "quiet"),
    [
        ("22:00", "07:00", time(21, 59), False),
        ("22:00", "07:00", time(22, 0), True),
        ("22:00", "07:00", time(3, 0), True),
        ("22:00", "07:00", time(6, 59), True),
        ("22:00", "07:00", time(7, 0), False),
        ("09:00", "17:00", time(9, 0), True),
        ("09:00", "17:00", time(17, 0), False),
        ("09:00", "17:00", time(8, 0), False),
        ("09:00", "09:00", time(9, 0), False),
    ],
)
def test_quiet_hours(start: str, end: str, now: time, quiet: bool) -> None:
    rule = Rule(quiet_enabled=True, quiet_start=start, quiet_end=end)

    assert in_quiet_hours(rule, now) is quiet


def test_quiet_hours_that_are_off_never_apply() -> None:
    assert in_quiet_hours(Rule(), time(23, 0)) is False


@pytest.mark.parametrize(
    ("people", "chosen", "expected"),
    [
        (None, (), "unknown"),
        ([], (), "unknown"),
        (_home("not_home", "Work"), (), "away"),
        (_home("not_home", "home"), (), "home"),
        (_home("not_home", "unknown"), (), "unknown"),
        (_home("unavailable"), (), "unknown"),
        (_home(""), (), "unknown"),
        (_home("home", "not_home"), ("person.p1",), "away"),
        (_home("home", "not_home"), ("person.p0",), "home"),
        # Somebody who counts is missing: it cannot be said that all are out.
        (_home("not_home"), ("person.p0", "person.gone"), "unknown"),
        (_home("home"), ("person.p0", "person.gone"), "home"),
        (_home("not_home"), ("person.gone",), "unknown"),
    ],
)
def test_presence(
    people: list[Person] | None, chosen: tuple[str, ...], expected: str
) -> None:
    assert presence(people, chosen) == expected


# ----------------------------------------------------------------------
# Deciding
# ----------------------------------------------------------------------


async def test_nothing_is_held_without_rules() -> None:
    assert await _service().hold_reason("Porch", "suspicious") is None


async def test_quiet_hours_hold_all_but_critical() -> None:
    service = _service(Clock(23))
    service.save(parse_rules({"default": {"quiet_enabled": True}}))

    assert await service.hold_reason("Porch", "suspicious") == "quiet_hours"
    assert await service.hold_reason("Porch", None) == "quiet_hours"
    assert await service.hold_reason("Porch", "critical") is None


async def test_critical_can_be_held_when_the_camera_says_so() -> None:
    service = _service(Clock(23))
    service.save(
        parse_rules(
            {"cameras": {"Porch": {"quiet_enabled": True, "critical_always": False}}}
        )
    )

    assert await service.hold_reason("Porch", "critical") == "quiet_hours"
    assert await service.hold_reason("Garage", "suspicious") is None


async def test_minimum_severity_holds_what_is_below_it() -> None:
    service = _service()
    service.save(parse_rules({"default": {"min_severity": "suspicious"}}))

    assert await service.hold_reason("Porch", "routine") == "severity"
    assert await service.hold_reason("Porch", "noteworthy") == "severity"
    assert await service.hold_reason("Porch", "suspicious") is None
    assert await service.hold_reason("Porch", "critical") is None
    # A clip nothing scored has no severity to hold it to.
    assert await service.hold_reason("Porch", None) is None


@pytest.mark.parametrize(
    ("people", "reason"),
    [
        (_home("home"), "someone_home"),
        (_home("not_home"), None),
        (_home("unknown"), None),
        ([], None),
        (None, None),
    ],
)
async def test_away_only_holds_only_when_someone_is_surely_home(
    people: list[Person] | None, reason: str | None
) -> None:
    ask = AsyncMock(return_value=people)
    service = _service(people=ask)
    service.save(parse_rules({"default": {"away_only": True}}))

    assert await service.hold_reason("Porch", "suspicious") == reason
    assert await service.hold_reason("Porch", "critical") is None
    ask.assert_awaited_once()


async def test_away_only_without_home_assistant_sends() -> None:
    service = _service()
    service.save(parse_rules({"default": {"away_only": True}}))

    assert await service.people() is None
    assert await service.hold_reason("Porch", "suspicious") is None


async def test_a_rule_follows_the_camera_under_its_current_name() -> None:
    service = _service(current_name=lambda name: {"Old": "New"}.get(name, name))
    service.save(parse_rules({"cameras": {"New": {"min_severity": "critical"}}}))

    assert await service.hold_reason("Old", "suspicious") == "severity"


async def test_a_held_alert_is_noted_newest_first(caplog) -> None:
    caplog.set_level(logging.INFO)
    clock = Clock(23)
    service = _service(clock)
    service.save(parse_rules({"default": {"quiet_enabled": True}}))

    assert await service.holds("Porch", "suspicious", "c1") is True
    assert await service.holds("Porch", None, "c2") is True

    held = service.held()
    assert [entry["clip_id"] for entry in held] == ["c2", "c1"]
    assert held[1] == {
        "at": clock.at.isoformat(),
        "camera": "Porch",
        "clip_id": "c1",
        "reason": "quiet_hours",
        "severity": "suspicious",
    }
    assert "c1 from Porch held back: quiet hours" in caplog.text


async def test_an_alert_that_goes_out_is_not_noted() -> None:
    service = _service()

    assert await service.holds("Porch", "suspicious", "c1") is False
    assert service.held() == []


async def test_only_the_newest_held_alerts_are_kept() -> None:
    service = _service(Clock(23))
    service.save(parse_rules({"default": {"quiet_enabled": True}}))

    for number in range(MAX_HELD + 3):
        await service.holds("Porch", None, f"c{number}")

    held = service.held()
    assert len(held) == MAX_HELD
    assert held[0]["clip_id"] == f"c{MAX_HELD + 2}"


async def test_a_failure_while_deciding_sends_the_alert(caplog) -> None:
    service = _service(people=AsyncMock(side_effect=RuntimeError("boom")))
    service.save(parse_rules({"default": {"away_only": True}}))

    assert await service.holds("Porch", "suspicious", "c1") is False
    assert "Sending the alert" in caplog.text


async def test_a_held_alert_that_cannot_be_noted_is_still_held(caplog) -> None:
    service = _service(Clock(23))
    service.save(parse_rules({"default": {"quiet_enabled": True}}))

    with patch("os.replace", side_effect=OSError("full")):
        assert await service.holds("Porch", None, "c1") is True

    assert "Could not record a held alert" in caplog.text


# ----------------------------------------------------------------------
# Mutes
# ----------------------------------------------------------------------


async def test_a_mute_holds_its_camera_until_it_runs_out() -> None:
    clock = Clock()
    service = _service(clock)

    service.mute("Porch", 60)

    assert await service.hold_reason("porch", "suspicious") == "muted"
    assert await service.hold_reason("Porch", "critical") is None
    assert await service.hold_reason("Garage", "suspicious") is None
    assert service.mutes() == [
        {"camera": "Porch", "until": (clock.at + timedelta(hours=1)).isoformat()}
    ]
    clock.at += timedelta(hours=1)
    assert service.mutes() == []
    assert await service.hold_reason("Porch", "suspicious") is None


async def test_every_camera_can_be_muted_and_unmuted() -> None:
    service = _service()
    service.mute("Porch", 30)
    service.mute("", 30)

    assert await service.hold_reason("Garage", None) == "muted"
    assert [mute["camera"] for mute in service.mutes()] == ["", "Porch"]

    service.mute("", 0)
    service.mute("porch", 0)
    assert service.mutes() == []


async def test_a_mute_is_never_longer_than_a_day() -> None:
    clock = Clock()
    service = _service(clock)

    service.mute("Porch", MAX_MUTE_MINUTES * 10)

    until = datetime.fromisoformat(service.mutes()[0]["until"])
    assert until - clock.at == timedelta(minutes=MAX_MUTE_MINUTES)


def test_a_mute_from_an_old_alert_lands_on_the_cameras_current_name() -> None:
    service = _service(current_name=lambda name: {"Old": "New"}.get(name, name))

    service.mute("Old", 60)

    assert service.mutes()[0]["camera"] == "New"


def test_a_mute_that_cannot_be_saved_is_reported() -> None:
    service = _service()

    with patch("os.replace", side_effect=OSError("full")), pytest.raises(OSError):
        service.mute("Porch", 60)


@pytest.mark.parametrize(
    "content",
    ["not json", "[]", '{"mutes": [{"camera": "Porch"}]}', '{"held": [5]}'],
)
def test_an_unreadable_state_file_mutes_nothing(content: str, caplog) -> None:
    alert_rules.STATE_FILE.write_text(content)

    service = _service()

    assert service.mutes() == []
    assert service.held() == []
    assert "Could not read the alert mutes" in caplog.text


# ----------------------------------------------------------------------
# Renames
# ----------------------------------------------------------------------


def test_a_rename_carries_the_rule_and_the_mute() -> None:
    service = _service()
    service.save(
        parse_rules(
            {
                "cameras": {"porch": {"away_only": True}, "Door": {}, "Yard": {}},
                "people": ["person.sam"],
            }
        )
    )
    service.mute("Porch", 60)
    service.mute("Door", 30)

    service.rename_camera("Porch", "Door")

    rules, _ = service.load()
    assert set(rules.cameras) == {"Door", "Yard"}
    assert rules.cameras["Door"].away_only is True
    assert rules.people == ("person.sam",)
    assert [mute["camera"] for mute in service.mutes()] == ["Door"]


def test_a_rename_drops_what_another_camera_left_under_the_new_name() -> None:
    service = _service()
    service.save(parse_rules({"cameras": {"Door": {"away_only": True}}}))
    service.mute("Door", 30)

    service.rename_camera("Porch", "Door")

    assert service.load()[0].cameras == {}
    assert service.mutes() == []


def test_a_rename_with_nothing_to_move_writes_nothing() -> None:
    _service().rename_camera("Porch", "Door")

    assert not alert_rules.RULES_FILE.exists()
    assert not alert_rules.STATE_FILE.exists()


def test_a_rename_leaves_rules_it_cannot_read_alone() -> None:
    alert_rules.RULES_FILE.write_text("not json")

    _service().rename_camera("Porch", "Door")

    assert alert_rules.RULES_FILE.read_text() == "not json"


def test_a_rename_that_cannot_be_saved_is_logged(caplog) -> None:
    service = _service()
    service.save(parse_rules({"cameras": {"Porch": {}}}))
    service.mute("Porch", 60)

    with patch("os.replace", side_effect=OSError("full")):
        service.rename_camera("Porch", "Door")

    assert "Could not rename a camera's alert rule" in caplog.text
    assert "Could not rename a camera's mute" in caplog.text
    assert json.loads(alert_rules.RULES_FILE.read_text())["cameras"]
