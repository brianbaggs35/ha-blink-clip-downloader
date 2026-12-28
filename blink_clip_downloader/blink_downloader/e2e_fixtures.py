"""Deterministic external-service fixtures for browser E2E runs."""

from __future__ import annotations

import asyncio
import json
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

from .camera_health import CAMERA, SYNC_MODULE, DeviceReading
from .live_view import LiveViewManager
from .vision import DetectedFace, FaceEmbedder

if TYPE_CHECKING:
    from .analyzer import BaseAnalyzer
    from .media_server import MediaServer

CAMERAS = ("Front Door", "Backyard", "Garage")
SCRATCH_CAMERA = "Test Scratch"
SECURITY_FEED_NO_SNAPSHOT_CAMERA = "Garage"
#: What each fake camera's temperature sensor reports, in °F. Garage has none,
#: which is what a camera without the sensor looks like on the Status tab.
E2E_TEMPERATURES_F: dict[str, float | None] = {
    "Front Door": 70.7,
    "Backyard": 41.0,
    "Garage": None,
}
E2E_FACES = (
    ([0.5, 0.5, 0.5, 0.5], 0.9, (214, 120, 90)),
    ([0.5, -0.5, 0.5, -0.5], 0.5, (90, 150, 214)),
    ([-0.5, 0.5, -0.5, 0.5], 0.1, (130, 130, 130)),
)


#: Seeded clips the specs analyze by hand. None of them has a video on disk, so
#: :func:`stand_in_analysis` answers for them.
ANALYZABLE_CLIPS = frozenset(f"e2e-clip-{i:03d}" for i in (0, 1, 8, 9, 10, 11))
STAND_IN_SUMMARY = "E2E stand-in analysis: nothing suspicious."


def stand_in_analysis(analyzer: BaseAnalyzer) -> None:
    """Stand in for ffmpeg and the provider on the seeded clips that have no
    video: one solid frame and a fixed reply, with the rest of the analysis
    real. Every other clip is analyzed, and can fail, as it would anyway.
    """
    frame = _solid_jpeg((40, 60, 80), size=(64, 36))
    reply = json.dumps(
        {"suspicious": False, "confidence": 0.2, "description": STAND_IN_SUMMARY}
    )
    real_extract = analyzer.extract_frames
    real_call = analyzer._call_model

    async def extract_frames(clip_path: str, clip_duration: float = 0.0) -> list[bytes]:
        if Path(clip_path).stem in ANALYZABLE_CLIPS:
            return [frame]
        return await real_extract(clip_path, clip_duration)

    async def call_model(frames: list[bytes], prompt: str) -> str:
        if frames == [frame]:
            return reply
        return await real_call(frames, prompt)

    analyzer.extract_frames = extract_frames  # type: ignore[method-assign]
    analyzer._call_model = call_model  # type: ignore[method-assign]


def _solid_jpeg(
    colour: tuple[int, int, int], size: tuple[int, int] = (112, 112)
) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="JPEG")
    return buffer.getvalue()


class E2EFaceEmbedder(FaceEmbedder):
    """Provide stable candidates while retaining the real server enrollment flow."""

    async def ensure_ready(self, *, retry_now: bool = False) -> bool:
        return True

    async def detect(
        self, frame: bytes, *, thumbnails: bool = False
    ) -> list[DetectedFace] | None:
        try:
            Image.open(BytesIO(frame)).verify()
        except Exception:  # noqa: BLE001
            return None
        return [
            DetectedFace(
                embedding=list(embedding),
                probability=0.99,
                width=80,
                quality=quality,
                thumbnail=_solid_jpeg(colour) if thumbnails else b"",
            )
            for embedding, quality, colour in E2E_FACES
        ]


class _FakeBlinkAuth:
    _VALID_CODE = "123456"
    _ERROR_CODE = "999999"

    def __init__(self) -> None:
        self.state = "connected"
        self.message = ""
        self._result_seq = 0
        self._result_ok: bool | None = None
        self._prompt = 0

    def status(self) -> dict[str, object]:
        return {
            "state": self.state,
            "message": self.message,
            "two_fa_result_seq": self._result_seq,
            "two_fa_result_ok": self._result_ok,
            "two_fa_prompt": self._prompt,
        }

    def request_new_code(self) -> bool:
        if self.state != "needs_2fa":
            return False
        self._prompt += 1
        return True

    def submit_two_fa(self, code: str) -> int:
        self._result_seq += 1
        if code == self._VALID_CODE:
            self.state = "connected"
            self.message = ""
            self._result_ok = True
        elif code == self._ERROR_CODE:
            self.state = "error"
            self.message = "Blink authentication failed (simulated E2E error)."
            self._result_ok = False
        else:
            self.state = "needs_2fa"
            self.message = "Incorrect verification code. Please try again."
            self._result_ok = False
        return self._result_seq


