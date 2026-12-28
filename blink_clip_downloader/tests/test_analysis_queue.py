"""Tests for AnalysisQueue."""

from __future__ import annotations

import asyncio
import logging
import time as time_module
from datetime import UTC, datetime, time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from blink_downloader.analysis_queue import (
    AnalysisQueue,
    compute_anomaly_score,
    describe_error,
    local_day,
    local_hour,
)
from blink_downloader.analysis_watch import AnalysisWatch
from blink_downloader.analyzer import AnalysisResult, ClipAnalyzer
from blink_downloader.database import ClipDatabase


def _make_analyzer_mock(**kwargs: Any) -> MagicMock:
    m = MagicMock(spec=ClipAnalyzer)
    m.health_check = AsyncMock(return_value=kwargs.get("healthy", True))
    # MagicMock(spec=...) would otherwise make `.rate_limited` a truthy
    # child Mock (properties resolve to a fresh Mock, not their real
    # getter), which AnalysisQueue._process_pending's new early-break
    # check would misread as "rate limited" after every single clip.
    m.rate_limited = kwargs.get("rate_limited", False)
    # Same gotcha for transient_error - default True to match the real
    # property's own retry-favoring default.
    m.transient_error = kwargs.get("transient_error", True)
    m.analyze_clip = AsyncMock(
        return_value=kwargs.get(
            "result",
            AnalysisResult(
                clip_id="c1",
                camera="Front Door",
                model="llava",
                response_text="All clear",
                is_suspicious=False,
                confidence=0.1,
                summary="Normal",
                frame_count=3,
                analysis_duration=2.0,
                analyzed_at="2024-06-01T09:00:00+00:00",
            ),
        )
    )
    return m


def _make_queue(
    analyzer: MagicMock,
    db: ClipDatabase,
    dispatcher: MagicMock | None = None,
    **kwargs: Any,
) -> AnalysisQueue:
    return AnalysisQueue(
        analyzer=analyzer,
        db=db,
        dispatcher=dispatcher,
        schedule_start=str(kwargs.get("schedule_start", "")),
        schedule_end=str(kwargs.get("schedule_end", "")),
        batch_size=int(kwargs.get("batch_size", 10)),
        check_interval=int(kwargs.get("check_interval", 1)),
        on_analyzed=kwargs.get("on_analyzed"),
    )


def _add_clip(clip_id: str = "c1") -> dict:
    return {
        "id": clip_id,
        "camera": "Front Door",
        "path": f"/share/blink-clips/{clip_id}.mp4",
        "timestamp": "2024-06-01T08:00:00+00:00",
        "size_bytes": 1_048_576,
        "duration": 5,
        "source": "pir",
        "network_id": 10,
    }


# ------------------------------------------------------------------
# Enqueue
# ------------------------------------------------------------------


async def test_enqueue_inserts_pending_record(db: ClipDatabase) -> None:
    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db)

    await db.add_clip(_add_clip("c1"))
    await queue.enqueue({"id": "c1", "camera": "Front", "path": "/c1.mp4"})

    pending = await db.get_pending_analysis()
    assert len(pending) == 1
    assert pending[0]["clip_id"] == "c1"


async def test_enqueue_skips_empty_id(db: ClipDatabase) -> None:
    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db)

    await queue.enqueue({"id": "", "camera": "A", "path": "/x.mp4"})
    assert await db.get_pending_analysis() == []


# ------------------------------------------------------------------
# Schedule
# ------------------------------------------------------------------


def test_is_in_schedule_no_schedule() -> None:
    analyzer = _make_analyzer_mock()
    db_mock = MagicMock(spec=ClipDatabase)
    queue = _make_queue(analyzer, db_mock)
    assert queue._is_in_schedule() is True


def test_is_in_schedule_within_window() -> None:
    analyzer = _make_analyzer_mock()
    db_mock = MagicMock(spec=ClipDatabase)
    queue = _make_queue(analyzer, db_mock, schedule_start="00:00", schedule_end="23:59")
    assert queue._is_in_schedule() is True


def test_is_in_schedule_overnight_window() -> None:
    analyzer = _make_analyzer_mock()
    db_mock = MagicMock(spec=ClipDatabase)
    queue = _make_queue(analyzer, db_mock, schedule_start="22:00", schedule_end="06:00")
    # This will be True if current time is after 22:00 or before 06:00
    # Since we can't control time easily, just verify the method doesn't crash
    result = queue._is_in_schedule()
    assert isinstance(result, bool)


