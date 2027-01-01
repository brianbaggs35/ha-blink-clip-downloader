"""Tests for blink_downloader.security.tracks."""

from __future__ import annotations

import math
from collections.abc import Sequence

import pytest

from blink_downloader.security.geometry import Box, Zone
from blink_downloader.security.tracks import (
    ANIMAL_LABELS,
    CARRYABLE_LABELS,
    PERSON_LABEL,
    PERSON_NESTED_OVERLAP,
    SUBJECT_LABELS,
    VEHICLE_LABELS,
    ObjectTrack,
    TrackPoint,
    build_tracks,
    duplicate_person_boxes,
    person_tracks,
    relabelled_subject_boxes,
    separate_people,
    subject_tracks,
)

FRAME = (640.0, 360.0)


def _track(
    boxes: Sequence[Box],
    *,
    label: str = PERSON_LABEL,
    track_id: int | None = 1,
    interval: float = 2.0,
    confidence: float = 0.9,
    frames: list[int] | None = None,
    frame_size: tuple[float, float] = FRAME,
    tracked: bool = True,
) -> ObjectTrack:
    indices = frames if frames is not None else list(range(len(boxes)))
    return ObjectTrack(
        label=label,
        track_id=track_id,
        points=[
            TrackPoint(frame_index=i, offset=i * interval, box=b, confidence=confidence)
            for i, b in zip(indices, boxes)
        ],
        frame_size=frame_size,
        tracked=tracked,
    )


# ----------------------------------------------------------------------
# label vocabulary
# ----------------------------------------------------------------------


def test_label_sets_are_disjoint_where_they_must_be() -> None:
    assert not SUBJECT_LABELS & VEHICLE_LABELS
    assert not SUBJECT_LABELS & CARRYABLE_LABELS
    assert ANIMAL_LABELS == SUBJECT_LABELS - {PERSON_LABEL}


# ----------------------------------------------------------------------
# build_tracks
# ----------------------------------------------------------------------


def test_build_tracks_groups_by_track_id_and_label() -> None:
    detections = [
        ("person", 0.9, (0.0, 0.0, 10.0, 20.0), 1, 0),
        ("person", 0.8, (5.0, 0.0, 15.0, 20.0), 1, 1),
        ("car", 0.95, (100.0, 0.0, 200.0, 60.0), 2, 0),
    ]
    tracks = build_tracks(detections, 2.0, FRAME)
    assert len(tracks) == 2
    person = next(t for t in tracks if t.label == "person")
    assert person.frame_count == 2
    assert person.tracked is True


def test_build_tracks_label_flip_starts_a_new_track() -> None:
    """A track id that changes class mid-clip must not produce one object
    that was a dog and then a person."""
    detections = [
        ("dog", 0.7, (0.0, 0.0, 10.0, 10.0), 3, 0),
        ("person", 0.7, (0.0, 0.0, 10.0, 10.0), 3, 1),
    ]
    tracks = build_tracks(detections, 2.0, FRAME)
    assert sorted(t.label for t in tracks) == ["dog", "person"]


def test_build_tracks_associates_untracked_detections_by_overlap() -> None:
    """With no tracker ids, a barely-moved object across two frames is still
    one object — that association is what makes a parked car identifiable
    when tracking is unavailable."""
    detections = [
        ("car", 0.9, (0.0, 0.0, 100.0, 60.0), None, 0),
        ("car", 0.9, (2.0, 1.0, 102.0, 61.0), None, 1),
    ]
    (track,) = build_tracks(detections, 2.0, FRAME)
    assert track.tracked is False
    assert track.track_id is None
    assert track.frame_count == 2


def test_build_tracks_does_not_merge_two_untracked_objects_into_one() -> None:
    """Two cars parked side by side must not collapse into a single phantom
    vehicle sitting in the gap between them — that box belongs to neither,
    and the whole point of identifying the protected vehicle is telling one
    from the other."""
    detections = [
        ("car", 0.9, (0.0, 0.0, 100.0, 60.0), None, 0),
        ("car", 0.9, (200.0, 0.0, 300.0, 60.0), None, 0),
        ("car", 0.9, (0.0, 0.0, 100.0, 60.0), None, 1),
        ("car", 0.9, (200.0, 0.0, 300.0, 60.0), None, 1),
    ]
    tracks = build_tracks(detections, 2.0, FRAME)
    assert len(tracks) == 2
    assert {t.frame_count for t in tracks} == {2}
    assert all(not t.tracked for t in tracks)


