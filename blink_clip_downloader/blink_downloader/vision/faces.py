"""Stage 6: local-only face recognition (facenet-pytorch, or opt-in OpenCV).

Embeddings are computed and compared entirely inside this add-on; nothing
about an enrolled household member — photo, embedding or name — is ever
sent to an AI provider. ``_build_recognition_hint`` is strictly name-free
by design: it reports a count and a fact, never who. The name is used
afterwards, locally, only to personalize the summary a human reads.

``_FACE_MATCH_THRESHOLD`` errs toward "no match": a missed match just
means analysis proceeds as it would with recognition off, while a false
match would wrongly reassure the model about a stranger.

The same detector backs the Biometrics tab's enrollment picker
(:meth:`FaceEmbedder.detect`), which is why a detected face carries a
quality score and, on request, a small crop alongside its embedding.
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..face_outcomes import FaceTally
from ..ffmpeg_output import ANALYSIS_FRAME_WIDTH
from . import runtime
from .face_models import (
    FACENET,
    FACENET_MATCH_THRESHOLD,
    FACENET_RESEMBLANCE_SIMILARITY,
    FaceModel,
)
from .face_weights import trusted_facenet_weights

if TYPE_CHECKING:
    from ..database import ClipDatabase

_LOGGER = logging.getLogger(__name__)


# Cosine-similarity floor (0.0-1.0, InceptionResnetV1 512-d embeddings) for
# treating a detected face as matching an enrolled household member. Chosen
# conservatively — a missed match just means no RECOGNIZED RESIDENT hint
# (analysis proceeds exactly as it would with face recognition off), while a
# false match would wrongly reassure the model, so this errs toward "no
# match" when uncertain rather than the reverse. Measured on camera-quality
# crops of five different people, the closest pair of *different* people
# scored 0.71 (both faces ~30px wide), which is how little room there is
# below this.
_FACE_MATCH_THRESHOLD = FACENET_MATCH_THRESHOLD

#: ``ai_face_recognition_resolution`` -> the width, in pixels, of the frames
#: faces are found and matched in. Face size is the biggest lever on
#: recognition there is: measured on a face ~60px wide in a 1080p frame,
#: standard recognized 11 of 30, high 27 and very high 30, at 33, 40 and
#: 55ms a frame, with no wrong-person match at any of them. Enrollment scans
#: use the same width, because a face enrolled at one size and matched at
#: another can fail outright (0 of 30 when one side was ~20px wide).
FACE_RESOLUTION_WIDTHS = {
    "standard": ANALYSIS_FRAME_WIDTH,
    "high": 960,
    "very_high": 1280,
}

# Longest side an image is shrunk to before detection — the widest
# FACE_RESOLUTION_WIDTHS entry, so a clip frame is never touched and only an
# uploaded phone photo is, where it spares MTCNN a 12-megapixel pyramid for a
# face that fills half the frame anyway.
_MAX_DETECTION_SIDE = max(FACE_RESOLUTION_WIDTHS.values())

# The most pixels a photo that cannot be decoded at a reduced size (anything but
# a JPEG) may have: 50 megapixels is about 150 MB as RGB before the copies the
# rotation and conversion make. A JPEG of any size is decoded reduced instead.
_MAX_UNREDUCED_PIXELS = 50_000_000

# The enrollment picker's crop around a face: the margin added on each side
# as a fraction of the face box, and the square size it is stored at.
_THUMBNAIL_MARGIN = 0.25
_THUMBNAIL_SIZE = 112

# Quality-score ramps, each mapping a measurement onto 0-1. Measured with
# real faces shrunk to camera size: a 40px face with a slight blur (Laplacian
# variance ~30) still matched itself at 0.67-0.78, a heavier blur (<10) at
# 0.04-0.48 — useless as a reference, and worse than useless if enrolled.
_SHARPNESS_RAMP = (10.0, 150.0)
_WIDTH_RAMP = (20.0, 80.0)

# A face whose box comes within this many pixels of the frame's border is cut
# off by it. MTCNN does not clip its boxes to the frame: measured on faces
# pushed half out of a 1280px frame, every box overran the border by 26-80px,
# while no whole face came within 76px of it.
_EDGE_MARGIN = 2.0

# --- Unclear faces (``ai_face_recognition_ignore_unclear_faces``) ---------
#
# By default a face that matches nobody counts as a possible stranger, and one
# such face anywhere in a clip withholds the bypass. That is right for a clear
# look at an unknown person and wrong for a poor look at a known one: a blurred
# frame of a resident matches nobody either. With two residents in a living
# room most clips contain such a frame, and the bypass almost never fires.
#
# The numbers below are from clips rendered out of real (LFW) faces -- two
# residents, one resident, and seven ways for a stranger to appear (beside
# both or one, in a resident's place, after they left, far behind; clear or
# poor look at the face) -- through H.264 and the real MTCNN + FaceNet, matched
# at each ``FACE_RESOLUTION_WIDTHS`` width. Through this code, resident-only
# clips eligible for the bypass went from 9% to 16% at 640px, 9% to 49% at
# 960px and 7% to 62% at 1280px, and none of 336 clips with a stranger were at
# any of them, option off or on. The gain tracks pixels because the width
# floor below is in pixels: 74% of those residents' faces are under it at
# 640px, 1% at 1280px. Re-measure before changing a constant or dropping a
# clause of ``_could_be``, ``_available`` or ``_each_has_their_own``: each
# closes a leak.

# Narrower than this a face is never set aside, whatever its quality: a face
# that small is as likely to be someone far away as someone blurred, and too
# small for "it matched nobody" to be read either way. For the same reason it
# is no evidence of a stranger either: the tally counts it as unclear (and as
# too small, FaceTally.small), so the Recognition results panel says to raise
# the resolution rather than to enroll a visitor, and routine door use
# (face_outcomes.face_evidence) gives it no weight either way.
_MIN_JUDGEABLE_WIDTH = 50

# The Biometrics tab's "Good" line (frontend components/biometrics/found.ts).
# A face scoring under it is Fair or Low quality: blurred, small or turned
# away. Resident faces blurred by motion that matched nobody scored a median
# 0.45; strangers' faces 80px and wider scored a median 0.89.
_CLEAR_FACE_QUALITY = 0.6

# A face that matched nobody but is at least this similar to a person seen
# nearby (the match bar is _FACE_MATCH_THRESHOLD) is taken for a poor view of
# them. Resident faces that were cut off, covered or simply did not quite
# match scored a median 0.6-0.7 against their own photos; a stranger's face
# reached this against two recognized people in 0.6% of cases, and against
# eight in 1.9%.
_RESEMBLANCE_SIMILARITY = FACENET_RESEMBLANCE_SIMILARITY


@dataclass
class FaceRecognitionResult:
    """Every distinct enrolled-member match found across a clip's sampled
    frames, plus whether any face present could not be matched to an
    *approved* enrollment.

    The latter is what gates the suspicious-flag bypass (see
    ``BaseAnalyzer._face_bypass_applies``) — a single unmatched or
    not-yet-approved face anywhere in the clip must block it, so a stranger
    standing next to a recognized family member still gets flagged.

    *unclear_faces* counts the unmatched faces that
    ``ai_face_recognition_ignore_unclear_faces`` set aside instead (see
    :meth:`FaceRecognizer.recognize`); it is always 0 with the option off,
    and a count only, never who.
    """

    approved_names: list[str] = field(default_factory=list)
    other_names: list[str] = field(default_factory=list)
    unrecognized_present: bool = False
    unclear_faces: int = 0
    #: ``None`` when nothing was examined: nobody is enrolled, or the lookup
    #: failed and the result above is the empty fail-safe one.
    tally: FaceTally | None = None
    #: The names matched in each frame, in frame order, approved or not.
    #: Used only here on the device, to check who was recognized at the moment
    #: each person was seen (``analyzer/people_check.py``).
    frame_names: list[frozenset[str]] | None = None


@dataclass(frozen=True)
class DetectedFace:
    """One face found in one image.

    *quality* (0-1) combines sharpness, size and how squarely the face
    points at the camera — the three things that decide whether it makes a
    useful enrollment reference. *thumbnail* is a small JPEG crop, only produced
    when the caller asks for it (the enrollment picker does; clip analysis
    does not). *cut_off* is whether the frame's border cuts the face, which
    *quality* does not see: a face half out of the frame scored a median 0.91.
    """

    embedding: list[float]
    probability: float
    width: int
    quality: float
    thumbnail: bytes = b""
    cut_off: bool = False


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Cosine similarity between two equal-length embedding vectors.

    A length mismatch (e.g. an embedding-model change, or a corrupted/
    malformed stored row) returns 0.0 ("can't compare, no match") rather than
    silently comparing a truncated, meaningless subset of both vectors via
    ``zip`` — consistent with this module's general "err toward no-match"
    safety posture.
    """
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if not norm_a or not norm_b:
        return 0.0
    return dot / (norm_a * norm_b)


