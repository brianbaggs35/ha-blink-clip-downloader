"""Newest clips are analyzed first, without starving the backlog or letting
late analyses undo what newer clips taught a camera (BCD-177)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from blink_downloader.analysis_queue import AnalysisQueue
from blink_downloader.analyzer import AnalysisResult, ClipAnalyzer
from blink_downloader.database import ClipDatabase
from blink_downloader.scene_baseline import MIN_SAMPLES, SceneChange
from blink_downloader.security import VehicleSignature
from blink_downloader.security.vehicles import SIGNATURE_MIN_SAMPLES

_CAMERA = "Front Door"


def _stamp(hours_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat()


def _result(clip_id: str) -> AnalysisResult:
    return AnalysisResult(
        clip_id=clip_id,
        camera=_CAMERA,
        model="llava",
        response_text="All clear",
        is_suspicious=False,
        confidence=0.1,
        summary="Normal",
        frame_count=3,
        analysis_duration=2.0,
        analyzed_at=datetime.now(UTC).isoformat(),
    )


class _Analyzer:
    """Records the order clips are analyzed in."""

    def __init__(self) -> None:
        self.analyzed: list[str] = []
        self.scores: dict[str, float] = {}
        self.fail: set[str] = set()
        self.limited: set[str] = set()
        self.during: Any = None
        self.mock = MagicMock(spec=ClipAnalyzer)
        self.mock.rate_limited = False
        self.mock.transient_error = True
        self.mock.health_check = AsyncMock(return_value=True)
        self.mock.analyze_clip = AsyncMock(side_effect=self._analyze)

    async def _analyze(self, **kwargs: Any) -> AnalysisResult:
        clip_id = kwargs["clip_id"]
        self.analyzed.append(clip_id)
        self.scores[clip_id] = kwargs["anomaly_score"]
        self.mock.rate_limited = clip_id in self.limited
        if self.during is not None:
            await self.during(clip_id)
        if clip_id in self.fail or clip_id in self.limited:
            raise RuntimeError("provider unavailable")
        return _result(clip_id)


def _queue(
    db: ClipDatabase, analyzer: _Analyzer, batch_size: int = 100
) -> AnalysisQueue:
    queue = AnalysisQueue(analyzer.mock, db, None, batch_size=batch_size)
    queue._running = True
    return queue


async def _add(db: ClipDatabase, clip_id: str, hours_ago: float) -> None:
    await db.add_clip(
        {
            "id": clip_id,
            "camera": _CAMERA,
            "path": f"/clips/{clip_id}.mp4",
            "timestamp": _stamp(hours_ago),
        }
    )
    await db.enqueue_for_analysis(clip_id, _CAMERA, f"/clips/{clip_id}.mp4")


async def test_clips_go_by_when_they_were_recorded_not_queued(
    db: ClipDatabase,
) -> None:
    await _add(db, "middle", 20)
    await _add(db, "newest", 10)
    await _add(db, "oldest", 30)
    analyzer = _Analyzer()
    await _queue(db, analyzer)._process_pending()
    assert analyzer.analyzed == ["newest", "middle", "oldest"]


async def test_a_new_clip_goes_ahead_of_fifty_old_ones(db: ClipDatabase) -> None:
    for i in range(50):
        await _add(db, f"old{i:02}", 100 - i)
    await _add(db, "new", 0)
    analyzer = _Analyzer()
    await _queue(db, analyzer, batch_size=1)._process_pending()
    assert analyzer.analyzed == ["new"]


async def test_a_clip_arriving_during_a_batch_is_next(db: ClipDatabase) -> None:
    for i in range(3):
        await _add(db, f"old{i}", 10 - i)
    analyzer = _Analyzer()

    async def arrive(clip_id: str) -> None:
        if clip_id == "old2":
            await _add(db, "new", 0)

    analyzer.during = arrive
    await _queue(db, analyzer)._process_pending()
    assert analyzer.analyzed == ["old2", "new", "old1", "old0"]


async def test_constant_new_clips_cannot_starve_the_oldest(db: ClipDatabase) -> None:
    for i in range(5):
        await _add(db, f"old{i}", 100 - i)
    await _add(db, "new00", 0.5)
    analyzer = _Analyzer()
    arrivals = 0

    async def arrive(_clip_id: str) -> None:
        nonlocal arrivals
        arrivals += 1
        await _add(db, f"new{arrivals:02}", 0)

    analyzer.during = arrive
    queue = _queue(db, analyzer, batch_size=3)
    for _ in range(4):
        await queue._process_pending()

    backlog = [(i, c) for i, c in enumerate(analyzer.analyzed) if c.startswith("old")]
    # One turn in four, oldest first, counted across batches.
    assert backlog == [(3, "old0"), (7, "old1"), (11, "old2")]


@pytest.mark.parametrize("stamp", ["", "not a time", "2020-01-01T08:00:00"])
async def test_only_a_recently_recorded_clip_counts_towards_the_turns(
    db: ClipDatabase, stamp: str
) -> None:
    for i in range(5):
        await db.add_clip(
            {"id": f"c{i}", "camera": _CAMERA, "path": "/c.mp4", "timestamp": stamp}
        )
        await db.enqueue_for_analysis(f"c{i}", _CAMERA, "/c.mp4")
    analyzer = _Analyzer()
    await _queue(db, analyzer)._process_pending()
    # No clip is new, so the oldest never needs a turn of its own.
    assert analyzer.analyzed == ["c4", "c3", "c2", "c1", "c0"]


async def test_a_rate_limit_does_not_use_up_the_oldest_clips_turn(
    db: ClipDatabase,
) -> None:
    await _add(db, "old", 50)
    await _add(db, "older", 60)
    for i in range(3):
        await _add(db, f"new{i}", 0.3 - i / 10)
    analyzer = _Analyzer()
    analyzer.limited = {"older"}
    queue = _queue(db, analyzer)
    await queue._process_pending()
    assert analyzer.analyzed == ["new2", "new1", "new0", "older"]

    analyzer.limited = set()
    analyzer.analyzed.clear()
    await queue._process_pending()
    assert analyzer.analyzed == ["older", "old"]


async def test_a_requeued_clip_waits_for_the_next_cycle(db: ClipDatabase) -> None:
    await _add(db, "old", 10)
    await _add(db, "flaky", 1)
    analyzer = _Analyzer()
    analyzer.fail = {"flaky"}
    queue = _queue(db, analyzer)
    await queue._process_pending()
    assert analyzer.analyzed == ["flaky", "old"]
    await queue._process_pending()
    assert analyzer.analyzed == ["flaky", "old", "flaky"]


async def test_the_status_says_when_the_oldest_waiting_clip_was_recorded(
    db: ClipDatabase,
) -> None:
    queue = _queue(db, _Analyzer())
    assert (await queue.get_queue_status())["oldest_pending"] is None
    await _add(db, "new", 1)
    await _add(db, "old", 30)
    oldest = (await db.get_clip("old") or {})["timestamp"]
    assert (await queue.get_queue_status())["oldest_pending"] == oldest
    assert await ClipDatabase().get_oldest_pending_recorded_at() is None


async def test_analysis_order_does_not_change_a_clips_anomaly_score(
    db: ClipDatabase,
) -> None:
    """Activity is learned when a clip arrives, so the score each clip is
    analyzed with is the one it arrived with."""
    await _add(db, "old", 30)
    await _add(db, "new", 1)
    assert db._pool is not None
    await db._pool.execute(
        "UPDATE clips SET arrival_anomaly_score = CASE id "
        "WHEN 'old' THEN 0.5 ELSE 0.1 END"
    )
    analyzer = _Analyzer()
    await _queue(db, analyzer)._process_pending()
    assert analyzer.scores == {"new": 0.1, "old": 0.5}


# -- learned background ------------------------------------------------

_BEFORE = [0.8] * 256
_AFTER = [0.4] * 256


async def _learn(
    db: ClipDatabase, thumbnail: list[float], hours_ago: float, *, night: bool = False
) -> SceneChange:
    return await db.record_scene_baseline(
        "Yard", thumbnail, night=night, recorded_at=_stamp(hours_ago)
    )


@pytest.mark.parametrize("night", [False, True])
async def test_a_backlog_cannot_bring_back_the_view_before_a_move(
    db: ClipDatabase, night: bool
) -> None:
    for i in range(MIN_SAMPLES):
        await _learn(db, _BEFORE, 100 - i, night=night)

    # The camera is moved, and old clips are analyzed between the new ones.
    changes = []
    for i in range(5):
        changes.append(await _learn(db, _AFTER, 10 - i, night=night))
        await _learn(db, _BEFORE, 50, night=night)
    assert changes[-1] == SceneChange.MOVED

    # Then the rest of the backlog, all from before the move.
    for i in range(8):
        assert await _learn(db, _BEFORE, 60 + i, night=night) == SceneChange.NONE
    assert await db.get_scene_deviation("Yard", _AFTER, night) == pytest.approx(0.0)


async def test_a_young_background_learns_from_clips_in_any_order(
    db: ClipDatabase,
) -> None:
    for i in range(MIN_SAMPLES):
        await _learn(db, _BEFORE, 1 + i)
    assert await db.get_scene_deviation("Yard", _BEFORE) == pytest.approx(0.0)


async def test_a_clip_with_a_future_or_unreadable_time_does_not_stop_learning(
    db: ClipDatabase,
) -> None:
    for i in range(MIN_SAMPLES - 1):
        await _learn(db, _BEFORE, 100 - i)
    await _learn(db, _BEFORE, -1000)
    await db.record_scene_baseline("Yard", _BEFORE, recorded_at="not a time")
    await db.record_scene_baseline("Yard", _BEFORE, recorded_at="2024-06-01T08:00:00")
    changes = [await _learn(db, _AFTER, 0) for _ in range(5)]
    assert changes[-1] == SceneChange.MOVED


async def test_a_rename_keeps_how_far_the_learning_has_got(db: ClipDatabase) -> None:
    for i in range(MIN_SAMPLES):
        await _learn(db, _BEFORE, 40 - i)
    await db.save_vehicle_signature(
        "Yard", _signature(0.1, SIGNATURE_MIN_SAMPLES), recorded_at=_stamp(20)
    )
    await db.rename_camera("Yard", "Garden")
    for _ in range(8):
        await db.record_scene_baseline("Garden", _AFTER, recorded_at=_stamp(90))
    await db.save_vehicle_signature(
        "Garden", _signature(0.7, 9), recorded_at=_stamp(90)
    )
    assert await db.get_scene_deviation("Garden", _BEFORE) == pytest.approx(0.0)
    kept = await db.get_vehicle_signature("Garden")
    assert kept is not None
    assert kept.box[0] == pytest.approx(0.1)


# -- learned protected vehicle -----------------------------------------


def _signature(left: float, samples: int) -> VehicleSignature:
    return VehicleSignature(
        box=(left, 0.2, 0.5, 0.6), histogram=(1.0,), sample_count=samples
    )


async def _learned_left(db: ClipDatabase) -> float:
    signature = await db.get_vehicle_signature("Yard")
    assert signature is not None
    return signature.box[0]


async def test_a_backlog_cannot_move_a_trusted_vehicle_signature_back(
    db: ClipDatabase,
) -> None:
    await db.save_vehicle_signature("Yard", _signature(0.3, 1), recorded_at=_stamp(1))
    # Not trusted yet, so older sightings still help it get there.
    await db.save_vehicle_signature(
        "Yard", _signature(0.2, SIGNATURE_MIN_SAMPLES), recorded_at=_stamp(9)
    )
    assert await _learned_left(db) == pytest.approx(0.2)

    await db.save_vehicle_signature("Yard", _signature(0.9, 5), recorded_at=_stamp(5))
    assert await _learned_left(db) == pytest.approx(0.2)

    await db.save_vehicle_signature("Yard", _signature(0.4, 5), recorded_at=_stamp(0))
    assert await _learned_left(db) == pytest.approx(0.4)

    # A clip that does not say when it was recorded is taken as it comes.
    await db.save_vehicle_signature("Yard", _signature(0.5, 6))
    assert await _learned_left(db) == pytest.approx(0.5)
