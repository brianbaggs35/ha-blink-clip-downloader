"""What the Dashboard tab counts (database/dashboard.py)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from blink_downloader.database import ClipDatabase
from blink_downloader.database.dashboard import summarize_dashboard

# Half past noon today, in the machine's own zone: days and hours are local.
NOON = datetime.now().astimezone().replace(hour=12, minute=30, second=0, microsecond=0)


def _at(**ago: float) -> str:
    return (NOON - timedelta(**ago)).astimezone(UTC).isoformat()


def _row(clip_id: str, **values) -> dict:
    return {
        "id": clip_id,
        "camera": "Front Door",
        "timestamp": _at(hours=1),
        "analyzed": True,
        "severity": "routine",
        "summary": f"Summary of {clip_id}",
        "household": False,
        "suspicious": False,
    } | values


def test_an_empty_week_has_seven_days_and_a_full_day_of_hours():
    found = summarize_dashboard([], {}, NOON)

    assert [d["clips"] for d in found["days"]] == [0] * 7
    assert found["days"][-1]["date"] == NOON.date().isoformat()
    assert found["days"][0]["date"] == (NOON.date() - timedelta(days=6)).isoformat()
    assert len(found["hours"]) == 24
    assert found["hours"][-1]["hour"] == 12
    assert found["today"] == {"attention": 0, "noted": 0, "clear": 0, "unchecked": 0}
    assert found["attention"] == []
    assert found["detection"] is False


def test_today_is_split_into_one_verdict_per_clip():
    rows = [
        _row("bad", suspicious=True, severity="critical"),
        _row("noted", severity="notable"),
        _row("clear"),
        _row("unsaid", severity=""),
        _row("new", analyzed=False, severity=""),
        _row("old", timestamp=_at(days=1), suspicious=True),
    ]

    found = summarize_dashboard(rows, {}, NOON)

    assert found["today"] == {"attention": 1, "noted": 1, "clear": 2, "unchecked": 1}
    assert found["days"][-1]["clips"] == 5
    assert found["days"][-1]["attention"] == 1
    assert found["days"][-2]["attention"] == 1


def test_each_clip_counts_once_an_hour_by_what_matters_most_in_it():
    rows = [_row(name) for name in ("person", "car", "cat", "bin", "nothing")]
    labels = {
        "person": {"car", "person", "dog"},
        "car": {"car", "cat"},
        "cat": {"cat"},
        "bin": {"potted plant"},
    }

    found = summarize_dashboard(rows, labels, NOON)

    last_hour = found["hours"][-2]
    assert last_hour == {
        "hour": 11,
        "person": 1,
        "vehicle": 1,
        "animal": 1,
        "other": 2,
    }
    assert found["detection"] is True
    assert found["days"][-1]["people"] == 1


def test_the_hours_cover_the_past_day_and_no_more():
    rows = [
        _row("now", timestamp=_at(minutes=0)),
        _row("edge", timestamp=_at(hours=23, minutes=30)),
        _row("gone", timestamp=_at(hours=23, minutes=31)),
    ]

    found = summarize_dashboard(rows, {}, NOON)

    assert found["hours"][-1]["other"] == 1
    assert found["hours"][0]["other"] == 1
    assert sum(h["other"] for h in found["hours"]) == 2


def test_the_newest_few_from_today_and_yesterday_are_listed_for_a_look():
    rows = [_row(f"c{i}", suspicious=True, household=True) for i in range(6)]
    rows.append(_row("yesterday", suspicious=True, timestamp=_at(days=1)))
    rows.append(_row("older", suspicious=True, timestamp=_at(days=3)))

    found = summarize_dashboard(rows, {}, NOON)

    assert [c["clip_id"] for c in found["attention"]] == ["c0", "c1", "c2", "c3", "c4"]
    assert found["attention"][0] == {
        "clip_id": "c0",
        "camera": "Front Door",
        "timestamp": rows[0]["timestamp"],
        "summary": "Summary of c0",
    }
    assert found["days"][-1]["household"] == 6

    older = summarize_dashboard(rows[-2:], {}, NOON)
    assert [c["clip_id"] for c in older["attention"]] == ["yesterday"]


def test_a_time_without_a_zone_is_utc_and_a_broken_one_is_left_out():
    rows = [
        _row("naive", timestamp=_at(hours=1).removesuffix("+00:00")),
        _row("broken", timestamp="yesterday-ish"),
        _row("ancient", timestamp=_at(days=30)),
    ]

    found = summarize_dashboard(rows, {}, NOON)

    assert sum(d["clips"] for d in found["days"]) == 1
    assert found["hours"][-2]["other"] == 1


async def _clip(db: ClipDatabase, clip_id: str, when: datetime) -> None:
    await db.add_clip(
        {
            "id": clip_id,
            "camera": "Front",
            "path": f"/share/blink-clips/{clip_id}.mp4",
            "timestamp": when.astimezone(UTC).isoformat(),
            "size_bytes": 100,
            "duration": 5,
            "source": "pir",
            "network_id": 1,
        }
    )


async def _verdict(
    db: ClipDatabase, clip_id: str, suspicious: bool, hours_ago: int, summary: str
) -> int | None:
    await db.add_analysis_result(
        {
            "clip_id": clip_id,
            "camera": "Front",
            "model": "m",
            "is_suspicious": suspicious,
            "summary": summary,
            "analyzed_at": (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat(),
        }
    )
    latest = await db.get_analysis_for_clip(clip_id)
    assert latest is not None
    return latest["id"]


async def test_the_latest_verdict_and_a_persons_answer_are_what_count(db):
    now = datetime.now(UTC)
    for clip_id in ("flagged", "cleared", "rerun"):
        await _clip(db, clip_id, now)
    await _clip(db, "long-ago", now - timedelta(days=40))
    await _verdict(db, "flagged", True, 1, "A stranger at the door")
    result = await _verdict(db, "cleared", True, 1, "A courier")
    await db.add_feedback(
        "cleared", "Front", result, True, 0.9, False, corrected_suspicious=False
    )
    await _verdict(db, "rerun", True, 2, "First look")
    await _verdict(db, "rerun", False, 1, "Second look")

    found = await db.get_dashboard()

    assert [c["clip_id"] for c in found["attention"]] == ["flagged"]
    assert found["attention"][0]["summary"] == "A stranger at the door"
    assert found["today"]["attention"] == 1
    assert found["today"]["clear"] == 2
    assert sum(d["clips"] for d in found["days"]) == 3
    assert found["detection"] is False


async def test_detected_labels_reach_the_figures(db):
    await _clip(db, "walker", datetime.now(UTC))
    assert db._pool is not None
    await db._pool.execute(
        "INSERT INTO detected_objects (clip_id, label) "
        "VALUES ('walker', 'person'), ('walker', 'person'), ('walker', 'car')"
    )

    found = await db.get_dashboard()

    assert found["detection"] is True
    assert found["days"][-1]["people"] == 1
    assert sum(h["person"] for h in found["hours"]) == 1
    assert sum(h["vehicle"] for h in found["hours"]) == 0


async def test_without_a_database_there_is_nothing_to_show():
    found = await ClipDatabase("postgresql://unused").get_dashboard()

    assert found["attention"] == []
    assert sum(d["clips"] for d in found["days"]) == 0
