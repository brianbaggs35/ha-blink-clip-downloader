#!/usr/bin/env python3
"""Boots a standalone MediaServer, seeded with a handful of fake clips,
against a real Postgres database — for Playwright's interaction tests
(frontend/e2e/) to exercise real frontend+backend+DB behavior without
Home Assistant, blinkpy, or a full Docker image build involved.

This mirrors how the add-on can genuinely run standalone in production
(the `enable_media_server` option — see DOCS.md), just pointed at a
throwaway database instead of the bundled one. Not used by the root
`e2e/` smoke tests, which boot the real container instead — this script
is for the frontend/e2e/ interaction-test suite only.

Usage:
    BLINK_DB_DSN=postgresql://postgres:postgres@localhost:5432/blink_clips_e2e \
        python3 scripts/standalone_server.py [port]

A second server on port + 1 has Direct Access Sign-In on, for
frontend/e2e/direct-access-signin.spec.ts: same database, sign-in checked by
_e2e_verify_credentials (``e2e-user`` / ``e2e-password``) instead of
Supervisor, which does not exist here.

With BLINK_E2E_SIGNIN=1 the main server asks for a sign-in as well, so the
whole suite can run the way a browser on the direct port would meet it, with
frontend/e2e/global-signin.ts signing in once up front. Off by default: the
suite proves the UI, and the sign-in has its own specs.

Requires `npm run build` (from frontend/) to have already produced
blink_downloader/static/, and a reachable, already-created Postgres
database at BLINK_DB_DSN (ClipDatabase.init() creates the schema, but not
the database itself).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import os
import pkgutil
import re
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path, PurePath, PurePosixPath
from typing import Any

from PIL import Image

import blink_downloader
from blink_downloader.ai_budget import AIBudget
from blink_downloader.alert_rules import AlertRules, Person
from blink_downloader.analyzer import ClipAnalyzer
from blink_downloader.analyzer.chat import ChatReply
from blink_downloader.archiver import ClipArchiver
from blink_downloader.arming_schedule import ArmingScheduler
from blink_downloader.camera_health import CameraHealthMonitor
from blink_downloader.clip_protection import ClipProtection
from blink_downloader.database import ClipDatabase
from blink_downloader.e2e_fixtures import E2EFixtures, stand_in_analysis
from blink_downloader.gdrive_client import GDriveClient
from blink_downloader.live_view import LiveViewManager
from blink_downloader.media_server import MediaServer
from blink_downloader.media_server import faces as media_server_faces
from blink_downloader.protected_assets import read_assets
from blink_downloader.security import SecurityEvent, SecurityEventType, Severity
from blink_downloader.security.vehicles import VehicleSignature
from blink_downloader.storage import StorageManager
from blink_downloader.tracker import ClipTracker
from blink_downloader.vision import DetectedFace, DetectedObject, FaceEmbedder


class _ExpectedE2ENoiseFilter(logging.Filter):
    """Hide expected optional-fixture warnings from Playwright's live output."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if record.name.startswith(
            ("blink_downloader.analyzer", "blink_downloader.ffmpeg_output")
        ):
            return not (
                message.startswith("ffmpeg exited ")
                and " for /share/blink-clips/" in message
            )
        if record.name.startswith("blink_downloader.vision"):
            return not message.startswith(
                "facenet_pytorch package is not installed, face recognition unavailable:"
            )
        return True


def _configure_e2e_logging() -> None:
    """Keep expected standalone-fixture noise out of CI without hiding errors."""
    if os.environ.get("BLINK_E2E") != "1":
        return
    noise_filter = _ExpectedE2ENoiseFilter()
    # A logging.Filter on a logger only sees records logged *through that
    # logger* — it is not consulted for a child logger's records on their way
    # up to the root handler. Each of these three areas is a package now, so
    # the submodule that actually emits the filtered message has to be named
    # here rather than just its parent package.
    for logger_name in (
        "blink_downloader.analyzer.base",
        "blink_downloader.ffmpeg_output",
        "blink_downloader.vision.faces",
    ):
        logging.getLogger(logger_name).addFilter(noise_filter)


# The package keeps its state (camera_configs.json, vehicle_settings.json,
# the Download Now trigger file, etc.) at fixed paths under /data, the HA
# Supervisor's persistent-storage mount, always present and writable in the
# real add-on container. This script runs directly on the host, where /data
# either doesn't exist (creating it needs root) or, worse, does: as root or
# in an HA devcontainer, a file written there leaks into anything else
# reading it, including a pytest run alongside this server. So every such
# path is redirected to a throwaway temp dir before anything is constructed,
# same idea as pointing BLINK_DB_DSN at a throwaway database instead of the
# bundled one. Genuinely required for any standalone (no Supervisor)
# deployment, not just for tests.
#
# Found by walking the package rather than listed, the same way
# tests/conftest.py's data_dir fixture does it: a list here once missed
# media_server/library.py's trigger file, which pytest's app tests then saw
# as a manual Download Now. Each constant is rebound where code looks it
# up: in every module's own globals (a route module resolves names in its
# own namespace, not the package facade's), and on the class that declares
# it (MediaServer inherits its settings-file attributes from its mixins).
# Every path keeps its place relative to /data, so two constants naming the
# same file still agree. Must run before GDriveClient() is constructed in
# _main(): its __init__ reads both of its files immediately.
def _redirect_owner_data_paths(owner: object, data_dir: Path) -> None:
    data_root = PurePosixPath("/data")
    for name, value in vars(owner).items():
        if not isinstance(value, str | PurePath):
            continue
        path = PurePosixPath(value)
        if not path.is_relative_to(data_root):
            continue
        redirected = data_dir / path.relative_to(data_root)
        setattr(
            owner, name, redirected if isinstance(value, PurePath) else str(redirected)
        )


def _redirect_data_files(data_dir: Path) -> None:
    modules = [blink_downloader] + [
        importlib.import_module(info.name)
        for info in pkgutil.walk_packages(
            blink_downloader.__path__, f"{blink_downloader.__name__}."
        )
    ]
    for module in modules:
        owners = [module] + [
            value
            for value in vars(module).values()
            if isinstance(value, type) and value.__module__ == module.__name__
        ]
        for owner in owners:
            _redirect_owner_data_paths(owner, data_dir)