def test_build_tracks_untracked_object_that_moves_far_starts_a_new_track() -> None:
    detections = [
        ("person", 0.9, (0.0, 0.0, 10.0, 20.0), None, 0),
        ("person", 0.9, (400.0, 0.0, 410.0, 20.0), None, 1),
    ]
    assert len(build_tracks(detections, 2.0, FRAME)) == 2


def test_build_tracks_untracked_association_never_claims_two_in_one_frame() -> None:
    """An open pseudo-track can only take one detection per frame; the
    second overlapping box in the same frame is a different object."""
    detections = [
        ("car", 0.9, (0.0, 0.0, 100.0, 60.0), None, 0),
        ("car", 0.9, (5.0, 5.0, 105.0, 65.0), None, 0),
    ]
    assert len(build_tracks(detections, 2.0, FRAME)) == 2


def test_build_tracks_mixes_tracked_and_untracked_detections() -> None:
    detections = [
        ("person", 0.9, (0.0, 0.0, 10.0, 20.0), 7, 0),
        ("car", 0.9, (0.0, 0.0, 100.0, 60.0), None, 0),
    ]
    tracks = build_tracks(detections, 2.0, FRAME)
    by_label = {t.label: t for t in tracks}
    assert by_label["person"].tracked is True
    assert by_label["person"].track_id == 7
    assert by_label["car"].tracked is False
    assert by_label["car"].track_id is None


def test_build_tracks_offsets_come_from_frame_index_and_interval() -> None:
    detections = [("person", 0.9, (0.0, 0.0, 1.0, 1.0), 1, 3)]
    (track,) = build_tracks(detections, 2.5, FRAME)
    assert track.first_offset == pytest.approx(7.5)


def test_build_tracks_sorts_points_by_frame_even_when_input_is_shuffled() -> None:
    detections = [
        ("person", 0.9, (30.0, 0.0, 40.0, 20.0), 1, 2),
        ("person", 0.9, (0.0, 0.0, 10.0, 20.0), 1, 0),
    ]
    (track,) = build_tracks(detections, 2.0, FRAME)
    assert [p.frame_index for p in track.points] == [0, 2]


def test_build_tracks_orders_tracks_by_first_appearance() -> None:
    detections = [
        ("person", 0.9, (0.0, 0.0, 10.0, 10.0), 2, 4),
        ("dog", 0.9, (0.0, 0.0, 10.0, 10.0), 1, 1),
    ]
    tracks = build_tracks(detections, 2.0, FRAME)
    assert [t.label for t in tracks] == ["dog", "person"]


def test_build_tracks_empty_input() -> None:
    assert build_tracks([], 2.0, FRAME) == []


def test_subject_and_person_filters() -> None:
    detections = [
        ("person", 0.9, (0.0, 0.0, 1.0, 1.0), 1, 0),
        ("dog", 0.9, (0.0, 0.0, 1.0, 1.0), 2, 0),
        ("car", 0.9, (0.0, 0.0, 1.0, 1.0), 3, 0),
    ]
    tracks = build_tracks(detections, 2.0, FRAME)
    assert sorted(t.label for t in subject_tracks(tracks)) == ["dog", "person"]
    assert [t.label for t in person_tracks(tracks)] == ["person"]


# ----------------------------------------------------------------------
# basic shape
# ----------------------------------------------------------------------


def test_dwell_and_frame_count() -> None:
    track = _track([(0, 0, 10, 20)] * 4)
    assert track.dwell_seconds == pytest.approx(6.0)
    assert track.frame_count == 4


def test_frame_count_counts_distinct_frames_only() -> None:
    track = _track([(0, 0, 10, 20)] * 3, frames=[0, 0, 1])
    assert track.frame_count == 2


def test_mean_confidence() -> None:
    track = ObjectTrack(
        label="person",
        track_id=1,
        points=[
            TrackPoint(0, 0.0, (0, 0, 1, 1), 0.4),
            TrackPoint(1, 2.0, (0, 0, 1, 1), 0.8),
        ],
        frame_size=FRAME,
    )
    assert track.mean_confidence == pytest.approx(0.6)


