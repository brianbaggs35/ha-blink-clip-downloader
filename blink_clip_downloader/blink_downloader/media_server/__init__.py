"""HTTP media server: REST API + embedded SPA with Video.js 10 media player.

:class:`MediaServer` is one class, exactly as before, assembled here from
one mixin per tab of the web UI. The API is big because the UI is big, and
the split follows the UI rather than the file's old line numbering, so the
module to open is the one named after the tab you are changing:

    app_shell        the SPA, its assets, /health, Blink auth state
    access           direct-port sign-in, the login page, the access token
    library          clips: list, stream, thumbnail, star, tag, export
    status           cameras, statistics, activity, battery
    camera_health    which cameras are offline or have weak Wi-Fi
    liveview         one live session at a time, and its HLS output
    security_feed    the grid of near-live snapshot tiles
    ai               analyzer status, models, queue, results
    assets           the things marked for protection on each camera's view
    usage            token spend, priced and bucketed
    camera_configs   /data/camera_configs.json, shared by AI and Vehicles
    vehicles         protected-vehicle settings, zones, learned signatures
    security_events  the deterministic event timeline
    sync_module      arming and disarming
    feedback         thumbs up/down, and the tuning it drives
    faces            enrollments, approval, bypass auditing
    finetune         Moondream Cloud fine-tuning
    storage          archived clips and Google Drive backup
    automations      writing HA config objects, notification tests
    backup           backing up and restoring the library and settings
    assistant        the Security Assistant's chats, model setting and questions

over :mod:`.support` (middleware, JSON parsing, paging, shared strings),
:mod:`.access_control` (the sign-in rules, with no routing in them) and
:mod:`.core` (the state every mixin reads, declared once).

Each mixin registers its own routes, so adding an endpoint is one file
rather than a handler here and a route line far away. Route order is not
load-bearing — no two registered patterns can match the same URL, and
``tests/test_media_server_routes.py`` fails if that ever stops being true.
"""

from __future__ import annotations

import asyncio
import logging
import ssl
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web

from .. import archive_cache
from ..arming_schedule import ArmingScheduler
from ..backup import RestoreStaging
from ..database import ClipDatabase
from ..detection_settings import DetectionControls, DetectionSettings
from ..face_enrollment import FaceCandidateStore
from ..ffmpeg_output import ANALYSIS_FRAME_WIDTH
from ..vision import create_face_embedder
from ..vision.face_models import face_model_for
from .access import AccessRoutesMixin
from .access_control import AccessControl
from .ai import AiRoutesMixin
from .alert_rules import AlertRulesRoutesMixin
from .app_shell import AppShellMixin
from .assets import AssetsRoutesMixin
from .assistant import AssistantRoutesMixin
from .automations import AutomationRoutesMixin
from .backup import BackupRoutesMixin
from .camera_configs import CameraConfigsRoutesMixin
from .camera_health import CameraHealthRoutesMixin
from .dashboard import DashboardRoutesMixin
from .faces import FaceRoutesMixin
from .feedback import FeedbackRoutesMixin
from .finetune import FineTuneRoutesMixin
from .incidents import IncidentRoutesMixin
from .library import LibraryRoutesMixin
from .liveview import LiveViewRoutesMixin
from .protection import ProtectionRoutesMixin
from .security_events import SecurityEventsRoutesMixin
from .security_feed import SecurityFeedRoutesMixin
from .status import StatusRoutesMixin
from .storage import StorageRoutesMixin
from .support import _security_middleware
from .sync_module import SyncModuleRoutesMixin
from .tls import HTTPS_PORT
from .usage import UsageRoutesMixin
from .vehicles import VehicleRoutesMixin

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

_LOGGER = logging.getLogger(__name__)


