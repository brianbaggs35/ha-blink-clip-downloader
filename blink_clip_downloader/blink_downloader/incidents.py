"""One alert per incident, for suspicious clips recorded close together.

Blink cuts long activity into short clips, often on several cameras, so one
visit would otherwise alert once per clip. A clip recorded within a few
minutes of an incident's first or last clip joins it. The first clip alerts as
before, at once; later clips update that notification without a sound, unless
one is rated more severe than the incident was, which alerts again. A later
clip with no rating at all could be anything, so email, Discord and other
channels that cannot update a message are sent it too.

This only changes which alerts are sent and what they say. It never changes a
clip's verdict, and it does not claim that two clips show the same person or
car: nothing here establishes that.

``/data/incident_settings.json`` holds what the Settings tab saves and
``/data/alert_incidents_state.json`` the incidents still open. Anything that
goes wrong sends the alert.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Self

from .alert_outbox import AlertMessage
from .atomic_write import write_atomic
from .rich_alerts import parse_instant
from .security.events import severity_rank

_LOGGER = logging.getLogger(__name__)

SETTINGS_FILE = Path("/data/incident_settings.json")
STATE_FILE = Path("/data/alert_incidents_state.json")

MAX_GAP_MINUTES = 30
MAX_SPAN_MINUTES = 180
# An incident nothing has joined or updated for this long is forgotten.
_KEEP_FOR = timedelta(hours=6)
_MAX_KEPT = 50
_MAX_CLIPS = 200


class IncidentSettingsError(ValueError):
    """Submitted settings are not usable; ``reason`` says why.

    ``reason`` is always one of this module's own fixed sentences.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class IncidentSettings:
    """What the Settings tab saves about incidents."""

    #: One alert per incident; off keeps one alert per clip.
    enabled: bool = True
    #: A clip joins when recorded within this long of the incident.
    gap_minutes: int = 3
    #: The longest an incident may run from its first clip to its last.
    max_minutes: int = 30

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _minutes(data: Mapping[str, Any], key: str, default: int, most: int) -> int:
    value = data.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= most:
        raise IncidentSettingsError(
            f"Choose whole minutes: 1 to {MAX_GAP_MINUTES} between clips and "
            f"1 to {MAX_SPAN_MINUTES} for the whole incident"
        )
    return value


def parse_settings(data: object) -> IncidentSettings:
    """Settings from JSON, refusing anything it does not understand."""
    if not isinstance(data, Mapping):
        raise IncidentSettingsError("The settings must be an object")
    defaults = IncidentSettings()
    enabled = data.get("enabled", defaults.enabled)
    if not isinstance(enabled, bool):
        raise IncidentSettingsError("Grouping must be on or off")
    gap = _minutes(data, "gap_minutes", defaults.gap_minutes, MAX_GAP_MINUTES)
    span = _minutes(data, "max_minutes", defaults.max_minutes, MAX_SPAN_MINUTES)
    if span < gap:
        raise IncidentSettingsError(
            "An incident cannot be shorter than the gap between its clips"
        )
    return IncidentSettings(enabled=enabled, gap_minutes=gap, max_minutes=span)


def load_settings() -> tuple[IncidentSettings, bool]:
    """The saved settings, and whether a saved file could not be read."""
    try:
        return parse_settings(json.loads(SETTINGS_FILE.read_text())), False
    except FileNotFoundError:
        return IncidentSettings(), False
    except (OSError, ValueError) as exc:
        _LOGGER.warning("Could not read the incident settings: %s", exc)
        return IncidentSettings(), True


def save_settings(settings: IncidentSettings) -> None:
    """Replace the saved settings. Raises OSError when they cannot be written."""
    write_atomic(SETTINGS_FILE, json.dumps(settings.to_dict(), indent=2))


def fits(
    first: datetime, last: datetime, when: datetime, settings: IncidentSettings
) -> bool:
    """Whether a clip recorded at *when* belongs to an incident running from
    *first* to *last*.

    Clips are not always analyzed in the order they were recorded, so *when*
    may also fall before the incident.
    """
    gap = timedelta(minutes=settings.gap_minutes)
    span = max(last, when) - min(first, when)
    return first - gap <= when <= last + gap and span <= timedelta(
        minutes=settings.max_minutes
    )


