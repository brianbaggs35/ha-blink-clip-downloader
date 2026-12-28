"""Who object detection saw that face recognition cannot account for.

Faces alone cannot see a stranger who never shows one -- back to the camera,
hood up, too far away -- so before a recognized face changes anything, the
people object detection saw are counted against the members recognized.

Two ways of counting:

* The older one (``strict`` off) compares the most people seen together in any
  one frame with the members recognized **anywhere** in the clip. A resident
  seen at the start therefore covers for a stranger who appears alone later.
* The strict one looks at the clip a stretch at a time. A stretch is a run of
  sampled frames with somebody in them, and it ends where a frame has nobody:
  no person box and no recognized face. Each stretch needs as many members
  recognized **within it** as people were seen together in it. Where it cannot
  be checked at all (object detection was on and failed) the answer is "not
  known", which never counts as everyone being accounted for.

The strict one is always at least as strict as the older one. What it cannot
see: one person leaving and another arriving between two sampled frames, with
no empty frame in between.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING

from ..security.tracks import duplicate_person_boxes

if TYPE_CHECKING:
    from ..vision.faces import FaceRecognitionResult
    from ..vision.pipeline import VisionHints

#: A person box counts toward "people seen at once" only this confident.
#: (Which of those is the same person boxed twice is decided by
#: ``security.tracks.duplicate_person_boxes``, shared with the clip modal's
#: people count and the multiple-people event.)
PERSON_COUNT_MIN_CONFIDENCE = 0.5


def people_per_frame(vision_hints: VisionHints) -> dict[int, int]:
    """How many people object detection confidently saw in each sampled frame.

    Gates the face bypass, so a lone resident miscounted as two loses a
    bypass they should have had, and the rules here are what keep that
    rare. Measured with the real detector on 100 real one-person scenes
    through H.264: counting every kept box saw a second "person" in 10 by
    day and 7 at night — mostly the same person boxed twice, the rest
    low-confidence shapes (an elephant's trunk). Counting only confident,
    un-nested boxes left 2 by day (one a man printed on a bus advert) and
    none at night, while still catching the second person in 66 of 100
    real two-person scenes by day and 50 at night. Counted frame by frame,
    not by track id: tracking across frames sampled seconds apart can split
    one person into two ids.
    """
    confident = [
        d
        for d in vision_hints.detections or ()
        if d.label == "person" and d.confidence >= PERSON_COUNT_MIN_CONFIDENCE
    ]
    duplicates = duplicate_person_boxes(
        [(d.frame_index, d.box, d.confidence) for d in confident]
    )
    per_frame: dict[int, int] = {}
    for index, d in enumerate(confident):
        if index not in duplicates:
            per_frame[d.frame_index] = per_frame.get(d.frame_index, 0) + 1
    return per_frame


def people_in_one_frame(vision_hints: VisionHints) -> int:
    """Most people seen together in any one sampled frame; 0 when detection
    did not run."""
    return max(people_per_frame(vision_hints).values(), default=0)


def unaccounted_people(
    vision_hints: VisionHints,
    faces: FaceRecognitionResult,
    names: Collection[str],
    *,
    strict: bool,
) -> int | None:
    """How many people were seen beyond the *names* recognized, or ``None``
    when the strict check could not be made.

    0 when object detection is off: recognition then vouches only for the
    faces it saw, as it always has.
    """
    if not strict:
        return max(0, people_in_one_frame(vision_hints) - len(names))
    if vision_hints.detection_failed:
        return None
    counts = people_per_frame(vision_hints)
    if not counts:
        return 0
    positions = vision_hints.scan_positions
    seen = faces.frame_names
    if positions is None or seen is None or max(counts) >= len(positions):
        return None
    allowed = set(names)
    return max(
        _short_in_stretch(stretch, counts, positions, seen, allowed)
        for stretch in _stretches(vision_hints, positions, seen)
    )


def _stretches(
    vision_hints: VisionHints,
    positions: Sequence[int],
    seen: Sequence[frozenset[str]],
) -> list[range]:
    """Runs of sampled frames that had somebody in them.

    A person box of any confidence keeps a run going, and so does a
    recognized face: a run only ends on a frame that showed nobody.
    """
    boxed = {
        d.frame_index for d in vision_hints.detections or () if d.label == "person"
    }
    stretches: list[range] = []
    start: int | None = None
    for index, position in enumerate(positions):
        occupied = index in boxed or (position < len(seen) and bool(seen[position]))
        if occupied and start is None:
            start = index
        elif not occupied and start is not None:
            stretches.append(range(start, index))
            start = None
    if start is not None:
        stretches.append(range(start, len(positions)))
    return stretches


def _short_in_stretch(
    stretch: range,
    counts: dict[int, int],
    positions: Sequence[int],
    seen: Sequence[frozenset[str]],
    allowed: set[str],
) -> int:
    """People seen together in *stretch* beyond the members recognized in it.

    Faces are matched in more frames than detection samples, so the members
    are gathered from every face frame between the empty frames that bound the
    stretch.
    """
    together = max(counts.get(index, 0) for index in stretch)
    first = positions[stretch.start - 1] + 1 if stretch.start > 0 else 0
    last = positions[stretch.stop] if stretch.stop < len(positions) else len(seen)
    present = allowed & set().union(*seen[first:last])
    return max(0, together - len(present))
