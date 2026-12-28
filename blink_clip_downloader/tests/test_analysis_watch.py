"""The notice that AI analysis has stopped working."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from blink_downloader import analysis_watch
from blink_downloader.analysis_watch import AnalysisWatch, forget_outage
from blink_downloader.problem_notices import (
    ANALYSIS_ID,
    ANALYSIS_RECOVERED,
    ProblemNotices,
    analysis_stopped,
)

_HOUR = 3600.0


class _Install:
    """An add-on's clock, Home Assistant and alert channels."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.announce = AsyncMock(return_value=True)
        self.channels = AsyncMock()
        self.watch = self.start()

    def start(self, minutes: int = 60) -> AnalysisWatch:
        """A watcher as a newly started add-on would make it."""
        notices = ProblemNotices(
            self.announce, AsyncMock(), self.channels, clock=lambda: self.now
        )
        return AnalysisWatch(notices, minutes, clock=lambda: self.now)

    async def cycle(
        self, seconds: float = 0.0, *, active: bool = True, waiting: bool = True
    ) -> None:
        """One queue cycle, *seconds* after the last thing that happened."""
        self.now += seconds
        await self.watch.check(active=active, waiting=waiting)

    async def unreachable_for(self, seconds: float, **kwargs: bool) -> None:
        for _ in range(int(seconds // 60)):
            self.watch.note_unreachable()
            await self.cycle(60, **kwargs)

    @property
    def sent(self) -> list[str]:
        """The titles the alert channels have carried."""
        return [call.args[0] for call in self.channels.await_args_list]


@pytest.fixture
def install() -> _Install:
    return _Install()


_STOPPED = "Blink Downloader: AI analysis has stopped"
_WORKING = ANALYSIS_RECOVERED.title


async def test_an_outage_is_reported_once_after_the_delay(install):
    install.watch.note_unreachable()
    await install.cycle()
    await install.unreachable_for(_HOUR - 60)
    assert install.sent == []

    await install.unreachable_for(3 * _HOUR)

    assert install.sent == [_STOPPED]
    message, title, notification_id = install.announce.await_args.args
    assert (title, notification_id) == (_STOPPED, ANALYSIS_ID)
    assert "not answering" in message
    assert "60 minutes" in message
    install.announce.assert_awaited_once()


async def test_the_first_success_after_a_notice_says_it_recovered(install):
    await install.unreachable_for(2 * _HOUR)

    install.watch.note_success()
    await install.cycle(waiting=False)
    await install.cycle(60, waiting=False)

    assert install.sent == [_STOPPED, _WORKING]
    assert install.announce.await_args.args[2] == ANALYSIS_ID
    assert install.announce.await_count == 2


async def test_a_second_outage_is_reported_again(install):
    await install.unreachable_for(2 * _HOUR)
    install.watch.note_success()
    await install.cycle()

    await install.unreachable_for(2 * _HOUR)

    assert install.sent == [_STOPPED, _WORKING, _STOPPED]


async def test_an_outage_shorter_than_the_delay_says_nothing(install):
    await install.unreachable_for(_HOUR - 120)
    install.watch.note_success()
    await install.cycle()
    await install.unreachable_for(_HOUR - 120)

    assert install.sent == []


async def test_time_outside_the_schedule_does_not_count(install):
    await install.unreachable_for(_HOUR / 2)
    await install.cycle(8 * _HOUR, active=False)
    assert install.sent == []

    await install.cycle(60)
    assert install.sent == []
    await install.unreachable_for(_HOUR / 2 + 120)

    assert install.sent == [_STOPPED]


async def test_nothing_is_sent_outside_the_schedule(install):
    await install.unreachable_for(_HOUR - 60)
    await install.unreachable_for(5 * _HOUR, active=False)

    assert install.sent == []
    install.announce.assert_not_awaited()


async def test_an_unreachable_provider_with_nothing_waiting_says_nothing(install):
    install.watch.note_unreachable()
    await install.cycle()
    await install.cycle(5 * _HOUR, waiting=False)

    assert install.sent == []


async def test_a_wait_that_ended_with_its_clips_is_not_carried_over(install):
    install.watch.note_unreachable()
    await install.cycle()
    await install.cycle(60, waiting=False)

    install.now += 24 * _HOUR
    install.watch.note_unreachable()
    await install.cycle(60)

    assert install.sent == []


async def test_a_refusing_provider_is_named_as_such(install):
    for _ in range(70):
        install.watch.note_failure("one", refused=True)
        await install.cycle(60)

    assert install.sent == [_STOPPED]
    assert "refusing requests" in install.announce.await_args.args[0]


async def test_one_clip_that_cannot_be_analyzed_is_not_an_outage(install):
    for _ in range(4):
        install.watch.note_failure("broken", refused=False)
    await install.cycle()
    await install.cycle(24 * _HOUR, waiting=False)

    assert install.sent == []


async def test_several_clips_failing_in_a_row_are(install):
    for clip_id in ("a", "b", "c", "d"):
        install.watch.note_failure(clip_id, refused=False)
    await install.cycle(waiting=False)
    assert install.sent == []

    await install.cycle(_HOUR, waiting=False)

    assert install.sent == [_STOPPED]
    assert "could not be analyzed" in install.announce.await_args.args[0]


async def test_a_brief_blip_long_after_a_bad_clip_is_not_reported(install):
    install.watch.note_failure("broken", refused=False)
    await install.cycle()
    await install.cycle(24 * _HOUR, waiting=False)

    install.watch.note_unreachable()
    await install.cycle(60)

    assert install.sent == []


async def test_a_notice_home_assistant_did_not_take_is_tried_again(install):
    install.announce.return_value = False
    await install.unreachable_for(2 * _HOUR)
    install.announce.return_value = True
    install.announce.reset_mock()

    await install.unreachable_for(180)

    install.announce.assert_awaited_once()
    assert install.sent == [_STOPPED]


async def test_the_all_clear_follows_a_restart(install):
    """A new API key is applied by restarting the add-on."""
    await install.unreachable_for(2 * _HOUR)
    install.watch = install.start()

    await install.unreachable_for(180)
    assert install.sent == [_STOPPED]

    install.watch.note_success()
    await install.cycle()

    assert install.sent == [_STOPPED, _WORKING]


async def test_the_delay_already_served_survives_a_restart(install):
    await install.unreachable_for(_HOUR - 300)
    install.watch = install.start()

    await install.unreachable_for(420)

    assert install.sent == [_STOPPED]


async def test_a_damaged_state_file_is_ignored(install, caplog):
    analysis_watch.STATE_FILE.write_text("{not json")

    install.watch = install.start()
    await install.cycle()

    assert "Could not load the AI outage state" in caplog.text
    assert install.sent == []


async def test_a_state_that_cannot_be_saved_is_logged(install, caplog, monkeypatch):
    def refuse(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", refuse)

    await install.cycle()

    assert "Could not save the AI outage state" in caplog.text


def test_the_duration_reads_right_for_a_single_minute():
    assert "for 1 minute," in analysis_stopped("unreachable", 1).message
    assert "could not be analyzed" in analysis_stopped("unknown", 5).message


async def test_turning_the_notice_off_takes_down_one_still_showing(install):
    await install.unreachable_for(2 * _HOUR)
    dismiss = AsyncMock(return_value=True)

    await forget_outage(dismiss)

    dismiss.assert_awaited_once_with(ANALYSIS_ID)
    assert not analysis_watch.STATE_FILE.exists()


async def test_a_dismissal_home_assistant_refused_is_left_to_retry(install):
    await install.unreachable_for(2 * _HOUR)

    await forget_outage(AsyncMock(return_value=False))

    assert json.loads(analysis_watch.STATE_FILE.read_text())["notified"]


async def test_forgetting_with_no_notice_out_dismisses_nothing(install):
    dismiss = AsyncMock()
    await forget_outage(dismiss)
    await install.cycle()

    await forget_outage(dismiss)

    dismiss.assert_not_awaited()
    assert not analysis_watch.STATE_FILE.exists()


async def test_forgetting_a_damaged_state_dismisses_to_be_safe(caplog, monkeypatch):
    analysis_watch.STATE_FILE.write_text("[]")
    dismiss = AsyncMock(return_value=True)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr("pathlib.Path.unlink", refuse)

    await forget_outage(dismiss)

    dismiss.assert_awaited_once_with(ANALYSIS_ID)
    assert "Could not remove the AI outage state" in caplog.text