class FaceEmbedder:
    """Face detection + embedding (facenet-pytorch: MTCNN + InceptionResnetV1).

    Entirely local — no network calls beyond the one-time pretrained-weight
    download facenet-pytorch performs itself on first use, cached under
    /data via TORCH_HOME (see the Dockerfile). Embeddings and any enrolled
    reference photos are stored in this add-on's own database, never sent
    to any cloud AI provider.

    The other backend (:class:`~blink_downloader.vision.opencv_faces.OpenCVFaceEmbedder`)
    is a subclass that replaces only what is model-specific: the load, the
    detection and the three names below. *model* says which embedding space
    and thresholds a backend's faces are read in.
    """

    model: FaceModel = FACENET
    _label = "face-recognition"
    _package = "facenet_pytorch"
    _install = "facenet-pytorch"

    def __init__(self) -> None:
        self._mtcnn: Any = None
        self._resnet: Any = None
        self._lock: asyncio.Lock | None = None
        self._load_guard = runtime.LoadGuard(runtime.STAGE_FACE_RECOGNITION)

    def health(self) -> runtime.StageHealth | None:
        """Whether the models loaded and, if not, why (``None``: not tried yet)."""
        return self._load_guard.health()

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    def _is_loaded(self) -> bool:
        return self._resnet is not None

    def _load_sync(self) -> None:
        if not runtime.torch_cpu_compatible():
            raise runtime.CPUIncompatibleError(runtime._CPU_INCOMPATIBLE_MESSAGE)
        # Whole body under the shared lock, not just the import - see
        # runtime._native_import_lock's comment and ObjectDetector._load_sync above
        # for why (this method also only ever runs once per process).
        with runtime._native_import_lock:
            from facenet_pytorch import (  # type: ignore[import-not-found]
                MTCNN,
                InceptionResnetV1,
            )

            _LOGGER.info("Loading local face-recognition models")
            # facenet-pytorch's weights are in torch's legacy format, which torch 2.16's
            # safe default refuses; see face_weights.py for what is let through.
            with trusted_facenet_weights():
                self._mtcnn = MTCNN(keep_all=True)
                self._resnet = InceptionResnetV1(pretrained="vggface2").eval()
            _LOGGER.info("Face-recognition models ready")

    async def ensure_ready(self, *, retry_now: bool = False) -> bool:
        """Load the models if they are not loaded; ``True`` when they are.

        *retry_now* is for a person who asked (the Biometrics tab's scan): it
        skips the wait after a failed load, which exists for clips, not for
        somebody who has just fixed the cause.
        """
        if retry_now:
            self._load_guard.retry_now()
        return await runtime.load_model(
            self._load_guard,
            self._get_lock(),
            self._is_loaded,
            self._load_sync,
            _LOGGER,
            label=self._label,
            package=self._package,
            install=self._install,
        )

    def _detect_sync(self, frame: bytes, thumbnails: bool) -> list[DetectedFace]:
        import torch  # type: ignore[import-not-found]

        image = _open_for_detection(frame)
        # detect() + extract() is exactly what MTCNN's own forward() does
        # with keep_all=True; calling them separately keeps the boxes,
        # probabilities and landmarks forward() throws away.
        boxes, probabilities, landmarks = self._mtcnn.detect(image, landmarks=True)
        if boxes is None:
            return []
        faces = self._mtcnn.extract(image, boxes, None)
        if faces.dim() == 3:
            faces = faces.unsqueeze(0)
        with torch.no_grad():
            embeddings = self._resnet(faces)
        return [
            _describe_face(
                image, box, float(probability), points, embedding.tolist(), thumbnails
            )
            for box, probability, points, embedding in zip(
                boxes, probabilities, landmarks, embeddings
            )
        ]

    async def detect(
        self, frame: bytes, *, thumbnails: bool = False
    ) -> list[DetectedFace] | None:
        """Every face MTCNN finds in *frame*, or ``None`` if *frame* could not
        be examined at all (models unavailable, undecodable image, a model
        error) — which callers must not mistake for "nobody there"."""
        async with runtime._cv_slot():
            if not await self.ensure_ready():
                return None
            try:
                loop = asyncio.get_running_loop()
                return await loop.run_in_executor(
                    None, self._detect_sync, frame, thumbnails
                )
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("Face detection failed: %s", exc)
                return None