def _force_face_recognition_available() -> None:
    """Biometrics' nav tab — and BiometricsPage.vue's whole enroll flow — are
    hidden/disabled whenever GET /api/ai/faces reports available=false,
    which vision.is_face_recognition_available() genuinely does here:
    facenet_pytorch is part of the optional CV-pipeline extra (see
    pyproject.toml), not this lightweight test environment. Patched to
    always return True (media_server/faces.py imported the name directly,
    via `from ..vision import is_face_recognition_available`, so it must be
    patched on that *route module* — not on vision, and not on the
    media_server package facade, since rebinding a name there does not
    change what an already-imported route module looks up — same reasoning
    as _redirect_data_files rebinding each constant where it is defined
    above). The model itself is replaced separately, by _E2EFaceEmbedder.
    """
    media_server_faces.is_face_recognition_available = lambda _backend="facenet": True


# The three "faces" _E2EFaceEmbedder finds in every image: two people and a
# face too blurred to offer by default. 4-d rather than 512-d, like the seeded
# enrollments in _seed(), and chosen so none of them matches any seeded
# person (every cosine below 0.75) or either other face (cosine 0 or -1) —
# so a scan offers three separate groups, and nothing is "already
# recognized" until a test enrolls one of them itself.
_E2E_FACES = (
    ([0.5, 0.5, 0.5, 0.5], 0.9, (214, 120, 90)),
    ([0.5, -0.5, 0.5, -0.5], 0.5, (90, 150, 214)),
    ([-0.5, 0.5, -0.5, 0.5], 0.1, (130, 130, 130)),
)


def _solid_jpeg(colour: tuple[int, int, int]) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (112, 112), colour).save(buf, format="JPEG")
    return buf.getvalue()


class _E2EFaceEmbedder(FaceEmbedder):
    """Stands in for facenet-pytorch's models: every readable image holds the
    same three faces (_E2E_FACES).

    Only the model is fake, the way Security Feed's snapshots are Pillow-
    generated rather than from a camera. Scanning a real ffmpeg-extracted
    clip, collapsing the six identical shots of each face it yields,
    grouping, enrolling from the held candidates and serving the stored
    thumbnails are all the real server code, which is what lets
    biometrics.spec.ts drive the whole enroll flow end to end. An
    unreadable image still returns None, exactly like the real embedder.
    """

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
            for embedding, quality, colour in _E2E_FACES
        ]


# Port 1 is a reserved/privileged port nothing ever listens on, so
# health_check() fails fast (connection refused) rather than hanging on
# a real timeout — this is a real ClipAnalyzer, not a mock, just pointed
# at a guaranteed-closed port. Unlocks the AI and AI Usage tabs (both
# gated on `analyzer is not None` server-side) for e2e testing without
# needing a real Ollama/cloud provider.
_UNREACHABLE_OLLAMA_URL = "http://127.0.0.1:1"


# Every name face enrollment seeds, so the Security Assistant's stand-in can
# say whether any of them reached the "provider" (see _e2e_chat).
_E2E_ENROLLED_NAMES = ("Alex E2E", "Jordan E2E", "Casey E2E", "Riley E2E")
_E2E_CHAT_MODELS = ("e2e-small", "e2e-large")


async def _e2e_chat(
    system: str,
    messages: list[dict[str, str]],
    max_tokens: int = 0,
    model: str | None = None,
) -> ChatReply:
    """Stands in for the provider's answer to a Security Assistant question.

    Everything *before* it is real: the report is built from the seeded
    database and the question and history are redacted by the real code. This
    only replaces the paid call, and reports back what it was sent so a spec
    can see the guardrail hold: the question as received (names already
    redacted), the model asked, whether the report has a clip to cite, and
    whether any enrolled name got through.
    """
    sent = system + "\n" + "\n".join(m["content"] for m in messages)
    leaked = any(name.lower() in sent.lower() for name in _E2E_ENROLLED_NAMES)
    cites = "\nC1 |" in system
    # What the report says the question was searched for, if it was.
    searched = re.search(
        r"Searched the stored AI descriptions of analyzed clips for: (.*)\.\n", system
    )
    return ChatReply(
        f"E2E answer to: {messages[-1]['content']} "
        f"[model: {model or 'default'}] "
        f"[enrolled names sent: {'yes' if leaked else 'no'}] "
        f"[search: {searched.group(1) if searched else 'none'}]"
        + (" See C1." if cites else ""),
        prompt_tokens=1200,
        completion_tokens=80,
    )


async def _e2e_chat_models() -> list[dict[str, Any]]:
    return [{"name": name} for name in _E2E_CHAT_MODELS]


class _FakeBlinkAuth:
    """Deterministic Blink auth/2FA state machine for browser E2E tests."""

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


_CAMERA_FRONT_DOOR = "Front Door"
_CAMERAS = (_CAMERA_FRONT_DOOR, "Backyard", "Garage")
# Real values the Library tab's source filter actually recognizes (see
# LibraryPage.vue's SOURCE_OPTIONS) — not arbitrary strings, so the
# source-filter e2e test asserts against real, meaningful filtering.
_SOURCES = ("pir", "liveview", "snapshot")
_CLIP_COUNT = 12

# Mirrors tests/conftest.py's `db` fixture: truncated before seeding so
# every run starts from the same deterministic state regardless of what a
# previous local run left behind — CI's Postgres service is ephemeral
# anyway, but a developer re-running this against a persistent local
# Postgres needs the same guarantee.
_ALL_TABLES = (
    "clips, analysis_results, ai_usage_reset, analysis_queue, "
    "gdrive_upload_queue, "
    "camera_baselines, camera_duration_stats, camera_scene_baselines, "
    "analysis_feedback, face_enrollments, battery_history, "
    "security_events, detected_objects, camera_vehicle_signatures, assistant_chats, assistant_usage, ai_spend, failed_analysis_usage, removed_analysis_usage, "
    "alert_deliveries"
)


def _clip(
    clip_id: str, camera: str, source: str, hours_ago: int, now: datetime
) -> dict:
    return {
        "id": clip_id,
        "camera": camera,
        "path": f"/share/blink-clips/{camera}/{clip_id}.mp4",
        "timestamp": (now - timedelta(hours=hours_ago)).isoformat(),
        "size_bytes": 2_000_000 + hours_ago * 10_000,
        "duration": 8,
        "source": source,
        "network_id": 10,
    }