def group_by_time[T](
    items: Iterable[tuple[datetime, T]], settings: IncidentSettings
) -> list[list[T]]:
    """Split timed *items* into incidents, each oldest first."""
    groups: list[list[T]] = []
    first = last = datetime.min.replace(tzinfo=UTC)
    for when, item in sorted(items, key=lambda pair: pair[0]):
        if groups and fits(first, last, when, settings):
            groups[-1].append(item)
        else:
            groups.append([item])
            first = when
        last = when
    return groups


def _clip_rank(row: Mapping[str, Any]) -> int:
    """A stored verdict's severity rank; 0 when it was never assessed."""
    return severity_rank(row["severity"]) if row["risk_score"] else 0


def describe(
    rows: Iterable[Mapping[str, Any]],
    settings: IncidentSettings,
    *,
    camera: str | None = None,
    min_severity: str | None = None,
) -> list[dict[str, Any]]:
    """Stored suspicious clips as incidents for the web UI, newest first.

    An incident is as severe as its most severe clip. *camera* keeps those
    with a clip from it, whole, and *min_severity* those at least that severe.
    A clip with no readable recording time is left out.
    """
    timed = [
        (when, row)
        for row in rows
        if (when := parse_instant(str(row["timestamp"]))) is not None
    ]
    incidents: list[dict[str, Any]] = []
    for clips in reversed(group_by_time(timed, settings)):
        worst = max(clips, key=lambda r: (_clip_rank(r), r["risk_score"]))
        cameras = list(dict.fromkeys(str(r["camera"]) for r in clips))
        if camera and camera.casefold() not in (c.casefold() for c in cameras):
            continue
        if min_severity and _clip_rank(worst) < severity_rank(min_severity):
            continue
        incidents.append(
            {
                "id": str(clips[0]["clip_id"]),
                "started_at": clips[0]["timestamp"],
                "ended_at": clips[-1]["timestamp"],
                "cameras": cameras,
                "severity": worst["severity"] if worst["risk_score"] else "",
                "risk_score": worst["risk_score"],
                "clips": [dict(r) for r in clips],
            }
        )
    return incidents


@dataclass(frozen=True)
class Member:
    """One alerted clip of an incident."""

    clip_id: str
    camera: str
    at: str
    rank: int


@dataclass(frozen=True)
class Incident:
    """An incident still open to later clips."""

    id: str
    clips: tuple[Member, ...]
    #: The alert of the most severe clip (the newest of equals), as stored.
    lead: str
    #: Clip ids that alerts with a sound were sent under since the severity
    #: last rose.
    sounded: tuple[str, ...]
    touched: str

    @property
    def rank(self) -> int:
        return max(clip.rank for clip in self.clips)

    def updated(
        self,
        *,
        clips: tuple[Member, ...],
        lead: str,
        sounded: tuple[str, ...],
        touched: str,
    ) -> Self:
        """This incident after another clip has joined it."""
        return replace(self, clips=clips, lead=lead, sounded=sounded, touched=touched)

    @property
    def times(self) -> list[datetime]:
        return [datetime.fromisoformat(clip.at) for clip in self.clips]

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Incident:
        incident = cls(
            id=str(data["id"]),
            clips=tuple(Member(**clip) for clip in data["clips"]),
            lead=str(data["lead"]),
            sounded=tuple(str(i) for i in data["sounded"]),
            touched=str(data["touched"]),
        )
        # An entry that cannot be used would fail every later alert.
        if not incident.times:
            raise ValueError("an incident without clips")
        datetime.fromisoformat(incident.touched)
        return incident


@dataclass(frozen=True)
class Plan:
    """How to send one clip's alert."""

    message: AlertMessage
    #: This clip's own alert, where ``message`` may be a more severe clip's.
    own: AlertMessage
    #: Whether this clip has a severity rating to compare with the incident's.
    rated: bool
    incident_id: str
    #: A new incident, or a more severe clip: every channel alerts with a sound.
    rise: bool
    #: Clip ids of the sounded alerts that went before this one.
    sounded: tuple[str, ...]


def _names(cameras: Sequence[str]) -> str:
    if len(cameras) == 1:
        return cameras[0]
    return f"{', '.join(cameras[:-1])} and {cameras[-1]}"


def summary_line(incident: Incident) -> str:
    """What the incident holds, in the add-on's local time."""
    ordered = sorted(incident.clips, key=lambda c: datetime.fromisoformat(c.at))
    cameras = list(dict.fromkeys(clip.camera for clip in ordered))
    first, last = (
        datetime.fromisoformat(clip.at).astimezone().strftime("%H:%M")
        for clip in (ordered[0], ordered[-1])
    )
    when = first if first == last else f"{first} to {last}"
    return f"Incident: {len(ordered)} clips from {_names(cameras)}, {when}."


