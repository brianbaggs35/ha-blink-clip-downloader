"""How a camera's learned background follows a view that has changed (BCD-124).

Pure arithmetic over the small grayscale thumbnails of ``frame_motion``, with
no database and no image library, so the rules below are testable as numbers.
``ClipDatabase.record_scene_baseline`` stores what this decides.

A camera's background has to do two opposite things. It must absorb the slow
changes of a real yard (seasons, a growing hedge) and the small ones left by
someone re-seating the camera after changing its batteries, and it must not
absorb a person, who is the thing it is there to notice. What tells the two
apart is **persistence**: a visitor is in one clip's opening frame, a changed
view is in every clip's. So a clip that differs from the background is not
blended into it. It starts, or joins, a *candidate*: the average of the
recent clips that differ in the *same* way. Only once several clips in a row
agree with each other is the candidate adopted whole, in one step, because the
view really is different now. (The first version blended half-way each time
five clips in a row differed, so a camera that had moved was still reporting
"differs from its usual background" on its tenth clip.)

Every number here is a judgement call, not a measurement of real cameras,
beyond the one below: on a synthetic yard scene (JPEG, 16 x 16 thumbnail) a
sensor-noise level of up to 10 grey levels moved the deviation by 0.003, a
camera shifted sideways by 1% of the frame by 0.011, by 4% by 0.041, by 7.5%
by 0.072, rotated by 5 degrees 0.035, and a 10% change of exposure about 0.05.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

#: Minimum recorded clips before a baseline is trusted enough to report a
#: deviation, and before it starts watching for a changed view at all.
MIN_SAMPLES = 20

#: Deviation (mean absolute difference, 0-1) below which a clip shows the same
#: view and is simply blended in. Well above sensor noise (0.003) and about a
#: 2% sideways shift of the camera, which is the least a re-seated camera is
#: expected to be off by and so the least worth noticing.
SETTLED_DEVIATION = 0.02

#: Deviation at or above which the view counts as "differs from its usual
#: background" in the prompt (``prompt_segments.SCENE_DEVIATION_ALERT_THRESHOLD``
#: is this) and, once adopted, as a camera that moved rather than nudged.
DIFFERS_DEVIATION = 0.12

#: Consecutive clips that must differ from the background *and agree with one
#: another* before the new view replaces it.
CHANGE_STREAK = 5

#: How far a clip may sit from the candidate and still agree with it, as a
#: share of how far it sits from the baseline. Never tighter than
#: :data:`SETTLED_DEVIATION`.
AGREEMENT_SHARE = 0.25

#: The slowest the running average of an unchanged view moves per clip.
MIN_BLEND_ALPHA = 0.05


class SceneChange(StrEnum):
    """What a clip's thumbnail did to the camera's learned background."""

    NONE = "none"
    #: A different view was adopted, close to the old one: a camera put back
    #: slightly differently, or something added or removed in the scene.
    ADJUSTED = "adjusted"
    #: A very different view was adopted: the camera was moved or re-aimed.
    MOVED = "moved"


@dataclass(frozen=True)
class SceneUpdate:
    """The new stored state for one of a camera's backgrounds."""

    thumbnail: list[float]
    #: Clips behind the background *before* this one.
    count: int
    #: Consecutive clips agreeing with the candidate (0 when there is none).
    streak: int
    #: The average of those clips, or ``None``.
    candidate: list[float] | None
    change: SceneChange = SceneChange.NONE


def mean_abs_difference(a: list[float], b: list[float]) -> float:
    """Mean per-pixel absolute difference of two same-sized thumbnails."""
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def load_thumbnail(stored: Any) -> list[float]:
    """A stored thumbnail, or ``[]`` for a missing, empty or damaged one."""
    try:
        loaded = json.loads(stored)
    except (json.JSONDecodeError, TypeError):
        return []
    return loaded if isinstance(loaded, list) else []


def update_baseline(
    stored: Any,
    sample_count: Any,
    streak_value: Any,
    candidate_stored: Any,
    thumbnail: list[float],
) -> SceneUpdate:
    """Fold one clip's thumbnail into one stored background.

    Returns the thumbnail, count, streak and candidate to store, and whether
    the view was just replaced.
    """
    existing = load_thumbnail(stored)
    count = int(sample_count or 0)
    streak = int(streak_value) if streak_value is not None else 0

    if not existing or len(existing) != len(thumbnail):
        # No background yet for this lighting (a camera's first night), or the
        # thumbnail size changed, or prior data was corrupt: start from this
        # sample rather than blending mismatched data.
        return SceneUpdate(thumbnail, 0, 0, None)

    alpha = max(MIN_BLEND_ALPHA, 1.0 / (count + 1))
    deviation = mean_abs_difference(existing, thumbnail)
    if count < MIN_SAMPLES or deviation < SETTLED_DEVIATION:
        # Still ramping up (the fast early alpha converges quickly, and a
        # background that is not yet trusted has nothing to be moved from), or
        # the same view: average it in.
        blended = [e * (1 - alpha) + t * alpha for e, t in zip(existing, thumbnail)]
        return SceneUpdate(blended, count, 0, None)

    candidate = load_thumbnail(candidate_stored)
    agrees = (
        streak > 0
        and len(candidate) == len(thumbnail)
        and mean_abs_difference(candidate, thumbnail)
        <= max(SETTLED_DEVIATION, deviation * AGREEMENT_SHARE)
    )
    if agrees:
        streak += 1
        candidate = [
            (c * (streak - 1) + t) / streak for c, t in zip(candidate, thumbnail)
        ]
    else:
        # A one-off (a visitor, a shadow) or a different change from the one
        # being tracked: start over from this clip. The background itself is
        # left alone either way, so neither can be absorbed into it.
        streak = 1
        candidate = list(thumbnail)

    if streak < CHANGE_STREAK:
        return SceneUpdate(existing, count, streak, candidate)

    moved = mean_abs_difference(existing, candidate) >= DIFFERS_DEVIATION
    return SceneUpdate(
        candidate, count, 0, None, SceneChange.MOVED if moved else SceneChange.ADJUSTED
    )
