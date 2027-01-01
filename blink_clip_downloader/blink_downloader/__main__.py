"""Entry point: `python3 -m blink_downloader`."""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

from .app import BlinkClipDownloaderApp
from .config import AppConfig, load_config
from .removed_options import carry_over_removed_options


class _HuggingFaceRequestFilter(logging.Filter):
    """Drops httpx's per-request lines for huggingface.co.

    Bringing up the optional vision pipeline's transformers models emits
    roughly thirty of these back to back — the Hub revalidating each
    cached config file, every one a 307/302 redirect to a CDN followed by
    a 200. That is normal, successful behaviour (the models themselves are
    already cached under HF_HOME; only the small metadata files are
    re-checked), but it reads like a wall of errors and buries the
    add-on's own startup lines between the two "model ready" messages.

    Only these are dropped: httpx stays at INFO otherwise, because its one
    concise line per AI-provider request is genuinely useful.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return "huggingface.co" not in record.getMessage()


# Module-level singleton so repeated _setup_logging() calls cannot stack
# duplicate copies of it (Logger.addFilter ignores one already attached).
_HF_REQUEST_FILTER = _HuggingFaceRequestFilter()


def _setup_logging(level: str) -> None:
    numeric = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        level=numeric,
        stream=sys.stdout,
        force=True,
    )
    # Suppress chatty third-party loggers at INFO level.
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    logging.getLogger("aiohttp.client").setLevel(logging.WARNING)
    logging.getLogger("blinkpy.helpers.util").setLevel(logging.WARNING)
    # blinkpy logs the raw response of Blink's own cloud "camera/usage" API
    # (id/name/lv_seconds/clip_seconds per camera) at INFO on every connect
    # (setup_camera_list() -> request_camera_usage()) -- it only ever reads
    # name/id back out of that response, and this add-on reads none of it.
    # The numbers are cumulative footage-seconds toward Blink's own cloud
    # plan, not a clip-count/activity signal, and the endpoint silently
    # omits Mini/Doorbell-type cameras entirely -- so a genuinely busy
    # camera can show near-zero "usage" while an idle one shows a lot. Easy
    # to misread as a bug; it's just Blink's own data, verbatim, and not
    # something a user can act on.
    logging.getLogger("blinkpy.blinkpy").setLevel(logging.WARNING)
    # At DEBUG level specifically, the openai SDK logs the entire outgoing
    # request body — including every frame's full base64 image data and
    # the complete prompt text — on every single analysis call, and
    # httpcore logs raw per-byte connection/TLS/header tracing underneath
    # it. Together these dwarf this add-on's own debug output (the
    # per-clip "Vision pipeline result" / "Car-zone check" / "Motion-
    # trajectory hint" lines in analyzer/ and vision/), making a debug-mode
    # log effectively unreadable without adding anything a user
    # troubleshooting *this add-on's* behavior can act on. Capped at
    # WARNING (rather than removed) so a genuine SDK-level problem —
    # retries, deprecation notices — still surfaces. httpx keeps its level,
    # since its own contribution is a single concise INFO line per request
    # ("HTTP Request: POST ... 200 OK") that's actually useful; only its
    # model-cache traffic is filtered out, see below.
    logging.getLogger("openai").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    # matplotlib logs its font-cache setup at DEBUG once per process
    # (triggered by the first YOLO/object-detection import) — a one-time
    # startup detail, not per-clip signal, so it's noise the same way.
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    # See _HuggingFaceRequestFilter above: the model cache's own HTTP
    # chatter, not this add-on's.
    logging.getLogger("httpx").addFilter(_HF_REQUEST_FILTER)
    logging.getLogger("huggingface_hub").setLevel(logging.WARNING)


# Where the AI tab's moondream install lands — the same directory as
# media_server/ai.py's _MOONDREAM_PACKAGES_DIR.
_MOONDREAM_PACKAGES_DIR = Path("/data/moondream_packages")


def main() -> None:
    # Add the persistent moondream packages dir so a moondream install
    # performed via the web UI survives container restarts.  Must run before
    # BlinkClipDownloaderApp is constructed (moondream is imported lazily).
    # Last, so it only supplies what the image lacks: what is in there was
    # built for whichever release installed it, and put first it replaced the
    # image's own numpy, torch and Pillow (BCD-324).
    pkg = str(_MOONDREAM_PACKAGES_DIR)
    if _MOONDREAM_PACKAGES_DIR.exists() and pkg not in sys.path:
        sys.path.append(pkg)

    # Bootstrap minimal logging so any startup error is visible in the HA log.
    logging.basicConfig(
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        level=logging.INFO,
        stream=sys.stdout,
        force=True,
    )
    _logger = logging.getLogger(__name__)

    config: AppConfig
    try:
        config = load_config()
        _setup_logging(config.log_level)
    except Exception as exc:
        # Do NOT call sys.exit() — the process must stay alive so the web
        # server can start and HA ingress remains reachable.  The app will run
        # in web-only mode and display the error on the Status tab.
        _logger.exception("Configuration error — starting in web-only mode")
        # Empty-string placeholders, not credentials (web-only fallback).
        # (str(exc) hoisted off the nosec line: bandit checks nosec comments
        # per AST node, and a second call node on the same line triggers a
        # spurious "nosec unused" warning.)
        startup_error = str(exc)
        config = AppConfig(username="", password="", startup_error=startup_error)  # nosec B106
    else:
        config = asyncio.run(carry_over_removed_options(config))

    app = BlinkClipDownloaderApp(config)
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        # Ctrl-C is a normal way to stop; run() has already shut down.
        pass


if __name__ == "__main__":
    main()
