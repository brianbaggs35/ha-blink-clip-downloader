"""A downloaded clip is handed over even when a step after it fails (BCD-189)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from blinkpy.auth import UnauthorizedError

from blink_downloader import tracker as tracker_module
from blink_downloader.analysis_queue import AnalysisQueue
from blink_downloader.app import BlinkClipDownloaderApp
from blink_downloader.database import ClipDatabase
from blink_downloader.tracker import ClipTracker


def _listed(*ids: int) -> list[dict]:
    """Clips as Blink lists them, recorded a minute apart."""
    return [
        {
            "id": clip_id,
            "device_name": "Front Door",
            "media": f"http://blink.test/{clip_id}.mp4",
            "created_at": f"2024-06-15T08:{clip_id:02d}:00+00:00",
            "duration": 5,
        }
        for clip_id in ids
    ]


def _build_app(base_config, db: ClipDatabase) -> BlinkClipDownloaderApp:
    """The real app, downloader, tracker and database; only the network, the
    notifications and the parts of a poll that play no part are replaced."""
    base_config.enable_library_db = True
    app = BlinkClipDownloaderApp(base_config)
    app._db = db
    app._downloader._db = db
    app._gdrive_queue._db = db
    app._downloader._blink = MagicMock()
    app._downloader._persist_auth = MagicMock()
    app._downloader.refresh_camera_state = AsyncMock()

    async def stream(url: str, dest: Path) -> int:
        dest.write_bytes(url.encode())
        return len(url)

    app._downloader._stream_to_file = stream  # type: ignore[method-assign]
    app._downloader._fetch_clip_list = AsyncMock(return_value=([], True))
    app._battery_monitor.check_and_alert = AsyncMock()
    app._archiver.run = AsyncMock(return_value=[])
    app._storage.apply_retention_policy_paths = MagicMock(return_value=[])
    for name in ("notify", "fire_event", "update_sensor", "call_webhook"):
        setattr(app._notifier, name, AsyncMock(return_value=True))
    app._publish_storage_sensors = AsyncMock()  # type: ignore[method-assign]
    app._analysis_queue = AnalysisQueue(
        analyzer=MagicMock(), db=db, dispatcher=None, check_interval=60
    )
    return app


@pytest.fixture
def app(base_config, db):
    return _build_app(base_config, db)


def _announced(app: BlinkClipDownloaderApp) -> list[str]:
    calls = app._notifier.fire_event.await_args_list  # type: ignore[attr-defined]
    return sorted(str(call.args[1]["clip_id"]) for call in calls)


async def _queued(db: ClipDatabase) -> list[str]:
    return sorted(row["clip_id"] for row in await db.get_pending_analysis(limit=50))


async def _poll(app: BlinkClipDownloaderApp, listed: list[dict] | None = None) -> None:
    app._downloader._fetch_clip_list = AsyncMock(return_value=(listed or [], True))
    await app._poll_cycle()


def _fail_once(target: object, name: str, exc: Exception):
    """Make ``target.name`` raise *exc* on its first call only."""
    real = getattr(target, name)
    failures = [exc]

    async def flaky(*args, **kwargs):
        if failures:
            raise failures.pop()
        return await real(*args, **kwargs)

    return patch.object(target, name, flaky)


async def test_a_clip_the_library_refuses_once_is_recorded_in_the_same_poll(
    app, db, caplog
):
    with (
        _fail_once(db, "add_clip", OSError("database restarting")),
        caplog.at_level(logging.WARNING),
    ):
        await _poll(app, _listed(1))

    assert "Could not add clip 1 to the library yet" in caplog.text
    assert await db.get_clip("1") is not None
    assert await _queued(db) == ["1"]
    assert _announced(app) == ["1"]
    assert app._tracker.held_clips() == []


async def test_a_clip_is_kept_until_the_library_takes_it(app, db, base_config):
    """With the database down the clip is still announced, once."""
    down = OSError("database restarting")
    with (
        patch.object(db, "add_clip", AsyncMock(side_effect=down)),
        patch.object(db, "enqueue_for_analysis", AsyncMock(side_effect=down)),
    ):
        await _poll(app, _listed(1))
        await _poll(app)

    assert await db.get_clip("1") is None
    assert _announced(app) == ["1"]
    # A restart in between forgets nothing.
    restarted = _build_app(base_config, db)

    await _poll(restarted)

    assert await db.get_clip("1") is not None
    assert await _queued(db) == ["1"]
    assert _announced(restarted) == []
    assert restarted._tracker.held_clips() == []
    assert ClipTracker().held_clips() == []


async def test_a_clip_interrupted_right_after_its_download_is_finished_later(
    app, db, base_config
):
    """A thumbnail step that dies while another clip saves the tracker."""
    base_config.download_thumbnails = True

    async def interrupted(video: Path, thumb: Path) -> bool:
        app._tracker.save()
        raise RuntimeError("add-on stopping")

    app._downloader._generate_thumbnail = interrupted  # type: ignore[method-assign]
    await _poll(app, _listed(1))
    assert await db.get_clip("1") is None
    assert [h.clip["id"] for h in ClipTracker().held_clips()] == ["1"]

    restarted = _build_app(base_config, db)
    await _poll(restarted)

    assert await db.get_clip("1") is not None
    assert await _queued(db) == ["1"]
    assert _announced(restarted) == ["1"]


async def test_one_clip_failing_to_queue_does_not_affect_the_others(app, db, caplog):
    with (
        _fail_once(db, "enqueue_for_analysis", OSError("database restarting")),
        caplog.at_level(logging.WARNING),
    ):
        await _poll(app, _listed(1, 2, 3))

    assert "Could not finish processing clip" in caplog.text
    assert _announced(app) == ["1", "2", "3"]
    assert len(await _queued(db)) == 2

    await _poll(app)

    assert await _queued(db) == ["1", "2", "3"]
    assert _announced(app) == ["1", "2", "3"]
    assert app._tracker.held_clips() == []


async def test_a_backup_upload_that_could_not_be_queued_is_queued_later(app, db):
    app._gdrive_client.backup_policy = "all_clips"
    refused = OSError("database restarting")
    with _fail_once(db, "enqueue_for_gdrive_upload", refused):
        await _poll(app, _listed(1))
        assert await db.get_pending_gdrive_uploads() == []

        await _poll(app)

    assert [r["clip_id"] for r in await db.get_pending_gdrive_uploads()] == ["1"]
    assert app._tracker.held_clips() == []


async def test_clips_of_a_poll_that_stopped_early_are_announced_by_the_next(app, db):
    stops = AsyncMock(side_effect=OSError("boom"))
    listed = _listed(1, 2)
    with patch.object(app, "_announce_quiet_feed", stops), pytest.raises(OSError):
        await _poll(app, listed)
    assert _announced(app) == []

    await _poll(app)
    await _poll(app)

    assert _announced(app) == ["1", "2"]
    assert await _queued(db) == ["1", "2"]
    assert app._session_downloads == 2
    assert app._tracker.held_clips() == []


async def test_a_failing_sync_module_download_keeps_the_cloud_clips_coming(
    app, db, caplog
):
    app._config.download_local_storage = True
    app._downloader._blink.sync = {"Home": MagicMock()}
    with (
        patch.object(
            app._downloader,
            "_refresh_local_storage_manifest",
            AsyncMock(return_value={"clip"}),
        ),
        patch.object(
            app._downloader,
            "_download_local_storage_manifest",
            AsyncMock(side_effect=OSError("no space left")),
        ),
        caplog.at_level(logging.ERROR),
    ):
        await _poll(app, _listed(1))

    assert "Downloading local-storage clips from 'Home' failed" in caplog.text
    assert _announced(app) == ["1"]
    assert await _queued(db) == ["1"]


async def test_a_sync_module_sign_in_failure_still_reaches_the_poll_loop(app):
    app._downloader._blink.sync = {"Home": MagicMock()}
    with (
        patch.object(
            app._downloader,
            "_refresh_local_storage_manifest",
            AsyncMock(return_value={"clip"}),
        ),
        patch.object(
            app._downloader,
            "_download_local_storage_manifest",
            AsyncMock(side_effect=UnauthorizedError),
        ),
        pytest.raises(UnauthorizedError),
    ):
        await app._downloader.download_local_storage_clips()


async def test_a_held_clip_whose_video_is_gone_is_dropped(app, db, tmp_path):
    """Deleted by the user or by retention: it must not come back."""
    app._tracker.hold_for_handover(
        {"id": "9", "camera": "Front Door", "path": str(tmp_path / "gone.mp4")}
    )

    await _poll(app)

    assert app._tracker.held_clips() == []
    assert await db.get_clip("9") is None
    assert _announced(app) == []


async def test_a_clip_left_out_of_a_burst_stays_out_of_analysis(app, db):
    """The choice made when the clip was announced is kept for the retry."""
    with patch.object(
        db, "add_clip", AsyncMock(side_effect=OSError("database restarting"))
    ):
        await _poll(app, _listed(1, 2, 3, 4, 5, 6, 7))
    assert _announced(app) == ["1", "2", "3", "4", "5", "6", "7"]

    await _poll(app)

    assert await _queued(db) == ["3", "4", "5", "6", "7"]
    assert await db.get_clip("1") is not None


async def test_the_startup_scan_does_not_import_a_held_clip_twice(app, db):
    with patch.object(
        db, "add_clip", AsyncMock(side_effect=OSError("database restarting"))
    ):
        await _poll(app, _listed(1))
    path = app._tracker.held_clips()[0].clip["path"]

    await app._reimport_library()

    assert await db.get_all_file_paths() == {path}
    assert await db.get_clip("1") is not None


async def test_a_held_clip_the_library_still_refuses_is_logged_at_startup(
    app, db, caplog
):
    with (
        patch.object(
            db, "add_clip", AsyncMock(side_effect=OSError("database restarting"))
        ),
        caplog.at_level(logging.WARNING),
    ):
        await _poll(app, _listed(1))
        await app._record_held_clips()

    assert "Could not add a downloaded clip" in caplog.text


async def test_a_held_clip_with_no_video_is_not_recorded_at_startup(app, db):
    with patch.object(
        db, "add_clip", AsyncMock(side_effect=OSError("database restarting"))
    ):
        await _poll(app, _listed(1))
    Path(app._tracker.held_clips()[0].clip["path"]).unlink()

    await app._record_held_clips()

    assert await db.get_clip("1") is None


async def test_an_error_while_finishing_earlier_downloads_does_not_stop_the_poll(
    app, caplog
):
    with (
        patch.object(
            app._tracker, "held_clips", MagicMock(side_effect=RuntimeError("odd"))
        ),
        caplog.at_level(logging.ERROR),
    ):
        await _poll(app, _listed(1))

    assert "Could not finish processing earlier downloads" in caplog.text
    assert _announced(app) == ["1"]


async def test_a_tracker_that_cannot_be_saved_does_not_stop_the_hand_over(
    app, db, caplog
):
    full = MagicMock(side_effect=OSError("full"))
    listed = _listed(1)
    with patch.object(app._tracker, "save", full), caplog.at_level(logging.WARNING):
        with pytest.raises(OSError):
            await _poll(app, listed)
        await _poll(app)

    assert "Could not save the download tracker" in caplog.text
    assert await _queued(db) == ["1"]
    assert _announced(app) == ["1"]
    assert app._tracker.held_clips() == []


def test_held_clips_survive_a_restart(tmp_path):
    first = ClipTracker(tmp_path / "tracker.json")
    first.hold_for_handover({"id": "1", "path": "/a.mp4"})
    first.hold_for_handover({"id": "2", "path": "/b.mp4"})
    assert first.mark_announced("2", analyze=False)
    assert not first.mark_announced("3", analyze=True)
    first.save()

    held = ClipTracker(tmp_path / "tracker.json").held_clips()

    assert [(h.clip["id"], h.announced, h.analyze) for h in held] == [
        ("1", False, True),
        ("2", True, False),
    ]


@pytest.mark.parametrize("stored", ['"not a list"', '[1, {}, {"clip": {}}]'])
def test_malformed_held_clips_cost_only_themselves(tmp_path, stored):
    file = tmp_path / "tracker.json"
    file.write_text(f'{{"downloaded_ids": ["7"], "held_clips": {stored}}}')

    tracker = ClipTracker(file)

    assert tracker.held_clips() == []
    assert tracker.is_downloaded("7")


def test_the_oldest_held_clips_are_dropped_past_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(tracker_module, "MAX_HELD_CLIPS", 2)
    tracker = ClipTracker(tmp_path / "tracker.json")
    for clip_id in ("1", "2", "3"):
        tracker.hold_for_handover(
            {"id": clip_id, "timestamp": datetime.now(UTC).isoformat()}
        )

    assert [h.clip["id"] for h in tracker.held_clips()] == ["2", "3"]
