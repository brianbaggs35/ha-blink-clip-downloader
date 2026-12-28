"""The notices raised when the add-on has stopped working."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from blink_downloader.problem_notices import (
    BLINK_UNREACHABLE,
    INVALID_CREDENTIALS,
    SIGN_IN_ID,
    TWO_FA_REQUIRED,
    ProblemNotices,
    configuration_error,
)


class _Home:
    """Home Assistant and the alert channels, as seen by the notices."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.announce = AsyncMock(return_value=True)
        self.dismiss = AsyncMock(return_value=True)
        self.channels = AsyncMock()
        self.notices = ProblemNotices(
            self.announce, self.dismiss, self.channels, clock=lambda: self.now
        )


@pytest.fixture
def home() -> _Home:
    return _Home()


async def test_a_problem_is_raised_once(home):
    await home.notices.report(TWO_FA_REQUIRED)
    await home.notices.report(TWO_FA_REQUIRED)

    home.announce.assert_awaited_once_with(
        TWO_FA_REQUIRED.message,
        TWO_FA_REQUIRED.title,
        TWO_FA_REQUIRED.notification_id,
    )
    home.channels.assert_awaited_once_with(
        TWO_FA_REQUIRED.title, TWO_FA_REQUIRED.message
    )


async def test_a_different_problem_under_the_same_id_replaces_it(home):
    await home.notices.report(BLINK_UNREACHABLE)
    await home.notices.report(INVALID_CREDENTIALS)

    assert home.announce.await_count == 2
    assert home.channels.await_count == 2


async def test_recovery_dismisses_once(home):
    await home.notices.report(TWO_FA_REQUIRED)
    await home.notices.resolve(TWO_FA_REQUIRED.notification_id)
    await home.notices.resolve(TWO_FA_REQUIRED.notification_id)

    home.dismiss.assert_awaited_once_with(TWO_FA_REQUIRED.notification_id)


async def test_a_notice_left_from_before_a_restart_is_dismissed(home):
    """Nothing was reported in this run, but Home Assistant may still show it."""
    await home.notices.resolve(SIGN_IN_ID)

    home.dismiss.assert_awaited_once_with(SIGN_IN_ID)


async def test_a_failed_dismissal_is_tried_again(home):
    home.dismiss.side_effect = [False, True]

    await home.notices.resolve(SIGN_IN_ID)
    await home.notices.resolve(SIGN_IN_ID)
    await home.notices.resolve(SIGN_IN_ID)

    assert home.dismiss.await_count == 2


async def test_a_problem_that_comes_back_is_raised_again(home):
    for _ in range(2):
        await home.notices.report(TWO_FA_REQUIRED)
        await home.notices.resolve(TWO_FA_REQUIRED.notification_id)

    assert home.announce.await_count == 2
    assert home.dismiss.await_count == 2
    assert home.channels.await_count == 2


async def test_a_notice_home_assistant_refused_is_retried_after_a_minute(home):
    home.announce.return_value = False

    await home.notices.report(INVALID_CREDENTIALS)
    await home.notices.report(INVALID_CREDENTIALS)
    assert home.announce.await_count == 1

    home.now += 61
    home.announce.return_value = True
    await home.notices.report(INVALID_CREDENTIALS)
    await home.notices.report(INVALID_CREDENTIALS)

    assert home.announce.await_count == 2
    home.channels.assert_awaited_once()


async def test_a_broken_alert_channel_does_not_raise(home, caplog):
    home.channels.side_effect = RuntimeError("smtp")

    await home.notices.report(TWO_FA_REQUIRED)

    assert "Could not send" in caplog.text
    home.announce.assert_awaited_once()


def test_configuration_error_names_what_is_wrong():
    problem = configuration_error("password is required")

    assert problem.notification_id == SIGN_IN_ID
    assert "password is required" in problem.message