def test_peak_height_fraction() -> None:
    track = _track([(0, 0, 10, 90), (0, 0, 10, 180)])
    assert track.peak_height_fraction == pytest.approx(0.5)


def test_peak_height_fraction_zero_height_frame() -> None:
    track = _track([(0, 0, 10, 90)], frame_size=(640.0, 0.0))
    assert track.peak_height_fraction == 0.0


def test_peak_height_fraction_is_capped_at_one() -> None:
    track = _track([(0, 0, 10, 900)])
    assert track.peak_height_fraction == pytest.approx(1.0)


def test_continuity_perfect_when_seen_every_frame() -> None:
    track = _track([(0, 0, 10, 20)] * 4)
    assert track.continuity(2.0) == pytest.approx(1.0)


def test_continuity_drops_when_track_is_lost_and_reacquired() -> None:
    track = _track([(0, 0, 10, 20)] * 3, frames=[0, 2, 4])
    assert track.continuity(2.0) == pytest.approx(0.6)


def test_continuity_of_single_sighting_is_one() -> None:
    assert _track([(0, 0, 10, 20)]).continuity(2.0) == pytest.approx(1.0)


def test_continuity_with_zero_interval_is_one() -> None:
    assert _track([(0, 0, 10, 20)] * 3).continuity(0.0) == pytest.approx(1.0)


# ----------------------------------------------------------------------
# motion
# ----------------------------------------------------------------------


def test_path_length_is_in_frame_widths() -> None:
    track = _track([(0, 0, 10, 10), (320, 0, 330, 10)])
    assert track.path_length == pytest.approx(0.5)


def test_path_length_single_point_is_zero() -> None:
    assert _track([(0, 0, 10, 10)]).path_length == 0.0


def test_path_length_zero_width_frame_is_zero() -> None:
    track = _track([(0, 0, 10, 10), (100, 0, 110, 10)], frame_size=(0.0, 360.0))
    assert track.path_length == 0.0


def test_average_speed() -> None:
    track = _track([(0, 0, 10, 10), (320, 0, 330, 10)], interval=2.0)
    assert track.average_speed == pytest.approx(0.25)


def test_average_speed_stationary_track_is_zero() -> None:
    assert _track([(0, 0, 10, 10)]).average_speed == 0.0


def test_net_drift() -> None:
    track = _track([(0, 0, 10, 10), (64, 36, 74, 46)])
    dx, dy = track.net_drift
    assert dx == pytest.approx(0.1)
    assert dy == pytest.approx(0.05625)


def test_net_drift_zero_width_frame() -> None:
    track = _track([(0, 0, 10, 10), (64, 36, 74, 46)], frame_size=(0.0, 0.0))
    assert track.net_drift == (0.0, 0.0)


def test_area_ratio_growth() -> None:
    track = _track([(0, 0, 10, 10), (0, 0, 20, 20)])
    assert track.area_ratio == pytest.approx(4.0)


def test_area_ratio_degenerate_first_box_is_one() -> None:
    track = _track([(0, 0, 0, 0), (0, 0, 20, 20)])
    assert track.area_ratio == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("boxes", "expected"),
    [
        ([(0, 0, 10, 10)], "seen once"),
        ([(0, 0, 10, 10), (0, 0, 30, 30)], "moving toward the camera"),
        ([(0, 0, 30, 30), (0, 0, 10, 10)], "moving away from the camera"),
        ([(0, 0, 10, 10), (2, 0, 12, 10)], "staying in roughly one place"),
        ([(0, 0, 10, 10), (200, 0, 210, 10)], "moving right across the frame"),
        ([(200, 0, 210, 10), (0, 0, 10, 10)], "moving left across the frame"),
        ([(0, 0, 10, 10), (0, 200, 10, 210)], "moving down the frame"),
        ([(0, 200, 10, 210), (0, 0, 10, 10)], "moving up the frame"),
    ],
)
def test_direction(boxes: list[Box], expected: str) -> None:
    assert _track(boxes).direction == expected


#: A car the tracks below walk up to, rush at, or leave.
_TARGET: Box = (290.0, 0.0, 400.0, 40.0)