def _distribution_clips(now: datetime) -> list[dict]:
    # 12 clips: an even 4-per-camera and 4-per-source split, so filtering
    # by either has a known, deterministic expected count to assert
    # against rather than just "some non-empty subset". Read-only as far
    # as the e2e specs are concerned — nothing should star/tag/delete
    # these, or every count-based assertion (e.g. "exactly 3 starred")
    # becomes dependent on test execution order.
    return [
        _clip(
            f"e2e-clip-{i:03d}",
            _CAMERAS[i % len(_CAMERAS)],
            _SOURCES[i % len(_SOURCES)],
            i,
            now,
        )
        for i in range(_CLIP_COUNT)
    ]


# A dedicated camera/id namespace for tests that star/tag/edit a clip —
# kept separate from the distribution clips above (and from each other)
# so a mutating test can never change what a filter-count assertion sees,
# regardless of what order the e2e spec files happen to run in.
_SCRATCH_CAMERA = "Test Scratch"
_SCRATCH_CLIP_IDS = ("e2e-scratch-star", "e2e-scratch-tag")

# Archived clips for the Storage tab. Reusing real distribution cameras
# (rather than a new camera name) is deliberate: get_camera_stats() and
# get_stats()'s total_count both filter WHERE archived=FALSE, so these
# are invisible to every existing Library/Vehicles/Status per-camera or
# total-clips assertion regardless of which camera they're on — but
# reusing real cameras (that also have non-archived clips) means they
# still show up as options in the Archived Clips camera filter dropdown,
# which only lists cameras from that same archived=FALSE-filtered query.
# Two clips share one archive_path (exercises the per-camera-subheader
# grouping within one expanded archive, and camera-filtering an archive
# group down to a subset of its clips); a third has its own archive_path
# with a single clip (its own archive group, dedicated to the delete
# test so removing it doesn't shrink the count the other assertions
# depend on — same isolation principle as _SCRATCH_CLIP_IDS above). A
# fourth, also two clips sharing one archive_path, is dedicated to the
# "delete entire archive" test (as opposed to deleting one clip within
# an archive) — deliberately neither clip is on Front Door, since the
# camera-filter test asserts an exact single-panel/single-clip result
# when filtered to that camera. storage.spec.ts's test ordering relies
# on this archive being deleted before the solo-archive delete test
# runs, so that test's own "back down to 1 panel" assertion doesn't
# need to change to account for this one.
_ARCHIVE_PATH_MULTI = "/archives/2024-01-e2e.zip"
_ARCHIVE_PATH_SOLO = "/archives/2024-02-e2e.zip"
_ARCHIVE_PATH_BULK_DELETE = "/archives/2024-03-e2e.zip"
_ARCHIVE_CLIPS = (
    ("e2e-archive-front", _CAMERA_FRONT_DOOR, _ARCHIVE_PATH_MULTI, 200),
    ("e2e-archive-back", "Backyard", _ARCHIVE_PATH_MULTI, 202),
    ("e2e-archive-solo", "Garage", _ARCHIVE_PATH_SOLO, 204),
    ("e2e-archive-bulk-1", "Backyard", _ARCHIVE_PATH_BULK_DELETE, 206),
    ("e2e-archive-bulk-2", "Garage", _ARCHIVE_PATH_BULK_DELETE, 208),
)

# A clip old enough to be eligible once the e2e ClipArchiver's
# archive_after_days=5 (see _main) is applied, for the "Run Archiving Now"
# test. Two independent constraints pin this to a narrow window: it must be
# older than 120 hours (archive_after_days=5) while every *other* fixture
# (distribution clips 0-11 hours, scratch clips ~100-101 hours, _ARCHIVE_CLIPS
# already archived=True regardless of age) stays under that so only this one
# clip is swept in — but it must also stay under 168 hours, or the Library
# tab's own default date filter (dateRange='week', LibraryPage.vue) would
# hide it from the Library grid entirely, which would silently break
# library-filters.spec.ts's TOTAL_CLIPS count (that filter isn't applied by
# /api/cameras or /api/stats, only by the Library tab's own clip list, which
# is what made this so non-obvious — confirmed by direct API queries before
# landing on 140h here). 140 clears both with a comfortable margin either way.
_PENDING_ARCHIVE_CLIP_ID = "e2e-pending-archive"
_PENDING_ARCHIVE_HOURS_AGO = 140  # ~5.8 days

# A clip with a simulated failed Google Drive upload, for the Storage tab's
# Failed Uploads / retry test. Deliberately its own clip rather than reusing
# one of _ARCHIVE_CLIPS above — "e2e-archive-solo" is already earmarked for
# the archive-delete test, and this needs to stay untouched by that.
#
# Also doubles as the AI tab's failed-analysis fixture (see _seed() below) —
# a second, independent queue-table row (analysis_queue, distinct from
# gdrive_upload_queue) on this same clip_id, rather than a whole new clip.
# Deliberate: every clip added here also has to be priced into
# library-filters.spec.ts's TOTAL_CLIPS and status.spec.ts's per-camera/
# total counts, which a same-clip second queue-row doesn't touch at all.
_FAILED_UPLOAD_CLIP_ID = "e2e-failed-upload"
# The failed analysis's stored error: the AI tab's Failed Analyses list shows
# the first line, the details dialog (and its Copy button) the whole of it.
_FAILED_ANALYSIS_ERROR = (
    "Simulated failure for e2e testing\n"
    "Provider reported: model 'e2e-model' not found (HTTP 404)"
)

# A second failed analysis, on the clip whose video really exists: the one the
# AI tab's retry test can requeue (the first one's file is not on disk, so it
# shows what retrying a clip with no video says).
_RETRYABLE_ANALYSIS_ERROR = "Provider was offline for the retry e2e test"

# A real, valid (not just placeholder bytes) short video, on _SCRATCH_CAMERA
# so it doesn't inflate any real camera's count. Unlocks two things that
# otherwise fail/404 in this environment: Biometrics' clip scan (the scan
# endpoint genuinely shells out to ffmpeg against the clip's file_path —
# placeholder bytes just fail extraction instead of exercising the real
# success path) and VehicleZonePicker's background
# image (its drawing surface only initializes once a real <img> load event
# fires on a clip thumbnail — reuses the exact camera the existing "car
# camera" e2e test already marks, Test Scratch, so no new test dependency).
_BIOMETRICS_CLIP_ID = "e2e-biometrics-source"
_BIOMETRICS_CLIP_DURATION = 3  # seconds — kept in sync with the generated video

