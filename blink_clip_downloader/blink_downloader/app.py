"""Main application orchestrator."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import ssl
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from .ai_budget import AIBudget
from .alert_actions import AlertActionHandler, AlertActionSigner
from .alert_media import AlertImageStore
from .alert_outbox import AlertOutbox
from .alert_rules import AlertRules
from .analysis_queue import AnalysisQueue, local_day, local_hour
from .analysis_watch import AnalysisWatch, forget_outage
from .analyzer import (
    AnalyzerSettings,
    BaseAnalyzer,
    ProviderCredentials,
    SecurityLayerSettings,
    create_analyzer,
)
from .archive_rules import load_retention_days
from .archiver import ClipArchiver
from .arming_schedule import ArmingScheduler
from .atomic_write import write_atomic
from .battery_monitor import BatteryMonitor
from .camera_entities import CameraEntities, EntityOptions, EntitySources
from .camera_health import CameraHealthMonitor
from .camera_names import current_camera_name
from .clip_protection import ClipProtection
from .config import DELETE_OLDEST, AppConfig
from .database import ClipDatabase
from .detection_settings import (
    DetectionControls,
    DetectionSettings,
    effective,
    read_overrides,
)
from .digest import DailyDigest
from .downloader import (
    AUTH_FATAL_EXCEPTIONS,
    AuthenticationError,
    BlinkDownloader,
    TwoFARequired,
    probe_clip_duration,
)
from .e2e_fixtures import E2EFixtures, stand_in_analysis
from .event_watcher import HAEventWatcher
from .gdrive_client import GDriveClient
from .gdrive_queue import GDriveUploadQueue
from .ha_config import HAConfigWriter
from .ha_core import HACoreClient
from .ha_entities import HAEntityPublisher
from .ha_links import HALinkResolver
from .incidents import AlertIncidents
from .library_scanner import (
    IMPORTED_CLIP_ID_PREFIX,
    import_existing_clips,
    reconcile_restored_media,
    unrecognised_imports,
)
from .live_view import LiveViewManager
from .log_text import loggable
from .manifest import ClipManifest
from .media_server import MediaServer
from .media_server.tls import TlsConfigError, load_ssl_context
from .model_catalog import yolo_deprecation_notice
from .notification_channels import NotificationDispatcher
from .notifier import HANotifier
from .poll_health import PollHealth, serve_health
from .poll_steps import PollSteps
from .problem_notices import (
    BLINK_UNREACHABLE,
    INVALID_CREDENTIALS,
    SIGN_IN_ID,
    TWO_FA_ID,
    TWO_FA_REQUIRED,
    UNREACHABLE_AFTER_ATTEMPTS,
    ProblemNotices,
    configuration_error,
)
from .protected_assets import read_assets
from .rich_alerts import RichAlertBuilder
from .sign_in import BlinkUnavailable, BlinkUnavailableAfterCode
from .sqlite_migration import migrate_legacy_sqlite
from .storage import StorageManager
from .tracker import ClipTracker
from .vision import (
    FACE_RESOLUTION_WIDTHS,
    VisionConfig,
    VisionPipeline,
    configure_cv_concurrency,
)

_LOGGER = logging.getLogger(__name__)

STATS_FILE = Path("/data/stats.json")
TRIGGER_FILE = Path("/data/trigger_download")
CAMERA_NAME_ALIASES_FILE = Path("/data/camera_name_aliases.json")
# Written by the web UI (media_server/), read here once at startup.
CAMERA_CONFIGS_FILE = Path("/data/camera_configs.json")
VEHICLE_SETTINGS_FILE = Path("/data/vehicle_settings.json")
FINETUNE_STATE_FILE = Path("/data/finetune_state.json")

# How many missing clip thumbnails to generate per poll cycle. Keeps ffmpeg
# CPU usage low on constrained hardware while gradually backfilling large
# libraries (e.g. after enabling download_thumbnails or after a reinstall).
# Each is a single `-frames:v 1` extract (well under a second on typical
# hardware, see _generate_thumbnail), sequential and bounded, so raising
# this from the original 5 still leaves plenty of margin in a 300s+ poll
# cycle — 5 meant a few-hundred-clip backlog took hours to fully catch up,
# which read as "thumbnails aren't working" rather than "still catching up".
_THUMBNAIL_BACKFILL_BATCH = 15

# How often deleted clips are cleared out of the download manifest. It is read
# whole each time, so not on every poll.
_MANIFEST_PRUNE_SECONDS = 3600.0

# Which downloaded clips are auto-queued for (paid) AI analysis. Every clip
# recorded within _ANALYZE_ALL_WITHIN (plus one poll interval) is, however
# many arrive together: a busy few minutes is what the analysis is for. Older
# clips are a backlog (a fresh install's first poll, catch-up after the add-on
# or Blink was down), where analyzing everything burns tokens on footage that
# is hours old, so only the newest _MAX_AUTO_ANALYZE_BACKLOG of each batch are
# queued. The rest download and appear in the library as usual, are counted as
# skipped on the AI tab, and can be analyzed with "Analyze Now".
_ANALYZE_ALL_WITHIN = timedelta(hours=1)
_MAX_AUTO_ANALYZE_BACKLOG = 5

#: One "storage full" notice at a time, taken down once there is room again.
_STORAGE_FULL_NOTIFICATION_ID = "blink_storage_full"
#: Followed by the sync module id: one notice per USB drive.
_USB_DRIVE_NOTIFICATION_ID = "blink_usb_drive_full"
#: The share of the limit the folder has to fall below before a full-storage
#: episode counts as over (a judgement call). Downloads resume as soon as it is
#: under the limit; this only stops retention freeing one clip from taking the
#: notice down and raising it again.
_STORAGE_FULL_OVER_BELOW = 0.95


def _recorded_at(clip: dict[str, Any]) -> datetime | None:
    """When a clip was recorded, or None if its timestamp cannot be read."""
    try:
        moment = datetime.fromisoformat(str(clip.get("timestamp") or ""))
    except ValueError:
        return None
    return moment.astimezone()


def _format_size(size: int) -> str:
    """MB below 1 GB, GB to two decimals from there, as the web UI shows it."""
    if size < 1024**3:
        return f"{size / 1024**2:.1f} MB"
    return f"{size / 1024**3:.2f} GB"


class BlinkClipDownloaderApp:  # pylint: disable=too-many-instance-attributes,too-few-public-methods
    """Co-ordinates polling, downloading, library, media server, and events."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._camera_name_aliases = self._load_camera_name_aliases()
        self._apply_camera_name_aliases(config, self._camera_name_aliases)
        if config.hf_token:
            os.environ["HF_TOKEN"] = config.hf_token
        else:
            os.environ.pop("HF_TOKEN", None)
        # Decided (and announced) once, here, so the media server and the
        # log agree on whether frames leave the device.
        self._remote_vision = self._remote_vision_active(config)
        self._warn_deprecated_yolo(config)
        # The Biometrics page's detection settings, over what the options say.
        self._detection_defaults = DetectionSettings.from_config(config)
        self._detection_settings = effective(self._detection_defaults, read_overrides())
        self._routine_door_blockers = self._routine_door_use_missing(config)

        self._storage = StorageManager(
            base_path=config.download_path,
            max_storage_gb=config.max_storage_gb,
            retention_days=config.retention_days,
            organize_by_camera=config.organize_by_camera,
            organize_by_date=config.organize_by_date,
            filename_format=config.filename_format,
        )
        # None until the first poll: a notice from before a restart may still
        # be up.
        self._storage_full: bool | None = None
        self._storage_full_notified = False
        self._archive_dir = config.download_path / "archives"
        self._tracker = ClipTracker()
        self._manifest = ClipManifest()
        # When the manifest was last cleared of deleted clips.
        self._manifest_pruned_at: float | None = None
        self._db = ClipDatabase()
        # A clip keeps the camera name it was recorded under; what a camera
        # learns is kept under its current one, so the database asks which
        # camera a clip's name is now (see camera_names.py).
        self._db.set_camera_resolver(self._current_camera_name)
        self._notifier = HANotifier(
            supervisor_token=config.supervisor_token,
            enabled=config.notify_ha,
            title=config.ha_notification_title,
            webhook_url=config.webhook_url,
        )
        # The storage sensors/events the Automations tab's builder writes
        # its YAML against (see ha_entities.py). Deliberately not gated on
        # notify_ha: that option controls *persistent notifications*, while
        # these are entities an automation reads — writing them costs one
        # Supervisor call per poll cycle and silently does nothing when
        # there is no Supervisor token at all.
        self._ha_entities = HAEntityPublisher(self._notifier)
        # Backs the Automations tab's "Create in Home Assistant" buttons.
        # Same Supervisor token as the notifier; a separate object because
        # writing configuration and sending notifications fail in different
        # ways and the UI reports one of them to the user directly.
        self._ha_config_writer = HAConfigWriter(config.supervisor_token)
        self._downloader = BlinkDownloader(
            config,
            self._storage,
            self._tracker,
            self._db,
            on_camera_renamed=self._handle_camera_renamed,
            on_camera_replaced=self._handle_camera_replaced,
            on_two_fa_required=self._report_two_fa_required,
            on_progress=self._note_poll_progress,
        )
        self._protection = self._build_protection(config)
        self._downloader.storage_full = self._protection.is_full
        self._health = PollHealth()
        self._steps = PollSteps()
        # Set while retention waits for a failing archiver.
        self._retention_held = False
        # The /health-only listener, when the web UI is turned off (see
        # serve_health).
        self._health_runner: Any = None
        # The HA integration job opts into these substitutes only after its
        # production-mode checks have completed.
        self._e2e_fixtures = (
            E2EFixtures() if os.environ.get("BLINK_E2E_FIXTURES") == "1" else None
        )
        self._live_view = (
            self._e2e_fixtures.live_view
            if self._e2e_fixtures is not None
            else LiveViewManager(
                get_camera=self._downloader.get_camera,
                list_camera_names=self._downloader.list_camera_names,
            )
        )
        self._digest = DailyDigest(
            notifier=self._notifier,
            db=self._db,
            digest_time=config.digest_time,
            enabled=config.digest_enabled,
        )
        self._archiver = ClipArchiver(
            db=self._db,
            archive_dir=self._archive_dir,
            archive_after_days=config.archive_after_days,
            enabled=config.archive_enabled,
            on_damaged=self._announce_damaged_archive,
            leave_alone=self._not_own_files,
            on_change=self._storage.note_changed,
        )
        self._downloader.leave_alone = self._not_own_files
        # One library scan at a time: see _reimport_library_in_turn.
        self._import_lock = asyncio.Lock()

        # --- Google Drive backup (optional) ---
        # Constructed unconditionally (no config-level enable flag) — there
        # is nothing to gate at construction time: client_id/secret, backup
        # policy, and the connected account itself are all set later from
        # the Storage tab, not config.yaml (see gdrive_client.py). Until
        # then GDriveClient.connected is False and GDriveUploadQueue's loop
        # harmlessly idles, the same way AnalysisQueue idles when nothing is
        # queued — this also means clips archived before the user ever
        # connects Drive still get enqueued (see _poll_cycle below) and are
        # picked up automatically the moment they do connect.
        self._gdrive_client = GDriveClient()
        self._gdrive_queue = GDriveUploadQueue(
            client=self._gdrive_client,
            db=self._db,
            notifier=self._notifier,
            batch_size=config.gdrive_batch_size,
            check_interval=config.gdrive_check_interval,
            keep_suspicious=config.retention_keep_suspicious,
        )

        # --- AI Analysis (optional) ---
        self._analyzer: BaseAnalyzer | None = None
        self._analysis_queue: AnalysisQueue | None = None
        self._analysis_watch: AnalysisWatch | None = None
        self._ai_budget: AIBudget | None = None
        self._auto_analysis_disabled_cameras: set[str] = set()
        # The "Not a threat" button on phone alerts: signed per clip so only
        # buttons this add-on sent count, and answered over the Home
        # Assistant WebSocket (see _event_watcher below), never port 8099.
        self._alert_action_signer = AlertActionSigner()
        # Quiet hours, home/away and mutes, set on the Settings tab. They only
        # decide whether a suspicious-activity alert is sent.
        self._people_client = HACoreClient(config.supervisor_token)
        self._alert_rules = AlertRules(
            people=self._people_client.people,
            current_name=self._current_camera_name,
            severity_available=self._severity_available(config),
        )
        self._alert_action_handler = AlertActionHandler(
            self._db, self._alert_action_signer, mute=self._alert_rules.mute
        )
        # Constructed unconditionally (not gated by ai_analysis_enabled) so the
        # web UI's "Send Test Email" button works even before AI analysis —
        # and therefore real suspicious-activity alerts — is turned on.
        self._alert_dispatcher = NotificationDispatcher(
            supervisor_token=config.supervisor_token,
            mobile_app_target=config.mobile_app_target,
            mobile_app_enabled=config.mobile_app_enabled,
            smtp_host=config.smtp_host,
            smtp_port=config.smtp_port,
            smtp_user=config.smtp_user,
            smtp_password=config.smtp_password,
            smtp_recipients=config.smtp_recipients,
            smtp_sender=config.smtp_sender,
            smtp_enabled=config.smtp_enabled,
            discord_webhook_url=config.discord_webhook_url,
            discord_enabled=config.discord_enabled,
            ha_notify_enabled=config.notify_ha_suspicious,
        )
        self._alert_dispatcher.attach_rules(self._alert_rules)
        self._alert_dispatcher.attach_rich_alerts(
            RichAlertBuilder(
                links=HALinkResolver(config.supervisor_token),
                image_store=AlertImageStore(),
                signer=self._alert_action_signer,
                include_image=config.alert_include_image,
            )
        )
        # A suspicious-activity alert is saved until each channel has it, so a
        # network that is down for a while does not lose it.
        self._alert_outbox = AlertOutbox(
            self._db,
            self._alert_dispatcher.deliver,
            announce=self._notifier.announce,
        )
        self._alert_dispatcher.attach_outbox(self._alert_outbox)
        # Clips recorded close together share one alert (Settings tab).
        self._alert_dispatcher.attach_incidents(
            AlertIncidents(dismissed=self._db.any_marked_not_a_threat)
        )
        # Sign-in and 2FA problems are reported whatever notify_ha says.
        self._problems = ProblemNotices(
            announce=self._notifier.announce,
            dismiss=self._notifier.dismiss,
            send_to_channels=self._alert_dispatcher.dispatch_system_alert,
        )
        self._gdrive_queue.attach_problem_notices(self._problems)
        self._battery_monitor = BatteryMonitor(
            db=self._db,
            dispatcher=self._alert_dispatcher,
            get_battery_snapshot=self._downloader.get_battery_snapshot,
            alerts_enabled=config.battery_alerts_enabled,
            on_low_battery=self._ha_entities.fire_battery_low,
        )
        self._camera_health = self._build_camera_health(config)

        if config.ai_analysis_enabled:
            self._setup_ai_analysis(config)

        # The per-camera Home Assistant entities (see camera_entities.py).
        self._camera_entities = self._build_camera_entities(config)

        # The Sync Module tab's schedules arm through the same two callables
        # the tab's own buttons use, so a schedule and a click can never
        # disagree about how a sync module is found or armed.
        get_sync_module_snapshot = (
            self._e2e_fixtures.sync_module.snapshot
            if self._e2e_fixtures is not None
            else self._downloader.get_sync_module_snapshot
        )
        arm_sync_module = (
            self._e2e_fixtures.sync_module.arm_module
            if self._e2e_fixtures is not None
            else self._downloader.set_sync_module_armed
        )
        self._arming_scheduler = ArmingScheduler(
            get_sync_module_snapshot,
            arm_sync_module,
            announce=self._notifier.announce,
        )
        submit_code, new_code, auth_status = self._sign_in_callbacks()
        self._media_server = MediaServer(
            db=self._db,
            clip_protection=self._protection,
            port=config.media_server_port,
            clip_storage_dir=config.download_path,
            trigger_download=self._trigger_immediate_download,
            two_fa_callback=submit_code,
            new_two_fa_code_callback=new_code,
            auth_state_getter=auth_status,
            analyzer=self._analyzer,
            analysis_queue=self._analysis_queue,
            ai_budget=self._ai_budget,
            notification_dispatcher=self._alert_dispatcher,
            alert_rules=self._alert_rules,
            ha_config_writer=self._ha_config_writer,
            gdrive_client=self._gdrive_client,
            gdrive_queue=self._gdrive_queue,
            archiver=self._archiver,
            on_files_changed=self._storage.note_changed,
            moondream_api_key=config.moondream_api_key,
            prompt_debug_enabled=config.ai_prompt_debug_enabled,
            face_recognition_enabled=config.ai_face_recognition_enabled,
            face_ignore_unclear=config.ai_face_recognition_ignore_unclear_faces,
            detection=DetectionControls(
                self._detection_defaults,
                self._apply_detection_settings,
                self._routine_door_blockers,
                config.ai_enhanced_detection_enabled,
            ),
            face_frame_width=FACE_RESOLUTION_WIDTHS[
                config.ai_face_recognition_resolution
            ],
            face_backend=config.ai_face_recognition_backend,
            remote_vision=self._remote_vision,
            live_view=self._live_view,
            merge_downloaded_clip_ids=self._tracker.merge_downloaded,
            list_camera_names=(
                self._e2e_fixtures.list_camera_names
                if self._e2e_fixtures is not None
                else self._downloader.list_camera_names
            ),
            get_camera_snapshot=(
                self._e2e_fixtures.get_camera_snapshot
                if self._e2e_fixtures is not None
                else self._downloader.get_camera_snapshot
            ),
            get_battery_snapshot=self._battery_snapshot_source(),
            get_camera_health=self._camera_health.report,
            update_auto_analysis_cameras=self._set_auto_analysis_disabled_cameras,
            get_sync_module_snapshot=get_sync_module_snapshot,
            arm_sync_module=arm_sync_module,
            arming_scheduler=self._arming_scheduler,
            arm_camera=(
                self._e2e_fixtures.sync_module.arm_camera
                if self._e2e_fixtures is not None
                else self._downloader.set_camera_armed
            ),
            direct_access_login=config.direct_access_login,
            supervisor_token=config.supervisor_token,
            ssl_context=self._load_ssl_context(config),
            health_report=self._health_report,
        )
        if self._e2e_fixtures is not None:
            self._e2e_fixtures.enable_face_recognition(self._media_server)
        self._event_watcher = HAEventWatcher(
            supervisor_token=config.supervisor_token,
            on_motion=self._on_blink_motion,
            on_motion_cleared=self._on_blink_motion_cleared,
            event_cameras=config.event_cameras,
            watch_motion=config.watch_ha_events,
            list_camera_names=self._downloader.list_camera_names,
            current_camera_name=self._current_camera_name,
            # Only a companion-app target ever gets the button (see
            # notification_channels.py), so only then is there a tap to hear.
            on_notification_action=(
                self._alert_action_handler.handle
                if config.mobile_app_enabled
                and config.mobile_app_target.startswith("mobile_app_")
                else None
            ),
        )

        self._running = False
        self._session_downloads = 0
        # Whether the notice that Blink has listed no clip for hours has been
        # sent for the current silence (BCD-61); cleared when a clip is listed.
        self._quiet_feed_announced = False
        # Fast-poll state: epoch time until which we poll at fast_poll_interval.
        self._fast_poll_until: float = 0.0
        self._bg_tasks: list[asyncio.Task] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        # Seconds before the first Blink auth retry, doubling after each further
        # failure up to the cap (override to 0 in unit tests).
        self._reconnect_interval: int = 60
        self._max_reconnect_interval: int = 600
        # Seconds between checks in startup-error waiting loop (override in tests).
        self._startup_poll_interval: float = 1.0

    # ------------------------------------------------------------------
    # AI analysis setup
    # ------------------------------------------------------------------

    @staticmethod
    def _apply_camera_config_from_ui(
        cam_cfg: object,
        camera_descriptions: dict[str, str],
        camera_prompts: dict[str, str],
        car_cameras_from_ui: list[str],
        car_zones: dict[str, dict[str, Any]],
        auto_analysis_disabled_cameras: set[str],
    ) -> None:
        """Apply one camera's web UI settings to the loaded configuration."""
        if not isinstance(cam_cfg, dict) or not cam_cfg.get("camera"):
            return

        cam = str(cam_cfg["camera"])
        if cam_cfg.get("description"):
            camera_descriptions[cam] = str(cam_cfg["description"])
        if cam_cfg.get("custom_prompt"):
            camera_prompts[cam] = str(cam_cfg["custom_prompt"])
        if cam_cfg.get("is_car_camera"):
            car_cameras_from_ui.append(cam)
        if cam_cfg.get("auto_analyze", True) is False:
            auto_analysis_disabled_cameras.add(cam)
        zone = MediaServer._normalize_car_zone(cam_cfg.get("car_zone"))
        if zone is not None:
            car_zones[cam] = zone

    def _load_camera_configs_from_ui(
        self,
    ) -> tuple[
        dict[str, str],
        dict[str, str],
        list[str],
        dict[str, dict[str, Any]],
        set[str],
    ]:
        """Load per-camera settings from the web UI config file.

        camera_configs.json is the primary source of truth for descriptions,
        custom prompts, car-camera flags, and automatic-analysis preferences.
        """
        camera_descriptions: dict[str, str] = {}
        camera_prompts: dict[str, str] = {}
        car_cameras_from_ui: list[str] = []
        car_zones: dict[str, dict[str, Any]] = {}
        auto_analysis_disabled_cameras: set[str] = set()

        cam_desc_file = CAMERA_CONFIGS_FILE
        if not cam_desc_file.exists():
            return (
                camera_descriptions,
                camera_prompts,
                car_cameras_from_ui,
                car_zones,
                auto_analysis_disabled_cameras,
            )

        try:
            cam_cfgs = json.loads(cam_desc_file.read_text())
            for cam_cfg in cam_cfgs:
                self._apply_camera_config_from_ui(
                    cam_cfg,
                    camera_descriptions,
                    camera_prompts,
                    car_cameras_from_ui,
                    car_zones,
                    auto_analysis_disabled_cameras,
                )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Could not load %s, starting with no per-camera AI "
                "descriptions/prompts/car-camera/automatic-analysis settings: %s",
                cam_desc_file,
                exc,
            )

        return (
            camera_descriptions,
            camera_prompts,
            car_cameras_from_ui,
            car_zones,
            auto_analysis_disabled_cameras,
        )

    def _load_vehicle_settings_from_ui(self) -> str | None:
        """Load the protected-vehicle description from the web UI config file.

        vehicle_settings.json is the source of truth once written (see
        MediaServer._handle_vehicle_settings_get/_put) — falling back to the
        ai_car_description option in options.json only until the file has
        been written for the first time. Returns None (not "") when the file
        doesn't exist or is unreadable, so the caller can tell "not written
        yet" apart from "written as an empty string" and fall back to
        options.json only for the former.
        """
        settings_file = VEHICLE_SETTINGS_FILE
        if not settings_file.exists():
            return None
        try:
            data = json.loads(settings_file.read_text())
            return str(data.get("car_description", ""))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Could not load %s, falling back to the configured "
                "ai_car_description option: %s",
                settings_file,
                exc,
            )
            return None

    def _load_finetune_model_from_ui(self) -> str | None:
        """Load the activated Moondream fine-tune checkpoint id, if any.

        finetune_state.json (written by
        MediaServer._handle_finetune_activate when a checkpoint is
        activated from the AI tab's Fine-Tune card) is the source of truth
        once written — falling back to the moondream_finetune_model option
        in options.json only until a checkpoint has been activated for the
        first time. Without this, an activated checkpoint would silently
        revert to whatever (or nothing) was last saved in options.json on
        every add-on restart, defeating the point of activating it.
        Returns None (not "") when the file doesn't exist or is
        unreadable, matching _load_vehicle_settings_from_ui's contract.
        """
        state_file = FINETUNE_STATE_FILE
        if not state_file.exists():
            return None
        try:
            data = json.loads(state_file.read_text())
            return str(data.get("active_model_id", ""))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Could not load %s, falling back to the configured "
                "moondream_finetune_model option: %s",
                state_file,
                exc,
            )
            return None

    @staticmethod
    def _merge_camera_config_fallbacks(
        config: AppConfig,
        camera_descriptions: dict[str, str],
        camera_prompts: dict[str, str],
    ) -> None:
        """Fall back to options.json values for cameras not yet configured.

        Preserves backward compatibility for cameras not configured in the
        web UI. Mutates the dicts in place.
        """
        for item in config.ai_camera_descriptions:
            cam = str(item.get("camera", ""))
            desc = str(item.get("description", ""))
            if cam and desc and cam not in camera_descriptions:
                camera_descriptions[cam] = desc
        for item in config.ai_camera_prompts:
            cam = str(item.get("camera", ""))
            pmt = str(item.get("prompt", ""))
            if cam and pmt and cam not in camera_prompts:
                camera_prompts[cam] = pmt

    @staticmethod
    def _load_ssl_context(config: AppConfig) -> ssl.SSLContext | None:
        """The certificate for the HTTPS listener, or None for plain HTTP.

        A certificate that is missing or wrong is an ERROR in the log and
        not an exception: ingress needs the plain listener, and a typo in
        a file name must not take the whole web UI down with it.
        """
        if not (config.ssl and config.enable_media_server):
            return None
        try:
            return load_ssl_context(config.certfile, config.keyfile)
        except TlsConfigError as exc:
            problem = exc
        # Outside the handler on purpose: a wrong file name is a mistake to
        # report plainly, not a failure to print a traceback for.
        _LOGGER.error(
            "HTTPS is turned on (ssl) but cannot start: %s. The web UI "
            "stays on plain HTTP; fix certfile/keyfile and restart the "
            "add-on.",
            problem,
        )
        return None

    def _health_report(self) -> dict[str, Any]:
        return self._health.report(self._downloader.auth_state)

    def _note_poll_progress(self) -> None:
        self._health.beat()

    async def _report_two_fa_required(self) -> None:
        await self._problems.report(TWO_FA_REQUIRED)

    async def _start_health_listener(self) -> None:
        """Answer the health check when the web UI is turned off."""
        if self._config.enable_media_server:
            return
        self._health_runner = await serve_health(self._health_report)

    def _set_auto_analysis_disabled_cameras(self, cameras: set[str]) -> None:
        """Apply automatic-analysis camera preferences without a restart."""
        self._auto_analysis_disabled_cameras = set(cameras)

    def _auto_analysis_disabled_for(self, camera: str) -> bool:
        """True when automatic analysis is switched off for *camera*.

        Compared without regard to capitalisation, like every other place a
        camera's saved settings are matched: a setting saved under
        "Front door" has to hold for a clip Blink names "Front Door".
        """
        key = camera.lower()
        return any(c.lower() == key for c in self._auto_analysis_disabled_cameras)

    async def _handle_camera_renamed(self, old_name: str, new_name: str) -> None:
        """Keep database, analyzer, filters, and persisted settings in sync."""
        # First, so that nothing running while the rest is carried over (an
        # analysis, a rating) files what the camera learns under the old name.
        # new_name belongs to a real camera now, so an alias that still sent
        # it somewhere else (the camera it once named was renamed away
        # earlier) would carry this camera's settings onto that other one.
        self._camera_name_aliases = {
            alias: target
            for alias, target in self._camera_name_aliases.items()
            if alias.lower() != new_name.lower()
        }
        self._camera_name_aliases[old_name] = new_name
        for alias, target in self._camera_name_aliases.items():
            if target.lower() == old_name.lower():
                self._camera_name_aliases[alias] = new_name
        await self._db.rename_camera(old_name, new_name)
        if self._analyzer is not None:
            self._analyzer.rename_camera(old_name, new_name)
        await self._live_view.rename_camera(old_name, new_name)
        await self._media_server.rename_camera(old_name, new_name)
        self._alert_rules.rename_camera(old_name, new_name)
        await self._camera_entities.rename_camera(old_name, new_name)
        self._config.camera_filter = [
            new_name if camera.lower() == old_name.lower() else camera
            for camera in self._config.camera_filter
        ]
        self._config.event_cameras = [
            new_name if camera.lower() == old_name.lower() else camera
            for camera in self._config.event_cameras
        ]
        self._config.ai_car_cameras = [
            new_name if camera.lower() == old_name.lower() else camera
            for camera in self._config.ai_car_cameras
        ]
        for entry in (
            *self._config.ai_camera_prompts,
            *self._config.ai_camera_descriptions,
        ):
            if str(entry.get("camera", "")).lower() == old_name.lower():
                entry["camera"] = new_name
        self._auto_analysis_disabled_cameras = {
            new_name if camera.lower() == old_name.lower() else camera
            for camera in self._auto_analysis_disabled_cameras
        }
        try:
            write_atomic(
                CAMERA_NAME_ALIASES_FILE,
                json.dumps(self._camera_name_aliases, indent=2),
            )
        except OSError as exc:
            _LOGGER.warning("Could not save camera name aliases: %s", exc)
            raise
        if hasattr(self, "_event_watcher"):
            self._event_watcher.rename_camera(old_name, new_name)

    def _current_camera_name(self, name: str) -> str:
        """Which camera *name* is today: itself if a camera on the account
        carries it, else whatever it was renamed to."""
        downloader = getattr(self, "_downloader", None)
        live = downloader.list_camera_names() if downloader is not None else []
        return current_camera_name(name, self._camera_name_aliases, live)

    @staticmethod
    def _load_camera_name_aliases() -> dict[str, str]:
        """Load durable camera-name aliases used by restart-sensitive options."""
        if not CAMERA_NAME_ALIASES_FILE.exists():
            return {}
        try:
            data = json.loads(CAMERA_NAME_ALIASES_FILE.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            _LOGGER.warning("Could not load camera name aliases: %s", exc)
            return {}
        if not isinstance(data, dict):
            _LOGGER.warning("Camera name aliases must be a JSON object")
            return {}
        return {
            str(alias): str(target)
            for alias, target in data.items()
            if alias and target
        }

    @staticmethod
    def _resolve_camera_name(name: str, aliases: dict[str, str]) -> str:
        """Resolve a camera name through any previously stored rename chain."""
        current = name
        seen: set[str] = set()
        aliases_lower = {alias.lower(): target for alias, target in aliases.items()}
        while current.lower() in aliases_lower and current.lower() not in seen:
            seen.add(current.lower())
            current = aliases_lower[current.lower()]
        return current

    @classmethod
    def _apply_camera_name_aliases(
        cls, config: AppConfig, aliases: dict[str, str]
    ) -> None:
        """Apply durable aliases to camera-keyed options after a restart."""
        if not aliases:
            return
        config.camera_filter = [
            cls._resolve_camera_name(camera, aliases) for camera in config.camera_filter
        ]
        config.event_cameras = [
            cls._resolve_camera_name(camera, aliases) for camera in config.event_cameras
        ]
        config.ai_car_cameras = [
            cls._resolve_camera_name(camera, aliases)
            for camera in config.ai_car_cameras
        ]
        for entry in (*config.ai_camera_prompts, *config.ai_camera_descriptions):
            camera = entry.get("camera")
            if camera:
                entry["camera"] = cls._resolve_camera_name(str(camera), aliases)

    async def _handle_camera_replaced(self, camera_name: str) -> None:
        """Reset battery state and AI baselines when a camera keeps its
        display name but the underlying hardware changed."""
        await self._db.reset_battery_history(camera_name)
        await self._db.reset_camera_baselines(camera_name)

    @staticmethod
    def _routine_door_use_missing(config: AppConfig) -> list[str]:
        """What routine door use needs that the options do not give it.

        It reads people's tracks off the temporal scan, so it needs object
        detection, the security layer that builds the tracks, and a scan
        that is evenly spaced -- ``ai_temporal_scan_frames`` of 0 reports
        durations that are not real, which this rule's whole test is.
        """
        return [
            name
            for name, on in (
                ("ai_enhanced_detection_enabled", config.ai_enhanced_detection_enabled),
                ("ai_security_events_enabled", config.ai_security_events_enabled),
                ("ai_temporal_scan_frames above 0", config.ai_temporal_scan_frames > 0),
                # Remote detection returns boxes without tracks, and a door
                # visit is defined by one person's continuous track.
                ("ai_vision_backend set to local", config.ai_vision_backend == "local"),
            )
            if not on
        ]

    def _gate_detection_settings(
        self, settings: DetectionSettings
    ) -> DetectionSettings:
        """*settings* with routine door use off where it cannot work."""
        if not (settings.routine_door_use and self._routine_door_blockers):
            return settings
        if not self._config.ai_routine_door_use_enabled:
            _LOGGER.warning(
                "Routine door use is switched on from the Biometrics page but "
                "will do nothing until %s is set.",
                ", ".join(self._routine_door_blockers),
            )
        return settings.without_routine_door_use()

    def _apply_detection_settings(self, settings: DetectionSettings) -> None:
        """Hand the Biometrics page's settings to everything that acts on them."""
        settings = self._gate_detection_settings(settings)
        if self._analyzer is not None:
            self._analyzer.apply_detection_settings(settings)
        if self._analysis_queue is not None:
            self._analysis_queue.min_confidence = settings.alert_min_confidence
        self._camera_entities.set_min_confidence(settings.alert_min_confidence)

    @staticmethod
    def _routine_door_use_active(config: AppConfig) -> bool:
        """Whether ``ai_routine_door_use_enabled`` can do anything, saying so
        in the log when it is on and cannot.

        Left silently inert, turning it on would look like it had not worked.
        """
        if not config.ai_routine_door_use_enabled:
            return False
        missing = BlinkClipDownloaderApp._routine_door_use_missing(config)
        if missing:
            _LOGGER.warning(
                "ai_routine_door_use_enabled is on but will do nothing until "
                "%s is set: it needs tracked people and an evenly spaced scan.",
                ", ".join(missing),
            )
        return not missing

    def _battery_snapshot_source(self) -> Callable[[], list[dict[str, Any]]]:
        """Where the Status tab's live temperatures come from (the CI fixtures or Blink)."""
        if self._e2e_fixtures is not None:
            return self._e2e_fixtures.get_battery_snapshot
        return self._downloader.get_battery_snapshot

    @staticmethod
    def _severity_available(config: AppConfig) -> bool:
        """Whether clips are given a severity, which "critical" and the
        minimum severity of the alert rules are read from."""
        return bool(
            config.ai_analysis_enabled
            and config.ai_enhanced_detection_enabled
            and config.ai_security_events_enabled
        )

    @staticmethod
    def _warn_deprecated_yolo(config: AppConfig) -> None:
        """Say once, at start-up, when a configured YOLO checkpoint is of a
        deprecated generation.

        Only for a stage that will load it: detection is local only with
        Enhanced Detection on and the local backend; pose needs Enhanced
        Detection and its own switch, and runs here under either backend. The
        switch itself happens where the model is loaded (vision/yolo_weights.py);
        this is the line that says so.
        """
        if not config.ai_enhanced_detection_enabled:
            return
        stages = []
        if config.ai_vision_backend == "local":
            stages.append(
                ("ai_object_detection_model", config.ai_object_detection_model)
            )
        if config.ai_pose_estimation_enabled:
            stages.append(("ai_pose_model", config.ai_pose_model))
        for option, model in stages:
            notice = yolo_deprecation_notice(option, model)
            if notice:
                _LOGGER.warning("%s", notice)

    @staticmethod
    def _remote_vision_active(config: AppConfig) -> bool:
        """Whether sampled clip frames are uploaded to Hugging Face for detection.

        Only when detection is on at all: ``ai_vision_backend`` names where the
        stage runs, and with the stage off nothing runs anywhere. Warns, once at
        start-up, about the two ways it can quietly do nothing useful (no token
        to make the calls with) or surprise (a privacy-minded setup that now
        sends frames to a cloud service), because neither shows anywhere else
        until a clip is analyzed.
        """
        if not (
            config.ai_enhanced_detection_enabled
            and config.ai_vision_backend == "huggingface"
        ):
            return False
        _LOGGER.info(
            "  Vision backend : object detection runs on Hugging Face (model=%s). "
            "Sampled clip frames are uploaded for it; enrolled photos, face "
            "data, names and audio never leave this device.",
            config.ai_remote_detection_model,
        )
        if not config.huggingface_inference_key():
            _LOGGER.warning(
                "ai_vision_backend is 'huggingface' but neither "
                "huggingface_api_key nor hf_token is set: object detection "
                "cannot run, and its evidence will be reported unavailable."
            )
        return True

    def _setup_ai_analysis(self, config: AppConfig) -> None:
        (
            camera_descriptions,
            camera_prompts,
            car_cameras_from_ui,
            car_zones,
            auto_analysis_disabled_cameras,
        ) = self._load_camera_configs_from_ui()
        self._auto_analysis_disabled_cameras = auto_analysis_disabled_cameras
        self._merge_camera_config_fallbacks(config, camera_descriptions, camera_prompts)

        # Derive car_cameras: web UI checkboxes take priority; fall back
        # to ai_car_cameras from options.json for backward compatibility.
        car_cameras: list[str] | None = (
            car_cameras_from_ui or config.ai_car_cameras or None
        )

        # vehicle_settings.json (Vehicles tab) takes priority once written;
        # fall back to ai_car_description from options.json until then.
        car_description = self._load_vehicle_settings_from_ui()
        if car_description is None:
            car_description = config.ai_car_description

        # finetune_state.json takes priority once a checkpoint has been
        # activated from the AI tab; fall back to moondream_finetune_model
        # from options.json until then.
        moondream_finetune_model = self._load_finetune_model_from_ui()
        if moondream_finetune_model is None:
            moondream_finetune_model = config.moondream_finetune_model

        self._analyzer = create_analyzer(
            ai_provider=config.ai_provider,
            prompt=config.ai_prompt,
            settings=AnalyzerSettings(
                car_description=car_description,
                max_frames=config.ai_max_frames,
                max_frames_long_clips=config.ai_max_frames_long_clips,
                frame_interval=config.ai_frame_interval,
                suspicious_keywords=config.ai_suspicious_keywords,
                camera_prompts=camera_prompts or None,
                camera_descriptions=camera_descriptions,
                frame_strategy=config.ai_frame_strategy,
                car_cameras=car_cameras,
                car_zones=car_zones or None,
                security_settings=SecurityLayerSettings(
                    enabled=config.ai_security_events_enabled,
                    risk_alert_threshold=config.ai_risk_alert_threshold,
                    routine_door_use=self._routine_door_use_active(config),
                ),
            ),
            credentials=ProviderCredentials(
                ollama_url=config.ollama_url,
                ollama_model=config.ollama_model,
                ollama_cloud_api_key=config.ollama_cloud_api_key,
                moondream_api_key=config.moondream_api_key,
                moondream_finetune_model=moondream_finetune_model,
                anthropic_api_key=config.anthropic_api_key,
                anthropic_model=config.anthropic_model,
                openai_api_key=config.openai_api_key,
                openai_model=config.openai_model,
                huggingface_api_key=config.huggingface_inference_key(),
                huggingface_model=config.huggingface_model,
                replicate_api_key=config.replicate_api_key,
                replicate_model=config.replicate_model,
            ),
            escalation_provider=config.ai_escalation_provider,
            escalation_model=config.ai_escalation_model,
            store_prompt_debug=config.ai_prompt_debug_enabled,
        )
        if self._analyzer is None:
            return
        if self._e2e_fixtures is not None:
            stand_in_analysis(self._analyzer)

        self._analyzer.attach_database(self._db)
        # Assets marked on the Assets tab. Handed over here rather than
        # threaded through create_analyzer(): none of the eight providers does
        # anything with them except inherit BaseAnalyzer's handling, and the
        # Assets tab updates the live analyzer through this same setter.
        self._analyzer.update_protected_assets(read_assets())
        # Applied before the first clip is analyzed: this caps how many heavy
        # torch stages may be resident at once across every concurrent
        # analysis, which on a Raspberry Pi is the difference between slow
        # and unusable.
        configure_cv_concurrency(config.ai_cv_concurrency)
        self._analyzer.attach_vision_pipeline(
            VisionPipeline(
                VisionConfig(
                    enhanced_detection_enabled=config.ai_enhanced_detection_enabled,
                    object_detection_model=config.ai_object_detection_model,
                    depth_estimation_model=config.ai_depth_estimation_model,
                    face_recognition_enabled=config.ai_face_recognition_enabled,
                    face_frame_width=FACE_RESOLUTION_WIDTHS[
                        config.ai_face_recognition_resolution
                    ],
                    face_backend=config.ai_face_recognition_backend,
                    face_ignore_unclear=config.ai_face_recognition_ignore_unclear_faces,
                    pose_estimation_enabled=config.ai_pose_estimation_enabled,
                    pose_model=config.ai_pose_model,
                    audio_analysis_enabled=config.ai_audio_analysis_enabled,
                    audio_model=config.ai_audio_model,
                    hf_token=config.hf_token,
                    vision_backend=config.ai_vision_backend,
                    remote_detection_model=config.ai_remote_detection_model,
                    remote_detection_token=config.huggingface_inference_key(),
                    temporal_scan_frames=config.ai_temporal_scan_frames,
                    security_events_enabled=config.ai_security_events_enabled,
                ),
                db=self._db,
            )
        )
        self._analyzer.apply_detection_settings(
            self._gate_detection_settings(self._detection_settings)
        )
        self._ai_budget = AIBudget(
            self._db,
            self._analyzer,
            announce=self._notifier.announce,
            dismiss=self._notifier.dismiss,
            send_to_channels=self._alert_dispatcher.dispatch_system_alert,
        )
        if config.ai_outage_alert_minutes:
            self._analysis_watch = AnalysisWatch(
                self._problems, config.ai_outage_alert_minutes
            )
        self._analysis_queue = AnalysisQueue(
            analyzer=self._analyzer,
            db=self._db,
            dispatcher=self._alert_dispatcher,
            schedule_start=config.ai_schedule_start,
            schedule_end=config.ai_schedule_end,
            batch_size=config.ai_batch_size,
            check_interval=config.ai_check_interval,
            min_confidence=self._detection_settings.alert_min_confidence,
            on_analyzed=self._on_clip_analyzed,
            budget=self._ai_budget,
            watch=self._analysis_watch,
        )

    def _build_camera_health(self, config: AppConfig) -> CameraHealthMonitor:
        """Offline and weak Wi-Fi alerts, and their sensor (camera_health.py)."""
        return CameraHealthMonitor(
            snapshot=(
                self._e2e_fixtures.health_snapshot
                if self._e2e_fixtures is not None
                else self._downloader.get_health_snapshot
            ),
            announce=self._notifier.announce,
            dismiss=self._notifier.dismiss,
            send_to_channels=self._alert_dispatcher.dispatch_system_alert,
            publish=self._ha_entities.publish_camera_health,
            camera_filter=lambda: self._config.camera_filter,
            alerts_enabled=config.camera_health_alerts_enabled,
            wait_minutes=config.camera_health_alert_minutes,
        )

    def _build_camera_entities(self, config: AppConfig) -> CameraEntities:
        fixtures = self._e2e_fixtures
        auth_state: Callable[[], object] = (
            (lambda: fixtures.auth.status()["state"])
            if fixtures is not None
            else (lambda: self._downloader.auth_state)
        )
        sources = EntitySources(
            list_cameras=(
                fixtures.list_camera_names
                if fixtures is not None
                else self._downloader.list_camera_names
            ),
            camera_filter=lambda: self._config.camera_filter,
            connected=lambda: (
                auth_state() == "connected"
                and self._downloader.clip_list_ok is not False
            ),
            current_name=self._current_camera_name,
            queue_counts=lambda: self._db.get_queue_counts(),
            confidence_threshold=lambda camera, base: (
                self._db.get_effective_confidence_threshold(camera, base)
            ),
            names_to_redact=self._db.get_names_to_redact,
            feedback=lambda clip_id: self._db.get_feedback_for_clip(clip_id),
        )
        options = EntityOptions(
            per_camera=config.ha_camera_entities,
            ai_enabled=self._analysis_queue is not None and config.enable_library_db,
            suspicious_minutes=config.ha_suspicious_minutes,
            include_names=config.ha_entity_names,
            min_confidence=self._detection_settings.alert_min_confidence,
        )
        return CameraEntities(HACoreClient(config.supervisor_token), sources, options)

    async def _on_clip_analyzed(
        self, result: Any, clip: dict[str, Any] | None = None
    ) -> None:
        await self._ha_entities.fire_clip_analyzed(result, clip)
        await self._camera_entities.record_analysis(result, clip)

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    async def run(self) -> None:
        """Start the main polling loop.

        The web server starts first so HA ingress is always reachable —
        even when the add-on has a configuration error or Blink auth fails.
        The process never calls sys.exit(); it stays alive and retries.
        """
        self._running = True
        self._storage.ensure_directory()

        # Reported to the sidebar's connection badge via /api/stats. Default
        # to False (not None/absent) from the first moment the media server
        # can answer requests, so a client that loads mid-startup-error (e.g.
        # invalid credentials, which never reaches _finish_startup below)
        # sees "Disconnected" rather than an indefinite "Unknown" — the
        # frontend only distinguishes those two when this key is present.
        self._media_server.extra_status["connected"] = False

        _LOGGER.info("Blink Clip Downloader starting up")

        self._loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            self._loop.add_signal_handler(sig, self._handle_shutdown)

        # Init database. Schema setup is cheap (a few CREATE TABLE IF NOT
        # EXISTS statements) so it's fine to await inline here.
        if self._config.enable_library_db:
            await self._db.init()

        # Before Blink signs in, so that "connected" is off rather than gone
        # while it cannot.
        if self._config.supervisor_token:
            self._bg_tasks.append(
                asyncio.create_task(self._camera_entities.run(), name="camera_entities")
            )

        # ── Web server FIRST ─────────────────────────────────────────────────
        # Must start before any blocking auth call so HA ingress always finds
        # port 8099 listening (avoids the "App not running, Start?" loop).
        if self._config.enable_media_server:
            if self._media_server.prepare_access() and self._tracker.has_history:
                self._bg_tasks.append(
                    asyncio.create_task(
                        self._announce_direct_access_login(),
                        name="direct_access_notice",
                    )
                )
            self._bg_tasks.append(
                asyncio.create_task(self._media_server.start(), name="media_server")
            )
            # Live View is only reachable through the media server's HTTP
            # routes, so its idle/hard-cap sweep loop is gated the same way
            # to avoid an idle background task when the whole web UI is off.
            self._bg_tasks.append(
                asyncio.create_task(self._live_view.start(), name="live_view_sweep")
            )
            # Yield once so the server task begins binding before we continue.
            await asyncio.sleep(0)
        await self._start_health_listener()

        if self._config.enable_library_db:
            if self._e2e_fixtures is None:
                # Keep startup maintenance away from the deterministic
                # database fixtures: the browser suite seeds its own rows
                # after startup, and a filesystem reimport/backfill/prune
                # racing those rows would make the same E2E run nondeterministic.
                # Production startup retains the existing maintenance path.
                self._bg_tasks.append(
                    asyncio.create_task(
                        self._reimport_library_in_turn(), name="library_reimport"
                    )
                )
                # Backfill duration for clips stuck at 0/unset (see
                # _backfill_clip_durations) — same non-blocking startup
                # reasoning as the library reimport above.
                self._bg_tasks.append(
                    asyncio.create_task(
                        self._backfill_clip_durations(), name="duration_backfill"
                    )
                )
                # One-time cleanup of clip rows left orphaned by a since-fixed
                # archiver.py bug (see ClipArchiver.prune_orphaned_archives).
                self._bg_tasks.append(
                    asyncio.create_task(
                        self._archiver.prune_orphaned_archives(),
                        name="archive_prune",
                    )
                )
            # Started unconditionally alongside the tasks above, not gated
            # behind Blink auth like AnalysisQueue (_finish_startup below) —
            # Drive backup only needs already-downloaded clips and the DB,
            # not a live Blink session.
            self._bg_tasks.append(
                asyncio.create_task(self._gdrive_queue.start(), name="gdrive_queue")
            )
            # Not gated on Blink sign-in either: an alert saved before a
            # restart must not wait for it.
            self._bg_tasks.append(
                asyncio.create_task(self._alert_outbox.run(), name="alert_outbox")
            )

        # ── Configuration error mode ─────────────────────────────────────────
        # options.json was missing or invalid.  Show the error on the Status
        # tab and keep the web server alive so the user can read it without SSH.
        if self._config.startup_error:
            await self._run_config_error_mode()
            return

        self._log_startup_config()

        # ── Blink authentication with auto-retry ─────────────────────────────
        # Never exits on auth failure — retries with a growing delay so a
        # transient network blip or expired token heals itself.
        if not await self._connect_with_retry():
            # _running was cleared by SIGTERM while we were between retries.
            await self._shutdown()
            return

        await self._finish_startup()
        await self._run_poll_loop()
        await self._shutdown()

    async def _announce_direct_access_login(self) -> None:
        """Tell an existing install, once, that the direct port now asks for
        a sign-in, and what that means for anything already pointed at it."""
        port = self._config.media_server_port
        await self._notifier.announce(
            f"The Blink Clips web UI on port {port} now asks for your Home "
            "Assistant username and password. Opening it from the sidebar "
            "doesn't change.\n\n"
            f"If Home Assistant itself uses port {port} — Generic Camera "
            "snapshots, the Sync now, Arm/Disarm or Archive scripts, or the "
            "Security Feed card on a dashboard — open the Automations tab and "
            "copy that YAML again: it now includes an access token. A "
            "dashboard card only needs you to sign in inside it once.\n\n"
            "To keep the old open behavior, turn off Direct Access Sign-In in "
            "the add-on's Configuration tab.",
            title="Blink Clips: direct-port sign-in is on",
            notification_id="blink_direct_access_login",
        )

    async def _announce_damaged_archive(self, zip_path: Path) -> bool:
        """Say that a monthly ZIP will not open. Sent even with ``notify_ha``
        off: only the person can repair or restore it."""
        return await self._notifier.announce(
            f"The clip archive {zip_path.name} in {zip_path.parent} is damaged "
            "and cannot be opened, so its clips will not play. Nothing was "
            "deleted: the file and the clips' Library records are kept. Restore "
            "the file from a backup, or repair it with `zip -FF`, and keep the "
            "same name.",
            title="Blink Clips: damaged clip archive",
            notification_id=f"blink_damaged_archive_{zip_path.stem}",
        )

    async def _announce_quiet_feed(self, quiet_hours: int | None) -> None:
        """Tell Home Assistant once that Blink has listed no clip for hours.

        Whatever the reason (Blink changing or stopping its clip list, an
        expired subscription, a filter), the clips already saved stay in the
        Library, and a stalled feed should not need someone to open an empty
        week to notice. Sent even with ``notify_ha`` off, once per silence.
        """
        if quiet_hours is None:
            self._quiet_feed_announced = False
            return
        if self._quiet_feed_announced:
            return
        self._quiet_feed_announced = True
        await self._notifier.announce(
            f"Blink has not listed a new clip for {quiet_hours} hours. Your saved "
            "clips are still in the Library. If your cameras have recorded since, "
            "the add-on may need an update, Blink's subscription may have "
            "changed, or camera_filter, motion_only or time_window_* may be "
            "excluding clips. The add-on log says more.",
            title="Blink Clips: no new clips",
            notification_id="blink_clip_feed_quiet",
        )

    async def _run_poll_loop(self) -> None:
        """Poll Blink until shutdown, healing what can be healed in place.

        An expired session is reconnected rather than fatal; any other error
        is logged and the next cycle simply tries again, so a single bad
        cycle never ends the add-on.
        """
        self._health.start_polling()
        while self._running:
            self._health.beat()
            try:
                await self._poll_cycle()
                self._health.poll_succeeded()
            except AUTH_FATAL_EXCEPTIONS as exc:
                if not await self._reconnect_after_auth_failure(exc):
                    break
            except Exception:
                _LOGGER.exception("Unhandled error in poll cycle")

            if self._running:
                await self._wait_with_trigger_check()

    async def _run_config_error_mode(self) -> None:
        """Keep the web server alive so the config error is visible in the UI."""
        _LOGGER.error(
            "Running in web-only mode — fix the add-on configuration and "
            "restart.  Error: %s",
            self._config.startup_error,
        )
        self._downloader.auth_state = "error"
        self._downloader.auth_message = (
            f"Configuration error: {self._config.startup_error}"
        )
        problem = configuration_error(self._config.startup_error)
        while self._running:
            await self._problems.report(problem)
            await asyncio.sleep(self._startup_poll_interval)
        await self._shutdown()

    def _log_startup_config(self) -> None:
        _LOGGER.info("  Download path   : %s", self._config.download_path)
        _LOGGER.info("  Poll interval   : %d s", self._config.poll_interval)
        _LOGGER.info("  Retention       : %d days", self._config.retention_days)
        _LOGGER.info("  Quota           : %.1f GB", self._config.max_storage_gb)
        _LOGGER.info(
            "  Media server    : %s (port %d)",
            "on" if self._config.enable_media_server else "off",
            self._config.media_server_port,
        )
        _LOGGER.info(
            "  HA event watch  : %s", "on" if self._config.watch_ha_events else "off"
        )
        self._warn_if_archive_after_retention()

    def _warn_if_archive_after_retention(self) -> None:
        """Archiving only ever gets a clip if it becomes archive-eligible
        *before* retention deletes it (see _poll_cycle's ordering comment).

        If archive_after_days >= retention_days, every clip is deleted by
        retention on or before the day it would have become eligible for
        archiving — archiving silently never runs on anything, and nothing
        ever reaches Google Drive under the "archived_only" backup policy.
        This is exactly the shipped default relationship (retention_days=30,
        archive_after_days=60), so it's worth a loud warning rather than
        just quietly doing nothing.
        """
        if not self._config.archive_enabled:
            return
        if self._config.retention_days == 0:
            return  # 0 means "keep forever" — retention can never race it.
        if self._config.archive_after_days >= self._config.retention_days:
            _LOGGER.warning(
                "archive_after_days (%d) is not less than retention_days "
                "(%d) — clips will be deleted by retention before they ever "
                "become old enough to archive, so archiving (and any Google "
                "Drive backup relying on it) will not do anything. Lower "
                "archive_after_days below retention_days, or raise "
                "retention_days above it, to fix this.",
                self._config.archive_after_days,
                self._config.retention_days,
            )

    async def _finish_startup(self) -> None:
        """Mark connected, publish status, and start event/analysis background tasks."""
        self._tracker.increment_session_count()

        # Expose connection status (and initial disk stats) to the media server
        # status endpoint so the Storage card is populated right away.
        disk = await asyncio.to_thread(self._storage.disk_stats)
        self._media_server.extra_status = {
            "connected": True,
            "account_id": self._downloader.account_id,
            "disk": disk,
        }
        if self._tracker.last_download:
            self._media_server.extra_status["last_download"] = (
                self._tracker.last_download
            )
        await self._publish_status_sensor(disk)
        # Same reasoning: a threshold automation written against these
        # sensors should not have to wait out a whole poll interval after a
        # restart before they exist again.
        await self._publish_storage_sensors(disk)

        # Motion watching as before, or on its own for the alert button.
        if self._config.supervisor_token and (
            self._config.watch_ha_events or self._event_watcher.has_work
        ):
            self._bg_tasks.append(
                asyncio.create_task(self._event_watcher.start(), name="event_watcher")
            )

        # After Blink auth, like the others here: arming needs a session.
        self._bg_tasks.append(
            asyncio.create_task(self._arming_scheduler.run(), name="arming_schedule")
        )

        # Again now that the camera names are known: a clip that is not in a
        # camera's own folder can only be told from other videos by them.
        if self._config.enable_library_db and self._e2e_fixtures is None:
            self._bg_tasks.append(
                asyncio.create_task(
                    self._reimport_library_in_turn(), name="library_reimport_signed_in"
                )
            )

        if self._analysis_watch is None:
            await forget_outage(self._notifier.dismiss)

        if self._analysis_queue:
            _model_by_provider = {
                "ollama": self._config.ollama_model,
                "ollama_cloud": self._config.ollama_model,
                "moondream_cloud": self._config.moondream_finetune_model,
                "anthropic": self._config.anthropic_model,
                "openai": self._config.openai_model,
                "huggingface": self._config.huggingface_model,
                "replicate": self._config.replicate_model,
            }
            _LOGGER.info(
                "  AI analysis    : on (provider=%s, model=%s)",
                self._config.ai_provider,
                _model_by_provider.get(self._config.ai_provider) or "(auto)",
            )
            self._bg_tasks.append(
                asyncio.create_task(self._analysis_queue.start(), name="analysis_queue")
            )

    # ------------------------------------------------------------------
    # Blink connection with auto-retry
    # ------------------------------------------------------------------

    async def _connect_with_retry(self) -> bool:
        """Attempt Blink authentication, retrying on transient failures.

        Returns True when connected.  Returns False only when *_running* is
        cleared (SIGTERM / SIGINT) while waiting between attempts — the caller
        should then proceed to shutdown.

        The method intentionally never raises; the process stays alive (web
        server keeps running) between retries so HA ingress stays green.
        """
        attempt = 0
        failures = 0
        while self._running:
            attempt += 1
            try:
                await self._downloader.connect()
                if attempt > 1:
                    _LOGGER.info("Connected to Blink after %d attempt(s)", attempt)
                await self._problems.resolve(SIGN_IN_ID)
                await self._problems.resolve(TWO_FA_ID)
                return True
            except TwoFARequired as exc:
                # The prompt has already done the waiting.
                delay = 0
                _LOGGER.warning("%s (attempt %d)", exc, attempt)
            except AuthenticationError:
                await self._handle_invalid_credentials()
                return False
            except BlinkUnavailable as exc:
                await self._drop_2fa_notice_if_accepted(exc)
                delay = self._backoff_delay(failures)
                failures += 1
                _LOGGER.warning(
                    "Can't reach Blink (attempt %d): %s — keeping the saved "
                    "sign-in and retrying in %d s",
                    attempt,
                    exc,
                    delay,
                )
                await self._report_if_unreachable(failures)
            except Exception:
                delay = self._backoff_delay(failures)
                failures += 1
                _LOGGER.exception(
                    "Failed to connect to Blink (attempt %d) — retrying in %d s",
                    attempt,
                    delay,
                )
                await self._report_if_unreachable(failures)

            # Interruptible wait: check _running every second so SIGTERM is
            # responded to promptly even during a long retry interval.
            if not await self._interruptible_wait(delay):
                return False

        return False

    async def _drop_2fa_notice_if_accepted(self, exc: BlinkUnavailable) -> None:
        """No code is wanted any more once Blink has taken one, then failed."""
        if isinstance(exc, BlinkUnavailableAfterCode):
            await self._problems.resolve(TWO_FA_ID)

    async def _report_if_unreachable(self, failures: int) -> None:
        """Say that Blink can't be reached once enough attempts in a row failed."""
        if failures >= UNREACHABLE_AFTER_ATTEMPTS:
            await self._problems.report(BLINK_UNREACHABLE)

    def _backoff_delay(self, failures: int) -> int:
        """Seconds to wait after *failures* earlier failed connection attempts."""
        # The exponent is capped too: an outage lasting days must not build an
        # enormous integer.
        return min(
            self._reconnect_interval * 2 ** min(failures, 10),
            self._max_reconnect_interval,
        )

    async def _reconnect_after_auth_failure(self, exc: Exception) -> bool:
        """Reconnect to Blink after a poll cycle raised an AUTH_FATAL_EXCEPTIONS error.

        Blink's session/token machinery is broken at this point (e.g. an
        expired or rejected refresh token) — every Blink API call this
        cycle and every future cycle would keep failing
        the exact same way, forever, since nothing about retrying the same
        broken refresh changes the outcome. Unlike the *startup* connection
        (_connect_with_retry, called once before the poll loop begins), the
        poll loop otherwise never calls connect() again — so without this,
        a mid-run auth failure silently strands the add-on until someone
        notices and restarts it (this happened in practice: ~11.5 hours of
        identical "Login endpoint failed" retries with no recovery).

        Reuses _connect_with_retry() so 2FA/invalid-credentials/backoff
        behavior stays identical to the startup path. Returns False only
        when _running was cleared (SIGTERM) during the retry wait — the
        caller should stop the poll loop in that case, same as
        _connect_with_retry()'s own contract.
        """
        _LOGGER.warning(
            "Blink session broke mid-run (%s: %s) — reconnecting",
            type(exc).__name__,
            exc,
        )
        self._media_server.extra_status["connected"] = False
        self._health.stop_polling()
        if not await self._connect_with_retry():
            return False
        self._health.start_polling()
        self._media_server.extra_status["connected"] = True
        self._media_server.extra_status["account_id"] = self._downloader.account_id
        return True

    async def _handle_invalid_credentials(self) -> None:
        # Invalid credentials — retrying with the same credentials
        # would trigger Blink's lockout protection. Stop immediately
        # and wait for the add-on to be restarted with fixed credentials.
        _LOGGER.error(
            "Blink authentication failed — invalid credentials. "
            "Fix the username/password in the add-on configuration "
            "and restart. Not retrying to prevent account lockout."
        )
        await self._problems.resolve(TWO_FA_ID)
        self._downloader.auth_state = "error"
        self._downloader.auth_message = (
            "Invalid credentials — fix username/password and restart the add-on."
        )
        while self._running:
            await self._problems.report(INVALID_CREDENTIALS)
            await asyncio.sleep(self._startup_poll_interval)

    async def _interruptible_wait(self, seconds: int) -> bool:
        """Sleep up to *seconds*, checking _running every second.

        Returns False if _running was cleared before the wait completed.
        """
        for _ in range(seconds):
            if not self._running:
                return False
            await asyncio.sleep(1)
        return True

    # ------------------------------------------------------------------
    # Poll cycle
    # ------------------------------------------------------------------

    async def _poll_cycle(self) -> None:
        """One poll: housekeeping, the new clips, then more housekeeping.

        Each housekeeping step goes through ``self._steps``, so one that fails
        is logged and everything after it, downloads included, still runs.
        """
        _LOGGER.debug("Poll cycle started")
        await self._finish_held_clips()
        step = self._steps.run

        refreshed = await step("camera refresh", self._downloader.refresh_camera_state)
        await step("battery check", self._battery_monitor.check_and_alert)
        # Only on fresh readings: stale ones say nothing about a camera now.
        if refreshed:
            await step("camera health check", self._camera_health.check)

        # Archiver runs BEFORE retention, not after: both are independent,
        # uncoordinated age cutoffs racing over the same clip, and retention
        # unconditionally deletes the file *and* the DB row (see below) with
        # nothing left for the archiver to find afterward. Archiving a clip
        # first removes its source file from download_path as a side effect
        # (see ClipArchiver._archive_month), so by the time retention's own
        # filesystem sweep runs moments later, that file is already gone —
        # retention can no longer race it away regardless of how close
        # archive_after_days and retention_days are, as long as archiving is
        # given the chance to run first. Doing this the other way around (as
        # this used to) meant any clip whose retention_days cutoff was
        # reached at or before its archive_after_days cutoff — true of this
        # add-on's own shipped defaults (retention_days=30 <
        # archive_after_days=60) — got permanently deleted before the
        # archiver ever saw it, silently defeating archiving/Drive backup
        # for most of the library. See _warn_if_archive_after_retention
        # for the startup-time warning covering that same misconfiguration.
        archived = await step("archiving", self._archiver.run)
        self._health.beat()
        if archived:
            _LOGGER.info("Archiver moved %d clip(s) into ZIP files", len(archived))
            await step(
                "Google Drive queueing",
                partial(self._queue_archived_for_drive, archived),
            )

        if not self._retention_must_wait(archiving_failed=archived is None):
            await step("retention", self._remove_expired_clips)
        # After the Drive queueing above: a waiting upload keeps its month.
        await step("archive expiry", self._expire_archives)
        # After both, so what they just removed leaves the manifest too.
        await step("clip manifest", self._prune_manifest)

        # A full library pauses downloading and nothing else: the rest of the
        # cycle, the digest and the sensors included, carries on.
        # The downloader asks about the limit again before each clip, so a
        # check that fails here does not let it be overrun.
        downloaded: list[dict[str, Any]] = []
        if not await step("storage limit check", self._pause_downloads_when_full):
            downloaded = await self._download_from_blink()

        # Clips already present on disk get re-linked into the tracker (see
        # BlinkDownloader._download_clip) rather than re-downloaded, which
        # happens whenever the tracker/database falls behind the files under
        # download_path — most commonly after restoring an older HA backup.
        # These are not new content, so they must not trigger notifications,
        # webhooks, or (critically) AI analysis — that would silently re-run
        # and re-bill analysis for clips that were likely already analyzed
        # before the restore.
        new_clips = [c for c in downloaded if not c.get("skipped")]
        rediscovered = len(downloaded) - len(new_clips)
        if rediscovered:
            _LOGGER.info(
                "%d clip(s) already on disk were re-linked into the tracker "
                "without notifications or AI analysis (tracker/database "
                "reset, e.g. after a backup restore)",
                rediscovered,
            )

        self._session_downloads += len(new_clips)

        if new_clips:
            await self._on_clips_downloaded(new_clips)

        # Gradually fill in thumbnails for clips downloaded before
        # download_thumbnails was enabled (or re-imported after a reinstall).
        backfilled = await step(
            "thumbnail backfill",
            partial(self._downloader.backfill_thumbnails, _THUMBNAIL_BACKFILL_BATCH),
        )
        if backfilled:
            _LOGGER.debug("Generated %d missing thumbnail(s)", backfilled)

        await step("daily digest", self._digest.check_and_send)
        await step("disk usage", self._refresh_disk_stats)
        await step("stats file", self._write_stats)
        await step(
            "status sensor",
            lambda: self._publish_status_sensor(
                self._media_server.extra_status["disk"]
            ),
        )
        await step(
            "storage sensors",
            lambda: self._publish_storage_sensors(
                self._media_server.extra_status["disk"]
            ),
        )
        await step("USB drive check", self._check_usb_drives)
        _LOGGER.debug("Poll cycle finished (%d new clip(s))", len(downloaded))

    async def _prune_manifest(self) -> None:
        """Once an hour, drop the manifest's entries of clips that are gone."""
        if not self._config.create_clip_manifest:
            return
        # A library that failed to open cannot say which clips it has.
        if self._config.enable_library_db and not self._db.is_open:
            return
        now = time.monotonic()
        if (
            self._manifest_pruned_at is not None
            and now - self._manifest_pruned_at < _MANIFEST_PRUNE_SECONDS
        ):
            return
        self._manifest_pruned_at = now
        known_ids: set[str] | None = None
        known_paths: set[str] = set()
        if self._config.enable_library_db:
            known_ids = await self._db.get_all_clip_ids()
            known_paths = await self._db.get_all_file_paths()
        gone = await asyncio.to_thread(self._manifest.find_gone, known_ids, known_paths)
        # Back on the event loop, where clips are appended, for the rewrite.
        removed = self._manifest.remove(gone)
        if removed:
            _LOGGER.info("Removed %d deleted clip(s) from the clip manifest", removed)

    async def _refresh_disk_stats(self) -> None:
        """Keep the web UI's Storage card current, new clips or not."""
        self._media_server.extra_status["disk"] = await asyncio.to_thread(
            self._storage.disk_stats
        )

    async def _queue_archived_for_drive(self, archived: list[dict[str, Any]]) -> None:
        """Queue newly archived clips for Google Drive.

        Always: both backup policies cover archived clips (the policy only
        affects whether *regular* clips also get backed up, see
        _handle_downloaded_clip). Enqueueing doesn't require Drive to be
        connected yet: rows sit "pending" until the user eventually connects,
        so nothing archived is ever missed.
        """
        for clip in archived:
            await self._gdrive_queue.enqueue(clip)

    def _retention_must_wait(self, *, archiving_failed: bool) -> bool:
        """Whether retention holds off because clips were to be archived first.

        Retention deletes for good, so when clips become old enough to archive
        before they expire, it does not run on a poll whose archiving failed.
        """
        wait = (
            archiving_failed
            and self._config.archive_enabled
            and self._config.archive_after_days < self._config.retention_days
        )
        if wait and not self._retention_held:
            _LOGGER.warning(
                "Retention is paused until archiving works again, so that no "
                "clip is deleted before it has been archived"
            )
        self._retention_held = wait
        return wait

    async def _remove_expired_clips(self) -> None:
        """Delete expired clips and their library rows."""
        deleted_paths = await self._apply_retention()
        if not deleted_paths:
            return
        _LOGGER.info("Retention removed %d file(s)", len(deleted_paths))
        if self._config.enable_library_db:
            # apply_retention_policy_paths() only touches the filesystem —
            # without this, a deleted clip's row (and its tags/analysis
            # results) would linger in the DB forever, pointing at a file that
            # no longer exists.
            for path in deleted_paths:
                await self._db.delete_clip_by_path(str(path))

    async def _expire_archives(self) -> None:
        """Delete the monthly ZIPs past the age limit set on the Storage tab."""
        await self._archiver.remove_expired_archives(
            load_retention_days(), self._protection.archived_clips
        )

    async def _apply_retention(self) -> list[Path]:
        """Delete expired clips, telling storage which files are the add-on's."""
        records: list[dict[str, Any]] = []
        if self._config.enable_library_db and self._config.retention_days:
            records = await self._db.get_recorded_clip_times(IMPORTED_CLIP_ID_PREFIX)
        keep: set[str] = set()
        if self._config.retention_days:
            keep = await self._protection.protected_paths()
            keep |= self._archiver.unarchived_paths
        return await asyncio.to_thread(
            self._storage.apply_retention_policy_paths,
            {str(r["file_path"]): str(r["timestamp"]) for r in records},
            {str(r["camera"]) for r in records}
            | set(self._downloader.list_camera_names()),
            keep,
            {str(r["file_path"]) for r in records if r.get("archived")},
        )

    def _sign_in_callbacks(
        self,
    ) -> tuple[Callable[[str], int], Callable[[], bool], Callable[[], dict]]:
        """What the web UI's 2FA popup calls: Blink's own, or the CI stand-ins."""
        if self._e2e_fixtures is not None:
            auth = self._e2e_fixtures.auth
            return auth.submit_two_fa, auth.request_new_code, auth.status
        downloader = self._downloader
        return (
            downloader.submit_two_fa_code,
            downloader.request_new_two_fa_code,
            lambda: {
                "state": downloader.auth_state,
                "message": downloader.auth_message,
                "two_fa_result_seq": downloader.two_fa_result_seq,
                "two_fa_result_ok": downloader.two_fa_result_ok,
                "two_fa_prompt": downloader.two_fa_prompt,
            },
        )

    def _build_protection(self, config: AppConfig) -> ClipProtection:
        """What retention and the storage limit must not delete."""
        delete_oldest = config.storage_full_action == DELETE_OLDEST
        if delete_oldest and not config.enable_library_db:
            _LOGGER.warning(
                "storage_full_action: delete_oldest needs the clip library "
                "(enable_library_db), so nothing is deleted at the storage limit"
            )
        return ClipProtection(
            self._db,
            self._storage,
            keep_suspicious=config.retention_keep_suspicious,
            delete_oldest=delete_oldest,
            library=config.enable_library_db,
            upload_waiting=self._drive_upload_possible,
            held_paths=self._held_paths,
            cameras=self._downloader.list_camera_names,
        )

    def _drive_upload_possible(self) -> bool:
        """Whether a queued Google Drive upload can still happen.

        A disconnected account never will, so its queued clips are not kept
        for it.
        """
        return (
            self._gdrive_client.connected or self._gdrive_client.needs_reauthorization
        )

    def _held_paths(self) -> list[str]:
        """The files of clips downloaded but not handed over yet."""
        return [str(h.clip.get("path") or "") for h in self._tracker.held_clips()]

    async def _download_from_blink(self) -> list[dict[str, Any]]:
        """Fetch new clips from Blink's cloud and, if enabled, the Sync Module."""
        downloaded = await self._downloader.download_new_clips()
        retries = self._downloader.download_retry_status()
        self._media_server.extra_status["download_retries"] = retries
        await self._announce_quiet_feed(retries.get("quiet_hours"))

        # Augment with clips from the Sync Module's USB local storage.
        if self._config.download_local_storage:
            local_clips = await self._downloader.download_local_storage_clips()
            downloaded = [*downloaded, *local_clips]
        return downloaded

    async def _pause_downloads_when_full(self) -> bool:
        """Whether the storage limit stops this cycle's downloads.

        With storage_full_action delete_oldest, old clips are deleted first.
        Home Assistant is told once when the folder fills up, and the notice
        is taken down once there is room again. A notice that could not be
        sent or taken down is tried again on the next cycle.
        """
        if not await self._protection.is_full():
            await self._clear_storage_full_notice()
            return False

        new_episode = not self._storage_full
        if new_episode:
            self._storage_full = True
            self._storage_full_notified = False
        if not self._storage_full_notified:
            message = await self._storage_full_message()
            if new_episode:
                _LOGGER.warning(message)
            # announce, not notify: downloading has stopped until someone acts,
            # and it is said once, so notify_ha does not silence it.
            self._storage_full_notified = await self._notifier.announce(
                message,
                title="Blink Downloader: Storage Full",
                notification_id=_STORAGE_FULL_NOTIFICATION_ID,
            )
        return True

    async def _clear_storage_full_notice(self) -> None:
        """Take the "storage full" notice down once the folder has room again."""
        if self._storage_full is False:
            return
        # Deleting the oldest clips keeps usage just under the limit, so
        # there is no margin to wait for.
        share = 1.0 if self._protection.deletes_oldest else _STORAGE_FULL_OVER_BELOW
        if self._storage_full and not await asyncio.to_thread(
            self._storage.is_below_quota_share, share
        ):
            return
        if await self._notifier.dismiss(_STORAGE_FULL_NOTIFICATION_ID):
            if self._storage_full:
                _LOGGER.info("The download folder has room again")
            self._storage_full = False

    async def _storage_full_message(self) -> str:
        """Say what fills the folder, clips or archives, and how to make room."""
        used = await asyncio.to_thread(self._storage.used_bytes)
        archives = await asyncio.to_thread(self._storage.bytes_in, self._archive_dir)
        message = (
            "The download folder has reached its storage limit of "
            f"{_format_size(self._storage.quota_bytes)}. New clips are not "
            "downloaded while it is at the limit. In use: "
            f"{_format_size(max(used - archives, 0))} "
            f"of clips and other files, {_format_size(archives)} of monthly "
            "archives. "
        )
        protected = (await self._protection.summary())["protected"]
        if protected["count"]:
            message += (
                f"{protected['count']} clip(s) using "
                f"{_format_size(protected['bytes'])} are protected from cleanup "
                "(see the Storage tab). "
            )
        if self._protection.deletes_oldest:
            message += "Deleting the oldest unprotected clips cannot make enough room. "
        return message + (
            "To make room, delete clips in the Library or lower retention_days, "
            "delete whole monthly archives or set an archive age limit on the "
            "Storage tab (deleting single archived clips frees no space), or "
            "raise max_storage_gb in the add-on configuration."
        )

    async def _check_usb_drives(self) -> None:
        """Report how full the Sync Module USB drives are, where Blink says.

        On a Sync Module that does not report it there is no reading, so
        nothing is published or announced. A notice that could not be sent or
        taken down is tried again on the next cycle.
        """
        await self._downloader.check_usb_drives()
        await self._ha_entities.publish_usb_storage(self._downloader.usb_drive_usage())
        for warning in self._downloader.usb_drive_warnings():
            state = "full" if warning.usage.full else f"{warning.usage.percent}% full"
            # announce, not notify: a full drive loses recordings, and it is
            # said once, so notify_ha does not silence it.
            if await self._notifier.announce(
                f"The USB drive in Blink sync module {warning.sync_name!r} is "
                f"{state}. Blink may not save new clips to a full drive. Free "
                "up space or format the drive in the Blink app.",
                title="Blink Downloader: USB Drive Filling Up",
                notification_id=f"{_USB_DRIVE_NOTIFICATION_ID}_{warning.sync_id}",
            ):
                _LOGGER.warning(
                    "The USB drive in sync module %r is %s", warning.sync_name, state
                )
                self._downloader.usb_drive_warning_sent(warning)
        for sync_id in self._downloader.usb_drive_ended_warnings():
            if await self._notifier.dismiss(f"{_USB_DRIVE_NOTIFICATION_ID}_{sync_id}"):
                self._downloader.usb_drive_warning_dismissed(sync_id)

    async def _publish_status_sensor(self, disk: dict[str, Any]) -> None:
        """Write ``sensor.blink_downloader_status``, the lifetime clip count.

        Written at startup, after downloads and once per poll cycle: a state
        set through the REST API is gone when Home Assistant restarts.
        """
        total = self._tracker.stats.get("total_downloaded", 0)
        attributes = {
            "friendly_name": "Blink Clip Downloader",
            "unit_of_measurement": "clips",
            "total_downloaded": total,
            "session_downloads": self._session_downloads,
            "used_mb": disk.get("used_mb", 0),
            "free_gb": disk.get("free_gb", 0),
        }
        if self._tracker.last_download:
            attributes["last_download"] = self._tracker.last_download
        await self._notifier.update_sensor(
            "sensor.blink_downloader_status", str(total), attributes
        )

    async def _publish_storage_sensors(self, disk: dict[str, Any]) -> None:
        """Write the local/cloud storage percentage sensors to HA.

        Runs last in a poll cycle so a Supervisor or Drive hiccup here can
        only ever cost the sensors themselves, never the download work that
        came before it. Both writes are best-effort inside
        :class:`HAEntityPublisher`; only the queue-count lookup below can
        actually raise, and it is a plain local database query.
        """
        await self._ha_entities.publish_local_storage(disk)
        connected = self._gdrive_client.connected
        await self._ha_entities.publish_cloud_storage(
            provider="google_drive" if self._gdrive_client.is_configured else "none",
            configured=self._gdrive_client.is_configured,
            connected=connected,
            # Skipped entirely when not connected: there is nothing to ask,
            # and get_quota() would spend a token refresh finding that out.
            quota=await self._gdrive_client.get_quota() if connected else None,
            queue=await self._gdrive_queue.get_queue_status(),
        )

    async def _on_clips_downloaded(self, clips: list[dict[str, Any]]) -> None:
        """Post-download: notifications, events, manifest, webhook, sensor."""
        cameras = sorted({c["camera"] for c in clips})
        count = len(clips)
        message = f"Downloaded {count} clip(s) from: {', '.join(cameras)}"
        _LOGGER.info(message)

        await self._notifier.notify(message)

        skipped = self._backlog_to_skip(clips)
        if skipped:
            _LOGGER.info(
                "%d older clip(s) arrived together (backlog catch-up or first "
                "run): auto-analyzing only the %d most recent of them. The "
                "other %d are in the library, counted as skipped on the AI "
                "tab, and analyzable with Analyze Now.",
                len(skipped) + _MAX_AUTO_ANALYZE_BACKLOG,
                _MAX_AUTO_ANALYZE_BACKLOG,
                len(skipped),
            )
        skipped_ids = {c.get("id") for c in skipped}

        # Before anything is queued for analysis, and oldest first, so that
        # each clip is scored against what came before it.
        await self._record_baselines(clips)

        for clip in clips:
            analyze = clip.get("id") not in skipped_ids
            await self._handle_downloaded_clip(clip, analyze=analyze)
            self._health.beat()

        disk = await asyncio.to_thread(self._storage.disk_stats)
        last_dl = datetime.now(UTC).isoformat()
        self._tracker.set_last_download(last_dl)
        self._save_tracker()
        self._media_server.extra_status["last_download"] = last_dl
        # Keep disk stats fresh so the Storage card in the web UI is accurate.
        self._media_server.extra_status["disk"] = disk
        await self._publish_status_sensor(disk)

    def _backlog_to_skip(self, clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The old clips of a batch to leave out of automatic analysis.

        A clip with an unreadable timestamp counts as new: analyzing one too
        many is better than missing one.
        """
        if not self._analysis_queue:
            return []
        cutoff = datetime.now(UTC) - (
            _ANALYZE_ALL_WITHIN + timedelta(seconds=self._config.poll_interval)
        )
        backlog: list[tuple[datetime, dict[str, Any]]] = []
        for clip in clips:
            recorded = _recorded_at(clip)
            # Clips that are never auto-analyzed take no place in the limit.
            if recorded and recorded < cutoff and self._wants_analysis(clip, True):
                backlog.append((recorded, clip))
        backlog.sort(key=lambda item: item[0])
        return [clip for _, clip in backlog[:-_MAX_AUTO_ANALYZE_BACKLOG]]

    async def _record_baselines(self, clips: list[dict[str, Any]]) -> None:
        """Add new clips to their cameras' behavior baselines, so anomaly
        scoring improves over time whether or not AI analysis is enabled."""
        if not self._config.enable_library_db:
            return
        for clip in sorted(clips, key=lambda c: str(c.get("timestamp") or "")):
            try:
                await self._db.record_clip_baseline(
                    camera=str(clip.get("camera") or ""),
                    hour=local_hour(str(clip.get("timestamp") or "")),
                    duration=float(clip.get("duration") or 0),
                    clip_id=str(clip.get("id") or ""),
                    day=local_day(str(clip.get("timestamp") or "")),
                )
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug(
                    "Could not record behavior baseline for clip %s: %s",
                    clip.get("id"),
                    exc,
                )

    async def _handle_downloaded_clip(
        self, clip: dict[str, Any], analyze: bool = True
    ) -> None:
        """Hand one downloaded clip over, without letting it affect the next.

        A clip a step failed for stays held by the tracker, and the rest of
        its steps are tried again on the next poll.
        """
        clip_id = str(clip.get("id") or "")
        # Noted before announcing: better to miss an announcement in a crash
        # than to make one twice.
        if self._tracker.mark_announced(clip_id, analyze):
            self._save_tracker()

        problem: Exception | None = None
        try:
            # First, as queueing needs the library row; a no-op when the
            # download already added it.
            await self._add_to_library(clip)
        except Exception as exc:  # noqa: BLE001
            problem = exc
        try:
            await self._announce_and_queue(clip, analyze)
        except Exception as exc:  # noqa: BLE001
            problem = problem or exc

        if problem is None:
            self._tracker.release_held(clip_id)
        else:
            _LOGGER.warning(
                "Could not finish processing clip %s, will try again on the "
                "next poll: %s",
                loggable(clip_id),
                problem,
            )

    async def _add_to_library(self, clip: dict[str, Any]) -> None:
        if self._config.enable_library_db:
            await self._db.add_clip(clip)

    def _wants_analysis(self, clip: dict[str, Any], analyze: bool) -> bool:
        """Whether *clip* goes to the automatic analysis queue.

        analyze=False is for backlog clips beyond _MAX_AUTO_ANALYZE_BACKLOG (see
        _backlog_to_skip): still downloaded, notified, and stored
        normally, just not queued for (paid) AI analysis. source="liveview"
        clips are excluded the same way regardless of the backlog limit:
        they're recordings of a session the user was already watching live,
        so an automatic analysis would just spend tokens summarizing
        something already seen firsthand. This only affects the automatic
        queue: media_server/ai.py's _handle_ai_analyze_now ("Analyze Now" on
        the clip modal) is a separate, unconditional path and still works
        for these clips on request.
        """
        return (
            analyze
            and clip.get("source") != "liveview"
            and not self._auto_analysis_disabled_for(str(clip.get("camera") or ""))
        )

    async def _finish_held_clips(self) -> None:
        """Hand over clips an earlier poll downloaded but could not finish.

        Never raises: whatever is wrong here must not stop new downloads.
        """
        try:
            await self._hand_over_held_clips()
        except Exception:
            _LOGGER.exception("Could not finish processing earlier downloads")

    async def _hand_over_held_clips(self) -> None:
        held = self._tracker.held_clips()
        if not held:
            return
        on_disk = await asyncio.to_thread(
            lambda: [Path(str(h.clip.get("path") or "")).is_file() for h in held]
        )
        missed: list[dict[str, Any]] = []
        unfinished = []
        for item, present in zip(held, on_disk):
            if not present:
                # Deleted by the user or by retention: nothing left to do.
                self._tracker.release_held(str(item.clip.get("id") or ""))
            elif item.announced:
                unfinished.append(item)
            else:
                missed.append(item.clip)

        if missed:
            self._session_downloads += len(missed)
            await self._on_clips_downloaded(missed)

        failures: list[Exception] = []
        for item in unfinished:
            try:
                await self._queue_held_clip(item.clip, item.analyze)
            except Exception as exc:  # noqa: BLE001
                failures.append(exc)
            else:
                self._tracker.release_held(str(item.clip.get("id") or ""))
        if failures:
            _LOGGER.warning(
                "%d downloaded clip(s) still could not be added to the library "
                "or queued, will try again on the next poll: %s",
                len(failures),
                failures[0],
            )
        self._save_tracker()

    async def _queue_held_clip(self, clip: dict[str, Any], analyze: bool) -> None:
        """The steps of an announced clip that are safe to repeat."""
        await self._add_to_library(clip)
        await self._queue_for_analysis(clip, analyze)
        if self._gdrive_client.backup_policy == "all_clips":
            await self._gdrive_queue.enqueue(clip)

    async def _queue_for_analysis(self, clip: dict[str, Any], analyze: bool) -> None:
        """Queue a clip for automatic analysis, or note that the backlog limit
        left it out. Safe to repeat.
        """
        if not self._analysis_queue or not self._wants_analysis(clip, True):
            return
        if analyze:
            await self._analysis_queue.enqueue(clip)
        else:
            await self._analysis_queue.skip(clip)

    async def _record_held_clips(self) -> None:
        """Add the library rows of clips still waiting to be handed over."""
        for item in self._tracker.held_clips():
            if await asyncio.to_thread(Path(str(item.clip.get("path"))).is_file):
                try:
                    await self._db.add_clip(item.clip)
                except Exception as exc:  # noqa: BLE001
                    _LOGGER.warning("Could not add a downloaded clip: %s", exc)

    def _save_tracker(self) -> None:
        try:
            self._tracker.save()
        except OSError as exc:
            _LOGGER.warning("Could not save the download tracker: %s", exc)

    async def _announce_and_queue(self, clip: dict[str, Any], analyze: bool) -> None:
        if self._config.create_clip_manifest:
            self._manifest.append(clip)

        await self._notifier.fire_event(
            "blink_clip_downloaded",
            {
                "clip_id": clip.get("id"),
                "camera": clip.get("camera"),
                "path": clip.get("path"),
                "timestamp": clip.get("timestamp"),
                "size_bytes": clip.get("size_bytes", 0),
                "duration": clip.get("duration"),
                "source": clip.get("source"),
            },
        )
        await self._notifier.call_webhook(clip)

        await self._queue_for_analysis(clip, analyze)

        # Regular (not-yet-archived) clips only get backed up under the
        # "all_clips" policy — "archived_only" clips are enqueued later by
        # _poll_cycle once archiver.py archives them. Deliberately *not*
        # gated on `analyze`/the AI backlog limit above — that gate exists
        # to cap paid, per-token AI usage, which doesn't apply to Drive
        # uploads, so reusing it would silently skip legitimate backlog
        # clips from ever being backed up.
        if self._gdrive_client.backup_policy == "all_clips":
            await self._gdrive_queue.enqueue(clip)

    # ------------------------------------------------------------------
    # Fast-poll mode (triggered by HA motion events)
    # ------------------------------------------------------------------

    def _on_blink_motion(self, camera_name: str) -> None:
        """Called by HAEventWatcher when a Blink motion sensor fires."""
        self._fast_poll_until = time.monotonic() + self._config.fast_poll_duration
        _LOGGER.info(
            "Motion on %r — fast-poll mode active for %ds",
            camera_name,
            self._config.fast_poll_duration,
        )

    def _on_blink_motion_cleared(self, camera_name: str) -> None:
        """Called when a Blink motion sensor clears.

        Schedules a download poll after *post_motion_delay* seconds to give
        Blink time to encode and upload the clip before we try to fetch it.
        """
        delay = self._config.post_motion_delay
        _LOGGER.info(
            "Motion cleared on %r — will poll for new clip in %ds",
            camera_name,
            delay,
        )
        try:
            loop = self._loop or asyncio.get_running_loop()
        except RuntimeError:
            _LOGGER.debug(
                "No running event loop available to schedule post-motion delay"
            )
            return
        self._loop = loop
        loop.call_later(delay, self._activate_fast_poll)

    def _activate_fast_poll(self) -> None:
        """Activate fast-poll mode for one cycle (used by post-motion timer)."""
        self._fast_poll_until = time.monotonic() + self._config.fast_poll_duration
        _LOGGER.debug("Post-motion delay elapsed — fast-poll mode activated")

    def _trigger_immediate_download(self) -> None:
        """Called by the media server's Sync Now button."""
        self._fast_poll_until = time.monotonic() + 30
        _LOGGER.info("Immediate download triggered via web UI")

    # ------------------------------------------------------------------
    # Wait / trigger helpers
    # ------------------------------------------------------------------

    async def _wait_with_trigger_check(self) -> None:
        """Wait for the next poll, honouring fast-poll mode and trigger files."""
        in_fast_mode = time.monotonic() < self._fast_poll_until
        interval = (
            self._config.fast_poll_interval
            if in_fast_mode
            else self._config.poll_interval
        )

        if in_fast_mode:
            _LOGGER.debug("Fast-poll mode: next poll in %ds", interval)

        remaining = interval
        while remaining > 0 and self._running:
            if TRIGGER_FILE.exists():
                try:
                    TRIGGER_FILE.unlink()
                except OSError:
                    # Already removed by someone else; the poll still goes ahead.
                    pass
                _LOGGER.info("Manual trigger detected — polling now")
                return
            await asyncio.sleep(min(5, remaining))
            remaining -= 5
            self._health.beat()

            # Re-check fast-poll; could have been activated mid-sleep.
            if time.monotonic() < self._fast_poll_until and not in_fast_mode:
                return

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    async def _write_stats(self) -> None:
        """Write the stats file, off the event loop.

        ``disk_stats()`` walks every file under download_path when its running
        total is due for a recount, which is not something to run inline while
        the web UI and Live View are served from the same loop.
        """
        await asyncio.to_thread(self._write_stats_sync)

    def _write_stats_sync(self) -> None:
        payload: dict[str, Any] = {
            "last_poll": datetime.now(UTC).isoformat(),
            "session_downloads": self._session_downloads,
            **self._tracker.stats,
            # The poll's own reading, taken just before this step.
            "disk": self._media_server.extra_status.get("disk")
            or self._storage.disk_stats(),
        }
        try:
            write_atomic(STATS_FILE, json.dumps(payload, indent=2))
        except OSError as exc:
            _LOGGER.warning("Could not write stats file: %s", exc)

    async def _reimport_library_in_turn(self) -> None:
        """Run :meth:`_reimport_library`, one run at a time.

        So the run after sign-in cannot import a clip the first one has yet to
        migrate.
        """
        async with self._import_lock:
            await self._reimport_library()

    async def _reimport_library(self) -> None:
        # Before the scan below: a clip downloaded just before a restart and
        # not yet in the library would otherwise be imported a second time,
        # under a made-up ID.
        await self._record_held_clips()
        # Must run before import_existing_clips below: that function
        # reconstructs untracked clip *files* with synthetic IDs and none
        # of a clip's original metadata, so migrating any pre-5.0.0 SQLite
        # data first means those clips already exist with their real data
        # by the time the filesystem rescan checks which paths are already
        # known, and correctly skips them instead of creating a lossy
        # duplicate. See sqlite_migration.py for why this exists at all.
        await migrate_legacy_sqlite(self._db)
        # Whatever put files here without the add-on (a restore, a copy) is
        # what this scan looks for, so the storage total is counted again too.
        self._storage.forget_total()
        imported = await import_existing_clips(
            self._db, self._config.download_path, await self._own_file_check()
        )
        if imported:
            _LOGGER.info("Library re-import: added %d pre-existing clip(s)", imported)
        # After the scan, not before: a restored clip's path is already known
        # to it, so the scan leaves it alone and only this notices its video.
        reunited = await reconcile_restored_media(self._db)
        if reunited:
            _LOGGER.info(
                "Library re-import: %d restored clip(s) have their video again",
                reunited,
            )

    async def _own_file_check(self) -> Callable[[Path], bool]:
        """Tells a clip file this add-on wrote from anyone else's video."""
        records = await self._db.get_recorded_clip_times(IMPORTED_CLIP_ID_PREFIX)
        # Old names too: a renamed camera's earlier clips carry them.
        cameras = {str(r["camera"]) for r in records}.union(
            self._downloader.list_camera_names(), self._camera_name_aliases
        )
        return partial(self._storage.wrote, cameras=cameras)

    async def _not_own_files(self) -> set[str]:
        """Library entries whose files must be left where they are."""
        return await unrecognised_imports(self._db, await self._own_file_check())

    async def _backfill_clip_durations(self) -> None:
        """One-time-per-clip catch-up for duration=0 rows already in the DB.

        Covers clips downloaded before probe_clip_duration existed, and any
        the Blink API never gave a real value for in the first place (see
        downloader.py's _download_clip) — both cases are already handled
        going forward for new downloads; this is only for clips that were
        already stored with duration=0 by the time this add-on updated.
        Self-limiting: a clip successfully backfilled here has a real
        duration from then on, so it's never selected again on a later
        startup. Runs as a background task, same non-blocking reasoning as
        _reimport_library — a large library means a lot of ffprobe calls.
        """
        candidates = await self._db.get_clips_missing_duration()
        if not candidates:
            return
        backfilled = 0
        for clip in candidates:
            file_path = Path(clip["file_path"])
            if not file_path.is_file():
                continue
            duration = await probe_clip_duration(file_path)
            if duration > 0 and await self._db.update_clip_duration(
                clip["id"], duration
            ):
                backfilled += 1
        if backfilled:
            _LOGGER.info(
                "Duration backfill: fixed %d of %d clip(s) with no known duration",
                backfilled,
                len(candidates),
            )

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------

    def _handle_shutdown(self) -> None:
        _LOGGER.info("Shutdown signal received")
        self._running = False
        self._downloader.cancel_two_fa_wait()

    async def _shutdown_step(self, name: str, coro) -> None:
        # Each cleanup step is isolated so one failure (e.g. media_server.stop()
        # raising) can't skip the rest — in particular db.close() and
        # tracker.save() must always run or we risk a corrupt DB handle or a
        # lost session count on the next start.
        try:
            await coro
        except Exception:
            _LOGGER.exception("Error during shutdown step %r", name)

    async def _shutdown(self) -> None:
        _LOGGER.info("Shutting down gracefully …")

        # Cancel background tasks.
        for task in self._bg_tasks:
            task.cancel()
        if self._bg_tasks:
            await asyncio.gather(*self._bg_tasks, return_exceptions=True)

        self._health.stop_polling()
        await self._shutdown_step("media_server.stop", self._media_server.stop())
        if self._health_runner is not None:
            await self._shutdown_step(
                "health_listener.stop", self._health_runner.cleanup()
            )
        await self._shutdown_step("event_watcher.stop", self._event_watcher.stop())
        self._gdrive_queue.stop()
        await self._shutdown_step("gdrive_client.close", self._gdrive_client.close())
        if self._analysis_queue:
            self._analysis_queue.stop()
        # Must run before downloader.disconnect() below: a session's
        # teardown makes one more API call (blinkpy's BlinkLiveStream.poll()
        # finally block) over the *shared* aiohttp session that disconnect()
        # closes — closing live_view first means that call still succeeds.
        self._live_view.stop()
        await self._shutdown_step("live_view.close", self._live_view.close())
        if self._analyzer:
            await self._shutdown_step("analyzer.close", self._analyzer.close())
            if self._analyzer.escalation_analyzer is not None:
                await self._shutdown_step(
                    "analyzer.escalation.close",
                    self._analyzer.escalation_analyzer.close(),
                )
        if self._alert_dispatcher:
            await self._shutdown_step(
                "alert_dispatcher.close", self._alert_dispatcher.close()
            )
        await self._shutdown_step("camera_entities.stop", self._camera_entities.stop())
        await self._shutdown_step("people_client.close", self._people_client.close())
        await self._shutdown_step(
            "downloader.disconnect", self._downloader.disconnect()
        )
        await self._shutdown_step("notifier.close", self._notifier.close())
        await self._shutdown_step(
            "ha_config_writer.close", self._ha_config_writer.close()
        )
        await self._shutdown_step("db.close", self._db.close())
        try:
            self._tracker.save()
        except Exception:
            _LOGGER.exception("Error during shutdown step 'tracker.save'")

        _LOGGER.info(
            "Blink Clip Downloader stopped. Session downloads: %d",
            self._session_downloads,
        )
