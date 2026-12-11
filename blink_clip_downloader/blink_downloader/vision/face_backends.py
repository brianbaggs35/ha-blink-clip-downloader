"""Which face-recognition backend runs, chosen by ``ai_face_recognition_backend``."""

from __future__ import annotations

from . import runtime
from .dual_faces import DualFaceEmbedder
from .face_models import BACKEND_BOTH, BACKEND_FACENET, BACKEND_OPENCV
from .faces import FaceEmbedder
from .opencv_faces import OpenCVFaceEmbedder

__all__ = ["create_face_embedder", "enrollment_backend"]


def create_face_embedder(backend: str = "facenet") -> FaceEmbedder:
    """The embedder for *backend*; anything but ``opencv`` or ``both`` is
    FaceNet, the default."""
    if backend == BACKEND_BOTH:
        return DualFaceEmbedder()
    if backend == BACKEND_OPENCV:
        return OpenCVFaceEmbedder()
    return FaceEmbedder()


def enrollment_backend(backend: str) -> str:
    """The one backend the Biometrics tab enrolls faces with under *backend*.

    The tab handles one model at a time, so under ``both`` it enrolls with
    FaceNet (the measured one), or with SFace where FaceNet cannot run here.
    A person enrolled with one model is judged by that model alone, so this
    never withholds anyone's recognition (see ``face_agreement.py``).
    """
    if backend != BACKEND_BOTH:
        return backend
    if runtime.is_face_recognition_available(BACKEND_FACENET):
        return BACKEND_FACENET
    return BACKEND_OPENCV