# Its own dedicated clip for the bulk-delete test — bulkDelete() is
# destructive, so this can't reuse _SCRATCH_CLIP_IDS (star/tag tests need
# those to keep existing) or a "distribution" clip (whose camera/source/
# starred/tagged counts other tests assert as exact numbers). Only one
# clip: exercising bulkDelete's Promise.all over a single id already
# covers the same code path a multi-id selection would.
_DELETE_TEST_CLIP_ID = "e2e-scratch-delete"


async def _generate_test_video(path: Path, duration: int) -> None:
    # 16:9, matching the 640x360 frame the seeded detected_objects rows
    # declare (see _seed_detected_objects) rather than contradicting it.
    # The size itself is load-bearing: a square fixture made the clip
    # modal's player square too, which is exactly the shape that hid a
    # detection-overlay bug where the <svg> resolved to its viewBox's 1:1
    # ratio instead of the player's — invisible when those happen to
    # agree. Still tiny; only the aspect ratio matters here.
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duration}:size=320x180:rate=5",
        "-pix_fmt",
        "yuv420p",
        str(path),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await proc.wait()


# Security Feed unlock: MediaServer's list_camera_names/get_camera_snapshot
# are narrow callables (see media_server/'s __init__), deliberately not
# routed through blinkpy/LiveViewManager — a fake camera list plus a real
# (tiny, Pillow-generated) JPEG per camera unlocks Security Feed for e2e
# testing the same cheap way the AI tab is unlocked by a real ClipAnalyzer
# pointed at an unreachable port, no actual camera hardware needed. Garage
# deliberately returns no snapshot (None) so its tile exercises the "No
# snapshot available yet" placeholder path instead of every camera taking
# the same happy path.
_SECURITY_FEED_NO_SNAPSHOT_CAMERA = "Garage"


def _list_camera_names() -> list[str]:
    # _CAMERAS alone (the 3 "distribution" cameras) would leave out
    # _SCRATCH_CAMERA ("Test Scratch") -- since media_server/'s
    # /api/ai/camera-configs now cross-checks *every* clip-history camera
    # against this live list (not just configured-but-unclipped ones; see
    # its own docstring), a fake list scoped only to Security Feed's
    # original 3 cameras would make Test Scratch -- which has real seeded
    # clips, used by several scratch/mutation tests including the Vehicles
    # tab's -- vanish from the AI/Vehicles camera list entirely. Deliberately
    # not added to _CAMERAS itself, which also drives the 12 distribution
    # clips' per-camera split (see its own definition) and the Live View
    # fake camera picker -- neither needs Test Scratch.
    return [*_CAMERAS, _SCRATCH_CAMERA]


# Status tab unlock for camera temperatures: MediaServer's get_battery_snapshot
# is the same kind of narrow callable. Front Door and Backyard report a
# temperature, Garage (which has no battery history either) reports none --
# in Fahrenheit, as blinkpy does, with the Celsius figure the downloader adds.
_TEMPERATURES_F: dict[str, float | None] = {
    _CAMERA_FRONT_DOOR: 70.7,
    "Backyard": 41.0,
    "Garage": None,
}


def _battery_snapshot() -> list[dict[str, Any]]:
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
        for camera, temperature_f in _TEMPERATURES_F.items()
    ]


# Status tab camera health card: the real watcher over fixed readings (the ones
# CI's HA run uses), checked twice with a clock set back so each problem has
# lasted long enough to be confirmed. Alerts are off, as they are by default.
async def _camera_health() -> CameraHealthMonitor:
    async def accept(*_args: str) -> bool:  # NOSONAR
        return True

    async def nothing(*_args: str) -> None:  # NOSONAR
        return None

    now = datetime.now(UTC)
    times = iter((now - timedelta(hours=1), now - timedelta(minutes=30)))
    monitor = CameraHealthMonitor(
        snapshot=E2EFixtures.health_snapshot,
        announce=accept,
        dismiss=accept,
        send_to_channels=nothing,
        clock=lambda: next(times),
    )
    await monitor.check()
    await monitor.check()
    return monitor


def _fake_snapshot_jpeg() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (4, 3), color=(80, 120, 160)).save(buf, format="JPEG")
    return buf.getvalue()


async def _camera_snapshot(camera: str) -> bytes | None:
    await asyncio.sleep(0)
    if camera == _SECURITY_FEED_NO_SNAPSHOT_CAMERA:
        return None
    return _fake_snapshot_jpeg()


# Live View unlock: MediaServer's live_view is a real LiveViewManager here
# (unlike list_camera_names/get_camera_snapshot above, it isn't optional —
# every /api/liveview/* route 503s without one), given a fake get_camera
# whose init_livestream() always raises. Actually starting a session needs
# a real Blink live-stream feeding a real ffmpeg process — completely out
# of reach here — but this still exercises everything up to that point for
# real: the camera picker, selecting a camera, the "starting" state, and a
# genuine (not mocked) LiveViewError being caught and surfaced as a toast,
# through live_view.py's real _create_session code path.
# Sync Module tab: MediaServer's get_sync_module_snapshot/arm_sync_module/
# arm_camera are the same narrow-callable DI idiom as list_camera_names/
# get_camera_snapshot above. State persists on this instance (mutated by
# its own arm methods and read back by snapshot()), the same idiom
# _FakeBlinkAuth already uses in this file -- so a Playwright test's
# arm/disarm click is reflected on the very next GET /api/sync-modules,
# same as the real add-on backed by a real blinkpy sync module would.
# Reuses _CAMERAS (rather than inventing new names) so the tab's data
# reads as part of the same fake account as every other tab.
def _camera_id(camera: str) -> str:
    """A stable id for a fixture camera, as Blink would give one."""
    return f"e2e-{camera.lower().replace(' ', '-')}"


