"""``ai_face_recognition_backend: both``: FaceNet and SFace on every frame.

Each model keeps its own detector (MTCNN for FaceNet, YuNet for SFace) and its
own embedding space and thresholds; nothing about either changes. What this
adds is the pairing: the two detectors box the same face differently and each
misses faces the other finds, so their faces are matched up by how much their
boxes overlap, and a face carries one embedding per model that saw it
(:attr:`DetectedFace.embeddings`). Whether the models *agree* about who it is
is :mod:`~blink_downloader.vision.face_agreement`'s question, asked by
:class:`~blink_downloader.vision.faces.FaceRecognizer`.

Rules that keep ``both`` from ever seeing fewer faces than either model alone:

* a face only one detector found is still a face (with one embedding), so it
  can block the bypass, and cannot be vouched for by a model that never saw it;
* a model that could not look at a frame at all (not installed, failed to load,
  an error on that frame) is named in :attr:`DetectedFace.unexamined`, and the
  other model then runs alone for that frame -- what a person who had chosen it
  alone would get -- rather than every face counting as unexamined; only when
  *neither* could look is the frame unexamined.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

from . import runtime
from .face_models import FACENET, OPENCV_SFACE, FaceModel
from .faces import DetectedFace, FaceEmbedder
from .opencv_faces import OpenCVFaceEmbedder

__all__ = ["PAIRING_IOU", "DualFaceEmbedder", "pair_faces"]

_LOGGER = logging.getLogger(__name__)

#: Two detectors' boxes are one face when they overlap at least this much
#: (intersection over union). A judgement call, not a measurement: MTCNN's and
#: YuNet's boxes for the same face differ in how much forehead and chin they
#: take, so a tight bar would split one face into two. A wrong pairing cannot
#: make a stranger a resident, because each model still has to name the same
#: person from its own embedding; it can only withhold a match.
PAIRING_IOU = 0.3


def _iou(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> float:
    """Intersection over union of two ``(x1, y1, x2, y2)`` boxes; 0 for a box
    with no area (the default of a face that carries none)."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    inter = width * height
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union


def pair_faces(
    first: list[DetectedFace],
    second: list[DetectedFace],
    first_model: FaceModel = FACENET,
    second_model: FaceModel = OPENCV_SFACE,
) -> list[DetectedFace]:
    """One face for each face either detector found: a pair carries both
    embeddings (and the first's measurements), the rest one.

    Greedy by overlap, best first, so two near faces are not swapped by the
    order the detectors listed them in. The first detector's faces come first,
    in its order, then the second's unpaired faces.
    """
    candidates = sorted(
        (
            (_iou(a.box, b.box), i, j)
            for i, a in enumerate(first)
            for j, b in enumerate(second)
        ),
        reverse=True,
    )
    partner: dict[int, int] = {}
    taken: set[int] = set()
    for overlap, i, j in candidates:
        if overlap < PAIRING_IOU:
            break
        if i not in partner and j not in taken:
            partner[i] = j
            taken.add(j)
    merged = []
    for i, face in enumerate(first):
        embeddings = {first_model.name: face.embedding}
        if i in partner:
            embeddings[second_model.name] = second[partner[i]].embedding
        merged.append(replace(face, embeddings=embeddings))
    merged.extend(
        replace(face, embeddings={second_model.name: face.embedding})
        for j, face in enumerate(second)
        if j not in taken
    )
    return merged


class DualFaceEmbedder(FaceEmbedder):
    """FaceNet's and SFace's embedders, run together on every frame.

    It is a :class:`~blink_downloader.vision.faces.FaceEmbedder` so everything
    that holds one (the vision pipeline) takes it unchanged; :attr:`model` is
    FaceNet's, the model the single-model parts of the add-on read, and
    :attr:`models` is what tells the recognizer to ask for agreement.
    """

    model: FaceModel = FACENET
    models: tuple[FaceModel, ...] = (FACENET, OPENCV_SFACE)

    def __init__(self) -> None:
        super().__init__()
        self._facenet = FaceEmbedder()
        self._sface = OpenCVFaceEmbedder()

    def _members(self) -> tuple[FaceEmbedder, FaceEmbedder]:
        return (self._facenet, self._sface)

    def health(self) -> runtime.StageHealth | None:
        """A failed member's health if there is one (so a model that did not
        load is what the tabs show), else the other's, else ``None``."""
        reports = [m.health() for m in self._members()]
        known = [report for report in reports if report is not None]
        failed = [report for report in known if report.state == "failed"]
        return (failed or known or [None])[0]

    async def ensure_ready(self, *, retry_now: bool = False) -> bool:
        """Load both models; ``True`` when at least one is ready, since the
        other then runs alone (see the module docstring)."""
        ready = await asyncio.gather(
            *(m.ensure_ready(retry_now=retry_now) for m in self._members())
        )
        return any(ready)

    async def detect(
        self, frame: bytes, *, thumbnails: bool = False
    ) -> list[DetectedFace] | None:
        """Every face either detector finds in *frame*, or ``None`` if neither
        could examine it."""
        facenet = await self._facenet.detect(frame, thumbnails=thumbnails)
        sface = await self._sface.detect(frame, thumbnails=thumbnails)
        if facenet is None and sface is None:
            return None
        if facenet is None or sface is None:
            down = FACENET if facenet is None else OPENCV_SFACE
            alone = sface if facenet is None else facenet
            running = OPENCV_SFACE if facenet is None else FACENET
            _LOGGER.debug("Face recognition: %s could not examine a frame", down.name)
            return [
                replace(
                    face,
                    embeddings={running.name: face.embedding},
                    unexamined=(down.name,),
                )
                for face in alone or []
            ]
        return pair_faces(facenet, sface)