def _camera_id(camera: str) -> str:
    """A stable id for a fixture camera, as Blink would give one."""
    return f"e2e-{camera.lower().replace(' ', '-')}"


class _FakeSyncModule:
    NETWORK_ID = 10

    def __init__(self) -> None:
        self.armed = True
        self.camera_armed: dict[str, bool] = dict.fromkeys(CAMERAS, True)

    def snapshot(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "Home",
                "network_id": self.NETWORK_ID,
                "serial": "E2E-SYNC-0001",
                "version": "2.13.30",
                "status": "online",
                "online": True,
                "armed": self.armed,
                "region_id": "e2e",
                "local_storage": False,
                "cameras": [
                    {
                        "name": camera,
                        "id": _camera_id(camera),
                        "armed": self.camera_armed[camera],
                        "online": camera != SECURITY_FEED_NO_SNAPSHOT_CAMERA,
                        "battery_state": "low" if camera == "Backyard" else "ok",
                        "battery_level": 1 if camera == "Backyard" else 3,
                        "wifi_strength": -60,
                        "type": "catalina",
                    }
                    for camera in CAMERAS
                ],
            }
        ]

    def _is_this_module(self, name: str, network_id: str | None) -> bool:
        if network_id is not None:
            return network_id == str(self.NETWORK_ID)
        return name == "Home"

    async def arm_module(  # NOSONAR
        self, name: str, armed: bool, network_id: str | None = None
    ) -> bool | None:
        if not self._is_this_module(name, network_id):
            return None
        self.armed = armed
        return True

    async def arm_camera(  # NOSONAR
        self,
        name: str,
        armed: bool,
        camera_id: str | None = None,
        network_id: str | None = None,
    ) -> bool | None:
        if network_id is not None and network_id != str(self.NETWORK_ID):
            return None
        if camera_id is not None:
            name = next(
                (c for c in self.camera_armed if _camera_id(c) == camera_id), ""
            )
        if name not in self.camera_armed:
            return None
        self.camera_armed[name] = armed
        return True


class _FakeLiveViewCamera:
    async def init_livestream(self) -> None:
        await asyncio.sleep(0.3)
        raise NotImplementedError("e2e fake camera has no live view support")


class E2EFixtures:
    """External-service substitutes used only by CI's HA browser run."""

    def __init__(self) -> None:
        self.auth = _FakeBlinkAuth()
        self.sync_module = _FakeSyncModule()
        self._live_view_cameras = {name: _FakeLiveViewCamera() for name in CAMERAS}
        self.live_view = LiveViewManager(
            get_camera=self._get_live_view_camera,
            list_camera_names=lambda: list(CAMERAS),
        )
        self.face_embedder = E2EFaceEmbedder()

    @staticmethod
    def list_camera_names() -> list[str]:
        return [*CAMERAS, SCRATCH_CAMERA]

    @staticmethod
    async def get_camera_snapshot(camera: str) -> bytes | None:
        if camera == SECURITY_FEED_NO_SNAPSHOT_CAMERA:
            return None
        return _solid_jpeg((80, 120, 160), size=(4, 3))

    @staticmethod
    def get_battery_snapshot() -> list[dict[str, Any]]:
        """Each fake camera's temperature, as the downloader's snapshot has it."""
        return [
            {
                "camera": camera,
                "temperature_f": temperature_f,
                "temperature_c": (
                    None
                    if temperature_f is None
                    else round((temperature_f - 32) / 9.0 * 5.0, 1)
                ),
            }
            for camera, temperature_f in E2E_TEMPERATURES_F.items()
        ]

    @staticmethod
    def health_snapshot() -> list[DeviceReading]:
        """One healthy, one weak and one offline camera under one module."""
        network = str(_FakeSyncModule.NETWORK_ID)
        return [
            DeviceReading(SYNC_MODULE, network, "Home", network, True),
            *(
                DeviceReading(
                    CAMERA,
                    _camera_id(camera),
                    camera,
                    network,
                    camera != SECURITY_FEED_NO_SNAPSHOT_CAMERA,
                    -80.0 if camera == "Backyard" else -60.0,
                    via_module=True,
                )
                for camera in CAMERAS
            ),
        ]

    def _get_live_view_camera(self, name: str) -> Any:
        return self._live_view_cameras.get(name)

    def enable_face_recognition(self, server: MediaServer) -> None:
        from .media_server import faces as faces_routes

        faces_routes.is_face_recognition_available = lambda _backend="facenet": True
        server._face_embedder = self.face_embedder


__all__ = [
    "CAMERAS",
    "E2E_TEMPERATURES_F",
    "SCRATCH_CAMERA",
    "SECURITY_FEED_NO_SNAPSHOT_CAMERA",
    "E2EFaceEmbedder",
    "E2EFixtures",
]
