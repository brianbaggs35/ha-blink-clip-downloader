"""Carry a saved setting that a release removed over to what replaced it.

Supervisor keeps what a user saved after an option leaves the add-on's schema,
but leaves it out of ``/data/options.json``, so reading the file cannot show
it. It is still in the saved options Supervisor reports to the add-on about
itself, so it is read from there, turned into the current settings, and the
saved options are written back without it. Any add-on may call these two
``/addons/self`` endpoints; no extra permission is needed.

The saved options hold passwords and API keys: nothing read here is ever
logged except the removed option's own value.
"""

from __future__ import annotations

import dataclasses
import logging
from typing import Any

import aiohttp

from .config import AppConfig
from .log_text import loggable

_LOGGER = logging.getLogger(__name__)

# Internal HA Supervisor API on the isolated `hassio` Docker network — not
# exposed externally and does not terminate TLS, so http:// is correct here.
_SUPERVISOR = "http://supervisor"  # NOSONAR
# Start-up waits on this, so it is short.
_TIMEOUT = aiohttp.ClientTimeout(total=10)

#: Removed in 6.3.0: the OpenAI-only forerunner of the ai_escalation_* options.
_ESCALATION_MODEL = "openai_escalation_model"


async def carry_over_removed_options(
    config: AppConfig, base_url: str = _SUPERVISOR
) -> AppConfig:
    """Convert a removed option that is still saved, and return the config to run.

    ``openai_escalation_model`` turned escalation on for the ``openai``
    provider unless ``ai_escalation_enabled`` was already on, and still does
    here; someone who has turned that on keeps what they chose. The saved
    option is then removed. If the saved settings cannot be rewritten the
    conversion still applies to this run, and is tried again at the next one.
    """
    if not config.supervisor_token:
        return config
    headers = {"Authorization": f"Bearer {config.supervisor_token}"}
    async with aiohttp.ClientSession(headers=headers, timeout=_TIMEOUT) as session:
        saved = await _saved_options(session, base_url)
        if _ESCALATION_MODEL not in saved:
            return config
        model = str(saved.pop(_ESCALATION_MODEL) or "").strip()
        if (
            model
            and config.ai_provider == "openai"
            and not config.ai_escalation_enabled
        ):
            chosen: dict[str, Any] = {
                "ai_escalation_enabled": True,
                "ai_escalation_provider": "openai",
                "ai_escalation_model": model,
            }
            saved.update(chosen)
            config = dataclasses.replace(config, **chosen)
            _LOGGER.warning(
                "%s has been removed: escalation now uses ai_escalation_enabled, "
                "ai_escalation_provider openai and ai_escalation_model %s",
                _ESCALATION_MODEL,
                loggable(model),
            )
        await _save_options(session, base_url, saved)
    return config


async def _saved_options(
    session: aiohttp.ClientSession, base_url: str
) -> dict[str, Any]:
    """The options Supervisor has saved for this add-on; empty if unreadable."""
    try:
        async with session.get(f"{base_url}/addons/self/info") as response:
            response.raise_for_status()
            options = (await response.json())["data"]["options"]
        return dict(options)
    except (aiohttp.ClientError, TimeoutError, KeyError, TypeError, ValueError) as exc:
        # The class only: an error's text could repeat what was in the reply.
        _LOGGER.warning(
            "Could not check the saved settings for removed options (%s)",
            type(exc).__name__,
        )
        return {}


async def _save_options(
    session: aiohttp.ClientSession, base_url: str, options: dict[str, Any]
) -> None:
    """Replace the saved options, as saving the Configuration tab does."""
    try:
        async with session.post(
            f"{base_url}/addons/self/options", json={"options": options}
        ) as response:
            response.raise_for_status()
    except (aiohttp.ClientError, TimeoutError) as exc:
        _LOGGER.warning(
            "Could not remove %s from the saved settings (%s); it will be tried "
            "again at the next start",
            _ESCALATION_MODEL,
            type(exc).__name__,
        )
        return
    _LOGGER.info("Removed %s from the saved settings", _ESCALATION_MODEL)
