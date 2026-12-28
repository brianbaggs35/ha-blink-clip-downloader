"""Turning classified sounds into security events.

The camera cannot see round a corner and cannot see in the dark, but the
microphone hears both. Glass going at the back of the house while nothing
at all is in frame is the case a purely visual security layer is blind to
by construction, and it is not a marginal one — it is what a break-in
sounds like.

This module is the audio half of :mod:`.detector`. It is deliberately much
smaller and much more conservative, because the evidence is much weaker: a
sound classifier working on compressed outdoor camera audio is wrong far
more often than bounding boxes are. Three rules keep that honest:

* **Only sounds with a near-zero routine-household rate raise an event.**
  That is the same test :data:`.events.BYPASS_BLOCKING_EVENTS` applies.
  Speech, footsteps, a dog, a car, a door, a power tool all reach the AI
  as a hint and stop there: each is something an ordinary household
  produces daily, and an event that fires daily is noise wearing a
  security label. Breaking glass, gunfire and an alarm going off are not
  daily.
* **A general sound needs a second one.** "Glass" is every glass sound and
  "Smash, crash" anything smashing, so neither means breaking glass without
  another breaking sound in the same clip.
* **The bar to raise an event is far higher than the bar to mention one.**
  ``vision.audio`` reports anything over 15% because the AI weighs it
  against the frames. An event here moves a risk score and can raise an
  alert by itself, so it needs :data:`_EVENT_CONFIDENCE`.
* **Nothing here is a verdict.** These are events like any other: scored
  in :mod:`.scoring`, described to the AI provider in :mod:`.narrative` as
  something to reconcile with what it can see.

Nothing in this package imports :mod:`blink_downloader.vision` — the
classified labels arrive as plain ``(label, score)`` pairs, so this module
and its tests need no torch, no transformers and no audio at all.
"""

from __future__ import annotations

import re

from .events import SecurityEvent, SecurityEventType, Severity

#: Confidence a classified sound needs before it becomes an event rather
#: than merely a hint. Judgement, not a measurement: the classifier's
#: real-world false-positive rate on Blink audio is not something this
#: repository can measure, so the bar is set well above the 15% reporting
#: floor and the consequences of being wrong are bounded by the fact that
#: the AI provider is told the sound is a guess and asked to reconcile it
#: with the frames.
_EVENT_CONFIDENCE = 0.5


def matches_any(label: str, keywords: frozenset[str]) -> bool:
    """True when *label* contains any of *keywords* as a whole word.

    Word boundaries rather than a plain substring test, so "Cartoon" is
    not a car and "Glasses" is not breaking glass. Keyword matching rather
    than an exact class allow-list because AudioSet checkpoints spell the
    same class several ways ("Gunshot, gunfire", "Smoke detector, smoke
    alarm") and an allow-list pinned to one spelling silently matches
    nothing the day the model id changes.
    """
    lowered = label.lower()
    return any(
        re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", lowered)
        for word in keywords
    )


#: Sounds that can mean glass being broken. "Breaking" on its own is
#: deliberately absent — it is a class in its own right and matches far too
#: much. It only backs one of these up (see :data:`_BREAKING_WORDS`).
GLASS_KEYWORDS: frozenset[str] = frozenset({"glass", "shatter", "smash"})

#: The words that say something broke, each mapped to the idea it names, so
#: that "Break" and "Breaking" do not count as two.
_BREAKING_WORDS: dict[str, str] = {
    "glass": "glass",
    "shatter": "shatter",
    "smash": "smash",
    "break": "break",
    "breaking": "break",
}

#: Confidence the second breaking sound needs before it backs up "Glass" or
#: "Smash, crash". The same 15% ``vision.audio`` needs to mention a sound at
#: all. A judgement call, not a measurement: it is low on purpose, because a
#: missed glass break costs more than a false one.
_CORROBORATION_CONFIDENCE = 0.15

#: Gunfire and explosions. Rare enough at a home that a false positive
#: costs one notification, and severe enough that a miss costs everything.
GUNSHOT_KEYWORDS: frozenset[str] = frozenset({"gunshot", "gunfire", "explosion"})

#: An alarm actually sounding: a car alarm, a house alarm, a smoke
#: detector. A passing emergency siren matches too and is the known false
#: positive here, which is why this one scores well below the other two
#: and cannot force an alert on its own.
ALARM_KEYWORDS: frozenset[str] = frozenset({"alarm", "siren", "smoke detector"})

#: AudioSet's one alarm class that an ordinary household produces daily. It
#: stays a hint and raises nothing.
_ALARM_CLOCK: frozenset[str] = frozenset({"alarm clock"})

#: The class AudioSet files an alarm clock under, so a ringing clock is
#: normally heard as both.
_GENERAL_ALARM_LABEL = "alarm"