class _FakeSyncModule:
    NETWORK_ID = 10

    def __init__(self) -> None:
        self.armed = True
        self.camera_armed: dict[str, bool] = dict.fromkeys(_CAMERAS, True)

    def snapshot(self) -> list[dict]:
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
                        "online": camera != _SECURITY_FEED_NO_SNAPSHOT_CAMERA,
                        "battery_state": "low" if camera == "Backyard" else "ok",
                        "battery_level": 1 if camera == "Backyard" else 3,
                        "wifi_strength": -60,
                        "type": "catalina",
                    }
                    for camera in _CAMERAS
                ],
            }
        ]

    # The tab sends the ids it was shown along with the name (see
    # media_server/sync_module.py): they win over the name, as with the real
    # downloader, so a rename since the page loaded cannot misdirect an arm.
    async def arm_module(
        self, name: str, armed: bool, network_id: str | None = None
    ) -> bool | None:
        await asyncio.sleep(0)
        if network_id is not None:
            if network_id != str(self.NETWORK_ID):
                return None
        elif name != "Home":
            return None
        self.armed = armed
        return True

    async def arm_camera(
        self,
        name: str,
        armed: bool,
        camera_id: str | None = None,
        network_id: str | None = None,
    ) -> bool | None:
        await asyncio.sleep(0)
        if network_id is not None and network_id != str(self.NETWORK_ID):
            return None
        if camera_id is not None:
            name = next((c for c in _CAMERAS if _camera_id(c) == camera_id), "")
        if name not in self.camera_armed:
            return None
        self.camera_armed[name] = armed
        return True


class _FakeLiveViewCamera:
    async def init_livestream(self) -> None:
        # A small, deliberate delay — a real blinkpy call to Blink's cloud
        # takes a real network round trip, giving LiveViewPage.vue's
        # "starting" placeholder a real window to render before the error
        # arrives. Without this, the fake camera fails near-instantly
        # (no real I/O happening at all), racing ahead of the frontend's
        # own render cycle and making that placeholder's e2e coverage
        # flaky/unreliable to assert on.
        await asyncio.sleep(0.3)
        raise NotImplementedError("e2e fake camera has no live view support")


# dict[str, Any] (not dict[str, _FakeLiveViewCamera]), matching
# tests/test_live_view.py's own _get_camera_from fixture helper — needed so
# _live_view_get_camera's inferred return type is Any (satisfies
# LiveViewManager's real BlinkCamera | None signature) rather than pyright
# tracking the concrete fake class and rejecting the mismatch.
_LIVE_VIEW_CAMERA_REGISTRY: dict[str, Any] = {
    name: _FakeLiveViewCamera() for name in _CAMERAS
}


def _live_view_get_camera(name: str):
    return _LIVE_VIEW_CAMERA_REGISTRY.get(name)