def _open_for_detection(frame: bytes) -> Any:
    """Decode *frame* for face detection: upright, RGB and no larger than
    ``_MAX_DETECTION_SIDE`` on its long side.

    Shared by both backends, so the photo is decoded the same way whichever
    one runs. Two things are done before the pixels are loaded, because the
    full-size decode is what costs: a JPEG is decoded already reduced
    (``Image.draft``, which also covers a phone's multi-picture "MPO" JPEG) -- a
    108 MP phone photo took 1.3 GB and a second to decode in full and 0.1 GB and
    0.16 s reduced, on a board that shares its memory with the database -- and any
    other format over ``_MAX_UNREDUCED_PIXELS`` is
    refused, since it cannot be decoded smaller. Clip frames are already
    ``_MAX_DETECTION_SIDE`` wide at most and pass through unchanged.

    ``exif_transpose``: a phone stores most photos sideways with an EXIF "rotate
    me" tag. Without honouring it MTCNN either misses the face or, worse, finds
    one and produces an embedding with no resemblance to the person (0.07
    similarity to the same photo upright, measured) -- which enrollment then
    stored as a reference. Frames ffmpeg extracts from a clip carry no such tag,
    so analysis is unaffected.
    """
    from PIL import Image, ImageOps
    from PIL.JpegImagePlugin import JpegImageFile

    photo = Image.open(io.BytesIO(frame))
    # Not ``photo.format == "JPEG"``: Pillow reports a phone's HDR or depth photo
    # (a JPEG with a second picture attached, which is what an Android "Ultra HDR"
    # file is) as "MPO", and that is still a JPEG it can decode reduced.
    if isinstance(photo, JpegImageFile):
        photo.draft("RGB", (_MAX_DETECTION_SIDE, _MAX_DETECTION_SIDE))
    elif photo.width * photo.height > _MAX_UNREDUCED_PIXELS:
        raise ValueError(
            f"{photo.width}x{photo.height} {photo.format} is too large to read "
            f"(over {_MAX_UNREDUCED_PIXELS:,} pixels)"
        )
    image = ImageOps.exif_transpose(photo).convert("RGB")
    image.thumbnail((_MAX_DETECTION_SIDE, _MAX_DETECTION_SIDE))
    return image


