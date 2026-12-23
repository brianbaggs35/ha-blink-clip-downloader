"""What /health answers, to people and to Supervisor's watchdog."""

from __future__ import annotations

import logging
from pathlib import Path

import aiohttp
import yaml

from blink_downloader.poll_health import (
    HEALTH_PORT,
    STALL_AFTER_SECONDS,
    PollHealth,
    health_response,
    serve_health,
)


class _Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


def test_an_add_on_that_is_not_polling_is_never_stalled():
    """Signed out, waiting for a 2FA code, or in config-error mode."""
    clock = _Clock()
    health = PollHealth(clock)
    clock.now += 10 * STALL_AFTER_SECONDS

    assert health.report("needs_2fa") == {
        "status": "ok",
        "sign_in": "needs_2fa",
        "last_poll_age_seconds": None,
    }


def test_a_poll_loop_that_stops_moving_is_stalled():
    clock = _Clock()
    health = PollHealth(clock)
    health.start_polling()
    health.poll_succeeded()
    clock.now += STALL_AFTER_SECONDS
    assert health.stalled() is False

    clock.now += 1
    assert health.report("connected") == {
        "status": "stalled",
        "sign_in": "connected",
        "last_poll_age_seconds": int(STALL_AFTER_SECONDS) + 1,
    }


def test_progress_and_signing_in_again_clear_the_stall():
    clock = _Clock()
    health = PollHealth(clock)
    health.start_polling()
    clock.now += STALL_AFTER_SECONDS + 1

    health.beat()
    assert health.stalled() is False

    clock.now += STALL_AFTER_SECONDS + 1
    health.stop_polling()
    assert health.stalled() is False


def test_only_a_stall_answers_an_error_status():
    assert health_response({"status": "ok"}).status == 200
    assert health_response({"status": "stalled"}).status == 503


async def test_health_alone_is_served_over_http(unused_tcp_port):
    runner = await serve_health(lambda: {"status": "stalled"}, unused_tcp_port)
    assert runner is not None
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"http://127.0.0.1:{unused_tcp_port}/health"
            ) as resp:
                assert resp.status == 503
                assert await resp.json() == {"status": "stalled"}
            async with session.get(f"http://127.0.0.1:{unused_tcp_port}/") as resp:
                assert resp.status == 404
    finally:
        await runner.cleanup()


async def test_a_taken_port_is_a_warning_not_a_crash(unused_tcp_port, caplog):
    first = await serve_health(dict, unused_tcp_port)
    assert first is not None
    try:
        with caplog.at_level(logging.WARNING):
            assert await serve_health(dict, unused_tcp_port) is None
    finally:
        await first.cleanup()
    assert "Could not serve /health" in caplog.text


def test_the_image_health_check_asks_this_endpoint():
    root = Path(__file__).resolve().parent.parent
    dockerfile = (root / "Dockerfile").read_text()
    config = yaml.safe_load((root / "config.yaml").read_text())

    check = dockerfile[dockerfile.index("\nHEALTHCHECK ") :].split("\n\n")[0]
    assert f"http://127.0.0.1:{HEALTH_PORT}/health" in check
    assert f"{HEALTH_PORT}/tcp" in config["ports"]
    # The add-on linter rejects the old key as obsolete.
    assert "watchdog" not in config