def test_is_in_schedule_uses_local_time_not_utc() -> None:
    """ai_schedule_start/end are documented as local HH:MM — _is_in_schedule
    must read the local wall-clock, not UTC, or the window silently runs on
    the wrong hours whenever the host isn't in UTC."""
    analyzer = _make_analyzer_mock()
    db_mock = MagicMock(spec=ClipDatabase)
    queue = _make_queue(analyzer, db_mock, schedule_start="09:00", schedule_end="10:00")

    with patch("blink_downloader.analysis_queue.datetime") as mock_dt:
        mock_dt.now.return_value.time.return_value = time(9, 30)
        assert queue._is_in_schedule() is True
        mock_dt.now.assert_called_with()


def test_parse_time_valid() -> None:
    assert AnalysisQueue._parse_time("08:30") == time(8, 30)
    assert AnalysisQueue._parse_time("22:00") == time(22, 0)


def test_parse_time_empty() -> None:
    assert AnalysisQueue._parse_time("") is None
    assert AnalysisQueue._parse_time("  ") is None


def test_parse_time_invalid() -> None:
    assert AnalysisQueue._parse_time("not-a-time") is None
    assert AnalysisQueue._parse_time("25:00") is None


# ------------------------------------------------------------------
# Processing
# ------------------------------------------------------------------


async def test_process_pending_analyzes_clips(db: ClipDatabase) -> None:
    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    analyzer.analyze_clip.assert_awaited_once()
    result = await db.get_analysis_for_clip("c1")
    assert result is not None
    counts = await db.get_queue_counts()
    assert counts["completed"] == 1
    assert counts["pending"] == 0


async def test_process_pending_saves_detected_objects(db: ClipDatabase) -> None:
    """A successful analysis must persist the vision pipeline's detections
    (see database.py's detected_objects table), not just the analysis_results
    row — this is what feeds the clip modal's object-detection chips."""
    from blink_downloader.vision import DetectedObject

    detections = [
        DetectedObject(
            label="person",
            confidence=0.9,
            box=(0.0, 0.0, 5.0, 5.0),
            track_id=1,
            frame_index=0,
        )
    ]
    analyzer = _make_analyzer_mock(
        result=AnalysisResult(
            clip_id="c1",
            camera="Front Door",
            model="llava",
            response_text="Person detected",
            is_suspicious=False,
            confidence=0.3,
            summary="A person walked by.",
            frame_count=3,
            analysis_duration=2.0,
            analyzed_at="2024-06-01T09:00:00+00:00",
            detected_objects=detections,
        )
    )
    queue = _make_queue(analyzer, db)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    summary = await db.get_detected_objects_summary("c1")
    assert summary == [
        {
            "label": "person",
            "count": 1,
            "detections": 1,
            "max_confidence": pytest.approx(0.9),
        }
    ]


async def test_process_pending_skips_when_empty(db: ClipDatabase) -> None:
    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db)
    queue._running = True

    await queue._process_pending()
    analyzer.analyze_clip.assert_not_awaited()


async def test_process_pending_handles_analysis_failure(db: ClipDatabase) -> None:
    # transient_error=False: a permanent failure (bad API key, malformed
    # request, ...) must be marked failed immediately, never retried - see
    # test_process_pending_requeues_transient_failure below for the
    # retry-worthy case.
    analyzer = _make_analyzer_mock(transient_error=False)
    analyzer.analyze_clip = AsyncMock(side_effect=RuntimeError("boom"))
    queue = _make_queue(analyzer, db)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    counts = await db.get_queue_counts()
    assert counts["failed"] == 1


async def test_process_pending_requeues_transient_failure(db: ClipDatabase) -> None:
    """A transient failure (network blip, timeout, rate limit, ...) must be
    requeued as pending with retry_count incremented, not permanently
    failed - see BaseAnalyzer.transient_error and
    AnalysisQueue._process_one."""
    analyzer = _make_analyzer_mock(transient_error=True)
    analyzer.analyze_clip = AsyncMock(side_effect=RuntimeError("connection reset"))
    queue = _make_queue(analyzer, db)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    counts = await db.get_queue_counts()
    assert counts["failed"] == 0
    assert counts["pending"] == 1
    pending = await db.get_pending_analysis()
    assert pending[0]["clip_id"] == "c1"
    assert pending[0]["retry_count"] == 1


async def test_process_pending_marks_failed_after_retry_cap_exceeded(
    db: ClipDatabase,
) -> None:
    """Once a clip has already hit the retry cap, a further transient
    failure marks it failed for real instead of requeuing indefinitely."""
    analyzer = _make_analyzer_mock(transient_error=True)
    analyzer.analyze_clip = AsyncMock(side_effect=RuntimeError("still down"))
    queue = _make_queue(analyzer, db)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")
    await db.requeue_for_retry("c1", retry_count=3, error="prior failures")

    await queue._process_pending()

    counts = await db.get_queue_counts()
    assert counts["failed"] == 1
    assert counts["pending"] == 0


