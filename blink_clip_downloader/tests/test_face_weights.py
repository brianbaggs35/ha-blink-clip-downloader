"""BCD-132: facenet-pytorch's legacy weight files load on torch 2.16, and nothing else does."""

from __future__ import annotations

import hashlib
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from blink_downloader.vision import face_weights
from blink_downloader.vision.faces import FaceEmbedder


@pytest.fixture
def weight_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A file whose hash is registered as one of facenet's weight files."""
    path = tmp_path / "pnet.pt"
    path.write_bytes(b"legacy weights")
    digest = hashlib.sha256(b"legacy weights").hexdigest()
    monkeypatch.setitem(face_weights.FACENET_WEIGHT_SHA256, digest, "pnet.pt")
    return path


@pytest.fixture
def fake_torch(monkeypatch: pytest.MonkeyPatch) -> types.SimpleNamespace:
    """A torch whose load() records how it was asked to read a file."""
    calls: list[tuple[Any, dict[str, Any]]] = []

    def load(f: Any, *args: Any, **kwargs: Any) -> str:
        calls.append((f, kwargs))
        return "loaded"

    module = types.SimpleNamespace(load=load, calls=calls)
    monkeypatch.setitem(sys.modules, "torch", module)
    return module


def test_the_shipped_hashes_are_four_distinct_sha256_digests() -> None:
    hashes = list(face_weights.FACENET_WEIGHT_SHA256)
    assert len(set(hashes)) == 4
    assert all(len(h) == 64 and int(h, 16) >= 0 for h in hashes)


def test_a_registered_file_is_recognised(weight_file: Path) -> None:
    assert face_weights.is_known_facenet_weight(str(weight_file))
    assert face_weights.is_known_facenet_weight(weight_file)


def test_anything_else_is_not_recognised(tmp_path: Path, weight_file: Path) -> None:
    other = tmp_path / "other.pt"
    other.write_bytes(b"something else")
    assert not face_weights.is_known_facenet_weight(other)
    assert not face_weights.is_known_facenet_weight(tmp_path / "missing.pt")
    assert not face_weights.is_known_facenet_weight(tmp_path)  # a directory
    assert not face_weights.is_known_facenet_weight("bad\x00path")
    assert not face_weights.is_known_facenet_weight(b"raw bytes")
    assert not face_weights.is_known_facenet_weight(None)


def test_a_file_that_cannot_be_read_is_not_trusted(
    weight_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(path: Path) -> str:
        raise PermissionError(path)

    monkeypatch.setattr(face_weights, "_sha256", unreadable)
    assert not face_weights.is_known_facenet_weight(weight_file)


def test_a_known_file_is_read_with_weights_only_off(
    weight_file: Path, fake_torch: types.SimpleNamespace
) -> None:
    with face_weights.trusted_facenet_weights():
        assert fake_torch.load(str(weight_file)) == "loaded"
    assert fake_torch.calls == [(str(weight_file), {"weights_only": False})]


def test_an_unknown_file_keeps_torchs_safe_default(
    tmp_path: Path, weight_file: Path, fake_torch: types.SimpleNamespace
) -> None:
    other = tmp_path / "other.pt"
    other.write_bytes(b"something else")
    with face_weights.trusted_facenet_weights():
        fake_torch.load(str(other))
    assert fake_torch.calls == [(str(other), {})]


def test_a_file_changed_upstream_is_not_trusted(
    weight_file: Path, fake_torch: types.SimpleNamespace
) -> None:
    weight_file.write_bytes(b"replaced by somebody")
    with face_weights.trusted_facenet_weights():
        fake_torch.load(str(weight_file))
    assert fake_torch.calls == [(str(weight_file), {})]


def test_an_explicit_weights_only_is_never_overridden(
    weight_file: Path, fake_torch: types.SimpleNamespace
) -> None:
    with face_weights.trusted_facenet_weights():
        fake_torch.load(str(weight_file), weights_only=True)
    assert fake_torch.calls == [(str(weight_file), {"weights_only": True})]


def test_other_arguments_pass_through(
    weight_file: Path, fake_torch: types.SimpleNamespace
) -> None:
    with face_weights.trusted_facenet_weights():
        fake_torch.load(str(weight_file), "cpu")
    assert fake_torch.calls == [(str(weight_file), {"weights_only": False})]


def test_torch_load_is_put_back_even_when_loading_fails(
    fake_torch: types.SimpleNamespace,
) -> None:
    original = fake_torch.load
    seen_inside: list[bool] = []

    def load_models() -> None:
        with face_weights.trusted_facenet_weights():
            seen_inside.append(fake_torch.load is not original)
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        load_models()
    assert seen_inside == [True]
    assert fake_torch.load is original


def test_without_torch_the_context_does_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "torch", None)  # import raises ImportError
    with face_weights.trusted_facenet_weights():
        pass


def test_the_embedder_builds_both_models_inside_the_context(
    weight_file: Path,
    fake_torch: types.SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MTCNN and InceptionResnetV1 call torch.load themselves; both must see the allowance."""
    from blink_downloader.vision import runtime

    monkeypatch.setattr(runtime, "torch_cpu_compatible", lambda: True)

    class Model:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            fake_torch.load(str(weight_file))

        def eval(self) -> Model:
            return self

    facenet = types.SimpleNamespace(MTCNN=Model, InceptionResnetV1=Model)
    monkeypatch.setitem(sys.modules, "facenet_pytorch", facenet)
    original = fake_torch.load

    FaceEmbedder()._load_sync()

    assert fake_torch.calls == [(str(weight_file), {"weights_only": False})] * 2
    assert fake_torch.load is original