async def _seed(db: ClipDatabase, archive_source_dir: Path) -> None:
    now = datetime.now(UTC)
    for clip in _distribution_clips(now):
        await db.add_clip(clip)
    # Starred/tagged distribution clips spread across different cameras
    # give the filter tests real, known-count subsets to assert against.
    for clip_id in ("e2e-clip-000", "e2e-clip-003", "e2e-clip-006"):
        await db.star_clip(clip_id, True)
    for clip_id in ("e2e-clip-001", "e2e-clip-004"):
        await db.set_tags(clip_id, ["delivery"])

    for i, clip_id in enumerate(_SCRATCH_CLIP_IDS):
        await db.add_clip(_clip(clip_id, _SCRATCH_CAMERA, "pir", 100 + i, now))

    for clip_id, camera, archive_path, hours_ago in _ARCHIVE_CLIPS:
        await db.add_clip(_clip(clip_id, camera, "pir", hours_ago, now))
        await db.mark_archived(clip_id, archive_path)

    # Both new clips below use _SCRATCH_CAMERA (not a real distribution
    # camera) and a non-"pir" source, deliberately — every distribution
    # camera's count, the "pir" source-filter count, and the total clip
    # count are all asserted as exact numbers elsewhere (status.spec.ts,
    # library-filters.spec.ts); landing on Test Scratch with a different
    # source only requires updating that camera's own count + the total,
    # not every one of those per-camera/per-source assertions individually.
    # A real file on disk is required for the pending-archive clip —
    # _archive_month treats a clip whose source file is missing as
    # unrecoverable and deletes its row instead of archiving it, which
    # would make this clip vanish rather than prove "Run Archiving Now"
    # actually archived something.
    archive_source_dir.mkdir(parents=True, exist_ok=True)
    pending_source = archive_source_dir / f"{_PENDING_ARCHIVE_CLIP_ID}.mp4"
    pending_source.write_bytes(b"fake video data for e2e archiving test")
    pending_clip = _clip(
        _PENDING_ARCHIVE_CLIP_ID,
        _SCRATCH_CAMERA,
        "snapshot",
        _PENDING_ARCHIVE_HOURS_AGO,
        now,
    )
    pending_clip["path"] = str(pending_source)
    await db.add_clip(pending_clip)

    # A clip with a failed Google Drive upload, for the Failed Uploads /
    # retry test — the retry endpoints only need self._db (see
    # media_server/storage.py's _handle_gdrive_queue_failed/_handle_gdrive_retry),
    # so no real GDriveClient/GDriveUploadQueue needs to be wired in here.
    await db.add_clip(
        _clip(_FAILED_UPLOAD_CLIP_ID, _SCRATCH_CAMERA, "snapshot", 50, now)
    )
    await db.enqueue_for_gdrive_upload(
        _FAILED_UPLOAD_CLIP_ID,
        _SCRATCH_CAMERA,
        f"/share/blink-clips/{_SCRATCH_CAMERA}/{_FAILED_UPLOAD_CLIP_ID}.mp4",
    )
    await db.update_gdrive_queue_status(
        _FAILED_UPLOAD_CLIP_ID, "failed", error="Simulated failure for e2e testing"
    )

    # Same clip also gets a failed AI analysis row, for the AI tab's Queue
    # Status "Failed" modal test — /api/ai/queue/failed only needs self._db
    # (see media_server/ai.py's _handle_ai_queue_failed), so no real
    # AnalysisQueue processing needs to run for this to show up. A
    # separate table (analysis_queue, not gdrive_upload_queue) keyed on
    # the same clip_id, so this doesn't add a new clip for any
    # total/per-camera count assertion to account for.
    await db.enqueue_for_analysis(
        _FAILED_UPLOAD_CLIP_ID,
        _SCRATCH_CAMERA,
        f"/share/blink-clips/{_SCRATCH_CAMERA}/{_FAILED_UPLOAD_CLIP_ID}.mp4",
    )
    # Two lines, because the failure's details (BCD-72) show the whole text
    # while the list shows only the first line.
    await db.update_queue_status(
        _FAILED_UPLOAD_CLIP_ID, "failed", error=_FAILED_ANALYSIS_ERROR
    )

    # See _BIOMETRICS_CLIP_ID's comment above for why this needs a *real*
    # video, not just a placeholder file like the archiving clip above.
    biometrics_dir = archive_source_dir.parent / "biometrics-source"
    biometrics_dir.mkdir(parents=True, exist_ok=True)
    biometrics_source = biometrics_dir / f"{_BIOMETRICS_CLIP_ID}.mp4"
    await _generate_test_video(biometrics_source, _BIOMETRICS_CLIP_DURATION)
    biometrics_source.with_suffix(".jpg").write_bytes(_fake_snapshot_jpeg())
    # source="snapshot" (not "pir"): keeps this off library-filters.spec.ts's
    # "pir" source-filter count. hours_ago=12 (not 0-11, where every
    # distribution clip already lives — see _distribution_clips): keeps it
    # from inserting into the *global* newest-first ordering those clips'
    # relative prev/next relationships depend on (library-modal.spec.ts),
    # while staying inside ClipFaceScanner's default 24h lookback, so
    # biometrics.spec.ts finds it without widening the range.
    biometrics_clip = _clip(_BIOMETRICS_CLIP_ID, _SCRATCH_CAMERA, "snapshot", 12, now)
    biometrics_clip["path"] = str(biometrics_source)
    biometrics_clip["duration"] = _BIOMETRICS_CLIP_DURATION
    await db.add_clip(biometrics_clip)
    # See _RETRYABLE_ANALYSIS_ERROR's comment above.
    await db.enqueue_for_analysis(
        _BIOMETRICS_CLIP_ID, _SCRATCH_CAMERA, str(biometrics_source)
    )
    await db.update_queue_status(
        _BIOMETRICS_CLIP_ID, "failed", error=_RETRYABLE_ANALYSIS_ERROR
    )

    # source="snapshot" (not "pir"), same reasoning as the biometrics clip
    # just above: keeps this off library-filters.spec.ts's "pir" source-
    # filter count. library-selection.spec.ts's bulk-delete test removes
    # this before status.spec.ts or storage.spec.ts run (declaration order
    # is execution order given workers: 1), so it never shows up in either
    # of their own Test-Scratch/total-clip counts. hours_ago=30, not
    # something under 24: ClipFaceScanner's default lookback window is the
    # last 24 hours, and biometrics.spec.ts (which runs first alphabetically,
    # well before this clip is deleted) asserts exactly one Test Scratch clip
    # shows up there — the biometrics-source clip itself, at hours_ago=12.
    await db.add_clip(_clip(_DELETE_TEST_CLIP_ID, _SCRATCH_CAMERA, "snapshot", 30, now))

    # Enrolled household members, seeded directly (as if by an older
    # version: no stored photo), in the same 4-d space as _E2E_FACES. The
    # values matter now that the tab reviews them: every person below is
    # unlike every other (cosine under 0.75), so nobody is flagged as "also
    # looks like" someone — except Riley's third photo, which resembles
    # none of Riley's others and exists to be flagged. "Alex E2E" has two
    # enrollments with different approved states (the mixedApproval
    # badge); "Jordan E2E" is fully approved.
    await db.add_face_enrollment("Alex E2E", [1.0, 0.0, 0.0, 0.0], approved=True)
    await db.add_face_enrollment("Alex E2E", [0.97, 0.24, 0.0, 0.0], approved=False)
    await db.add_face_enrollment("Jordan E2E", [0.0, 1.0, 0.0, 0.0], approved=True)
    # Dedicated to the rename-then-remove test — kept apart from Alex (a
    # static mixedApproval reference) and Jordan (dedicated to the
    # approve-toggle test) so those two tests' assertions never have to
    # account for this one's mutations.
    await db.add_face_enrollment("Casey E2E", [0.0, 0.0, 1.0, 0.0], approved=True)
    for embedding in (
        [0.0, 0.0, 0.0, 1.0],
        [0.0, 0.0, 0.2, 0.98],
        [-0.6, -0.8, 0.0, 0.0],
    ):
        await db.add_face_enrollment(_RILEY_E2E_NAME, embedding, approved=False)

    # Security events for the Security tab, attached to *existing*
    # distribution clips rather than new ones: security_events is its own
    # table that no other spec counts, while an extra clip would perturb the
    # exact per-camera/source/total counts library-filters.spec.ts and
    # status.spec.ts assert. Three clips across three cameras and three
    # severities give the camera filter, the severity filter and the
    # "most severe event wins" collapse something real to assert against.
    #
    # Clips 003/004/005 specifically. Re-analyzing a clip *replaces* its
    # security events (see save_security_events' own docstring), so any clip
    # another spec analyzes would have these wiped out from under it before
    # security.spec.ts runs: 000 (ai.spec.ts's Test Analysis, which always
    # takes the most recent clip), 001 (library-modal.spec.ts's Analyze Now)
    # and 008/009 (library-selection.spec.ts's bulk analyze) are all spoken
    # for. These three are not, and their cameras happen to be one of each.
    await db.save_security_events(
        "e2e-clip-003",
        _CAMERA_FRONT_DOOR,
        [
            SecurityEvent(
                event_type=SecurityEventType.SUBJECT_PRESENT,
                severity=Severity.ROUTINE,
                confidence=0.91,
                detail="A person was visible for at least 6s, moving left across the frame.",
                subject_label="person",
                track_id=1,
                start_offset=0.0,
                end_offset=6.0,
                evidence={"dwell_seconds": 6.0, "frames_seen": 4},
            )
        ],
        risk_score=4.0,
        evidence_quality=0.82,
    )
    await db.save_security_events(
        "e2e-clip-004",
        "Backyard",
        [
            SecurityEvent(
                event_type=SecurityEventType.SUBJECT_PRESENT,
                severity=Severity.ROUTINE,
                confidence=0.88,
                detail="A person was visible for at least 14s, staying in one place.",
                subject_label="person",
                track_id=1,
                start_offset=0.0,
                end_offset=14.0,
                evidence={"dwell_seconds": 14.0},
            ),
            SecurityEvent(
                event_type=SecurityEventType.LOITERING,
                severity=Severity.SUSPICIOUS,
                confidence=0.7,
                detail="The person remained at the protected vehicle for at least 14s.",
                subject_label="person",
                track_id=1,
                asset_name="silver sedan",
                asset_type="vehicle",
                start_offset=2.0,
                end_offset=14.0,
                evidence={"dwell_seconds": 14.0, "near_asset": True},
            ),
        ],
        risk_score=58.0,
        evidence_quality=0.66,
    )
    await db.save_security_events(
        "e2e-clip-005",
        "Garage",
        [
            SecurityEvent(
                event_type=SecurityEventType.IMPACT_CANDIDATE,
                severity=Severity.CRITICAL,
                confidence=0.79,
                detail=(
                    "Possible impact with the silver sedan: the subject accelerated "
                    "sharply around that moment. This is a candidate for review, not "
                    "a confirmed impact."
                ),
                subject_label="person",
                track_id=2,
                asset_name="silver sedan",
                asset_type="vehicle",
                start_offset=6.0,
                end_offset=11.0,
                evidence={"max_speed_increase": 0.21},
            )
        ],
        risk_score=88.0,
        evidence_quality=0.58,
    )

    # A learned protected-vehicle signature on Garage, so the Vehicles tab's
    # signature card has an established one to render and reset. Garage is
    # deliberately not Test Scratch, whose car-camera toggle vehicles.spec.ts
    # mutates.
    await db.save_vehicle_signature(
        "Garage",
        VehicleSignature(
            box=(0.28, 0.42, 0.71, 0.79),
            histogram=tuple([0.05] * 20),
            sample_count=11,
        ),
    )

    # Per-box object detections for the clip modal's Boxes overlay, on the
    # one seeded clip with a *real* video file (see _BIOMETRICS_CLIP_ID):
    # the overlay is deliberately not rendered once the player reports an
    # error, so a placeholder-bytes clip would prove nothing. Stored in the
    # detector's own pixel space against a recorded frame size, exactly as
    # vision/detection.py's ObjectDetector produces them, so the test exercises
    # get_detected_object_boxes' real normalization back to 0-1 fractions
    # rather than a hand-written fraction. detected_objects is its own
    # table that no other spec counts, so this perturbs nothing.
    await db.save_detected_objects(
        _BIOMETRICS_CLIP_ID,
        [
            DetectedObject(
                label="person",
                confidence=0.93,
                box=(64.0, 72.0, 160.0, 288.0),
                track_id=1,
                frame_index=index,
            )
            for index in range(3)
        ]
        + [
            DetectedObject(
                label="car",
                confidence=0.88,
                box=(320.0, 160.0, 576.0, 300.0),
                track_id=2,
                frame_index=index,
            )
            for index in range(3)
        ],
        times=[0.0, 1.0, 2.0],
        frame_size=(640.0, 360.0),
    )

    # Battery history for the Status tab's battery strip/history modal
    # tests — Front Door ends up "ok", Backyard ends up "low" with one
    # prior recovered episode so the history modal has something to show.
    await db.add_battery_reading(_CAMERA_FRONT_DOOR, "ok", 3, 165)
    await db.add_battery_reading("Backyard", "ok", 3, 170)
    await db.add_battery_reading("Backyard", "low", 0, 108)
    await db.add_battery_reading("Backyard", "ok", 3, 172)
    await db.add_battery_reading("Backyard", "low", 0, 104)

    await _seed_alert_history(db, now)