def test_max_speed_increase_detects_a_sudden_rush() -> None:
    steady = _track([(0, 0, 10, 10), (64, 0, 74, 10), (128, 0, 138, 10)])
    lurching = _track([(0, 0, 10, 10), (10, 0, 20, 10), (300, 0, 310, 10)])
    assert steady.max_speed_increase_at(_TARGET) == pytest.approx(0.0)
    # Well over the detector's abrupt_speed_change (1.2 heights/second).
    assert lurching.max_speed_increase_at(_TARGET) > 2.0


def test_max_speed_increase_counts_bolting_away_from_the_target() -> None:
    bolting = _track([(300, 0, 310, 10), (302, 0, 312, 10), (620, 0, 630, 10)])
    assert bolting.max_speed_increase_at(_TARGET) > 2.0


def test_max_speed_increase_is_in_the_subjects_own_heights() -> None:
    """The same walk reads the same whatever the lens: 0.8 heights a second
    from standing still, for a subject 150 px tall covering 240 px in a
    two-second leg, in a narrow frame or a wide one."""
    walk = [(300, 0, 360, 150)] * 2 + [(540, 0, 600, 150)]
    narrow = _track(walk, frame_size=(640.0, 360.0))
    wide = _track(walk, frame_size=(1920.0, 1080.0))
    assert narrow.max_speed_increase_at(_TARGET) == pytest.approx(0.8)
    assert wide.max_speed_increase_at(_TARGET) == pytest.approx(0.8)


def test_max_speed_increase_scales_by_the_tallest_sighting() -> None:
    """A car hides the legs of someone standing at it; the full-height
    sighting walking away is the one that says how tall they are."""
    hidden_legs = [(300, 0, 360, 90)] * 2 + [(540, 30, 600, 180)]
    assert _track(hidden_legs).max_speed_increase_at(_TARGET) == pytest.approx(
        math.hypot(240, 60) / 150 / 2
    )


def test_max_speed_increase_ignores_setting_off_away_from_the_target() -> None:
    """A resident standing at their door, then walking to their car at a
    normal pace, goes from nothing to walking speed — a large increase, but
    nowhere near the car, and not what rushing at it means."""
    doorstep = [(20, 0, 30, 10), (20, 0, 30, 10), (110, 0, 120, 10), (200, 0, 210, 10)]
    walks_on = _track([*doorstep, (290, 0, 300, 10), (295, 0, 305, 10)])
    assert walks_on.max_speed_increase_at(_TARGET) == pytest.approx(0.0)


def test_max_speed_increase_ignores_slowing_down() -> None:
    """Everyone slows to a stop on reaching a car; only speeding up is
    unusual enough to mean anything."""
    stopping = _track([(0, 0, 10, 10), (300, 0, 310, 10), (302, 0, 312, 10)])
    assert stopping.max_speed_increase_at(_TARGET) == pytest.approx(0.0)


def test_max_speed_increase_needs_three_sightings() -> None:
    two = _track([(0, 0, 10, 10), (300, 0, 310, 10)])
    assert two.max_speed_increase_at(_TARGET) == 0.0


def test_max_speed_increase_zero_height_boxes() -> None:
    track = _track([(0, 5, 10, 5)] * 3)
    assert track.max_speed_increase_at(_TARGET) == 0.0


def test_max_speed_increase_ignores_duplicate_offsets() -> None:
    """Two sightings in the same frame give no time to divide by, so they
    contribute no leg rather than an infinite speed."""
    track = _track([(300, 0, 310, 10)] * 3, frames=[0, 0, 1])
    assert track.max_speed_increase_at(_TARGET) == 0.0


# ----------------------------------------------------------------------
# approach profiles
# ----------------------------------------------------------------------


def test_approach_profile_measures_ground_distance() -> None:
    """Everything on the same ground line, so the gap is purely horizontal
    and the feet-based measure matches the edge-based one."""
    target: Box = (500.0, 0.0, 600.0, 100.0)
    track = _track([(0, 0, 10, 100), (200, 0, 210, 100), (450, 0, 460, 100)])
    profile = track.approach_to(target)
    assert profile.first_gap == pytest.approx(495.0)
    assert profile.min_gap == pytest.approx(45.0)
    assert profile.min_gap_offset == pytest.approx(4.0)
    assert profile.approached is True
    assert profile.retreated is False


