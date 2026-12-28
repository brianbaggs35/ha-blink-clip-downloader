"""One alert per incident (BCD-179)."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from blink_downloader import incidents
from blink_downloader.alert_outbox import AlertMessage, AlertOutbox
from blink_downloader.analyzer import AnalysisResult
from blink_downloader.database import ClipDatabase
from blink_downloader.delivery import DELIVERED, Delivery
from blink_downloader.incidents import (
    AlertIncidents,
    IncidentSettings,
    IncidentSettingsError,
    describe,
    fits,
    group_by_time,
    load_settings,
    parse_settings,
    save_settings,
)
from blink_downloader.notification_channels import NotificationDispatcher
from blink_downloader.rich_alerts import AlertExtras

START = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _at(minutes: float) -> str:
    return (START + timedelta(minutes=minutes)).isoformat()


class _Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


def _message(
    clip_id: str = "c1",
    camera: str = "Front",
    severity: str = "suspicious",
    risk: float | None = 60.0,
) -> AlertMessage:
    return AlertMessage(
        title=f"Suspicious Activity — {camera}",
        body=f"Camera: {camera}\nSummary: {clip_id} happened",
        camera=camera,
        summary=f"{clip_id} happened",
        confidence=0.9,
        risk=risk,
        severity=severity,
        risk_override=False,
        extras=AlertExtras(clip_id=clip_id),
    )


def _row(
    clip_id: str,
    minutes: float,
    camera: str = "Front",
    severity: str = "suspicious",
    risk_score: float = 60.0,
) -> dict[str, Any]:
    return {
        "clip_id": clip_id,
        "camera": camera,
        "timestamp": _at(minutes),
        "duration": 10,
        "summary": "s",
        "severity": severity,
        "risk_score": risk_score,
    }


# ----------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------


def test_the_defaults_group_within_three_minutes_up_to_thirty() -> None:
    assert parse_settings({}) == IncidentSettings(True, 3, 30)
    assert parse_settings({"enabled": False}).to_dict() == {
        "enabled": False,
        "gap_minutes": 3,
        "max_minutes": 30,
    }


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {"enabled": "yes"},
        {"gap_minutes": 0},
        {"gap_minutes": 31},
        {"gap_minutes": 2.5},
        {"gap_minutes": True},
        {"max_minutes": 181},
        {"gap_minutes": 10, "max_minutes": 5},
    ],
)
def test_unusable_settings_are_refused(data: object) -> None:
    with pytest.raises(IncidentSettingsError) as error:
        parse_settings(data)
    assert error.value.reason


def test_saved_settings_are_read_back() -> None:
    assert load_settings() == (IncidentSettings(), False)
    save_settings(IncidentSettings(False, 5, 45))
    assert load_settings() == (IncidentSettings(False, 5, 45), False)


@pytest.mark.parametrize("text", ["not json", '{"gap_minutes": 99}'])
def test_unreadable_settings_fall_back_to_the_defaults(
    text: str, caplog: pytest.LogCaptureFixture
) -> None:
    incidents.SETTINGS_FILE.write_text(text)
    assert load_settings() == (IncidentSettings(), True)
    assert "Could not read the incident settings" in caplog.text


# ----------------------------------------------------------------------
# Which clips belong together
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("when", "belongs"),
    [(-3.1, False), (-3, True), (2, True), (8, True), (8.1, False)],
)
def test_a_clip_joins_within_the_gap_of_either_end(when: float, belongs: bool) -> None:
    first, last = START, START + timedelta(minutes=5)
    moment = START + timedelta(minutes=when)
    assert fits(first, last, moment, IncidentSettings()) is belongs


def test_an_incident_stops_growing_at_its_longest() -> None:
    settings = IncidentSettings(gap_minutes=3, max_minutes=10)
    items = [(START + timedelta(minutes=m), m) for m in range(0, 24, 2)]
    assert group_by_time(items, settings) == [
        [0, 2, 4, 6, 8, 10],
        [12, 14, 16, 18, 20, 22],
    ]


def test_grouping_reads_clips_in_the_order_they_were_recorded() -> None:
    items = [(START + timedelta(minutes=m), m) for m in (90, 1, 0, 89)]
    assert group_by_time(items, IncidentSettings()) == [[0, 1], [89, 90]]
    assert group_by_time([], IncidentSettings()) == []


def test_stored_clips_are_described_as_incidents_newest_first() -> None:
    rows = [
        _row("late", 120, "Back", "noteworthy"),
        _row("b", 1, "Back", "critical", 90),
        _row("a", 0, "Front"),
        _row("c", 2, "Front", "routine", 0),
        {**_row("bad", 3), "timestamp": "sometime"},
    ]
    newest, oldest = describe(rows, IncidentSettings())

    assert newest["id"] == "late"
    assert oldest["id"] == "a"
    assert oldest["cameras"] == ["Front", "Back"]
    assert (oldest["severity"], oldest["risk_score"]) == ("critical", 90)
    assert [c["clip_id"] for c in oldest["clips"]] == ["a", "b", "c"]
    assert (oldest["started_at"], oldest["ended_at"]) == (_at(0), _at(2))


def test_an_incident_is_kept_whole_by_the_camera_and_severity_filters() -> None:
    rows = [
        _row("a", 0, "Front", "suspicious"),
        _row("b", 1, "Back", "critical", 90),
        _row("c", 60, "Front", "routine", 0),
    ]
    settings = IncidentSettings()

    [with_back] = describe(rows, settings, camera="back")
    assert [c["clip_id"] for c in with_back["clips"]] == ["a", "b"]
    assert [i["id"] for i in describe(rows, settings, min_severity="critical")] == ["a"]
    # A clip the security layer never assessed has no severity.
    assert describe(rows, settings)[0]["severity"] == ""


# ----------------------------------------------------------------------
# Alerts
# ----------------------------------------------------------------------


async def test_five_clips_on_three_cameras_make_one_incident() -> None:
    alerts = AlertIncidents(clock=_Clock())
    cameras = ["Front", "Back", "Side", "Front", "Back"]
    plans = []
    for number, camera in enumerate(cameras):
        plan = await alerts.plan(_message(f"c{number}", camera), _at(number))
        assert plan is not None
        if plan.rise:
            alerts.note_sounded(plan.incident_id, f"c{number}")
        plans.append(plan)

    assert len({p.incident_id for p in plans}) == 1
    assert [p.rise for p in plans] == [True, False, False, False, False]
    assert plans[0].sounded == ()
    assert all(p.sounded == ("c0",) for p in plans[1:])
    # The first alert is worded as ever; later ones say what there is.
    assert plans[0].message.body == "Camera: Front\nSummary: c0 happened"
    assert plans[0].message.extras.incident_id == plans[0].incident_id
    line = "Incident: 5 clips from Front, Back and Side,"
    assert line in plans[-1].message.body
    assert line in plans[-1].message.summary


async def test_clips_an_hour_apart_are_two_incidents() -> None:
    alerts = AlertIncidents(clock=_Clock())
    first = await alerts.plan(_message("a"), _at(0))
    second = await alerts.plan(_message("b"), _at(60))

    assert first
    assert second
    assert first.incident_id != second.incident_id
    assert second.rise
    assert "Incident:" not in second.message.body


async def test_a_more_severe_clip_alerts_again_and_leads_the_notification() -> None:
    alerts = AlertIncidents(clock=_Clock())
    first = await alerts.plan(_message("a"), _at(0))
    assert first
    alerts.note_sounded(first.incident_id, "a")
    worse = await alerts.plan(_message("b", "Back", "critical", 90), _at(1))
    assert worse
    alerts.note_sounded(worse.incident_id, "b")
    lesser = await alerts.plan(_message("c", "Side"), _at(2))
    assert lesser

    assert (worse.rise, worse.sounded) == (True, ("a",))
    assert worse.message.severity == "critical"
    # A lesser clip only adds to the line; the notification keeps the worst.
    assert not lesser.rise
    assert lesser.sounded == ("b",)
    assert lesser.message.extras.clip_id == "b"
    assert lesser.message.body.startswith("Camera: Back\nSummary: b happened\n")
    assert "Incident: 3 clips from Front, Back and Side" in lesser.message.body


async def test_without_the_security_layer_nothing_is_more_severe() -> None:
    alerts = AlertIncidents(clock=_Clock())
    await alerts.plan(_message("a", severity="routine", risk=None), _at(0))
    plan = await alerts.plan(_message("b", severity="critical", risk=None), _at(1))
    assert plan
    assert not plan.rise
    assert plan.message.extras.clip_id == "b"


async def test_clips_analyzed_out_of_order_join_the_same_incident() -> None:
    alerts = AlertIncidents(clock=_Clock())
    first = await alerts.plan(_message("late"), _at(4))
    earlier = await alerts.plan(_message("early", "Back"), _at(2))
    assert first
    assert earlier
    assert first.incident_id == earlier.incident_id
    assert earlier.message.body.count("Incident: 2 clips from Back and Front") == 1


async def test_a_clip_that_fits_two_incidents_joins_the_nearer() -> None:
    save_settings(IncidentSettings(gap_minutes=3, max_minutes=30))
    alerts = AlertIncidents(clock=_Clock())
    old = await alerts.plan(_message("a"), _at(0))
    new = await alerts.plan(_message("b"), _at(5))
    between = await alerts.plan(_message("c"), _at(3))
    assert old
    assert new
    assert between
    assert old.incident_id != new.incident_id
    assert between.incident_id == new.incident_id


async def test_analyzing_a_clip_again_does_not_add_it_twice() -> None:
    alerts = AlertIncidents(clock=_Clock())
    await alerts.plan(_message("a"), _at(0))
    again = await alerts.plan(_message("a", risk=30.0, severity="noteworthy"), _at(0))
    assert again
    assert not again.rise
    assert "Incident:" not in again.message.body
    assert again.message.severity == "noteworthy"


async def test_an_incident_marked_not_a_threat_takes_no_more_clips() -> None:
    dismissed = AsyncMock(return_value=False)
    alerts = AlertIncidents(dismissed=dismissed, clock=_Clock())
    first = await alerts.plan(_message("a"), _at(0))
    second = await alerts.plan(_message("b"), _at(1))
    dismissed.return_value = True
    third = await alerts.plan(_message("c"), _at(2))

    assert first
    assert second
    assert third
    assert second.incident_id == first.incident_id
    assert third.incident_id != first.incident_id
    assert third.rise
    dismissed.assert_awaited_with(["a", "b"])
    stored = json.loads(incidents.STATE_FILE.read_text())["incidents"]
    assert [i["id"] for i in stored] == [third.incident_id]


async def test_an_incident_is_forgotten_once_nothing_has_touched_it() -> None:
    clock = _Clock()
    alerts = AlertIncidents(clock=clock)
    first = await alerts.plan(_message("a"), _at(0))
    clock.now += timedelta(hours=7)
    later = await alerts.plan(_message("b"), _at(1))
    assert first
    assert later
    assert first.incident_id != later.incident_id


async def test_only_so_many_incidents_and_clips_are_kept() -> None:
    alerts = AlertIncidents(clock=_Clock())
    with patch.object(incidents, "_MAX_KEPT", 2):
        for hour in range(4):
            await alerts.plan(_message(f"c{hour}"), _at(hour * 60))
    assert len(json.loads(incidents.STATE_FILE.read_text())["incidents"]) == 2
    with patch.object(incidents, "_MAX_CLIPS", 2):
        for number in range(3):
            await alerts.plan(_message(f"d{number}"), _at(600 + number))
    newest = json.loads(incidents.STATE_FILE.read_text())["incidents"]
    assert [c["clip_id"] for i in newest for c in i["clips"]][:2] == ["d1", "d2"]


@pytest.mark.parametrize(
    ("clip_id", "recorded_at"), [("a", ""), ("a", "sometime"), ("", _at(0))]
)
async def test_a_clip_that_cannot_be_placed_alerts_on_its_own(
    clip_id: str, recorded_at: str
) -> None:
    alerts = AlertIncidents(clock=_Clock())
    assert await alerts.plan(_message(clip_id), recorded_at) is None


async def test_switching_grouping_off_keeps_one_alert_per_clip() -> None:
    save_settings(IncidentSettings(enabled=False))
    alerts = AlertIncidents(clock=_Clock())
    assert await alerts.plan(_message("a"), _at(0)) is None
    assert not incidents.STATE_FILE.exists()


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"incidents": [{}]}',
        json.dumps(
            {
                "incidents": [
                    {"id": "x", "clips": [], "lead": "", "sounded": [], "touched": ""}
                ]
            }
        ),
    ],
)
async def test_unreadable_state_starts_over(
    text: str, caplog: pytest.LogCaptureFixture
) -> None:
    incidents.STATE_FILE.write_text(text)
    with caplog.at_level(logging.WARNING):
        plan = await AlertIncidents(clock=_Clock()).plan(_message("a"), _at(0))
    assert plan
    assert plan.rise
    assert "Could not read the open incidents" in caplog.text


async def test_a_failure_while_grouping_sends_the_alert_on_its_own(
    caplog: pytest.LogCaptureFixture,
) -> None:
    alerts = AlertIncidents(clock=_Clock())
    with patch("os.replace", side_effect=OSError("disk full")):
        assert await alerts.plan(_message("a"), _at(0)) is None
    assert "grouping failed" in caplog.text


async def test_failing_to_note_a_sounded_alert_is_only_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    alerts = AlertIncidents(clock=_Clock())
    plan = await alerts.plan(_message("a"), _at(0))
    assert plan
    with patch("os.replace", side_effect=OSError("disk full")):
        alerts.note_sounded(plan.incident_id, "a")
    assert "Could not record an incident's alert" in caplog.text
    # Other incidents are left as they were.
    alerts.note_sounded("nothing", "a")
    [stored] = json.loads(incidents.STATE_FILE.read_text())["incidents"]
    assert stored["sounded"] == []


# ----------------------------------------------------------------------
# Through the dispatcher
# ----------------------------------------------------------------------


class _Phone:
    """A dispatcher with every channel, recording what would have been sent."""

    def __init__(
        self, db: ClipDatabase, *, grouping: bool = True, target: str = "mobile_app_x"
    ) -> None:
        self.clock = _Clock()
        self.sent: list[tuple[str, AlertMessage]] = []
        self.outcomes: dict[str, list[Delivery]] = {}
        self.dispatcher = NotificationDispatcher(
            supervisor_token="t",
            mobile_app_target=target,
            mobile_app_enabled=True,
            ha_notify_enabled=True,
            smtp_enabled=True,
            smtp_host="mail",
            smtp_recipients=["a@b.c"],
            discord_enabled=True,
            discord_webhook_url="http://discord.invalid/hook",
        )
        patch.object(self.dispatcher, "deliver", self._deliver).start()
        self.outbox = AlertOutbox(db, self.dispatcher.deliver, clock=self.clock)
        self.dispatcher.attach_outbox(self.outbox)
        if grouping:
            self.dispatcher.attach_incidents(
                AlertIncidents(dismissed=db.any_marked_not_a_threat, clock=self.clock)
            )

    async def _deliver(self, channel: str, message: AlertMessage) -> Delivery:
        self.sent.append((channel, message))
        script = self.outcomes.get(channel)
        return script.pop(0) if script else DELIVERED

    async def alert(
        self,
        clip_id: str,
        minutes: float,
        camera: str = "Front",
        severity: str = "suspicious",
        rated: bool = True,
    ) -> None:
        self.sent.clear()
        await self.dispatcher.dispatch(
            _result(clip_id, camera, severity, rated),
            {"id": clip_id, "timestamp": _at(minutes), "camera": camera},
        )

    def loud(self) -> list[str]:
        return sorted(c for c, m in self.sent if not m.extras.quiet)

    def quiet(self) -> list[str]:
        return sorted(c for c, m in self.sent if m.extras.quiet)


def _result(
    clip_id: str, camera: str, severity: str, rated: bool = True
) -> AnalysisResult:
    score = 90.0 if severity == "critical" else 60.0
    return AnalysisResult(
        clip_id=clip_id,
        camera=camera,
        model="test",
        response_text="",
        is_suspicious=True,
        confidence=0.9,
        summary=f"{clip_id} happened",
        frame_count=1,
        analysis_duration=1.0,
        analyzed_at=_at(0),
        risk_score=score if rated else 0.0,
        severity=severity,
    )


ALL = ["discord", "email", "ha", "mobile"]


@pytest.fixture(autouse=True)
def _stop_patches() -> Any:
    yield
    patch.stopall()


async def test_one_visit_is_one_alert_that_updates(db: ClipDatabase) -> None:
    phone = _Phone(db)
    await phone.alert("c0", 0)
    assert (phone.loud(), phone.quiet()) == (ALL, [])
    first = phone.sent[0][1].extras.incident_id

    for number, camera in enumerate(["Back", "Side", "Front", "Back"], start=1):
        await phone.alert(f"c{number}", number, camera)
        # The notification is updated without a sound; mail and Discord
        # cannot be updated, so they hear nothing more.
        assert (phone.loud(), phone.quiet()) == ([], ["ha", "mobile"])
        assert {m.extras.incident_id for _, m in phone.sent} == {first}

    assert "Incident: 5 clips from Front, Back and Side" in phone.sent[0][1].body


@pytest.mark.parametrize(
    ("target", "sent_again", "updated"),
    [
        ("mobile_app_x", ["discord", "email"], ["ha", "mobile"]),
        ("family_group", ["discord", "email", "mobile"], ["ha"]),
    ],
)
async def test_an_unrated_clip_is_sent_where_nothing_can_be_updated(
    db: ClipDatabase, target: str, sent_again: list[str], updated: list[str]
) -> None:
    """Without a rating, nothing says the later clip is no worse."""
    phone = _Phone(db, target=target)
    await phone.alert("a", 0, rated=False)
    assert (phone.loud(), phone.quiet()) == (ALL, [])
    for number, camera in enumerate(["Back", "Side"], start=1):
        await phone.alert(f"b{number}", number, camera, rated=False)
        assert (phone.loud(), phone.quiet()) == (sent_again, updated)
        assert all(m.body.startswith(f"Camera: {camera}") for _, m in phone.sent)
    assert "Incident: 3 clips from Front, Back and Side" in phone.sent[0][1].body


async def test_an_unrated_clip_of_a_rated_incident_is_sent_as_itself(
    db: ClipDatabase,
) -> None:
    phone = _Phone(db)
    await phone.alert("a", 0)
    await phone.alert("b", 1, "Back", rated=False)
    # The notifications keep showing the rated clip; the mail is about this one.
    assert {c: m.extras.clip_id for c, m in phone.sent} == {
        "ha": "a",
        "mobile": "a",
        "discord": "b",
        "email": "b",
    }


async def test_an_unrated_clip_is_retried_like_any_alert(db: ClipDatabase) -> None:
    phone = _Phone(db)
    await phone.alert("a", 0, rated=False)
    phone.outcomes = {"email": [Delivery(error="down")]}
    await phone.alert("b", 1, rated=False)
    phone.sent.clear()
    phone.clock.now += timedelta(minutes=1)
    await phone.outbox.deliver_due("email")
    assert [(c, m.extras.clip_id) for c, m in phone.sent] == [("email", "b")]


async def test_events_an_hour_apart_alert_twice(db: ClipDatabase) -> None:
    phone = _Phone(db)
    await phone.alert("a", 0)
    await phone.alert("b", 60)
    assert (phone.loud(), phone.quiet()) == (ALL, [])


async def test_a_rise_to_critical_alerts_again(db: ClipDatabase) -> None:
    phone = _Phone(db)
    await phone.alert("a", 0)
    await phone.alert("b", 1, "Back", "critical")
    assert (phone.loud(), phone.quiet()) == (ALL, [])
    await phone.alert("c", 2)
    assert (phone.loud(), phone.quiet()) == ([], ["ha", "mobile"])
    assert phone.sent[0][1].severity == "critical"


async def test_a_channel_that_has_not_alerted_yet_still_does(
    db: ClipDatabase,
) -> None:
    phone = _Phone(db)
    refused = Delivery(error="404", permanent=True, status=404)
    down = Delivery(error="down")
    phone.outcomes = {"email": [refused], "mobile": [down]}
    await phone.alert("a", 0)
    await phone.alert("b", 1)

    # Email never got one, so it is sent with a sound. The phone's first is
    # still waiting to be retried, so nothing goes to it now.
    assert (phone.loud(), phone.quiet()) == (["email"], ["ha"])
    phone.sent.clear()
    phone.clock.now += timedelta(minutes=1)
    await phone.outbox.deliver_due("mobile")
    [(_, retried)] = phone.sent
    assert retried.extras.clip_id == "a"
    assert not retried.extras.quiet


async def test_a_more_severe_alert_replaces_one_still_waiting(
    db: ClipDatabase,
) -> None:
    phone = _Phone(db)
    phone.outcomes = {"mobile": [Delivery(error="down"), Delivery(error="down")]}
    await phone.alert("a", 0)
    await phone.alert("b", 1, severity="critical")

    assert db._pool is not None
    rows = await db._pool.fetch(
        "SELECT clip_id, status FROM alert_deliveries WHERE channel = 'mobile'"
    )
    assert [(r["clip_id"], r["status"]) for r in rows] == [("b", "pending")]


async def test_not_a_threat_makes_the_next_clip_alert_in_full(
    db: ClipDatabase,
) -> None:
    phone = _Phone(db)
    await phone.alert("a", 0)
    await db.add_clip({"id": "a", "camera": "Front", "timestamp": _at(0)})
    await db.add_feedback("a", "Front", None, True, 0.9, correct=False)
    await phone.alert("b", 1)
    assert (phone.loud(), phone.quiet()) == (ALL, [])


async def test_a_phone_that_cannot_replace_a_notification_gets_one(
    db: ClipDatabase,
) -> None:
    phone = _Phone(db, target="telegram")
    await phone.alert("a", 0)
    await phone.alert("b", 1)
    assert (phone.loud(), phone.quiet()) == ([], ["ha"])


async def test_a_failed_quiet_update_is_logged_and_left(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    phone = _Phone(db)
    await phone.alert("a", 0)
    phone.outcomes = {"mobile": [Delivery(error="The server answered HTTP 500")]}
    await phone.alert("b", 1)

    assert "Could not update the incident's mobile notification" in caplog.text
    assert db._pool is not None
    waiting = await db._pool.fetchval(
        "SELECT COUNT(*) FROM alert_deliveries WHERE status = 'pending'"
    )
    assert waiting == 0


async def test_with_grouping_off_every_clip_alerts_as_before(
    db: ClipDatabase,
) -> None:
    save_settings(IncidentSettings(enabled=False))
    phone = _Phone(db)
    await phone.alert("a", 0)
    await phone.alert("b", 1)
    assert (phone.loud(), phone.quiet()) == (ALL, [])
    assert {m.extras.incident_id for _, m in phone.sent} == {""}


async def test_an_unreadable_delivery_record_sends_the_alert(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    phone = _Phone(db)
    await phone.alert("a", 0)
    with patch.object(
        db, "get_alert_delivery_state", AsyncMock(side_effect=OSError("gone"))
    ):
        await phone.alert("b", 1)
    assert (phone.loud(), phone.quiet()) == (ALL, [])
    assert "Could not read what was delivered" in caplog.text


async def test_without_a_database_pool_nothing_is_known_or_dropped() -> None:
    unused = ClipDatabase("postgresql://unused")
    assert await unused.get_alert_delivery_state("mobile", ["a"]) == "none"
    await unused.drop_waiting_alerts("mobile", ["a"])
    assert await unused.any_marked_not_a_threat(["a"]) is False
    assert await unused.get_incident_clips() == []


class _Recorder:
    """An aiohttp session that keeps what Home Assistant would be sent."""

    closed = False

    def __init__(self, *statuses: int) -> None:
        self.statuses = list(statuses)
        self.posts: list[tuple[str, dict[str, Any]]] = []

    def post(self, url: str, **kwargs: Any) -> Any:
        self.posts.append((url, kwargs["json"]))
        response = AsyncMock()
        response.status = self.statuses.pop(0) if self.statuses else 200
        response.__aenter__.return_value = response
        return response

    async def close(self) -> None:
        return None


def _home_assistant(recorder: _Recorder) -> NotificationDispatcher:
    dispatcher = NotificationDispatcher(
        supervisor_token="t",
        mobile_app_target="mobile_app_phone",
        mobile_app_enabled=True,
        ha_notify_enabled=True,
    )
    patch.object(dispatcher, "_get_session", return_value=recorder).start()
    return dispatcher


def _incident_message(*, quiet: bool) -> AlertMessage:
    message = _message("c1")
    extras = AlertExtras(clip_id="c1", incident_id="abc", quiet=quiet)
    return AlertMessage(**{**message.__dict__, "extras": extras})


@pytest.mark.parametrize("quiet", [False, True])
async def test_home_assistant_is_told_to_replace_the_notification(
    quiet: bool,
) -> None:
    recorder = _Recorder()
    dispatcher = _home_assistant(recorder)
    message = _incident_message(quiet=quiet)
    assert (await dispatcher.deliver("mobile", message)).ok
    assert (await dispatcher.deliver("ha", message)).ok

    (_, push), (_, persistent) = recorder.posts
    expected: dict[str, Any] = {"tag": "blink-incident-abc"}
    if quiet:
        expected["alert_once"] = True
        expected["push"] = {"sound": "none", "interruption-level": "passive"}
    assert push["data"] == expected
    assert persistent["notification_id"] == "blink_incident_abc"


async def test_a_refused_quiet_update_is_not_resent_with_a_sound() -> None:
    recorder = _Recorder(400)
    dispatcher = _home_assistant(recorder)
    outcome = await dispatcher.deliver("mobile", _incident_message(quiet=True))
    assert not outcome.ok
    assert len(recorder.posts) == 1