async def _seed_alert_history(db: ClipDatabase, now: datetime) -> None:
    """Past alerts for the Notification Channels card: one that never arrived
    on Discord and one email that got through on a retry. Both are finished,
    so an add-on running on this database never tries to send either."""
    earlier = (now - timedelta(hours=2)).isoformat()
    later = (now - timedelta(hours=1)).isoformat()
    for channel, status, error in (
        ("discord", "failed", "The server answered HTTP 404"),
        ("email", "delivered", "Timed out waiting for an answer"),
    ):
        row = await db.add_alert_delivery(
            f"e2e-alert-{channel}", channel, "{}", None, earlier
        )
        assert row is not None
        await db.reschedule_alert_delivery(row, 1, later, error, earlier)
        await db.finish_alert_delivery(row, status, 2, later)


#: The asset the Assets tab starts with, on a camera whose clips have no
#: real thumbnail: seeded straight into the redirected assets file, with a
#: reference frame of its own, rather than as a new clip — a clip would shift
#: the per-camera counts other specs assert, and this is all assets.spec.ts
#: needs to prove a second camera's assets live beside the first's.
_SEEDED_ASSET = {
    "id": "e2emailbox01",
    "camera": _CAMERA_FRONT_DOOR,
    "name": "Mailbox",
    "asset_type": "mailbox",
    "description": "Black mailbox on a post",
    "zone": {
        "shape": "rect",
        "x_min": 0.66,
        "y_min": 0.42,
        "x_max": 0.8,
        "y_max": 0.72,
    },
    "enabled": True,
    "created_at": "2026-09-24T00:00:00+00:00",
    "updated_at": "2026-09-24T00:00:00+00:00",
}


def _asset_frame_jpeg() -> bytes:
    """A 16:9 porch-ish scene: a wall, a door, a mailbox on a post, a path.

    Only there so the Assets tab has a real, decodable frame to draw on and
    to screenshot — the shapes line up with _SEEDED_ASSET's zone.
    """
    from PIL import ImageDraw

    image = Image.new("RGB", (640, 360), color=(92, 108, 96))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 640, 250), fill=(176, 160, 138))
    draw.rectangle((90, 70, 190, 250), fill=(120, 60, 48))
    draw.ellipse((170, 150, 180, 160), fill=(220, 190, 90))
    draw.rectangle((190, 250, 290, 360), fill=(150, 146, 140))
    draw.rectangle((440, 150, 500, 190), fill=(30, 30, 34))
    draw.rectangle((464, 190, 476, 260), fill=(60, 50, 40))
    buf = BytesIO()
    image.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _seed_assets() -> None:
    MediaServer._ASSET_SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    MediaServer._asset_snapshot_path(_CAMERA_FRONT_DOOR).write_bytes(
        _asset_frame_jpeg()
    )
    MediaServer._PROTECTED_ASSETS_FILE.write_text(
        json.dumps({"assets": [_SEEDED_ASSET]})
    )


#: The one Home Assistant login the sign-in server accepts.
_RILEY_E2E_NAME = "Riley E2E"
_E2E_USERNAME = "e2e-user"
_E2E_PASSWORD = "e2e-password"  # nosec B105 - a fixture for the e2e backend


async def _e2e_people() -> list[Person]:
    """Home Assistant's people, standing in for the Settings tab: one in, one out."""
    await asyncio.sleep(0)
    return [
        Person("person.alex", "Alex", "home"),
        Person("person.jordan", "Jordan", "not_home"),
    ]


