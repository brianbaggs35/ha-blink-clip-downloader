"""Letting facenet-pytorch read its own, known weight files on current torch.

facenet-pytorch 2.6.0 (unmaintained since 2024) calls a bare ``torch.load(path)`` for
its four weight files: ``pnet.pt``, ``rnet.pt`` and ``onet.pt`` (shipped inside the
package) and the VGGFace2 InceptionResnetV1 checkpoint (downloaded from the project's
GitHub release). All four are in torch's pre-1.6 *legacy* format. Since torch 2.6 a bare
``torch.load`` means ``weights_only=True``, which torch 2.15 still read for the legacy
format and torch 2.16 no longer does ("Cannot use ``weights_only=True`` with a checkpoint
that is not in the zipfile format"), so on 2.16 the face models never loaded and every
face-recognition feature reported them unavailable.

The fix keeps torch's safe default for everything except those four files:
:func:`trusted_facenet_weights` makes ``torch.load`` read a file with
``weights_only=False`` only when the caller did not say otherwise **and** the file's
SHA-256 is one of the four below. Any other file, a changed upstream file included, is
read exactly as before and fails the way it would have. Imports nothing heavy at module
level; ``torch`` is imported when the context is entered.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

# SHA-256 of the files facenet-pytorch 2.6.0 loads, read on 2026-12-16 from the 2.6.0
# wheel (pnet/rnet/onet) and from the v2.2.9 release asset
# 20180402-114759-vggface2.pt. Bump them together with the pinned facenet-pytorch.
FACENET_WEIGHT_SHA256: dict[str, str] = {
    "a2a71925e0b9996a42f63e47efc1ca19043e69558b5c523b978d611dfae49c8f": "pnet.pt",
    "bbb937de72efc9ef83b186c49f5f558467a1d7e3453a8ece0d71a886633f6a86": "rnet.pt",
    "165bfbe42940416ccfb977545cf0e976d5bf321f67083ae2aaaa5c764280118d": "onet.pt",
    "281cebca8662831adb987a874bdcb36e73f5b1c6dc5ee5878f305e985625d99b": (
        "20180402-114759-vggface2.pt"
    ),
}
_CHUNK_BYTES = 1024 * 1024


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_known_facenet_weight(source: object) -> bool:
    """Whether *source* is a path to one of facenet-pytorch's four weight files."""
    if not isinstance(source, str | os.PathLike):
        return False
    try:
        path = Path(os.fspath(source))
        return path.is_file() and _sha256(path) in FACENET_WEIGHT_SHA256
    except (OSError, ValueError):
        return False


def _allowing(original: Callable[..., Any]) -> Callable[..., Any]:
    """*original* (``torch.load``) with legacy reads allowed for the known files."""

    def load(f: Any, *args: Any, **kwargs: Any) -> Any:
        if "weights_only" not in kwargs and is_known_facenet_weight(f):
            kwargs["weights_only"] = False
        return original(f, *args, **kwargs)

    return load


@contextmanager
def trusted_facenet_weights() -> Iterator[None]:
    """While active, ``torch.load`` reads facenet-pytorch's own weight files.

    Meant to wrap the model constructors under ``runtime._native_import_lock``, the one
    place face models load. ``torch.load`` is put back on exit, whatever happens.
    """
    try:
        import torch  # type: ignore[import-not-found]
    except ImportError:
        yield  # no torch: facenet cannot load either, and says so itself
        return
    original = torch.load
    torch.load = _allowing(original)
    try:
        yield
    finally:
        torch.load = original