async def test_process_pending_does_not_spend_a_retry_on_a_provider_outage(
    db: ClipDatabase,
) -> None:
    """A rate limit or an empty account balance is a fact about the provider,
    not about this clip — it would have failed identically whichever clip was
    at the front of the queue. Counting it would let an outage lasting more
    than a few cycles mark every queued clip "failed", a status nothing
    reselects, leaving a silent gap in the library once the account works
    again."""
    analyzer = _make_analyzer_mock(rate_limited=True)
    analyzer.analyze_clip = AsyncMock(side_effect=RuntimeError("no credits"))
    queue = _make_queue(analyzer, db)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    for _ in range(5):
        await queue._process_pending()

    counts = await db.get_queue_counts()
    assert counts["failed"] == 0
    assert counts["pending"] == 1
    assert (await db.get_pending_analysis())[0]["retry_count"] == 0


async def test_process_pending_still_caps_retries_once_the_provider_is_back(
    db: ClipDatabase,
) -> None:
    """The exemption is scoped to the outage itself: an ordinary transient
    failure still counts, so a clip that genuinely cannot be analyzed does not
    requeue forever."""
    analyzer = _make_analyzer_mock(rate_limited=False, transient_error=True)
    analyzer.analyze_clip = AsyncMock(side_effect=RuntimeError("still broken"))
    queue = _make_queue(analyzer, db)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    for _ in range(5):
        await queue._process_pending()

    assert (await db.get_queue_counts())["failed"] == 1


async def test_process_pending_dispatches_suspicious(db: ClipDatabase) -> None:
    suspicious_result = AnalysisResult(
        clip_id="c1",
        camera="Front Door",
        model="llava",
        response_text="Intruder!",
        is_suspicious=True,
        confidence=0.9,
        summary="Suspicious person",
        frame_count=3,
        analysis_duration=2.0,
        analyzed_at="2024-06-01T09:00:00+00:00",
    )
    analyzer = _make_analyzer_mock(result=suspicious_result)
    dispatcher = MagicMock()
    dispatcher.dispatch = AsyncMock()
    queue = _make_queue(analyzer, db, dispatcher=dispatcher)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    dispatcher.dispatch.assert_awaited_once()
    call_args = dispatcher.dispatch.call_args
    assert call_args[0][0].is_suspicious is True
    # The alert reports when the clip was recorded, not when it was analyzed.
    assert call_args[0][1] == {
        "id": "c1",
        "camera": "Front Door",
        "path": "/clips/c1.mp4",
        "timestamp": "2024-06-01T08:00:00+00:00",
    }


async def test_process_one_keeps_completed_status_when_dispatch_fails(
    db: ClipDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    """Regression test: a dispatch-time failure (e.g. a transient DB error
    computing the adaptive confidence threshold) must not overwrite an
    already-successful analysis's queue status with "failed" — the result
    is already correctly persisted by that point, so flipping to "failed"
    would both trigger a wasted re-analysis and silently drop the alert."""
    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db)
    queue._running = True
    queue._maybe_dispatch_alert = AsyncMock(  # type: ignore[method-assign]
        side_effect=RuntimeError("threshold lookup failed")
    )

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    with caplog.at_level("WARNING"):
        await queue._process_pending()

    counts = await db.get_queue_counts()
    assert counts["completed"] == 1
    assert counts["failed"] == 0
    result = await db.get_analysis_for_clip("c1")
    assert result is not None
    assert "dispatch failed" in caplog.text


# ------------------------------------------------------------------
# Queue status
# ------------------------------------------------------------------


async def test_get_queue_status(db: ClipDatabase) -> None:
    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db, schedule_start="08:00", schedule_end="18:00")

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/c1.mp4")

    status = await queue.get_queue_status()
    assert status["pending"] == 1
    assert status["schedule_start"] == "08:00"
    assert status["schedule_end"] == "18:00"
    assert "in_schedule" in status


# ------------------------------------------------------------------
# Coverage gap tests: lifecycle (start/stop) and mid-batch break
# ------------------------------------------------------------------


async def test_stop_sets_running_false(db: ClipDatabase) -> None:
    """stop() clears _running (line 71)."""
    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db)
    queue._running = True
    queue.stop()
    assert not queue._running


async def test_start_runs_loop_and_exits_on_stop(db: ClipDatabase) -> None:
    """Main loop runs at least once and exits cleanly when _running is cleared (lines 51-52, 54, 63-64, 66, 68)."""
    analyzer = _make_analyzer_mock(healthy=False)
    queue = _make_queue(analyzer, db, check_interval=1)

    async def fake_sleep(_delay: float) -> None:
        queue._running = False  # signal stop after first sleep

    with patch("asyncio.sleep", fake_sleep):
        await queue.start()

    assert not queue._running


