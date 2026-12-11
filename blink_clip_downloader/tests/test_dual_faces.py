"""FaceNet and SFace on the same frame: pairing their faces, and running one
alone when the other cannot."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from blink_downloader.vision import runtime
from blink_downloader.vision.dual_faces import PAIRING_IOU, DualFaceEmbedder, pair_faces
from blink_downloader.vision.face_models import FACENET, OPENCV_SFACE
from blink_downloader.vision.faces import DetectedFace, FaceEmbedder
from blink_downloader.vision.opencv_faces import OpenCVFaceEmbedder

FN = FACENET.name
SF = OPENCV_SFACE.name


def _face(
    embedding: list[float],
    box: tuple[float, float, float, float] | None,
    width: int = 80,
) -> DetectedFace:
    face = DetectedFace(embedding=embedding, probability=1.0, width=width, quality=0.9)
    return face if box is None else replace(face, box=box)


def test_a_face_with_no_box_never_pairs() -> None:
    merged = pair_faces([_face([1.0], None)], [_face([2.0], None)])
    assert [f.embeddings for f in merged] == [{FN: [1.0]}, {SF: [2.0]}]


def test_faces_in_the_same_place_are_one_face_with_both_embeddings() -> None:
    first = _face([1.0, 0.0], (100, 100, 180, 180), width=80)
    second = _face([0.0, 1.0], (105, 95, 185, 185), width=90)
    (merged,) = pair_faces([first], [second])
    assert merged.embeddings == {FN: [1.0, 0.0], SF: [0.0, 1.0]}
    # The first detector's measurements stand for the pair.
    assert merged.width == 80
    assert merged.box == (100, 100, 180, 180)


def test_a_face_only_one_detector_found_is_still_a_face() -> None:
    near = _face([1.0], (0, 0, 50, 50))
    far = _face([2.0], (400, 400, 460, 460))
    merged = pair_faces([near], [far])
    assert [f.embeddings for f in merged] == [{FN: [1.0]}, {SF: [2.0]}]


def test_boxes_that_barely_touch_are_two_faces() -> None:
    a = _face([1.0], (0, 0, 100, 100))
    b = _face([2.0], (90, 90, 190, 190))  # IoU about 0.005
    assert len(pair_faces([a], [b])) == 2


def test_the_better_overlap_wins_when_two_faces_are_near() -> None:
    """Greedy by overlap, not by the order the detectors listed them in."""
    left = _face([1.0], (0, 0, 100, 100))
    right = _face([2.0], (60, 0, 160, 100))
    # One SFace box that overlaps both, far more with the right-hand face.
    sface = _face([9.0], (70, 0, 170, 100))
    merged = pair_faces([left, right], [sface])
    by_first = {f.embeddings[FN][0]: f.embeddings for f in merged}
    assert SF in by_first[2.0]
    assert SF not in by_first[1.0]


def test_each_face_pairs_at_most_once() -> None:
    a1 = _face([1.0], (0, 0, 100, 100))
    a2 = _face([2.0], (0, 0, 100, 100))
    b = _face([9.0], (0, 0, 100, 100))
    merged = pair_faces([a1, a2], [b])
    assert sum(SF in f.embeddings for f in merged) == 1
    assert len(merged) == 2


def test_the_pairing_bar_is_a_judgement_not_a_measurement() -> None:
    assert 0 < PAIRING_IOU < 0.5


def _embedder(
    faces: list[DetectedFace] | None, backend: type[Any] = FaceEmbedder
) -> Any:
    member = backend()
    member.detect = AsyncMock(return_value=faces)  # type: ignore[method-assign]
    return member


def _dual(
    facenet: list[DetectedFace] | None, sface: list[DetectedFace] | None
) -> DualFaceEmbedder:
    dual = DualFaceEmbedder()
    dual._facenet = _embedder(facenet)
    dual._sface = _embedder(sface, OpenCVFaceEmbedder)
    return dual


async def test_detect_pairs_what_both_detectors_found() -> None:
    dual = _dual([_face([1.0], (0, 0, 80, 80))], [_face([2.0], (2, 2, 82, 82))])
    faces = await dual.detect(b"frame", thumbnails=True)
    assert faces is not None
    assert [f.embeddings for f in faces] == [{FN: [1.0], SF: [2.0]}]
    assert faces[0].unexamined == ()
    dual._facenet.detect.assert_awaited_once_with(b"frame", thumbnails=True)  # type: ignore[attr-defined]


async def test_a_frame_neither_model_could_examine_is_unexamined() -> None:
    assert await _dual(None, None).detect(b"frame") is None


async def test_with_sface_down_facenet_runs_alone_and_says_so() -> None:
    faces = await _dual([_face([1.0], (0, 0, 80, 80))], None).detect(b"frame")
    assert faces is not None
    assert faces[0].embeddings == {FN: [1.0]}
    assert faces[0].unexamined == (SF,)


async def test_with_facenet_down_sface_runs_alone_and_says_so() -> None:
    faces = await _dual(None, [_face([2.0], (0, 0, 80, 80))]).detect(b"frame")
    assert faces is not None
    assert faces[0].embeddings == {SF: [2.0]}
    assert faces[0].unexamined == (FN,)


async def test_a_lone_model_that_sees_nobody_finds_nobody() -> None:
    assert await _dual([], None).detect(b"frame") == []


@pytest.mark.parametrize(
    ("facenet", "sface", "expected"),
    [(True, False, True), (False, True, True), (False, False, False)],
)
async def test_ready_when_either_model_is(
    facenet: bool, sface: bool, expected: bool
) -> None:
    dual = DualFaceEmbedder()
    dual._facenet.ensure_ready = AsyncMock(return_value=facenet)  # type: ignore[method-assign]
    dual._sface.ensure_ready = AsyncMock(return_value=sface)  # type: ignore[method-assign]
    assert await dual.ensure_ready(retry_now=True) is expected
    dual._facenet.ensure_ready.assert_awaited_once_with(retry_now=True)  # type: ignore[attr-defined]


def _health(state: str, detail: str = "") -> runtime.StageHealth:
    return runtime.StageHealth(runtime.STAGE_FACE_RECOGNITION, state, detail)


def test_health_is_none_until_something_was_tried() -> None:
    assert DualFaceEmbedder().health() is None


def test_health_shows_the_model_that_failed() -> None:
    dual = DualFaceEmbedder()
    dual._facenet.health = lambda: _health("ready")  # type: ignore[method-assign]
    dual._sface.health = lambda: _health("failed", "no download")  # type: ignore[method-assign]
    report = dual.health()
    assert report is not None
    assert report.detail == "no download"


def test_health_is_ready_when_nothing_failed() -> None:
    dual = DualFaceEmbedder()
    dual._facenet.health = lambda: _health("ready")  # type: ignore[method-assign]
    report = dual.health()
    assert report is not None
    assert report.state == "ready"
