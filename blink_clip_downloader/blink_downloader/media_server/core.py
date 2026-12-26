"""The state every route module reads, declared in one place.

``_MediaServerBase`` holds nothing but annotations: the dependencies
:class:`~blink_downloader.media_server.MediaServer` is constructed with,
and the few pieces of runtime state it accumulates. Every route mixin
inherits it, which is what lets each one be type-checked on its own
instead of guessing at attributes some other module happens to set.

Nothing is assigned here — the real construction is
``MediaServer.__init__`` — so importing this module costs nothing and
creates no ordering constraint between the route modules.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web

from ..arming_schedule import ArmingScheduler
from ..backup import RestoreStaging
from ..database import ClipDatabase
from ..detection_settings import DetectionControls
from ..face_enrollment import FaceCandidateStore
from ..vision import FaceEmbedder, FaceModel
from .access_control import AccessControl

if TYPE_CHECKING:
    from ..ai_budget import AIBudget
    from ..alert_rules import AlertRules
    from ..analysis_queue import AnalysisQueue
    from ..analyzer import BaseAnalyzer
    from ..archiver import ClipArchiver
    from ..clip_protection import ClipProtection
    from ..gdrive_client import GDriveClient
    from ..gdrive_queue import GDriveUploadQueue
    from ..ha_config import HAConfigWriter
    from ..live_view import LiveViewManager
    from ..notification_channels import NotificationDispatcher


class _MediaServerBase:
    """Dependencies and runtime state shared by every route mixin."""

    # Injected dependencies.
    _db: ClipDatabase
    _port: int
    _clip_storage_dir: Path
    _trigger_download: Callable[[], None] | None
    _two_fa_callback: Callable[[str], int] | None
    _new_two_fa_code_callback: Callable[[], bool] | None
    _auth_state_getter: Callable[[], dict] | None
    _analyzer: BaseAnalyzer | None
    _analysis_queue: AnalysisQueue | None
    _ai_budget: AIBudget | None
    _notification_dispatcher: NotificationDispatcher | None
    _alert_rules: AlertRules | None
    _ha_config_writer: HAConfigWriter | None
    _gdrive_client: GDriveClient | None
    _gdrive_queue: GDriveUploadQueue | None
    _archiver: ClipArchiver | None
    _clip_protection: ClipProtection | None
    #: Told of files the web UI deletes, to keep the storage total right.
    _on_files_changed: Callable[..., None] | None
    _live_view: LiveViewManager | None
    _moondream_api_key: str
    _prompt_debug_enabled: bool
    _face_recognition_enabled: bool
    _face_ignore_unclear: bool
    _detection: DetectionControls
    _face_frame_width: int
    _face_backend: str
    _face_model: FaceModel
    _remote_vision: bool
    # What /health answers (see poll_health.py).
    _health_report: Callable[[], dict[str, Any]] | None

    # Narrow callables from BlinkDownloader, so no route module has to
    # import blinkpy or reach through LiveViewManager to get at a camera.
    _list_camera_names: Callable[[], list[str]] | None
    _get_camera_snapshot: Callable[[str], Awaitable[bytes | None]] | None
    _get_battery_snapshot: Callable[[], list[dict[str, Any]]] | None
    _get_camera_health: Callable[[], dict[str, Any]] | None
    _update_auto_analysis_cameras: Callable[[set[str]], None] | None
    _get_sync_module_snapshot: Callable[[], list[dict[str, Any]]] | None
    _arm_sync_module: Callable[..., Awaitable[bool | None]] | None
    _arm_camera: Callable[..., Awaitable[bool | None]] | None
    _arming_scheduler: ArmingScheduler | None
    # Records clip ids in the downloader's history (the Backup & Restore tab).
    _merge_downloaded_clip_ids: Callable[[Iterable[str]], int] | None

    # Runtime state.
    _access: AccessControl
    _face_embedder: FaceEmbedder
    _face_candidates: FaceCandidateStore
    _runner: web.AppRunner | None
    # The port the TLS listener is really serving on, or None when HTTPS is
    # off or could not start. access.py sends sign-in there when it is set.
    _https_port: int | None
    _camera_configs_lock: asyncio.Lock
    # The one backup or restore allowed to run at a time, and the upload a
    # restore is working from.
    _backup_lock: asyncio.Lock
    # The one Security Assistant question answered at a time.
    _assistant_lock: asyncio.Lock
    _restore_staging: RestoreStaging
    _moondream_install_task: asyncio.Task | None
    _gdrive_connect_task: asyncio.Task | None
    extra_status: dict

    def _files_changed(self, *paths: Path) -> None:
        if self._on_files_changed is not None:
            self._on_files_changed(*paths)