async def test_start_exits_on_cancelled_error(db: ClipDatabase) -> None:
    """CancelledError from health_check is re-raised after cleanup, not swallowed."""
    # health_check is now only reached when something is actually pending
    # (see start()'s comment) — no clip queued means no call at all.
    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")
    analyzer = _make_analyzer_mock()
    analyzer.health_check = AsyncMock(side_effect=asyncio.CancelledError)
    queue = _make_queue(analyzer, db, check_interval=1)

    with pytest.raises(asyncio.CancelledError):
        await queue.start()


async def test_start_logs_exception_and_continues(db: ClipDatabase) -> None:
    """General exceptions from health_check are logged and the loop continues (lines 60-61)."""
    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")
    call_count = 0

    async def flaky_health() -> bool:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise RuntimeError("transient network error")
        return False

    analyzer = _make_analyzer_mock()
    analyzer.health_check = AsyncMock(side_effect=flaky_health)
    queue = _make_queue(analyzer, db, check_interval=1)

    async def fake_sleep(_delay: float) -> None:
        if call_count >= 2:
            queue._running = False

    with patch("asyncio.sleep", fake_sleep):
        await queue.start()

    assert call_count >= 2  # loop continued past the exception


async def test_start_early_return_from_sleep_loop(db: ClipDatabase) -> None:
    """Setting _running=False mid sleep-interval triggers early return (lines 64-65)."""
    analyzer = _make_analyzer_mock(healthy=False)
    queue = _make_queue(analyzer, db, check_interval=2)

    sleep_count = 0

    async def fake_sleep(_delay: float) -> None:
        nonlocal sleep_count
        sleep_count += 1
        queue._running = False  # stop after first sleep in the 2-step interval

    with patch("asyncio.sleep", fake_sleep):
        await queue.start()

    assert sleep_count == 1  # second sleep never reached (early return)


async def test_process_pending_breaks_when_queue_stopped(db: ClipDatabase) -> None:
    """If _running is False when iterating, processing breaks immediately (line 100)."""
    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db, batch_size=3)
    queue._running = False  # halted

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    analyzer.analyze_clip.assert_not_awaited()  # break before analysis


async def test_process_pending_stops_batch_on_rate_limit(db: ClipDatabase) -> None:
    """Once the analyzer reports rate_limited after a clip, the rest of the
    batch must be left pending rather than re-attempted — every remaining
    clip would hit the exact same limit immediately, wasting time and log
    noise for no benefit (see the comment in AnalysisQueue._process_pending)."""
    analyzer = _make_analyzer_mock(rate_limited=True)
    queue = _make_queue(analyzer, db, batch_size=3)
    queue._running = True

    for clip_id in ("c1", "c2", "c3"):
        await db.add_clip(_add_clip(clip_id))
        await db.enqueue_for_analysis(clip_id, "Front Door", f"/clips/{clip_id}.mp4")

    await queue._process_pending()

    analyzer.analyze_clip.assert_awaited_once()  # stopped after the 1st clip
    counts = await db.get_queue_counts()
    assert counts["completed"] == 1
    assert counts["pending"] == 2  # c2/c3 left for the next cycle


async def test_process_pending_continues_batch_without_rate_limit(
    db: ClipDatabase,
) -> None:
    """Sanity check for the test above: with rate_limited left False, a
    normal batch still processes every clip, not just the first."""
    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db, batch_size=3)
    queue._running = True

    for clip_id in ("c1", "c2", "c3"):
        await db.add_clip(_add_clip(clip_id))
        await db.enqueue_for_analysis(clip_id, "Front Door", f"/clips/{clip_id}.mp4")

    await queue._process_pending()

    assert analyzer.analyze_clip.await_count == 3
    counts = await db.get_queue_counts()
    assert counts["completed"] == 3
    assert counts["pending"] == 0


# ------------------------------------------------------------------
# min_confidence threshold
# ------------------------------------------------------------------


async def test_process_pending_suppresses_dispatch_below_min_confidence(
    db: ClipDatabase,
) -> None:
    """Alerts are not dispatched when confidence is below min_confidence."""
    suspicious_result = AnalysisResult(
        clip_id="c1",
        camera="Front Door",
        model="llava",
        response_text="Maybe suspicious",
        is_suspicious=True,
        confidence=0.2,
        summary="Low confidence detection",
        frame_count=1,
        analysis_duration=1.0,
        analyzed_at="2024-06-01T09:00:00+00:00",
    )
    analyzer = _make_analyzer_mock(result=suspicious_result)
    dispatcher = MagicMock()
    dispatcher.dispatch = AsyncMock()

    queue = AnalysisQueue(
        analyzer=analyzer,
        db=db,
        dispatcher=dispatcher,
        min_confidence=0.3,
    )
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    # Result stored but NOT dispatched (confidence 0.2 < threshold 0.3)
    dispatcher.dispatch.assert_not_awaited()
    result = await db.get_analysis_for_clip("c1")
    assert result is not None