async def _e2e_verify_credentials(username: str, password: str) -> bool:
    """Supervisor's /auth, standing in: nothing here runs under Supervisor.
    Everything else about signing in — the form, the cookie, the lockout,
    the token — is the real code in media_server/access.py."""
    await asyncio.sleep(0)
    return username == _E2E_USERNAME and password == _E2E_PASSWORD


async def _main() -> None:
    _configure_e2e_logging()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8199
    dsn = os.environ.get("BLINK_DB_DSN")
    if not dsn:
        raise SystemExit("BLINK_DB_DSN must be set to a reachable Postgres DSN")

    data_dir = Path(tempfile.mkdtemp(prefix="blink-e2e-data-"))
    _redirect_data_files(data_dir)
    _force_face_recognition_available()

    db = ClipDatabase(dsn=dsn)
    await db.init()
    assert db._pool is not None
    await db._pool.execute(f"TRUNCATE {_ALL_TABLES} RESTART IDENTITY CASCADE")
    archive_dir = data_dir / "archives"
    await _seed(db, data_dir / "pending-archive-source")
    _seed_assets()

    analyzer = ClipAnalyzer(
        ollama_url=_UNREACHABLE_OLLAMA_URL, model="llava", prompt="Describe this clip."
    )
    # The one paid call the Security Assistant makes, and the model list its
    # picker shows (the unreachable server above has neither).
    analyzer.chat = _e2e_chat  # type: ignore[method-assign]
    analyzer.fetch_models = _e2e_chat_models  # type: ignore[method-assign]
    # And the frames and verdict of the seeded clips the specs analyze.
    stand_in_analysis(analyzer)
    # As app.py does at startup, so the seeded asset is live from the start.
    analyzer.update_protected_assets(read_assets(MediaServer._PROTECTED_ASSETS_FILE))
    fake_auth = _FakeBlinkAuth()
    # archive_after_days=5 (not the config.yaml default of 60) — see
    # _PENDING_ARCHIVE_HOURS_AGO's comment above for exactly why 5, not a
    # rounder-looking number.
    archiver = ClipArchiver(
        db=db, archive_dir=archive_dir, archive_after_days=5, enabled=True
    )
    # Not started (no .start() call) — its sweep loop only matters for a
    # session that actually got past _create_session, which the fake
    # camera above can never reach; start_session/stop_session/get_status
    # don't depend on the sweep loop running.
    live_view = LiveViewManager(
        get_camera=_live_view_get_camera, list_camera_names=_list_camera_names
    )
    # A real (but unconfigured/uncredentialed) GDriveClient — constructing
    # one does nothing beyond loading the two files redirected above (both
    # absent, so it starts out blank/disconnected). This unlocks the
    # Storage tab's settings-save flow for e2e coverage; every endpoint
    # that needs an actual connection (status beyond "disconnected", quota,
    # folders, backup-now, upload) still correctly reports not-connected or
    # fails fast rather than making a real call to Google — same
    # real-dependency-that-fails-gracefully idea as everywhere else in this
    # script. _handle_gdrive_connect (the one path that *would* call out to
    # Google) stays unreachable without both a client id and secret saved,
    # which nothing here does.
    gdrive = GDriveClient()
    # A real tracker (its file is among the paths redirected above), so the
    # Backup & Restore tab's download history has something real to merge into.
    tracker = ClipTracker()
    sync_module = _FakeSyncModule()
    # BLINK_E2E_SIGNIN=1: see the module docstring.
    signin_on = os.environ.get("BLINK_E2E_SIGNIN") == "1"
    server = MediaServer(
        db=db,
        port=port,
        clip_storage_dir=data_dir,
        direct_access_login=signin_on,
        two_fa_callback=fake_auth.submit_two_fa,
        new_two_fa_code_callback=fake_auth.request_new_code,
        auth_state_getter=fake_auth.status,
        analyzer=analyzer,
        ai_budget=AIBudget(db, analyzer),
        archiver=archiver,
        # On, as it would be for anyone using the Biometrics tab; the
        # "switched off" notice is covered by the page's Vitest spec.
        face_recognition_enabled=True,
        list_camera_names=_list_camera_names,
        get_camera_snapshot=_camera_snapshot,
        get_battery_snapshot=_battery_snapshot,
        get_camera_health=(await _camera_health()).report,
        live_view=live_view,
        gdrive_client=gdrive,
        merge_downloaded_clip_ids=tracker.merge_downloaded,
        # The real thing over the seeded clips, with the options at their
        # defaults; it only ever reads here (nothing downloads).
        clip_protection=ClipProtection(
            db,
            StorageManager(data_dir, 10.0, 30, True, True, "{camera}_{timestamp}"),
            keep_suspicious=False,
            delete_oldest=False,
            library=True,
            upload_waiting=lambda: False,
            held_paths=list,
            cameras=list,
        ),
        get_sync_module_snapshot=sync_module.snapshot,
        arm_sync_module=sync_module.arm_module,
        arm_camera=sync_module.arm_camera,
        # The real rules and mutes; only who is home is made up.
        alert_rules=AlertRules(people=_e2e_people, severity_available=True),
        # Never started (no run()): the Sync Module tab edits and shows the
        # list, and nothing fires in the middle of a Playwright run.
        arming_scheduler=ArmingScheduler(sync_module.snapshot, sync_module.arm_module),
    )
    # After construction: MediaServer builds its own FaceEmbedder, and this
    # replaces only the model behind it — see _E2EFaceEmbedder.
    server._face_embedder = _E2EFaceEmbedder()
    if signin_on:
        server._access.verify_credentials = _e2e_verify_credentials  # type: ignore[method-assign]
    # Started before the main server: Playwright begins once the main one
    # answers /health, and the sign-in spec must find this one up by then.
    signin_server = MediaServer(
        db=db,
        port=port + 1,
        clip_storage_dir=data_dir,
        analyzer=analyzer,
        list_camera_names=_list_camera_names,
        get_camera_snapshot=_camera_snapshot,
        trigger_download=lambda: None,
        direct_access_login=True,
    )
    signin_server._access.verify_credentials = _e2e_verify_credentials  # type: ignore[method-assign]
    await signin_server.start()
    await server.start()
    print(
        f"Standalone e2e server ready on http://localhost:{port}/"
        + (" (Direct Access Sign-In on)" if signin_on else ""),
        flush=True,
    )

    # Runs until killed — Playwright's webServer config owns this process's
    # lifecycle (see frontend/playwright.config.ts).
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(_main())