_RULES: tuple[tuple[frozenset[str], SecurityEventType, Severity, str], ...] = (
    (
        GLASS_KEYWORDS,
        SecurityEventType.GLASS_BREAK_HEARD,
        Severity.CRITICAL,
        "Breaking glass was heard",
    ),
    (
        GUNSHOT_KEYWORDS,
        SecurityEventType.GUNSHOT_HEARD,
        Severity.CRITICAL,
        "A gunshot or explosion was heard",
    ),
    (
        ALARM_KEYWORDS,
        SecurityEventType.ALARM_HEARD,
        Severity.SUSPICIOUS,
        "An alarm or siren was heard",
    ),
)


def is_alarming(label: str, score: float) -> bool:
    """True when a sound at *score* is one an event can be raised from.

    What ``vision.audio`` uses to decide which classified sounds must not be
    dropped from the prompt, so that the two cannot drift. It includes a
    general sound such as "Glass", which raises nothing without a second
    breaking sound but is still worth telling the model about.
    """
    return (
        score >= _EVENT_CONFIDENCE
        and not _is_alarm_clock(label)
        and any(matches_any(label, rule[0]) for rule in _RULES)
    )


def _is_alarm_clock(label: str) -> bool:
    """True for an alarm clock, however the checkpoint spells it."""
    return matches_any(label.replace("_", " "), _ALARM_CLOCK)


def _sounds_like_an_alarm_clock(label: str, labels: list[tuple[str, float]]) -> bool:
    """Whether *label*, an alarm sound, is only an alarm clock.

    An alarm clock is one, and so is the general "Alarm" when *labels* also
    hold an alarm clock at :data:`_EVENT_CONFIDENCE`: the model is naming the
    same sound twice. The confidence is a judgement call, not a measurement.
    A car alarm, fire alarm, smoke detector or siren is never explained away.
    """
    if _is_alarm_clock(label):
        return True
    return label.lower() == _GENERAL_ALARM_LABEL and any(
        score >= _EVENT_CONFIDENCE and _is_alarm_clock(other) for other, score in labels
    )


def _breaking_words(label: str) -> set[str]:
    """What *label* says about something breaking."""
    return {
        meaning
        for word, meaning in _BREAKING_WORDS.items()
        if matches_any(label, frozenset({word}))
    }


def _sounds_like_breaking_glass(
    label: str, labels: list[tuple[str, float]]
) -> tuple[bool, str | None]:
    """Whether *label*, a glass sound, means glass actually broke.

    "Shatter" does on its own, as does a single class that already says both
    things ("Breaking glass"). "Glass" and "Smash, crash" do only when another
    sound in *labels* adds something they do not say: "Shatter", "Breaking",
    or the other of the two. Returns the verdict and that other sound, if it
    was the reason.
    """
    said = _breaking_words(label)
    if "shatter" in said or len(said) > 1:
        return True, None
    for other, score in labels:
        if score >= _CORROBORATION_CONFIDENCE and _breaking_words(other) - said:
            return True, other
    return False, None


def _event_for(
    label: str, score: float, labels: list[tuple[str, float]]
) -> SecurityEvent | None:
    """The event *label* raises under the first rule that accepts it, if any."""
    for keywords, event_type, severity, detail in _RULES:
        if not matches_any(label, keywords):
            continue
        if event_type is SecurityEventType.ALARM_HEARD and _sounds_like_an_alarm_clock(
            label, labels
        ):
            continue
        alongside = ""
        if event_type is SecurityEventType.GLASS_BREAK_HEARD:
            broke, other = _sounds_like_breaking_glass(label, labels)
            if not broke:
                continue
            if other is not None:
                alongside = f", and also heard '{other}'"
        return SecurityEvent(
            event_type=event_type,
            severity=severity,
            confidence=min(1.0, max(0.0, score)),
            detail=(
                f"{detail} — a sound classifier matched this clip's audio "
                f"to '{label}' with {score:.0%} confidence{alongside}. "
                "Audio only: nothing was seen, and the sound may come from "
                "outside the camera's view."
            ),
            evidence={"sound": label, "sound_confidence": round(score, 4)},
        )
    return None


def detect_audio_events(
    labels: list[tuple[str, float]] | None,
) -> list[SecurityEvent]:
    """Raise a security event for each alarming sound in *labels*.

    *labels* are ``(class name, confidence)`` pairs as a sound classifier
    produced them — already filtered for relevance, in no particular
    order, and all of them, since one can back up another. Everything that
    is merely informative produces nothing here.

    Offsets are zero because there is nothing truthful to put there: the
    classifier reports *what* it heard across the whole window it was
    given, never *when* within it. Zero is not a measurement here, and the
    UI does render it as one — a "0s" seek button on the timeline row like
    any other event's. That is accepted rather than fixed, because the
    alternative is a nullable offset threaded through the events table,
    the API and two components for a cosmetic gain; the event's own detail
    text says "Audio only" instead, everywhere the offset is shown.
    """
    heard = labels or []
    raised = (
        _event_for(label, score, heard)
        for label, score in heard
        if score >= _EVENT_CONFIDENCE
    )
    return [event for event in raised if event is not None]