def test_approach_profile_ignores_foreground_traffic() -> None:
    """A passer-by whose box touches the target while standing well in
    front of it is not close to it, and must not read as though they are."""
    target: Box = (200.0, 0.0, 400.0, 100.0)
    passing = _track([(180, 100, 220, 200)]).approach_to(target)
    beside = _track([(180, 20, 220, 100)]).approach_to(target)
    # Both touch the target's outline in the image...
    assert passing.min_box_gap <= 0
    assert beside.min_box_gap <= 0
    # ...but only one of them is actually standing next to it.
    assert beside.min_gap == pytest.approx(0.0)
    assert passing.min_gap > 200.0


def test_approach_profile_retreat_after_getting_close() -> None:
    target: Box = (500.0, 0.0, 600.0, 100.0)
    track = _track([(400, 0, 410, 100), (450, 0, 460, 100), (100, 0, 110, 100)])
    profile = track.approach_to(target)
    assert profile.retreated is True
    assert profile.retreat_fraction == pytest.approx((395 - 45) / 395)


def test_approach_profile_records_the_deepest_overlap_separately() -> None:
    target: Box = (100.0, 0.0, 200.0, 100.0)
    track = _track([(0, 0, 10, 100), (120, 10, 180, 100)])
    profile = track.approach_to(target)
    assert profile.min_gap == pytest.approx(0.0)
    assert profile.min_box_gap < 0
    assert profile.min_box_gap_index == 1
    assert profile.approach_fraction == pytest.approx(1.0)


def test_approach_profile_starting_on_top_of_the_target() -> None:
    """A first gap of zero leaves nothing to close, so the approach fraction
    is zero rather than a division by zero."""
    target: Box = (0.0, 0.0, 100.0, 100.0)
    track = _track([(0, 0, 100, 100), (500, 0, 510, 100)])
    profile = track.approach_to(target)
    assert profile.approach_fraction == 0.0
    assert profile.retreat_fraction == pytest.approx(1.0)


def test_approach_profile_ending_on_top_of_the_target() -> None:
    target: Box = (0.0, 0.0, 100.0, 100.0)
    track = _track([(500, 0, 510, 100), (0, 0, 100, 100)])
    profile = track.approach_to(target)
    assert profile.retreat_fraction == 0.0


# ----------------------------------------------------------------------
# zones
# ----------------------------------------------------------------------


def _zone() -> Zone:
    zone = Zone.from_config({"x_min": 0.5, "y_min": 0.0, "x_max": 1.0, "y_max": 1.0})
    assert zone is not None
    return zone


def test_zone_membership_uses_the_subjects_feet() -> None:
    zone = Zone.from_config({"x_min": 0.0, "y_min": 0.8, "x_max": 1.0, "y_max": 1.0})
    assert zone is not None
    # Box centre sits above the zone; the feet are inside it.
    track = _track([(0.0, 200.0, 40.0, 320.0)])
    assert track.zone_membership(zone) == [True]


def test_zone_membership_is_cached_per_zone() -> None:
    track = _track([(0, 0, 10, 10)])
    zone = _zone()
    first = track.zone_membership(zone)
    assert track.zone_membership(zone) is first


def test_zone_membership_zero_sized_frame_is_all_false() -> None:
    track = _track([(0, 0, 10, 10)] * 2, frame_size=(0.0, 0.0))
    assert track.zone_membership(_zone()) == [False, False]


def test_entered_zone_requires_an_outside_then_inside_transition() -> None:
    entering = _track([(0.0, 0.0, 20.0, 100.0), (400.0, 0.0, 420.0, 100.0)])
    already_inside = _track([(400.0, 0.0, 420.0, 100.0)] * 2)
    assert entering.entered_zone(_zone()) is True
    assert already_inside.entered_zone(_zone()) is False


def test_zone_dwell_spans_first_to_last_in_zone_sighting() -> None:
    track = _track(
        [
            (0.0, 0.0, 20.0, 100.0),
            (400.0, 0.0, 420.0, 100.0),
            (500.0, 0.0, 520.0, 100.0),
        ]
    )
    assert track.zone_dwell(_zone()) == pytest.approx(2.0)