class MediaServer(
    AppShellMixin,
    AccessRoutesMixin,
    LibraryRoutesMixin,
    StatusRoutesMixin,
    CameraHealthRoutesMixin,
    DashboardRoutesMixin,
    LiveViewRoutesMixin,
    SecurityFeedRoutesMixin,
    AiRoutesMixin,
    UsageRoutesMixin,
    VehicleRoutesMixin,
    CameraConfigsRoutesMixin,
    AssetsRoutesMixin,
    SecurityEventsRoutesMixin,
    SyncModuleRoutesMixin,
    FeedbackRoutesMixin,
    FaceRoutesMixin,
    FineTuneRoutesMixin,
    StorageRoutesMixin,
    AutomationRoutesMixin,
    BackupRoutesMixin,
    AssistantRoutesMixin,
    ProtectionRoutesMixin,
    AlertRulesRoutesMixin,
    IncidentRoutesMixin,
):
    """aiohttp web server: clip library REST API + Video.js browser UI."""

    # Sonar's S107 (too many parameters) is deliberately suppressed here.
    # Every parameter is an independent, optional collaborator this
    # server may be given: a database, a port, and sixteen callables and
    # services that each area's mixin uses if it was handed one.
    # Grouping them into a config object would satisfy the parameter
    # count and make every one of the ~185 call sites worse — they are
    # overwhelmingly `MediaServer(db=db, port=0)`, naming only the two or
    # three collaborators that test needs, and a bag object forces
    # `MediaServer(deps=ServerDeps(db=db), port=0)` for no gain. This is
    # constructor injection working as intended, not an over-long
    # function.
    #
    # The marker sits on `self` rather than on `def` because SonarPython
    # reports S107 against the *parameter list*, which on a multi-line
    # signature begins on the line after `def`. Putting the marker on the
    # `def` line silently suppresses nothing, which is how this was first
    # written and why the finding survived a round. Do not tidy it up
    # onto the line above. (The marker is deliberately not spelled out
    # anywhere in this comment: Sonar treats the bare word as a directive
    # wherever it appears, and prose following it reads as malformed
    # syntax — which is what the *second* round of this cost.)
    def __init__(  # nosec B107 - supervisor_token="" means no Supervisor
        self,  # NOSONAR
        db: ClipDatabase,
        port: int,
        trigger_download: Callable[[], None] | None = None,
        two_fa_callback: Callable[[str], int] | None = None,
        new_two_fa_code_callback: Callable[[], bool] | None = None,
        auth_state_getter: Callable[[], dict] | None = None,
        analyzer: BaseAnalyzer | None = None,
        analysis_queue: AnalysisQueue | None = None,
        ai_budget: AIBudget | None = None,
        notification_dispatcher: NotificationDispatcher | None = None,
        alert_rules: AlertRules | None = None,
        ha_config_writer: HAConfigWriter | None = None,
        gdrive_client: GDriveClient | None = None,
        gdrive_queue: GDriveUploadQueue | None = None,
        archiver: ClipArchiver | None = None,
        moondream_api_key: str = "",
        prompt_debug_enabled: bool = False,
        face_recognition_enabled: bool = False,
        face_ignore_unclear: bool = False,
        detection: DetectionControls | None = None,
        face_frame_width: int = ANALYSIS_FRAME_WIDTH,
        face_backend: str = "facenet",
        remote_vision: bool = False,
        live_view: LiveViewManager | None = None,
        list_camera_names: Callable[[], list[str]] | None = None,
        get_camera_snapshot: Callable[[str], Awaitable[bytes | None]] | None = None,
        get_battery_snapshot: Callable[[], list[dict[str, Any]]] | None = None,
        get_camera_health: Callable[[], dict[str, Any]] | None = None,
        update_auto_analysis_cameras: Callable[[set[str]], None] | None = None,
        get_sync_module_snapshot: Callable[[], list[dict[str, Any]]] | None = None,
        arm_sync_module: Callable[..., Awaitable[bool | None]] | None = None,
        arm_camera: Callable[..., Awaitable[bool | None]] | None = None,
        arming_scheduler: ArmingScheduler | None = None,
        merge_downloaded_clip_ids: Callable[[Iterable[str]], int] | None = None,
        direct_access_login: bool = False,
        supervisor_token: str = "",
        clip_storage_dir: Path = Path("/share/blink-clips"),
        ssl_context: ssl.SSLContext | None = None,
        health_report: Callable[[], dict[str, Any]] | None = None,
        https_port: int = HTTPS_PORT,
        clip_protection: ClipProtection | None = None,
        on_files_changed: Callable[..., None] | None = None,
    ) -> None:
        self._db = db
        self._port = port
        # With a context, start() also serves over TLS on https_port; see
        # tls.py for why that is a second listener and not the first one.
        self._ssl_context = ssl_context
        self._health_report = health_report
        self._https_listen_port = https_port
        self._https_port: int | None = None
        self._clip_storage_dir = clip_storage_dir
        self._trigger_download = trigger_download
        self._two_fa_callback = two_fa_callback
        self._new_two_fa_code_callback = new_two_fa_code_callback
        self._auth_state_getter = auth_state_getter
        self._analyzer = analyzer
        self._analysis_queue = analysis_queue
        self._ai_budget = ai_budget
        self._notification_dispatcher = notification_dispatcher
        self._alert_rules = alert_rules
        self._ha_config_writer = ha_config_writer
        self._gdrive_client = gdrive_client
        self._gdrive_queue = gdrive_queue
        self._archiver = archiver
        self._clip_protection = clip_protection
        self._on_files_changed = on_files_changed
        self._live_view = live_view
        # Narrow callables from BlinkDownloader (same DI idiom as
        # trigger_download/two_fa_callback above, and as get_camera/
        # list_camera_names passed into LiveViewManager itself) for the
        # Security Feed tab — deliberately not routed through
        # LiveViewManager, so Security Feed works independently of it.
        self._list_camera_names = list_camera_names
        self._get_camera_snapshot = get_camera_snapshot
        # The live battery/temperature readings for the Status tab's strip.
        self._get_battery_snapshot = get_battery_snapshot
        self._get_camera_health = get_camera_health
        self._update_auto_analysis_cameras = update_auto_analysis_cameras
        # Same narrow-callable DI idiom, for the Sync Module tab.
        self._get_sync_module_snapshot = get_sync_module_snapshot
        self._arm_sync_module = arm_sync_module
        self._arm_camera = arm_camera
        # The Sync Module tab's schedule list and the loop that runs it.
        self._arming_scheduler = arming_scheduler
        # Hands a restored backup's list of already-downloaded clips to the
        # running downloader. A narrow callable like the rest, and for a
        # reason beyond tidiness: the downloader rewrites its own history
        # file from memory, so a restore that replaced the file behind its
        # back would be undone by the next save.
        self._merge_downloaded_clip_ids = merge_downloaded_clip_ids
        # Used only to stand up a MoondreamFineTuneManager for the Fine-Tuning
        # API/panel when provider == "moondream_cloud" — see _handle_finetune_*.
        self._moondream_api_key = moondream_api_key
        # Gates whether /api/ai/status advertises the feature and whether
        # /api/ai/results/{clip_id} ever includes prompt_text — see
        # ai_prompt_debug_enabled. Off means fully hidden, not just
        # unpopulated, even if a prompt happens to be stored from when the
        # feature was previously on.
        self._prompt_debug_enabled = prompt_debug_enabled
        # Only reported, never acted on: the Biometrics tab uses it to say
        # when enrolled people are not being recognized because the option
        # is off. Recognition itself runs in the analyzer's VisionPipeline.
        self._face_recognition_enabled = face_recognition_enabled
        # Likewise only reported: the Recognition results panel words its advice
        # about unclear faces differently once the option is already on.
        self._face_ignore_unclear = face_ignore_unclear
        # The Biometrics page's detection settings (media_server/detection_settings.py).
        self._detection = detection or DetectionControls(
            DetectionSettings(ignore_unclear_faces=face_ignore_unclear)
        )
        # The width recognition matches faces at, which enrollment scans
        # must use too (see vision/faces.py's FACE_RESOLUTION_WIDTHS).
        self._face_frame_width = face_frame_width
        # Only reported, like the three above: whether object detection runs
        # on Hugging Face's servers, which the Biometrics tab has to say
        # next to its promise that face data stays on this device (the
        # sampled frames it detects in can contain the very faces it
        # recognizes), and the AI tab shows beside the provider.
        self._remote_vision = remote_vision
        # Independent from any FaceEmbedder the analyzer's VisionPipeline may
        # hold (see vision/runtime.py) — enrollment is a rare, occasional action, so
        # a second lazily-loaded model instance here is simpler than piping
        # a reference to the analyzer's private pipeline through for it.
        self._face_backend = face_backend
        self._face_model = face_model_for(face_backend)
        self._face_embedder = create_face_embedder(face_backend)
        # Faces a Biometrics scan found, held until the user enrolls some —
        # see face_enrollment.py for why the browser only ever gets ids.
        self._face_candidates = FaceCandidateStore()
        # Who may use the direct port (see access.py). Off unless app.py
        # turns it on from direct_access_login, so tests and the e2e
        # backend that build a MediaServer directly keep an open port.
        self._access = AccessControl(
            enabled=direct_access_login, supervisor_token=supervisor_token
        )
        self._runner: web.AppRunner | None = None
        self._camera_configs_lock = asyncio.Lock()
        # One backup or restore at a time, and the uploaded file a restore
        # reads from (see backup/staging.py).
        self._backup_lock = asyncio.Lock()
        self._assistant_lock = asyncio.Lock()
        self._restore_staging = RestoreStaging()
        self.extra_status: dict = {}
        # Holds a strong reference to the background moondream-install task —
        # asyncio only keeps a weak reference internally, so an unreferenced
        # task can be garbage-collected mid-install.
        self._moondream_install_task: asyncio.Task | None = None
        # Same reasoning, for the Google Drive device-flow poll task.
        self._gdrive_connect_task: asyncio.Task | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def prepare_access(self) -> bool:
        """Load or create the sign-in secrets before the server starts.

        Returns True when they were created just now — the first start with
        direct-port sign-in available, which app.py uses to tell an existing
        install what changed. Does nothing with sign-in off.
        """
        if not self._access.enabled:
            return False
        return self._access.load_or_create()

    async def start(self) -> None:
        # Copies made to play archived clips: none is needed across a restart,
        # and one may be of a clip deleted before this release (BCD-172).
        archive_cache.clear()
        app = self._build_app()
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        # Binding all interfaces is required: HA ingress reaches this server
        # from outside the container's network namespace.
        site = web.TCPSite(self._runner, "0.0.0.0", self._port)  # nosec B104
        await site.start()
        _LOGGER.info("Media server listening on port %d", self._port)
        await self._start_https()

    async def _start_https(self) -> None:
        """Serve the same app over TLS as well, when there is a certificate.

        A failure here (the port is taken, say) is logged and nothing more:
        the plain listener is already up and ingress depends on it, so HTTPS
        not starting must never cost the add-on its web UI.
        """
        if self._ssl_context is None or self._runner is None:
            return
        already = len(self._runner.addresses)
        site = web.TCPSite(
            self._runner,
            "0.0.0.0",  # nosec B104 - same reasoning as above
            self._https_listen_port,
            ssl_context=self._ssl_context,
        )
        try:
            await site.start()
        except OSError as exc:
            problem = exc
        else:
            self._https_port = self._runner.addresses[already][1]
            _LOGGER.info(
                "Media server listening with HTTPS on port %d", self._https_port
            )
            return
        # Outside the handler on purpose: a taken port is a fact to report,
        # not a failure to print a traceback for.
        _LOGGER.error(
            "HTTPS could not start on port %d (%s); the web UI stays on "
            "plain HTTP only",
            self._https_listen_port,
            problem,
        )

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
        self._https_port = None
        self._restore_staging.discard()

    # ------------------------------------------------------------------
    # App factory
    # ------------------------------------------------------------------

    def _build_app(self) -> web.Application:
        """Create the aiohttp application and let each area register itself.

        Order is the nav order, and it does not matter — but not because
        the patterns are disjoint: ``/api/ai/feedback/stats`` and
        ``/api/ai/feedback/{clip_id}`` both match that URL. aiohttp's
        dispatcher indexes plain paths ahead of dynamic ones, so a concrete
        path wins over a placeholder whichever was registered first.
        ``tests/test_media_server_routes.py`` asserts every registered
        pattern still resolves to its own handler, so if that ever stops
        holding it fails here rather than as one endpoint quietly
        answering for another.

        aiohttp's default client_max_size (1 MB) is comfortably exceeded by
        a single base64-encoded face-enrollment photo (see
        _handle_faces_detect) — a normal phone photo is routinely 2-8 MB
        even before the ~33% base64 overhead, which would otherwise fail
        every real-world enrollment with an opaque 413 before the handler
        ever runs. 10 MB comfortably fits a real photo while still
        bounding request size.
        """
        app = web.Application(
            middlewares=[_security_middleware, self._access_middleware()],
            client_max_size=10 * 1024 * 1024,
        )
        self._register_core_routes(app)
        self._register_access_routes(app)
        self._register_library_routes(app)
        self._register_status_routes(app)
        self._register_dashboard_routes(app)
        self._register_camerahealth_routes(app)
        self._register_liveview_routes(app)
        self._register_securityfeed_routes(app)
        self._register_ai_routes(app)
        self._register_usage_routes(app)
        self._register_camera_configs_routes(app)
        self._register_vehicles_routes(app)
        self._register_assets_routes(app)
        self._register_security_routes(app)
        self._register_syncmodule_routes(app)
        self._register_feedback_routes(app)
        self._register_faces_routes(app)
        self._register_finetune_routes(app)
        self._register_storage_routes(app)
        self._register_protection_routes(app)
        self._register_automations_routes(app)
        self._register_backup_routes(app)
        self._register_alert_rules_routes(app)
        self._register_incident_routes(app)
        self._register_assistant_routes(app)
        return app

    # A camera rename has to reach three different areas at once — its
    # per-camera config, the Security Feed's selected cameras, and its
    # vehicle-zone snapshot — so it belongs to none of them and lives here.
    async def rename_camera(self, old_name: str, new_name: str) -> None:
        """Migrate persisted camera settings after Blink changes a name."""
        async with self._camera_configs_lock:
            self._migrate_camera_configs(old_name, new_name)
            self._migrate_security_feed_settings(old_name, new_name)
            self._migrate_vehicle_zone_snapshot(old_name, new_name)
            self._migrate_protected_assets(old_name, new_name)


__all__ = ["MediaServer"]