def _worded(lead: AlertMessage, incident: Incident) -> AlertMessage:
    """*lead* carrying the incident's id and, from the second clip, its line."""
    message = lead.with_extras(incident_id=incident.id)
    if len(incident.clips) < 2:
        return message
    return message.followed_by(summary_line(incident))


class AlertIncidents:
    """Keeps the open incidents and says how each new alert fits them."""

    def __init__(
        self,
        *,
        dismissed: Callable[[list[str]], Awaitable[bool]] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        #: Whether any of the clips has been marked "Not a threat".
        self._dismissed = dismissed
        self._clock = clock

    def _read(self) -> list[Incident]:
        try:
            entries = json.loads(STATE_FILE.read_text())["incidents"]
            oldest = self._clock() - _KEEP_FOR
            return [
                incident
                for incident in map(Incident.from_dict, entries)
                if datetime.fromisoformat(incident.touched) > oldest
            ]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError, KeyError) as exc:
            _LOGGER.warning("Could not read the open incidents: %s", exc)
            return []

    def _write(self, incidents: list[Incident]) -> None:
        kept = sorted(incidents, key=lambda i: i.touched, reverse=True)[:_MAX_KEPT]
        write_atomic(STATE_FILE, json.dumps({"incidents": [asdict(i) for i in kept]}))

    async def plan(self, message: AlertMessage, recorded_at: str) -> Plan | None:
        """Place *message*'s clip in an incident and say how to send it.

        None sends it on its own, as without grouping: grouping is off, the
        clip says nothing about when it was recorded, or something failed.
        """
        try:
            return await self._plan(message, recorded_at)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Sending the alert on its own; grouping failed: %s", exc)
            return None

    async def _plan(self, message: AlertMessage, recorded_at: str) -> Plan | None:
        settings, _failed = load_settings()
        when = parse_instant(recorded_at)
        clip_id = message.extras.clip_id
        if not settings.enabled or when is None or not clip_id:
            return None
        rank = severity_rank(message.severity) if message.risk is not None else 0
        member = Member(clip_id, message.camera, when.isoformat(), rank)
        incidents = self._read()
        found = await self._find(incidents, when, settings)
        stored = message.to_stored()[0]
        now = self._clock().isoformat()
        if found is None:
            incident = Incident(uuid.uuid4().hex[:12], (member,), stored, (), now)
            rise, earlier = True, ()
            worded = own = _worded(message, incident)
        else:
            rise = rank > found.rank
            earlier = found.sounded
            others = [c for c in found.clips if c.clip_id != clip_id]
            clips = (*others, member)[-_MAX_CLIPS:]
            # The notification shows the most severe clip, so a lesser one
            # only adds to the incident's line.
            lead = AlertMessage.from_stored(found.lead, None)
            leads = rank >= found.rank or lead.extras.clip_id == clip_id
            incident = found.updated(
                clips=clips,
                lead=stored if leads else found.lead,
                sounded=() if rise else found.sounded,
                touched=now,
            )
            own = _worded(message, incident)
            worded = own if leads else _worded(lead, incident)
        self._write([incident, *(i for i in incidents if i.id != incident.id)])
        return Plan(worded, own, message.risk is not None, incident.id, rise, earlier)

    async def _find(
        self,
        incidents: list[Incident],
        when: datetime,
        settings: IncidentSettings,
    ) -> Incident | None:
        """The open incident a clip recorded at *when* belongs to.

        One holding a clip marked "Not a threat" takes no more: its alert was
        judged and put away, so whatever comes next alerts in full.
        """
        matching = [
            i for i in incidents if fits(min(i.times), max(i.times), when, settings)
        ]
        matching.sort(key=lambda i: min(abs(t - when) for t in i.times))
        for incident in matching:
            ids = [clip.clip_id for clip in incident.clips]
            if self._dismissed is None or not await self._dismissed(ids):
                return incident
            incidents.remove(incident)
        return None

    def note_sounded(self, incident_id: str, clip_id: str) -> None:
        """Remember that an alert with a sound went out under *clip_id*."""
        try:
            self._write(
                [
                    replace(i, sounded=tuple(dict.fromkeys((*i.sounded, clip_id))))
                    if i.id == incident_id
                    else i
                    for i in self._read()
                ]
            )
        except OSError as exc:
            _LOGGER.warning("Could not record an incident's alert: %s", exc)