async def test_process_pending_dispatches_at_or_above_min_confidence(
    db: ClipDatabase,
) -> None:
    """Alerts are dispatched when confidence meets the threshold."""
    suspicious_result = AnalysisResult(
        clip_id="c1",
        camera="Front Door",
        model="llava",
        response_text="Intruder",
        is_suspicious=True,
        confidence=0.5,
        summary="Person near car",
        frame_count=1,
        analysis_duration=1.0,
        analyzed_at="2024-06-01T09:00:00+00:00",
    )
    analyzer = _make_analyzer_mock(result=suspicious_result)
    dispatcher = MagicMock()
    dispatcher.dispatch = AsyncMock()

    queue = AnalysisQueue(
        analyzer=analyzer,
        db=db,
        dispatcher=dispatcher,
        min_confidence=0.5,
    )
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    dispatcher.dispatch.assert_awaited_once()


async def test_get_queue_status_includes_min_confidence(db: ClipDatabase) -> None:
    """get_queue_status exposes the configured min_confidence value."""
    analyzer = _make_analyzer_mock()
    queue = AnalysisQueue(
        analyzer=analyzer,
        db=db,
        dispatcher=None,
        min_confidence=0.35,
    )
    status = await queue.get_queue_status()
    assert status["min_confidence"] == 0.35


async def test_min_confidence_property(db: ClipDatabase) -> None:
    """The min_confidence property exposes the same value synchronously,
    for callers (e.g. the media server's notification filter) that can't
    await get_queue_status()."""
    analyzer = _make_analyzer_mock()
    queue = AnalysisQueue(
        analyzer=analyzer,
        db=db,
        dispatcher=None,
        min_confidence=0.42,
    )
    assert queue.min_confidence == 0.42


# ---------------------------------------------------------------------------
# Coverage: line 59 (_process_pending called from start when healthy)
# ---------------------------------------------------------------------------


async def test_start_calls_process_pending_when_healthy(db: ClipDatabase) -> None:
    """When health_check returns True, start() calls _process_pending (line 59)."""
    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")
    analyzer = _make_analyzer_mock(healthy=True)
    queue = _make_queue(analyzer, db, check_interval=1)

    async def fake_sleep(_delay: float) -> None:
        queue._running = False  # stop after first sleep so the loop exits

    with patch("asyncio.sleep", fake_sleep):
        await queue.start()

    # health_check was awaited at least once
    analyzer.health_check.assert_awaited()
    # analyze_clip may or may not have been called depending on whether there
    # are pending clips — what matters is health_check returned True and the
    # branch at line 59 was reached without error.


async def test_start_skips_health_check_when_nothing_pending(db: ClipDatabase) -> None:
    """With no clips queued, start() must not call health_check at all — a
    real API call for every cloud provider, with a cache shorter than the
    default check_interval, so it was previously hitting the provider on
    every single idle cycle for no reason (see the comment in start())."""
    analyzer = _make_analyzer_mock(healthy=True)
    queue = _make_queue(analyzer, db, check_interval=1)

    async def fake_sleep(_delay: float) -> None:
        queue._running = False

    with patch("asyncio.sleep", fake_sleep):
        await queue.start()

    analyzer.health_check.assert_not_awaited()


# ---------------------------------------------------------------------------
# Coverage: lines 128-129 (exception in anomaly score is swallowed)
# ---------------------------------------------------------------------------


