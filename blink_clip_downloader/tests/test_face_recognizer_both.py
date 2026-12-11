"""``ai_face_recognition_backend: both`` through the real FaceRecognizer: a face
is a household member only where FaceNet and SFace agree, and every way for them
not to must leave the suspicious-flag bypass withheld."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from unittest.mock import MagicMock

from blink_downloader.database import ClipDatabase
from blink_downloader.vision.dual_faces import DualFaceEmbedder
from blink_downloader.vision.face_models import FACENET, OPENCV_SFACE
from blink_downloader.vision.faces import DetectedFace, FaceRecognizer

FN = FACENET.name
SF = OPENCV_SFACE.name

# Unit vectors in 3-d: the same vector is similarity 1.0, orthogonal ones 0.0.
AMY = [1.0, 0.0, 0.0]
BEN = [0.0, 1.0, 0.0]
NOBODY = [0.0, 0.0, 1.0]


def _face(
    facenet: list[float] | None,
    sface: list[float] | None,
    *,
    quality: float = 0.9,
    width: int = 90,
    unexamined: tuple[str, ...] = (),
) -> DetectedFace:
    """A face as the dual embedder hands it over: an embedding per model that saw it."""
    embeddings = {}
    if facenet is not None:
        embeddings[FN] = facenet
    if sface is not None:
        embeddings[SF] = sface
    return DetectedFace(
        embedding=facenet or sface or [],
        probability=1.0,
        width=width,
        quality=quality,
        embeddings=embeddings,
        unexamined=unexamined,
    )


def _dual(by_frame: Mapping[bytes, list[DetectedFace] | None]) -> MagicMock:
    embedder = MagicMock(spec=DualFaceEmbedder)
    embedder.models = (FACENET, OPENCV_SFACE)
    embedder.model = FACENET

    async def _detect(frame: bytes, **_kwargs: Any) -> list[DetectedFace] | None:
        return by_frame[frame]

    embedder.detect = _detect
    return embedder


async def _enroll_both(db: ClipDatabase, name: str, embedding: list[float]) -> None:
    await db.add_face_enrollment(name, embedding, model=FN)
    await db.add_face_enrollment(name, embedding, model=SF)


async def _recognize(
    db: ClipDatabase,
    faces: list[DetectedFace] | None,
    *,
    ignore_unclear: bool = False,
):
    return await FaceRecognizer(_dual({b"f": faces}), db).recognize(
        [b"f"], ignore_unclear=ignore_unclear
    )


async def test_both_models_naming_the_person_recognizes_them(db: ClipDatabase) -> None:
    await _enroll_both(db, "Amy", AMY)
    result = await _recognize(db, [_face(AMY, AMY)])
    assert result.approved_names == ["Amy"]
    assert result.unrecognized_present is False
    assert result.tally is not None
    assert result.tally.matched == 1


async def test_one_model_alone_cannot_recognize_a_person_both_know(
    db: ClipDatabase,
) -> None:
    """A stranger FaceNet mistakes for Amy is stopped by SFace, and the other way."""
    await _enroll_both(db, "Amy", AMY)
    for faces in ([_face(AMY, NOBODY)], [_face(NOBODY, AMY)]):
        result = await _recognize(db, faces)
        assert result.approved_names == []
        assert result.unrecognized_present is True


async def test_models_naming_different_people_recognize_nobody(
    db: ClipDatabase,
) -> None:
    await _enroll_both(db, "Amy", AMY)
    await _enroll_both(db, "Ben", BEN)
    result = await _recognize(db, [_face(AMY, BEN)])
    assert result.approved_names == []
    assert result.unrecognized_present is True


async def test_a_person_enrolled_with_one_model_is_judged_by_that_model_alone(
    db: ClipDatabase,
) -> None:
    """Every install has only FaceNet photos the day ``both`` is switched on:
    nobody loses recognition by it."""
    await db.add_face_enrollment("Amy", AMY, model=FN)
    result = await _recognize(db, [_face(AMY, NOBODY)])
    assert result.approved_names == ["Amy"]
    assert result.unrecognized_present is False


async def test_a_person_enrolled_with_sface_only_is_judged_by_sface_alone(
    db: ClipDatabase,
) -> None:
    await db.add_face_enrollment("Amy", AMY, model=SF)
    result = await _recognize(db, [_face(NOBODY, AMY)])
    assert result.approved_names == ["Amy"]


async def test_a_second_model_naming_someone_else_still_blocks_a_one_model_person(
    db: ClipDatabase,
) -> None:
    await db.add_face_enrollment("Amy", AMY, model=FN)
    await _enroll_both(db, "Ben", BEN)
    result = await _recognize(db, [_face(AMY, BEN)])
    assert result.approved_names == []
    assert result.unrecognized_present is True


async def test_a_face_only_one_detector_found_cannot_be_a_two_model_person(
    db: ClipDatabase,
) -> None:
    await _enroll_both(db, "Amy", AMY)
    result = await _recognize(db, [_face(AMY, None)])
    assert result.approved_names == []
    assert result.unrecognized_present is True


async def test_a_stranger_beside_a_resident_still_blocks(db: ClipDatabase) -> None:
    await _enroll_both(db, "Amy", AMY)
    result = await _recognize(db, [_face(AMY, AMY), _face(NOBODY, NOBODY)])
    assert result.approved_names == ["Amy"]
    assert result.unrecognized_present is True


async def test_with_one_model_down_the_other_runs_alone(db: ClipDatabase) -> None:
    await _enroll_both(db, "Amy", AMY)
    result = await _recognize(db, [_face(AMY, None, unexamined=(SF,))])
    assert result.approved_names == ["Amy"]
    assert result.unrecognized_present is False


async def test_a_stranger_is_still_a_stranger_with_one_model_down(
    db: ClipDatabase,
) -> None:
    await _enroll_both(db, "Amy", AMY)
    result = await _recognize(db, [_face(NOBODY, None, unexamined=(SF,))])
    assert result.approved_names == []
    assert result.unrecognized_present is True


async def test_a_frame_nobody_could_examine_blocks(db: ClipDatabase) -> None:
    await _enroll_both(db, "Amy", AMY)
    result = await _recognize(db, None)
    assert result.unrecognized_present is True
    assert result.tally is not None
    assert result.tally.unexamined == 1


async def test_the_unapproved_person_is_not_an_approved_match(
    db: ClipDatabase,
) -> None:
    await db.add_face_enrollment("Nanny", AMY, approved=False, model=FN)
    await db.add_face_enrollment("Nanny", AMY, approved=True, model=SF)
    result = await _recognize(db, [_face(AMY, AMY)])
    assert result.approved_names == []
    assert result.other_names == ["Nanny"]


async def test_nobody_enrolled_with_either_model_looks_for_nobody(
    db: ClipDatabase,
) -> None:
    result = await _recognize(db, [_face(AMY, AMY)])
    assert result.approved_names == []
    assert result.unrecognized_present is False
    assert result.tally is None


async def test_the_set_aside_leniency_is_off_with_both_models(
    db: ClipDatabase,
) -> None:
    """SFace's resemblance bar was never measured, so a blurred face that
    matched nobody is a stranger however the option is set."""
    await _enroll_both(db, "Amy", AMY)
    frames = [_face(AMY, AMY), _face(NOBODY, NOBODY, quality=0.1)]
    result = await _recognize(db, frames, ignore_unclear=True)
    assert result.approved_names == ["Amy"]
    assert result.unrecognized_present is True
    assert result.unclear_faces == 0


async def test_a_database_error_is_nobody_and_never_a_bypass(
    db: ClipDatabase,
) -> None:
    broken = MagicMock(spec=ClipDatabase)

    async def _fail(*_args: Any, **_kwargs: Any) -> list:
        raise RuntimeError("boom")

    broken.list_face_enrollments = _fail
    embedder = _dual({b"f": [_face(AMY, AMY)]})
    result = await FaceRecognizer(embedder, broken).recognize([b"f"])
    assert result.approved_names == []
    assert result.unrecognized_present is False