def test_zone_dwell_is_zero_when_never_in_zone() -> None:
    track = _track([(0.0, 0.0, 20.0, 100.0)])
    assert track.zone_dwell(_zone()) == 0.0


def test_in_zone() -> None:
    assert _track([(400.0, 0.0, 420.0, 100.0)]).in_zone(_zone()) is True
    assert _track([(0.0, 0.0, 20.0, 100.0)]).in_zone(_zone()) is False


def test_build_tracks_does_not_resurrect_a_track_after_a_long_absence() -> None:
    """One person at the door at the start and a different one there at the
    end must not merge into a single track whose dwell spans the whole clip
    — that reads as loitering when nobody loitered."""
    detections = [
        ("person", 0.9, (0.0, 0.0, 40.0, 120.0), None, 0),
        ("person", 0.9, (0.0, 0.0, 40.0, 120.0), None, 8),
    ]
    tracks = build_tracks(detections, 2.0, FRAME)
    assert len(tracks) == 2
    assert all(t.dwell_seconds == 0.0 for t in tracks)


def test_build_tracks_tolerates_one_missed_frame() -> None:
    """A subject the detector loses for a single frame is still one subject."""
    detections = [
        ("person", 0.9, (0.0, 0.0, 40.0, 120.0), None, 0),
        ("person", 0.9, (2.0, 1.0, 42.0, 121.0), None, 2),
    ]
    (track,) = build_tracks(detections, 2.0, FRAME)
    assert track.frame_count == 2


# ----------------------------------------------------------------------
# Zone membership honours a freeform outline
# ----------------------------------------------------------------------


def test_zone_membership_box_overlap_respects_a_freeform_outline() -> None:
    """The box-overlap half of the membership test used to run against the
    zone's bounding box, so a subject standing in a corner the user
    deliberately traced *around* still counted as being at the car -- and a
    zone event is what raises a clip's risk score."""
    # A driveway running from the top-left corner down to the bottom-left,
    # widening toward the camera. Its bounding box is the entire frame.
    drive = Zone.from_config(
        {"shape": "polygon", "points": [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]]}
    )
    assert drive is not None
    assert drive.to_pixel_box(*FRAME) == (0.0, 0.0, *FRAME)

    # Someone down in the bottom-right corner, the part of the frame the
    # outline deliberately excludes. Their feet were always outside it;
    # their *box* used to put them in the zone anyway, because it overlaps
    # the bounding box completely.
    away = _track([(500.0, 250.0, 600.0, 340.0)] * 3)
    assert drive.contains(550.0 / FRAME[0], 340.0 / FRAME[1]) is False
    assert away.zone_membership(drive) == [False, False, False]
    assert away.entered_zone(drive) is False
    assert away.zone_dwell(drive) == 0.0

    # Someone actually in the drive still counts, feet or box.
    at_the_car = _track([(20.0, 40.0, 120.0, 130.0)] * 3)
    assert at_the_car.zone_membership(drive) == [True, True, True]


def test_zone_membership_box_overlap_still_counts_for_rectangles() -> None:
    """Unchanged for the common case: a subject whose feet fall outside a
    rectangle zone but whose box substantially overlaps it is still "at the
    car" -- that is what a zone drawn around a parked vehicle looks like."""
    zone = Zone.from_config({"x_min": 0.0, "y_min": 0.0, "x_max": 0.5, "y_max": 0.5})
    assert zone is not None
    # Feet at y=280 (0.78 of the frame) -- below the zone -- but most of
    # the box is inside it.
    leaning_in = _track([(10.0, 20.0, 200.0, 280.0)] * 2)
    assert zone.contains(105.0 / FRAME[0], 280.0 / FRAME[1]) is False
    assert leaning_in.zone_membership(zone) == [True, True]


# ----------------------------------------------------------------------
# the same person boxed twice
# ----------------------------------------------------------------------

_WHOLE: Box = (100.0, 50.0, 160.0, 250.0)
_UPPER: Box = (105.0, 55.0, 155.0, 130.0)


def test_a_box_inside_a_more_confident_one_is_a_duplicate() -> None:
    assert duplicate_person_boxes([(0, _WHOLE, 0.9), (0, _UPPER, 0.6)]) == {1}