def _describe_face(
    image: Any,
    box: Any,
    probability: float,
    points: Any,
    embedding: list[float],
    thumbnail: bool,
) -> DetectedFace:
    """Measure one detected face and, if asked, crop its thumbnail."""
    x1, y1, x2, y2 = (float(v) for v in box)
    width = max(0.0, x2 - x1)
    # Size scales the rest rather than adding to it: a sharp, frontal face
    # 25px wide still carries too little detail to be a good reference.
    quality = math.sqrt(_ramp(width, *_WIDTH_RAMP)) * (
        0.6 * _ramp(_sharpness(image, (x1, y1, x2, y2)), *_SHARPNESS_RAMP)
        + 0.4 * _frontality(points)
    )
    return DetectedFace(
        embedding=embedding,
        probability=probability,
        width=round(width),
        quality=round(quality, 3),
        thumbnail=_crop_thumbnail(image, (x1, y1, x2, y2)) if thumbnail else b"",
        cut_off=min(x1, y1, image.width - x2, image.height - y2) <= _EDGE_MARGIN,
    )


def _ramp(value: float, low: float, high: float) -> float:
    """Map *value* linearly onto 0-1 between *low* and *high*, clamped."""
    return min(1.0, max(0.0, (value - low) / (high - low)))


def _sharpness(image: Any, box: tuple[float, float, float, float]) -> float:
    """Variance of the Laplacian over the face, normalised to a 64px crop.

    Normalising the size first keeps the number comparable between a 20px
    face in a camera frame and a 600px one in a portrait.
    """
    import numpy as np
    from PIL import Image

    x1, y1, x2, y2 = box
    if x2 - x1 < 2 or y2 - y1 < 2:
        return 0.0
    crop = image.crop((round(x1), round(y1), round(x2), round(y2)))
    gray = np.asarray(
        crop.convert("L").resize((64, 64), Image.Resampling.BILINEAR),
        dtype=np.float32,
    )
    laplacian = (
        4 * gray[1:-1, 1:-1]
        - gray[:-2, 1:-1]
        - gray[2:, 1:-1]
        - gray[1:-1, :-2]
        - gray[1:-1, 2:]
    )
    return float(laplacian.var())


