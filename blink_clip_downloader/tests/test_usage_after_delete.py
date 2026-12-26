"""What was spent analyzing a clip stays on the AI Usage tab once the clip is gone.

``analysis_results`` rows cascade away with their clip, so their token counts
are kept in ``removed_analysis_usage`` and read back through the
``analysis_usage`` view.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from blink_downloader.backup import (
    BackupArchive,
    RestoreHooks,
    create_backup,
    restore_backup,
)
from blink_downloader.database import ClipDatabase
from tests.backup_helpers import add_clip
from tests.conftest import _ALL_TABLES


async def _analyze(db: ClipDatabase, clip_id: str, **extra: Any) -> None:
    await db.add_analysis_result(
        {
            "clip_id": clip_id,
            "camera": "Front Door",
            "model": "gpt-4o",
            "analyzed_at": datetime.now(UTC).isoformat(),
            "tokens_prompt": 1000,
            "tokens_completion": 100,
            **extra,
        }
    )


async def _analyzed_clips(db: ClipDatabase, media_dir: Path) -> None:
    """Two clips, one of them analyzed twice and escalated once."""
    await add_clip(db, "c1", media_dir)
    await add_clip(db, "c2", media_dir)
    await _analyze(
        db,
        "c1",
        escalation_model="claude-opus",
        escalation_provider="anthropic",
        escalation_tokens_prompt=500,
        escalation_tokens_completion=50,
    )
    await _analyze(db, "c1")
    await _analyze(db, "c2")


async def _usage(db: ClipDatabase) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    totals = await db.get_token_usage_stats()
    daily = await db.get_daily_usage_stats()
    totals["by_model"].sort(key=lambda r: (r["model"], r["escalated"]))
    daily.sort(key=lambda r: (r["day"], r["model"], r["escalated"]))
    return totals, daily


async def test_deleting_clips_leaves_the_camera_chart_alone(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _analyzed_clips(db, tmp_path)
    before = await db.get_daily_camera_analyses()
    assert [(row["camera"], row["analyses"]) for row in before] == [("Front Door", 3)]

    await db.delete_clip("c1")

    assert await db.get_daily_camera_analyses() == before


@pytest.mark.parametrize("delete_by", ["id", "file path", "archive"])
async def test_deleting_clips_leaves_the_usage_figures_alone(
    db: ClipDatabase, tmp_path: Path, delete_by: str
) -> None:
    await _analyzed_clips(db, tmp_path)
    before = await _usage(db)
    assert before[0]["total_analyses"] == 3
    assert before[0]["total_escalations"] == 1
    assert before[0]["total_tokens"] == 3 * 1100 + 550

    if delete_by == "id":
        assert await db.delete_clip("c1")
        assert await db.delete_clip("c2")
    elif delete_by == "file path":
        for clip_id in ("c1", "c2"):
            assert await db.delete_clip_by_path(str(tmp_path / f"{clip_id}.mp4"))
    else:
        assert db._pool is not None
        await db._pool.execute("UPDATE clips SET archived=TRUE, archive_path='a.zip'")
        assert await db.delete_clips_by_archive_path("a.zip") == 2

    assert await db.get_analysis_for_clip("c1") is None
    assert await _usage(db) == before


async def test_clear_stats_hides_the_usage_of_deleted_clips_too(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _analyzed_clips(db, tmp_path)
    await db.delete_clip("c1")
    await db.clear_ai_usage_stats()

    totals, daily = await _usage(db)
    assert totals["total_tokens"] == 0
    assert totals["by_model"] == []
    assert daily == []


async def test_a_restored_clip_is_counted_once(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _analyzed_clips(db, tmp_path)
    before = await _usage(db)
    target = tmp_path / "backup.zip"
    await create_backup(
        db, target, addon_version="6.3.0", clip_folder="/share/blink-clips"
    )
    archive = BackupArchive.open(target)

    await db.delete_clip("c1")
    await restore_backup(db, archive, replace_settings=False, hooks=RestoreHooks())
    assert await db.get_analysis_for_clip("c1") is not None
    assert await _usage(db) == before

    # Deleted again, it is kept once, not once for each time.
    await db.delete_clip("c1")
    assert await _usage(db) == before


async def test_a_backup_carries_the_usage_of_deleted_clips(
    db: ClipDatabase, tmp_path: Path
) -> None:
    await _analyzed_clips(db, tmp_path)
    before = await _usage(db)
    await db.delete_clip("c1")
    target = tmp_path / "backup.zip"
    await create_backup(
        db, target, addon_version="6.3.0", clip_folder="/share/blink-clips"
    )

    assert db._pool is not None
    await db._pool.execute(f"TRUNCATE {_ALL_TABLES} RESTART IDENTITY CASCADE")
    await restore_backup(
        db,
        BackupArchive.open(target),
        replace_settings=False,
        hooks=RestoreHooks(),
    )

    assert await _usage(db) == before