def test_which_box_is_kept_follows_confidence_not_order_or_size() -> None:
    assert duplicate_person_boxes([(0, _WHOLE, 0.5), (0, _UPPER, 0.9)]) == {0}
    assert duplicate_person_boxes([(0, _UPPER, 0.9), (0, _WHOLE, 0.5)]) == {1}


def test_equally_confident_nested_boxes_keep_the_first() -> None:
    assert duplicate_person_boxes([(0, _WHOLE, 0.8), (0, _UPPER, 0.8)]) == {1}


def test_boxes_in_different_frames_never_duplicate_each_other() -> None:
    assert duplicate_person_boxes([(0, _WHOLE, 0.9), (1, _UPPER, 0.6)]) == set()


def test_overlap_below_the_bar_is_a_second_person() -> None:
    beside: Box = (_WHOLE[0] + 40.0, _WHOLE[1], _WHOLE[2] + 40.0, _WHOLE[3])
    assert duplicate_person_boxes([(0, _WHOLE, 0.9), (0, beside, 0.8)]) == set()
    # 0.5 of the narrow box is inside: well short of the bar.
    assert PERSON_NESTED_OVERLAP > 0.5


def test_a_box_inside_a_duplicate_is_judged_against_the_kept_person() -> None:
    """Only kept boxes are compared with, so a chain cannot hide a person."""
    sliver: Box = (118.0, 60.0, 122.0, 80.0)
    far: Box = (400.0, 60.0, 460.0, 260.0)
    result = duplicate_person_boxes(
        [(0, _WHOLE, 0.9), (0, _UPPER, 0.8), (0, sliver, 0.7), (0, far, 0.6)]
    )
    assert result == {1, 2}


def test_no_sightings_has_no_duplicates() -> None:
    assert duplicate_person_boxes([]) == set()


def test_a_second_box_on_the_same_person_is_not_a_separate_person() -> None:
    whole = _track([_WHOLE] * 3, track_id=1, confidence=0.9)
    upper = _track([_UPPER] * 3, track_id=2, confidence=0.6)
    assert separate_people([whole, upper]) == [whole]


def test_a_track_that_stands_apart_even_once_is_a_separate_person() -> None:
    whole = _track([_WHOLE] * 3, track_id=1, confidence=0.9)
    other = _track([_UPPER, _UPPER, (400.0, 50.0, 460.0, 250.0)], track_id=2)
    assert separate_people([whole, other]) == [whole, other]


def test_inferred_tracks_are_never_counted_as_separate_people() -> None:
    tracked = _track([_WHOLE] * 2, track_id=1)
    inferred = _track([(400.0, 50.0, 460.0, 250.0)] * 2, track_id=None, tracked=False)
    assert separate_people([tracked, inferred]) == [tracked]


def test_an_inferred_box_can_still_be_what_covers_another() -> None:
    inferred = _track([_WHOLE] * 2, track_id=None, tracked=False, confidence=0.9)
    nested = _track([_UPPER] * 2, track_id=2, confidence=0.6)
    assert separate_people([inferred, nested]) == []


def test_animals_and_cars_are_not_people() -> None:
    dog = _track([_WHOLE] * 2, label="dog", track_id=3)
    assert separate_people([dog]) == []


def test_one_box_named_twice_keeps_only_the_more_confident_name() -> None:
    box = (10.0, 10.0, 60.0, 90.0)
    assert relabelled_subject_boxes([("person", box, 0.3), ("dog", box, 0.8)]) == {0}
    assert relabelled_subject_boxes([("dog", box, 0.3), ("person", box, 0.8)]) == {0}
    # A person wins a tie, whichever order the two arrive in.
    assert relabelled_subject_boxes([("cat", box, 0.5), ("person", box, 0.5)]) == {0}


def test_a_pet_in_somebodys_arms_and_a_bag_on_their_back_are_all_kept() -> None:
    person = (10.0, 10.0, 60.0, 90.0)
    assert not relabelled_subject_boxes(
        [
            ("person", person, 0.9),
            ("cat", (25.0, 30.0, 55.0, 55.0), 0.6),
            ("backpack", person, 0.5),
            ("person", person, 0.4),
        ]
    )
