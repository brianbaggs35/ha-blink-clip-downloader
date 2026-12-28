"""Which checkpoint the object-detection and pose stages actually load.

A deprecated choice is replaced where the model is loaded, and an install
that worked before the replacement must keep working when the new file cannot
be downloaded.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from blink_downloader.vision import runtime
from blink_downloader.vision.detection import ObjectDetector
from blink_downloader.vision.pose import PoseEstimator
from blink_downloader.vision.yolo_weights import load_yolo

_LOGGER = logging.getLogger("blink_downloader.vision.test")


@pytest.fixture(name="cache")
def cache_fixture(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    cache = tmp_path / "yolo"
    monkeypatch.setattr(runtime, "_YOLO_MODEL_CACHE_DIR", str(cache))
    return cache


class _FakeYolo:
    """Stands in for ``ultralytics.YOLO``: fails for the file names it is told
    to, and remembers every path it was asked for."""

    def __init__(self, *failing: str) -> None:
        self._failing = failing
        self.asked: list[Path] = []

    def __call__(self, path: str) -> str:
        self.asked.append(Path(path))
        if Path(path).name in self._failing:
            raise ConnectionError(f"Download failure for {Path(path).name}")
        return Path(path).name


def _load(yolo: _FakeYolo, model: str) -> str:
    return load_yolo(yolo, model, label="object-detection", logger=_LOGGER)


@pytest.mark.parametrize(
    ("configured", "loaded"),
    [
        ("yolo11n.pt", "yolo26n.pt"),
        ("yolo11m-pose.pt", "yolo26m-pose.pt"),
        ("yolo26s.pt", "yolo26s.pt"),
        ("yolov8n.pt", "yolov8n.pt"),
    ],
)
def test_the_checkpoint_for_the_configured_name_is_loaded_from_the_cache(
    cache: Path, configured: str, loaded: str
) -> None:
    yolo = _FakeYolo()
    assert _load(yolo, configured) == loaded
    assert yolo.asked == [cache / loaded]


def test_a_path_is_loaded_exactly_as_given(cache: Path, tmp_path: Path) -> None:
    own = tmp_path / "mine" / "yolo11n.pt"
    yolo = _FakeYolo()
    _load(yolo, str(own))
    assert yolo.asked == [own]
    assert not cache.exists()


def test_the_downloaded_old_file_is_used_when_the_new_one_cannot_be_fetched(
    cache: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cache.mkdir()
    (cache / "yolo11s.pt").write_bytes(b"weights")
    yolo = _FakeYolo("yolo26s.pt")

    assert _load(yolo, "yolo11s.pt") == "yolo11s.pt"

    assert yolo.asked == [cache / "yolo26s.pt", cache / "yolo11s.pt"]
    assert "Could not load YOLO object-detection model 'yolo26s.pt'" in caplog.text
    assert "using the already downloaded 'yolo11s.pt'" in caplog.text


def test_nothing_old_on_disk_means_the_failure_is_the_new_ones(cache: Path) -> None:
    """Falling back would only start a second download of a deprecated model."""
    yolo = _FakeYolo("yolo26s.pt")
    with pytest.raises(ConnectionError, match=r"yolo26s\.pt"):
        _load(yolo, "yolo11s.pt")
    assert yolo.asked == [cache / "yolo26s.pt"]


def test_a_model_that_was_not_replaced_is_not_tried_twice(cache: Path) -> None:
    cache.mkdir()
    (cache / "yolo26s.pt").write_bytes(b"weights")
    yolo = _FakeYolo("yolo26s.pt")
    with pytest.raises(ConnectionError):
        _load(yolo, "yolo26s.pt")
    assert len(yolo.asked) == 1


@pytest.mark.parametrize(
    ("stage", "configured", "loaded"),
    [
        (ObjectDetector, "yolo11x.pt", "yolo26x.pt"),
        (PoseEstimator, "yolo11s-pose.pt", "yolo26s-pose.pt"),
    ],
)
async def test_both_stages_load_the_replacement(
    monkeypatch: pytest.MonkeyPatch,
    cache: Path,
    stage: type[ObjectDetector | PoseEstimator],
    configured: str,
    loaded: str,
) -> None:
    ultralytics = MagicMock()
    monkeypatch.setitem(sys.modules, "ultralytics", ultralytics)

    assert await stage(configured).ensure_ready() is True

    ultralytics.YOLO.assert_called_once_with(str(cache / loaded))