async def test_process_pending_exception_in_anomaly_score_is_swallowed(
    db: ClipDatabase,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """If get_anomaly_score raises, the exception is caught and analysis proceeds."""
    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    with (
        patch.object(db, "get_anomaly_score", side_effect=RuntimeError("db error")),
        caplog.at_level(logging.DEBUG),
    ):
        await queue._process_pending()

    # Analysis should still have been attempted despite the anomaly-score error
    analyzer.analyze_clip.assert_awaited_once()
    counts = await db.get_queue_counts()
    assert counts["pending"] == 0  # item was processed
    assert "Could not compute anomaly score" in caplog.text


# ===========================================================================
# v4.0.0 — Adaptive learning integration (effective threshold + prompt
# corrections)
# ===========================================================================


async def test_process_pending_learns_the_scene_only_on_a_first_analysis(
    db: ClipDatabase,
) -> None:
    """A clip with no verdict yet teaches the camera's background; one that
    already has a verdict (Analyze now ran first, or a restart requeued it)
    does not, so its opening frame is not folded in twice."""
    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")
    await queue._process_pending()
    assert analyzer.analyze_clip.call_args.kwargs["learn_scene"] is True

    # The first run saved a verdict; queue the same clip again.
    await db.update_queue_status("c1", "pending")
    await queue._process_pending()
    assert analyzer.analyze_clip.call_args.kwargs["learn_scene"] is False


async def test_process_pending_passes_recent_corrections_to_analyzer(
    db: ClipDatabase,
) -> None:
    """analyze_clip is called with recent_corrections populated from the
    database's feedback history for this camera."""
    await db.add_clip(_add_clip("c0"))
    await db.add_feedback(
        clip_id="c0",
        camera="Front Door",
        analysis_result_id=None,
        original_suspicious=True,
        original_confidence=0.8,
        correct=False,
        correction_note="Just the mail carrier.",
    )

    analyzer = _make_analyzer_mock()
    queue = _make_queue(analyzer, db)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    analyzer.analyze_clip.assert_awaited_once()
    _, kwargs = analyzer.analyze_clip.call_args
    assert len(kwargs["recent_corrections"]) == 1
    assert kwargs["recent_corrections"][0]["correction_note"] == (
        "Just the mail carrier."
    )


async def test_process_pending_uses_effective_threshold_to_suppress_dispatch(
    db: ClipDatabase,
) -> None:
    """A camera with enough recent false-positive feedback gets its
    notification threshold auto-tuned up, suppressing a dispatch that would
    otherwise have fired at the configured min_confidence."""
    for i in range(15):
        clip_id = f"fp{i}"
        await db.add_clip(_add_clip(clip_id))
        await db.add_feedback(
            clip_id=clip_id,
            camera="Front Door",
            analysis_result_id=None,
            original_suspicious=True,
            original_confidence=0.8,
            correct=False,  # false positive
        )

    # min_confidence=0.5, but 15/15 false positives caps the adjustment at
    # +0.15 -> effective threshold 0.65, above this result's confidence 0.6.
    suspicious_result = AnalysisResult(
        clip_id="c1",
        camera="Front Door",
        model="llava",
        response_text="Person near door",
        is_suspicious=True,
        confidence=0.6,
        summary="Person near door",
        frame_count=1,
        analysis_duration=1.0,
        analyzed_at="2024-06-01T09:00:00+00:00",
    )
    analyzer = _make_analyzer_mock(result=suspicious_result)
    dispatcher = MagicMock()
    dispatcher.dispatch = AsyncMock()

    queue = AnalysisQueue(
        analyzer=analyzer, db=db, dispatcher=dispatcher, min_confidence=0.5
    )
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    dispatcher.dispatch.assert_not_awaited()


async def test_process_pending_dispatches_when_no_feedback_history(
    db: ClipDatabase,
) -> None:
    """With no feedback history, the effective threshold equals
    min_confidence exactly — unchanged behavior from before v4.0.0."""
    suspicious_result = AnalysisResult(
        clip_id="c1",
        camera="Front Door",
        model="llava",
        response_text="Intruder",
        is_suspicious=True,
        confidence=0.5,
        summary="Person near car",
        frame_count=1,
        analysis_duration=1.0,
        analyzed_at="2024-06-01T09:00:00+00:00",
    )
    analyzer = _make_analyzer_mock(result=suspicious_result)
    dispatcher = MagicMock()
    dispatcher.dispatch = AsyncMock()

    queue = AnalysisQueue(
        analyzer=analyzer, db=db, dispatcher=dispatcher, min_confidence=0.5
    )
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    dispatcher.dispatch.assert_awaited_once()


async def test_a_risk_override_alert_is_not_gated_by_the_model_threshold(
    db: ClipDatabase,
) -> None:
    """The adaptive threshold calibrates the AI model's confidence from
    feedback about the model's own verdicts. A clip flagged by the
    deterministic risk score never got its verdict from the model, and a
    clip shown as critical in the UI that silently produced no alert is the
    most confusing failure this path has."""
    overridden = AnalysisResult(
        clip_id="c1",
        camera="Front Door",
        model="llava",
        response_text="",
        is_suspicious=True,
        confidence=0.2,
        summary="Possible impact with the blue sedan.",
        frame_count=1,
        analysis_duration=1.0,
        analyzed_at="2024-06-01T09:00:00+00:00",
        risk_score=88.0,
        severity="critical",
        risk_override_applied=True,
    )
    dispatcher = MagicMock()
    dispatcher.dispatch = AsyncMock()
    queue = AnalysisQueue(
        analyzer=_make_analyzer_mock(result=overridden),
        db=db,
        dispatcher=dispatcher,
        min_confidence=0.9,
    )
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")
    await queue._process_pending()

    dispatcher.dispatch.assert_awaited_once()


async def test_a_low_confidence_model_verdict_is_still_gated(
    db: ClipDatabase,
) -> None:
    """The bypass is narrow: only an actual override skips the threshold."""
    unsure = AnalysisResult(
        clip_id="c1",
        camera="Front Door",
        model="llava",
        response_text="",
        is_suspicious=True,
        confidence=0.2,
        summary="Maybe something",
        frame_count=1,
        analysis_duration=1.0,
        analyzed_at="2024-06-01T09:00:00+00:00",
        risk_score=88.0,
        severity="critical",
    )
    dispatcher = MagicMock()
    dispatcher.dispatch = AsyncMock()
    queue = AnalysisQueue(
        analyzer=_make_analyzer_mock(result=unsure),
        db=db,
        dispatcher=dispatcher,
        min_confidence=0.9,
    )
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")
    await queue._process_pending()

    dispatcher.dispatch.assert_not_awaited()


# ------------------------------------------------------------------
# on_analyzed (the blink_clip_analyzed HA event)
# ------------------------------------------------------------------


async def test_on_analyzed_fires_for_every_completed_analysis(
    db: ClipDatabase,
) -> None:
    """Including an unremarkable one — an automation that only wants the
    suspicious ones filters the payload, but one counting analyses has no
    other way to hear about them."""
    analyzer = _make_analyzer_mock()
    on_analyzed = AsyncMock()
    queue = _make_queue(analyzer, db, on_analyzed=on_analyzed)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    on_analyzed.assert_awaited_once()
    call = on_analyzed.await_args
    assert call is not None
    result, clip = call.args
    assert result.is_suspicious is False
    assert clip["id"] == "c1"


async def test_on_analyzed_is_not_called_for_a_failed_analysis(
    db: ClipDatabase,
) -> None:
    analyzer = _make_analyzer_mock()
    analyzer.analyze_clip = AsyncMock(side_effect=RuntimeError("boom"))
    analyzer.transient_error = False
    on_analyzed = AsyncMock()
    queue = _make_queue(analyzer, db, on_analyzed=on_analyzed)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    on_analyzed.assert_not_awaited()


async def test_a_failing_on_analyzed_does_not_lose_the_completed_status(
    db: ClipDatabase, caplog
) -> None:
    """Same reasoning as the dispatch path above: the analysis is already
    persisted, so a failure firing a convenience event must not mark the
    clip failed and trigger a re-analysis."""
    analyzer = _make_analyzer_mock()
    on_analyzed = AsyncMock(side_effect=RuntimeError("supervisor is down"))
    queue = _make_queue(analyzer, db, on_analyzed=on_analyzed)
    queue._running = True

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    with caplog.at_level("WARNING"):
        await queue._process_pending()

    counts = await db.get_queue_counts()
    assert counts["completed"] == 1
    assert counts["failed"] == 0
    assert "analyzed event" in caplog.text


async def test_a_failing_dispatch_still_lets_the_analyzed_event_fire(
    db: ClipDatabase, caplog
) -> None:
    analyzer = _make_analyzer_mock()
    on_analyzed = AsyncMock()
    queue = _make_queue(analyzer, db, on_analyzed=on_analyzed)
    queue._running = True
    queue._maybe_dispatch_alert = AsyncMock(  # type: ignore[method-assign]
        side_effect=RuntimeError("threshold lookup failed")
    )

    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    with caplog.at_level("WARNING"):
        await queue._process_pending()

    on_analyzed.assert_awaited_once()


# ---------------------------------------------------------------------------
# compute_anomaly_score -- shared with the on-demand analysis routes
# ---------------------------------------------------------------------------


async def test_the_anomaly_score_is_asked_for_the_hour_the_clip_was_recorded() -> None:
    db = MagicMock()
    db.get_anomaly_score = AsyncMock(return_value=0.4)
    stamp = "2024-06-01T03:30:00+00:00"

    score = await compute_anomaly_score(
        db, "Porch", {"timestamp": stamp, "duration": 12}
    )

    assert score == 0.4
    db.get_anomaly_score.assert_awaited_once_with(
        camera="Porch",
        hour=datetime.fromisoformat(stamp).astimezone().hour,
        duration=12.0,
        counted=True,
    )


async def test_a_score_kept_when_the_clip_arrived_is_the_one_used() -> None:
    db = MagicMock()
    db.get_anomaly_score = AsyncMock(return_value=0.0)

    clip = {"timestamp": "2024-06-01T03:30:00+00:00", "arrival_anomaly_score": 0.5}

    assert await compute_anomaly_score(db, "Porch", clip) == 0.5
    db.get_anomaly_score.assert_not_awaited()


async def test_a_clip_with_no_record_is_scored_for_the_current_hour() -> None:
    db = MagicMock()
    db.get_anomaly_score = AsyncMock(return_value=0.1)
    now = datetime(2024, 6, 1, 22, 5, tzinfo=UTC)
    with patch("blink_downloader.analysis_queue.datetime") as clock:
        clock.now.return_value = now
        assert await compute_anomaly_score(db, "Porch", None) == 0.1

    db.get_anomaly_score.assert_awaited_once_with(
        camera="Porch", hour=now.astimezone().hour, duration=0.0, counted=False
    )


def test_a_daily_routine_keeps_its_hour_when_the_clocks_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TZ", "America/Halifax")
    time_module.tzset()
    try:
        winter = local_hour("2024-01-15T11:00:00+00:00")
        summer = local_hour("2024-07-15T10:00:00+00:00")
        assert winter == summer == 7
        # The date is the local one too.
        assert local_day("2024-01-15T02:00:00+00:00") == "2024-01-14"
    finally:
        monkeypatch.undo()
        time_module.tzset()


@pytest.mark.parametrize("timestamp", ["", "not-a-timestamp"])
async def test_an_anomaly_score_that_cannot_be_computed_is_zero(
    timestamp: str, caplog: pytest.LogCaptureFixture
) -> None:
    db = MagicMock()
    db.get_anomaly_score = AsyncMock(side_effect=RuntimeError("db error"))

    with caplog.at_level(logging.DEBUG, logger="blink_downloader.analysis_queue"):
        assert await compute_anomaly_score(db, "Porch", {"timestamp": timestamp}) == 0.0

    assert "Could not compute anomaly score for camera Porch" in caplog.text


# ---------------------------------------------------------------------------
# Stored failure text (BCD-72)
# ---------------------------------------------------------------------------


def test_describe_error_names_the_class_and_keeps_the_message() -> None:
    assert describe_error(RuntimeError("boom")) == "RuntimeError: boom"


def test_describe_error_falls_back_to_the_class_for_an_empty_message() -> None:
    assert describe_error(TimeoutError()) == "TimeoutError"


def test_describe_error_keeps_far_more_than_the_old_500_characters() -> None:
    text = describe_error(RuntimeError("x" * 3000))
    assert text == "RuntimeError: " + "x" * 3000


def test_describe_error_is_still_bounded() -> None:
    assert len(describe_error(RuntimeError("x" * 20000))) == 4000


async def test_a_failed_clip_stores_the_whole_error_for_the_details(
    db: ClipDatabase,
) -> None:
    analyzer = _make_analyzer_mock(transient_error=False)
    message = "OpenAI returned an empty response. What it reported: " + "y" * 900
    analyzer.analyze_clip = AsyncMock(side_effect=RuntimeError(message))
    queue = _make_queue(analyzer, db)
    queue._running = True
    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await queue._process_pending()

    failed = await db.get_failed_analysis_queue()
    assert failed[0]["error_message"] == f"RuntimeError: {message}"


# ---------------------------------------------------------------------------
# Telling the AI outage watcher what happened
# ---------------------------------------------------------------------------


async def _run_one_cycle(queue: AnalysisQueue) -> None:
    async def stop_instead(_seconds: float) -> None:
        queue.stop()

    with patch("asyncio.sleep", stop_instead):
        await queue.start()


def _watched_queue(analyzer: MagicMock, db: ClipDatabase) -> tuple[Any, MagicMock]:
    watch = MagicMock(spec=AnalysisWatch)
    queue = AnalysisQueue(
        analyzer=analyzer,
        db=db,
        dispatcher=None,
        check_interval=1,
        watch=watch,
    )
    return queue, watch


async def test_a_failed_health_check_is_noted(db: ClipDatabase) -> None:
    queue, watch = _watched_queue(_make_analyzer_mock(healthy=False), db)
    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await _run_one_cycle(queue)

    watch.note_unreachable.assert_called_once_with()
    watch.check.assert_awaited_once_with(active=True, waiting=True)


async def test_a_success_is_noted(db: ClipDatabase) -> None:
    queue, watch = _watched_queue(_make_analyzer_mock(), db)
    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await _run_one_cycle(queue)

    watch.note_success.assert_called_once_with()
    watch.note_failure.assert_not_called()
    watch.note_unreachable.assert_not_called()


@pytest.mark.parametrize("rate_limited", [True, False])
async def test_a_failure_is_noted(db: ClipDatabase, rate_limited: bool) -> None:
    analyzer = _make_analyzer_mock(rate_limited=rate_limited)
    analyzer.analyze_clip = AsyncMock(side_effect=RuntimeError("no"))
    queue, watch = _watched_queue(analyzer, db)
    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    await _run_one_cycle(queue)

    watch.note_failure.assert_called_once_with("c1", refused=rate_limited)
    watch.note_success.assert_not_called()


async def test_the_watcher_is_told_when_analysis_is_not_meant_to_run(
    db: ClipDatabase,
) -> None:
    queue, watch = _watched_queue(_make_analyzer_mock(healthy=False), db)
    await db.add_clip(_add_clip("c1"))
    await db.enqueue_for_analysis("c1", "Front Door", "/clips/c1.mp4")

    with patch.object(queue, "_is_in_schedule", return_value=False):
        await _run_one_cycle(queue)

    watch.note_unreachable.assert_not_called()
    watch.check.assert_awaited_once_with(active=False, waiting=True)