def _frontality(points: Any) -> float:
    """1.0 for a face looking straight at the camera, falling to 0 in profile.

    From MTCNN's landmarks (left eye, right eye, nose, ...): the further the
    nose sits from the midpoint between the eyes, relative to how far apart
    the eyes are, the more the head is turned.
    """
    if points is None:
        return 0.0
    (left_x, _), (right_x, _), (nose_x, _) = points[0], points[1], points[2]
    eye_span = abs(float(right_x) - float(left_x))
    if eye_span <= 0:
        return 0.0
    offset = abs(float(nose_x) - (float(left_x) + float(right_x)) / 2) / eye_span
    return max(0.0, 1.0 - 2.0 * offset)


def _crop_thumbnail(image: Any, box: tuple[float, float, float, float]) -> bytes:
    """A square JPEG of the face plus a margin, for showing a person the face."""
    from PIL import Image

    x1, y1, x2, y2 = box
    side = max(x2 - x1, y2 - y1) * (1 + 2 * _THUMBNAIL_MARGIN)
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    left = max(0, round(cx - side / 2))
    top = max(0, round(cy - side / 2))
    right = min(image.width, round(cx + side / 2))
    bottom = min(image.height, round(cy + side / 2))
    crop = image.crop((left, top, right, bottom))
    crop.thumbnail((_THUMBNAIL_SIZE, _THUMBNAIL_SIZE), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    crop.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


@dataclass(frozen=True)
class _Unmatched:
    """A face that matched no enrolled person, kept for the clip's accounting."""

    face: DetectedFace
    #: Best similarity to each enrolled person's photos, by name -- what "looks
    #: like one of the people it could be" is read from. Worked out for every
    #: face, option on or off, so the tally can say what the option would do.
    resemblance: dict[str, float]


@dataclass
class _Sighting:
    """What one frame showed: who matched (name, approved) and who did not."""

    matches: list[tuple[str, bool]] = field(default_factory=list)
    unmatched: list[_Unmatched] = field(default_factory=list)


class FaceRecognizer:
    """Matches embedded faces in a clip against locally enrolled household members."""

    def __init__(self, embedder: FaceEmbedder, db: ClipDatabase) -> None:
        self._embedder = embedder
        self._db = db

    async def recognize(
        self, frames: list[bytes], *, ignore_unclear: bool = False
    ) -> FaceRecognitionResult:
        """Match every detected face across *frames* against enrollments.

        Every sampled frame's every detected face (MTCNN detects all faces
        per frame, not just one) is independently matched against its
        single best-scoring enrollment above ``_FACE_MATCH_THRESHOLD``, and
        bucketed by that enrollment's ``approved`` flag — or counted as
        unrecognized if nothing matched. This full accounting (not just a
        single best match) is what lets the caller tell "only known people
        present" apart from "a known person AND a stranger both appear,"
        which the suspicious-flag bypass depends on for safety.

        A frame that could not be examined at all counts as unrecognized
        too: it might have held anyone, so it can never help vouch that
        everyone in the clip is known. Before this, a frame whose detection
        raised was skipped as if it were empty, letting the other frames'
        approved match clear a clip that had not been fully checked.

        With *ignore_unclear* (``ai_face_recognition_ignore_unclear_faces``,
        off by default) a face that matched nobody may be set aside instead of
        counted -- a blurred or half-hidden frame of a resident matches nobody
        either -- but only when both of these hold, so a stranger is still
        counted wherever they could be told apart from a resident:

        * the face is wide enough to judge (``_MIN_JUDGEABLE_WIDTH``) and is
          either a poor look (quality under Good, or cut off by the frame) or
          clearly resembles one of the people it could be
          (``_RESEMBLANCE_SIMILARITY``) -- a clear face that resembles nobody
          is exactly what a stranger looks like, and always counts;
        * it can be put down to a recognized person: one seen in that frame
          or the one before or after, and not already matched in it, and a
          different one for each such face (a poor look could be any of
          them, a sharp one only someone it resembles). A stranger beside a
          resident has nobody left to be; one who arrives once the residents
          have gone has nobody nearby; one who takes a resident's place
          beside the other only passes for as long as the resident they
          replaced was seen a frame ago.

        Guards the whole lookup like every other vision stage — a DB error
        or corrupted embedding row degrades to an empty ("nothing matched,
        nothing bypasses") result rather than propagating out of
        process_clip() and failing the entire clip, and never the reverse.
        """
        try:
            model: FaceModel = getattr(self._embedder, "model", FACENET)
            # Only the photos this backend's model made: another model's
            # embeddings are a different space, and a person enrolled only
            # with it is simply not enrolled here (nothing bypasses).
            enrollments = await self._db.list_face_enrollments(model.name)
            if not enrollments:
                return FaceRecognitionResult()
            enrollments = _approved_only_if_every_photo_is(enrollments)
            sightings = [
                await self._sight(frame, enrollments, model.match_threshold)
                for frame in frames
            ]
            # A model whose thresholds were never measured here gets none of
            # the set-aside leniency, whatever the option says: every face that
            # matched nobody and is wide enough to judge counts as a stranger.
            return _account_for(
                sightings,
                ignore_unclear and model.resemblance_similarity is not None,
                model.resemblance_similarity,
            )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Face recognition failed: %s", exc)
            return FaceRecognitionResult()

    async def _sight(
        self,
        frame: bytes,
        enrollments: list[dict[str, Any]],
        threshold: float = _FACE_MATCH_THRESHOLD,
    ) -> _Sighting | None:
        """What one frame showed, or ``None`` if it could not be examined."""
        faces = await self._embedder.detect(frame)
        if faces is None:
            return None
        sighting = _Sighting()
        for face in faces:
            # Worked out once and used for both: the cosines are what cost
            # time here, and they run on the event loop.
            similarities = _similarities(face.embedding, enrollments)
            closest = _closest(similarities, enrollments, threshold)
            if closest is None:
                likeness = _by_person(similarities, enrollments)
                sighting.unmatched.append(_Unmatched(face, likeness))
            else:
                enrollment, _similarity = closest
                name = str(enrollment["name"])
                sighting.matches.append((name, bool(enrollment.get("approved", True))))
        return sighting


def _approved_only_if_every_photo_is(
    enrollments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """*enrollments* with each person's approval read the way the Biometrics tab
    reads it: approved only when **every** photo enrolled under their name is.

    Approval is stored per photo, and a person can end up with a mix (a backup
    restored onto an install where their approval was since switched off adds
    approved photos beside the unapproved ones). Taking the flag of whichever
    photo a face happened to be closest to let that person clear a suspicious
    flag while the tab, and ``get_person_approval``, showed them as not
    approved. A person whose photos agree is unchanged.
    """
    approved: dict[str, bool] = {}
    for enrollment in enrollments:
        name = str(enrollment["name"])
        approved[name] = approved.get(name, True) and bool(
            enrollment.get("approved", True)
        )
    return [
        {**enrollment, "approved": approved[str(enrollment["name"])]}
        for enrollment in enrollments
    ]


def _account_for(
    sightings: list[_Sighting | None],
    ignore_unclear: bool,
    resemblance: float | None = _RESEMBLANCE_SIMILARITY,
) -> FaceRecognitionResult:
    """The clip's result from what each of its frames showed.

    The set-aside rule is applied to every clip, so the tally can say what it
    would have done, but it only decides the verdict with *ignore_unclear*
    on: without it, any face that matched nobody counts, exactly as before.
    A frame nothing could be said about counts either way.
    """
    examined = [s for s in sightings if s is not None]
    unexamined = len(sightings) - len(examined)
    matches = [match for s in examined for match in s.matches]
    unmatched = [u for s in examined for u in s.unmatched]
    approved = {name for name, is_approved in matches if is_approved}
    other = {name for name, is_approved in matches if not is_approved}
    blocked, set_aside, unclear = _account_unmatched(sightings, resemblance)
    if ignore_unclear:
        unrecognized = bool(unexamined) or blocked
    else:
        unrecognized = bool(unexamined) or bool(unmatched)
    return FaceRecognitionResult(
        approved_names=sorted(approved),
        other_names=sorted(other),
        unrecognized_present=unrecognized,
        unclear_faces=set_aside if ignore_unclear and not unrecognized else 0,
        frame_names=[
            frozenset() if s is None else frozenset(name for name, _ in s.matches)
            for s in sightings
        ],
        tally=FaceTally(
            seen=len(matches) + len(unmatched),
            matched=len(matches),
            unclear=unclear,
            small=sum(u.face.width < _MIN_JUDGEABLE_WIDTH for u in unmatched),
            unexamined=unexamined,
            would_clear=not unexamined and not blocked,
        ),
    )


def _account_unmatched(
    sightings: list[_Sighting | None],
    resemblance: float | None = _RESEMBLANCE_SIMILARITY,
) -> tuple[bool, int, int]:
    """Apply the set-aside rule to every frame: whether any face still counts
    as a stranger, how many faces it set aside, and how many of the faces that
    matched nobody gave no clear look at anybody (too small to judge among
    them, though those are never set aside)."""
    names_by_frame = [
        set() if s is None else {name for name, _ in s.matches} for s in sightings
    ]
    blocked = False
    set_aside = unclear = 0
    for index, sighting in enumerate(sightings):
        if sighting is None or not sighting.unmatched:
            continue
        available = _available(index, names_by_frame)
        options = [_could_be(u, available, resemblance) for u in sighting.unmatched]
        unclear += sum(people is not None for people in options)
        candidates = [people for people in options if people]
        if len(candidates) == len(options) and _each_has_their_own(candidates):
            set_aside += len(options)
        else:
            blocked = True
    return blocked, set_aside, unclear


def _available(index: int, names_by_frame: list[set[str]]) -> set[str]:
    """The recognized people a face in this frame could be: seen in the frame
    before, itself or the one after, and not already in the frame."""
    nearby: set[str] = set().union(*names_by_frame[max(0, index - 1) : index + 2])
    return nearby - names_by_frame[index]


def _could_be(
    unmatched: _Unmatched,
    available: set[str],
    resemblance: float | None = _RESEMBLANCE_SIMILARITY,
) -> set[str] | None:
    """Who this face matching nobody could still be: ``None`` for a clear look
    at somebody unfamiliar (sharp, whole and like no one *available*),
    otherwise the *available* people it leaves open -- empty when it is too
    narrow to judge, which is never set aside, or unclear with nobody there
    for it to be.

    A poor look (quality under Good, or cut off by the frame) says nothing
    about who it is, so it could be any of them; a sharp, whole face could
    only be one it clearly resembles. A face too narrow to judge is no clear
    look at anybody either, so it is tallied as unclear, but it can never be
    put down to anyone: it is as likely to be someone farther off.

    *resemblance* is the model's likeness bar; ``None`` (a model whose numbers
    were never measured here) leaves nothing but the width floor, so every
    other face that matched nobody is a clear look at somebody unfamiliar.
    """
    face = unmatched.face
    if face.width < _MIN_JUDGEABLE_WIDTH:
        return set()
    if resemblance is None:
        return None
    if face.quality < _CLEAR_FACE_QUALITY or face.cut_off:
        return set(available)
    likenesses = {
        name for name in available if unmatched.resemblance[name] >= resemblance
    }
    return likenesses or None


def _each_has_their_own(options: list[set[str]]) -> bool:
    """Whether every face can be put down to a different person.

    Counting heads is not enough: two sharp faces that both resemble only
    Amy cannot both be Amy. Tries each face in turn, moving an earlier one
    to someone else to make room when it has to -- a bipartite matching, on
    sets small enough (the faces in one frame) that this is instant.
    """
    owner: dict[str, int] = {}

    def place(face: int, tried: set[str]) -> bool:
        for name in sorted(options[face]):
            if name in tried:
                continue
            tried.add(name)
            if name not in owner or place(owner[name], tried):
                owner[name] = face
                return True
        return False

    return all(place(face, set()) for face in range(len(options)))


def _similarities(embedding: Any, enrollments: list[dict[str, Any]]) -> list[float]:
    """Cosine similarity of one face to every enrolled photo, in enrollment order."""
    return [cosine_similarity(embedding, e["embedding"]) for e in enrollments]


def _by_person(
    similarities: list[float], enrollments: list[dict[str, Any]]
) -> dict[str, float]:
    """Best similarity to each enrolled person's photos."""
    best: dict[str, float] = {}
    for enrollment, similarity in zip(enrollments, similarities):
        name = str(enrollment["name"])
        best[name] = max(best.get(name, similarity), similarity)
    return best


def _closest(
    similarities: list[float],
    enrollments: list[dict[str, Any]],
    threshold: float = _FACE_MATCH_THRESHOLD,
) -> tuple[dict[str, Any], float] | None:
    """The best-scoring enrollment for one face and its similarity, or
    ``None`` below *threshold* (``_FACE_MATCH_THRESHOLD`` for FaceNet).

    Comparison is ``>=`` so that a later enrollment wins an exact tie —
    arbitrary either way, but preserved from the loop this was lifted out
    of, because this feeds the safety-critical suspicious-flag bypass and
    "arbitrary but unchanged" is worth more here than "arbitrary and
    different".
    """
    best: dict[str, Any] | None = None
    best_similarity = threshold
    for enrollment, similarity in zip(enrollments, similarities):
        if similarity >= best_similarity:
            best_similarity = similarity
            best = enrollment
    return None if best is None else (best, best_similarity)


def _closest_enrollment(
    embedding: Any,
    enrollments: list[dict[str, Any]],
    threshold: float = _FACE_MATCH_THRESHOLD,
) -> tuple[dict[str, Any], float] | None:
    """:func:`_closest` for one face on its own, as the enrollment picker
    asks it (see :func:`match_enrollment`)."""
    return _closest(_similarities(embedding, enrollments), enrollments, threshold)


def match_enrollment(
    embedding: list[float],
    enrollments: list[dict[str, Any]],
    model: FaceModel = FACENET,
) -> tuple[str, float] | None:
    """``(name, similarity)`` of the enrollment clip analysis would match
    this face to, or ``None`` — so the enrollment picker says "already
    recognized as Brian" on exactly the faces analysis would."""
    closest = _closest_enrollment(embedding, enrollments, model.match_threshold)
    if closest is None:
        return None
    enrollment, similarity = closest
    return (str(enrollment["name"]), similarity)


def _build_recognition_hint(result: FaceRecognitionResult) -> str | None:
    """Build a strictly name-free advisory hint for the AI prompt.

    Deliberately never includes the enrolled person's actual name — this
    text is sent to whichever AI provider is configured, including cloud
    providers, and a name is data derived from a local biometric match. Only
    a count/fact is shared; the name itself is only ever used later, purely
    locally (see BaseAnalyzer._personalize_summary), never in any prompt or
    outbound request.
    """
    if not result.approved_names:
        return None
    count = len(result.approved_names)
    member_word = "member" if count == 1 else "members"
    hint = (
        f"\n\nRECOGNIZED RESIDENT(S): {count} locally-enrolled household "
        f"{member_word} matched on-device (name withheld from AI analysis, "
        "never sent to any AI provider). This is a strong signal that this "
        "is routine activity by someone who lives here, not a stranger — "
        "but still judge any concerning behavior (tampering, forced entry) "
        "on its own merits regardless of who is present."
    )
    if result.other_names or result.unrecognized_present:
        hint += (
            " NOTE: at least one additional face in this clip did NOT match "
            "an approved household member — do not assume everyone present "
            "is a known resident."
        )
    elif result.unclear_faces:
        # Set aside for the bypass, but still not identified, so the model is
        # told it is not a known resident -- a fact, like the NOTE above, with
        # no name and no count.
        hint += (
            " NOTE: at least one face in this clip was too unclear to "
            "identify — do not assume everyone present is a known resident."
        )
    return hint
