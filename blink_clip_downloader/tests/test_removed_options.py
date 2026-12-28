"""Tests for converting a saved option that a release removed."""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import AsyncGenerator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from blink_downloader import __main__ as entry
from blink_downloader.config import AppConfig
from blink_downloader.removed_options import carry_over_removed_options


class FakeSupervisor:
    """The two ``/addons/self`` endpoints, as Supervisor serves them."""

    def __init__(self) -> None:
        self.info: Any = {"result": "ok", "data": {"options": {}}}
        self.info_status = 200
        self.save_status = 200
        self.saved: list[Any] = []
        self.tokens: list[str | None] = []

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/addons/self/info", self._info)
        app.router.add_post("/addons/self/options", self._options)
        return app

    async def _info(self, request: web.Request) -> web.Response:
        self.tokens.append(request.headers.get("Authorization"))
        return web.json_response(self.info, status=self.info_status)

    async def _options(self, request: web.Request) -> web.Response:
        self.tokens.append(request.headers.get("Authorization"))
        self.saved.append(await request.json())
        return web.json_response({"result": "ok"}, status=self.save_status)

    def stored(self, **options: Any) -> None:
        self.info = {"result": "ok", "data": {"options": options}}


@pytest.fixture
async def supervisor() -> AsyncGenerator[tuple[FakeSupervisor, str]]:
    fake = FakeSupervisor()
    server = TestServer(fake.app())
    await server.start_server()
    yield fake, str(server.make_url("")).rstrip("/")
    await server.close()


def _config(base: AppConfig, **changes: Any) -> AppConfig:
    changes.setdefault("supervisor_token", "token")
    changes.setdefault("ai_provider", "openai")
    return dataclasses.replace(base, **changes)


async def test_a_saved_model_becomes_the_escalation_settings(
    supervisor: tuple[FakeSupervisor, str],
    base_config: AppConfig,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake, url = supervisor
    fake.stored(
        password="!secret blink_password",
        ai_escalation_enabled=False,
        ai_escalation_provider="ollama",
        openai_escalation_model=" gpt-5.6 ",
    )

    with caplog.at_level(logging.INFO):
        result = await carry_over_removed_options(_config(base_config), url)

    assert result.ai_escalation_enabled is True
    assert result.ai_escalation_provider == "openai"
    assert result.ai_escalation_model == "gpt-5.6"
    assert fake.saved == [
        {
            "options": {
                "password": "!secret blink_password",
                "ai_escalation_enabled": True,
                "ai_escalation_provider": "openai",
                "ai_escalation_model": "gpt-5.6",
            }
        }
    ]
    assert fake.tokens == ["Bearer token", "Bearer token"]
    assert "Removed openai_escalation_model" in caplog.text
    assert "blink_password" not in caplog.text


@pytest.mark.parametrize(
    ("model", "changes"),
    [
        # Escalation someone has turned on is theirs.
        (
            "gpt-5.6",
            {
                "ai_escalation_enabled": True,
                "ai_escalation_provider": "anthropic",
                "ai_escalation_model": "claude-opus-5",
            },
        ),
        # The old option only ever worked for the openai provider.
        ("gpt-5.6", {"ai_provider": "ollama"}),
        ("", {}),
        (None, {}),
    ],
)
async def test_the_old_option_is_only_taken_out(
    supervisor: tuple[FakeSupervisor, str],
    base_config: AppConfig,
    model: str | None,
    changes: dict[str, Any],
) -> None:
    fake, url = supervisor
    fake.stored(retention_days=7, openai_escalation_model=model)
    config = _config(base_config, **changes)

    result = await carry_over_removed_options(config, url)

    assert result == config
    assert fake.saved == [{"options": {"retention_days": 7}}]


async def test_nothing_is_written_when_the_option_is_not_saved(
    supervisor: tuple[FakeSupervisor, str], base_config: AppConfig
) -> None:
    fake, url = supervisor
    fake.stored(retention_days=7)
    config = _config(base_config)

    assert await carry_over_removed_options(config, url) == config
    assert not fake.saved


async def test_nothing_is_asked_without_a_supervisor_token(
    supervisor: tuple[FakeSupervisor, str], base_config: AppConfig
) -> None:
    fake, url = supervisor
    config = _config(base_config, supervisor_token="")

    assert await carry_over_removed_options(config, url) == config
    assert not fake.tokens


@pytest.mark.parametrize(
    ("status", "info"),
    [
        (403, {"result": "error"}),
        (200, {"result": "ok", "data": {}}),
        (200, {"result": "ok", "data": {"options": None}}),
        (200, "not an object"),
    ],
)
async def test_unreadable_saved_settings_change_nothing(
    supervisor: tuple[FakeSupervisor, str],
    base_config: AppConfig,
    caplog: pytest.LogCaptureFixture,
    status: int,
    info: Any,
) -> None:
    fake, url = supervisor
    fake.info, fake.info_status = info, status
    config = _config(base_config)

    assert await carry_over_removed_options(config, url) == config
    assert not fake.saved
    assert "Could not check the saved settings" in caplog.text


async def test_an_unreachable_supervisor_changes_nothing(
    base_config: AppConfig, unused_tcp_port: int
) -> None:
    config = _config(base_config)

    result = await carry_over_removed_options(
        config, f"http://127.0.0.1:{unused_tcp_port}"
    )

    assert result == config


async def test_a_refused_rewrite_still_escalates_this_run(
    supervisor: tuple[FakeSupervisor, str],
    base_config: AppConfig,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake, url = supervisor
    fake.stored(password="hunter2", openai_escalation_model="gpt-5.6")
    fake.save_status = 400

    result = await carry_over_removed_options(_config(base_config), url)

    assert result.ai_escalation_model == "gpt-5.6"
    assert "tried again at the next start" in caplog.text
    assert "hunter2" not in caplog.text


@pytest.mark.parametrize("loads", [True, False])
def test_main_runs_with_the_converted_config(
    monkeypatch: pytest.MonkeyPatch, base_config: AppConfig, loads: bool
) -> None:
    """Only a configuration that loaded is converted."""
    converted = dataclasses.replace(base_config, ai_escalation_model="converted")
    carry_over = AsyncMock(return_value=converted)
    app = MagicMock()
    app.return_value.run = AsyncMock()

    def load() -> AppConfig:
        if not loads:
            raise ValueError("username is required")
        return base_config

    monkeypatch.setattr(entry, "load_config", load)
    monkeypatch.setattr(entry, "_setup_logging", MagicMock())
    monkeypatch.setattr(entry.logging, "basicConfig", MagicMock())
    monkeypatch.setattr(entry, "carry_over_removed_options", carry_over)
    monkeypatch.setattr(entry, "BlinkClipDownloaderApp", app)

    entry.main()

    if loads:
        assert app.call_args.args[0] is converted
    else:
        assert app.call_args.args[0].startup_error == "username is required"
        carry_over.assert_not_called()
