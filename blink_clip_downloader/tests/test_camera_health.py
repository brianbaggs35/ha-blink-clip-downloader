"""Tests for the camera health watch: offline and weak Wi-Fi alerts."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp.test_utils import TestClient, TestServer
from blinkpy.blinkpy import Blink
from blinkpy.camera import BlinkCamera, BlinkCameraMini, BlinkDoorbell
from blinkpy.sync_module import BlinkLotus, BlinkOwl, BlinkSyncModule

from blink_downloader import camera_health
from blink_downloader.camera_health import (
    CAMERA,
    HEALTHY,
    MODULE_OFFLINE,
    OFFLINE,
    SYNC_MODULE,
    UNKNOWN,
    WEAK_WIFI,
    CameraHealthMonitor,
    DeviceReading,
    describe_wifi,
    device_status,
    wifi_is_weak,
)
from blink_downloader.downloader import BlinkDownloader
from blink_downloader.ha_entities import CAMERA_HEALTH_SENSOR, HAEntityPublisher
from blink_downloader.media_server import MediaServer
from blink_downloader.storage import StorageManager
from blink_downloader.tracker import ClipTracker

START = datetime(2026, 1, 5, 4, 0, tzinfo=UTC)


def module(online: bool | None = True, network: str = "10") -> DeviceReading:
    return DeviceReading(SYNC_MODULE, network, "Home", network, online)


def camera(
    name: str = "Porch",
    online: bool | None = True,
    wifi: float | None = -55.0,
    *,
    via_module: bool = True,
    device_id: str = "",
) -> DeviceReading:
    return DeviceReading(
        CAMERA,
        device_id or name.lower(),
        name,
        "10",
        online,
        wifi,
        via_module=via_module,
    )


class Watch:
    """A monitor over readings the test sets, on a clock the test moves."""

    def __init__(self, *readings: DeviceReading, **options: object) -> None:
        self.readings = list(readings)
        self.now = START
        self.announce = AsyncMock(return_value=True)
        self.dismiss = AsyncMock(return_value=True)
        self.send = AsyncMock()
        self.publish = AsyncMock()
        self.filter: list[str] = []
        options.setdefault("alerts_enabled", True)
        self.monitor = CameraHealthMonitor(
            snapshot=lambda: self.readings,
            announce=self.announce,
            dismiss=self.dismiss,
            send_to_channels=self.send,
            publish=self.publish,
            camera_filter=lambda: self.filter,
            clock=lambda: self.now,
            **options,  # type: ignore[arg-type]
        )

    async def after(self, minutes: float = 0, *readings: DeviceReading) -> None:
        """Move the clock on, swap in *readings* if given, and check."""
        self.now += timedelta(minutes=minutes)
        if readings:
            self.readings = list(readings)
        await self.monitor.check()

    def state(self) -> tuple[str, dict]:
        return self.publish.await_args.args

    def titles(self) -> list[str]:
        return [call.args[0] for call in self.send.await_args_list]


# ---------------------------------------------------------------------------
# Reading a signal
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "was_weak", "expected"),
    [
        (-80.0, False, True),
        (-75.0, False, True),
        (-72.0, False, False),
        (-72.0, True, True),
        (-70.0, True, False),
        (-40.0, False, False),
        (1.0, False, True),
        (1.5, True, True),
        (2.0, True, False),
        (5.0, False, False),
        (0.0, False, None),
        (90.0, False, None),
        (None, True, None),
    ],
)
def test_wifi_is_weak(value, was_weak, expected):
    assert wifi_is_weak(value, was_weak) is expected


def test_describe_wifi_keeps_the_unit_blink_used():
    assert describe_wifi(-61.0) == "-61 dBm"
    assert describe_wifi(3.0) == "3 of 5 bars"


@pytest.mark.parametrize(
    ("reading", "problem", "expected"),
    [
        (camera(), None, HEALTHY),
        (camera(online=False), None, OFFLINE),
        (camera(wifi=-90), None, WEAK_WIFI),
        (camera(online=None, wifi=None), None, UNKNOWN),
        (camera(online=None, wifi=-50), None, HEALTHY),
        (camera(online=None, wifi=-90), None, WEAK_WIFI),
        (camera(wifi=None), None, HEALTHY),
        # Only an explicit "online" ends an offline spell.
        (camera(online=None), OFFLINE, UNKNOWN),
        # A signal that stops being reported does not clear a weak one.
        (camera(wifi=None), WEAK_WIFI, UNKNOWN),
        (camera(online=False), WEAK_WIFI, OFFLINE),
    ],
)
def test_device_status(reading, problem, expected):
    assert device_status(reading, set(), problem) == expected


def test_a_camera_behind_an_offline_module_is_not_judged():
    assert device_status(camera(online=False), {"10"}, None) == MODULE_OFFLINE
    mini = camera(online=False, via_module=False)
    assert device_status(mini, {"10"}, None) == OFFLINE


# ---------------------------------------------------------------------------
# Waiting, alerting and recovering
# ---------------------------------------------------------------------------


async def test_offline_is_alerted_once_it_has_lasted_and_only_once():
    watch = Watch(module(), camera(online=False))
    await watch.after()
    await watch.after(14)
    watch.announce.assert_not_awaited()
    assert watch.state()[0] == "0"

    await watch.after(1)
    await watch.after(60)

    watch.announce.assert_awaited_once()
    message, title, notification_id = watch.announce.await_args.args
    assert title == "Blink Downloader: Porch is offline"
    assert "for 15 minutes or more" in message
    assert notification_id == "blink_camera_health_camera_porch"
    assert watch.titles() == [title]
    state, attributes = watch.state()
    assert state == "1"
    assert attributes["offline"] == ["Porch"]
    assert attributes["weak_wifi"] == []
    assert attributes["icon"] == "mdi:cctv-off"


async def test_a_brief_drop_says_nothing():
    watch = Watch(module(), camera(online=False))
    await watch.after()
    await watch.after(10, module(), camera())
    await watch.after(10, module(), camera(online=False))
    await watch.after(10)
    watch.announce.assert_not_awaited()


async def test_recovery_is_reported_after_the_same_wait():
    watch = Watch(module(), camera(online=False))
    await watch.after()
    await watch.after(15)

    await watch.after(1, module(), camera())
    await watch.after(10)
    watch.dismiss.assert_not_awaited()
    # Dropping out again restarts the wait without a second alert.
    await watch.after(1, module(), camera(online=False))
    await watch.after(1, module(), camera())
    await watch.after(14)
    watch.dismiss.assert_not_awaited()

    await watch.after(1)

    watch.dismiss.assert_awaited_once_with("blink_camera_health_camera_porch")
    assert watch.titles()[1:] == ["Blink Downloader: Porch is back online"]
    watch.announce.assert_awaited_once()
    assert watch.state()[0] == "0"
    assert watch.state()[1]["icon"] == "mdi:cctv"


async def test_weak_wifi_is_alerted_and_recovers_with_its_own_words():
    watch = Watch(module(), camera(wifi=-82), wait_minutes=5)
    await watch.after()
    await watch.after(5)
    message, title, _ = watch.announce.await_args.args
    assert title == "Blink Downloader: Porch has weak Wi-Fi"
    assert "(-82 dBm) for 5 minutes or more" in message
    assert watch.state()[1]["weak_wifi"] == ["Porch"]

    await watch.after(1, module(), camera(wifi=-50))
    await watch.after(5)
    assert watch.titles()[-1] == "Blink Downloader: Porch has good Wi-Fi"


async def test_a_weak_camera_that_goes_offline_is_alerted_again():
    watch = Watch(module(), camera(wifi=-82))
    await watch.after()
    await watch.after(15)
    await watch.after(1, module(), camera(online=False, wifi=None))
    await watch.after(15)
    assert watch.titles() == [
        "Blink Downloader: Porch has weak Wi-Fi",
        "Blink Downloader: Porch is offline",
    ]
    assert watch.state()[0] == "1"


async def test_weak_wifi_without_a_figure_reads_plainly():
    """A retried weak alert after the signal stopped being reported."""
    watch = Watch(module(), camera(wifi=-82))
    watch.announce.return_value = False
    await watch.after()
    await watch.after(15)
    await watch.after(1, module(), camera(online=False, wifi=None))
    assert "Wi-Fi signal for 15 minutes" in watch.announce.await_args.args[0]


async def test_an_offline_module_is_one_alert_naming_its_cameras():
    watch = Watch(
        module(False),
        camera("Porch", online=False),
        camera("Yard", online=False),
        camera("Mini", via_module=False),
    )
    await watch.after()
    await watch.after(15)

    watch.announce.assert_awaited_once()
    message, title, notification_id = watch.announce.await_args.args
    assert title == "Blink Downloader: Sync Module Home is offline"
    assert "Cameras that connect through it: Porch, Yard." in message
    assert notification_id == "blink_camera_health_sync_module_10"
    assert watch.state()[1]["sync_modules_offline"] == ["Home"]
    assert watch.state()[1]["offline"] == []


async def test_a_module_with_no_cameras_has_nothing_to_name():
    watch = Watch(module(False))
    await watch.after()
    await watch.after(15)
    assert "Cameras that connect" not in watch.announce.await_args.args[0]


async def test_a_reading_blink_does_not_give_raises_and_clears_nothing():
    watch = Watch(module(None), camera(online=None, wifi=None))
    await watch.after()
    await watch.after(60)
    watch.announce.assert_not_awaited()

    await watch.after(1, module(), camera(online=False))
    await watch.after(15)
    await watch.after(60, module(), camera(online=None, wifi=None))
    watch.dismiss.assert_not_awaited()
    assert watch.state()[0] == "1"


async def test_with_alerts_off_the_sensor_still_counts():
    watch = Watch(module(), camera(online=False), alerts_enabled=False)
    await watch.after()
    await watch.after(15)
    assert watch.state()[0] == "1"
    await watch.after(1, module(), camera())
    await watch.after(15)
    watch.announce.assert_not_awaited()
    watch.send.assert_not_awaited()
    watch.dismiss.assert_not_awaited()
    assert watch.state()[0] == "0"


async def test_a_notice_home_assistant_refused_is_tried_again():
    watch = Watch(module(), camera(online=False))
    watch.announce.side_effect = [False, True]
    await watch.after()
    await watch.after(15)
    await watch.after(1)
    await watch.after(1)
    assert watch.announce.await_count == 2
    # The other channels are only told once.
    watch.send.assert_awaited_once()


async def test_a_notice_that_could_not_be_dismissed_is_tried_again():
    watch = Watch(module(), camera(online=False))
    watch.dismiss.side_effect = [False, True]
    await watch.after()
    await watch.after(15)
    await watch.after(1, module(), camera())
    await watch.after(15)
    assert watch.titles() == ["Blink Downloader: Porch is offline"]
    await watch.after(1)
    assert watch.titles()[-1] == "Blink Downloader: Porch is back online"


async def test_a_failing_channel_does_not_stop_the_check(caplog):
    watch = Watch(module(), camera(online=False))
    watch.send.side_effect = RuntimeError("smtp down")
    await watch.after()
    await watch.after(15)
    assert "Could not send" in caplog.text
    assert watch.state()[0] == "1"


async def test_a_failing_snapshot_is_logged_not_raised(caplog):
    watch = Watch()
    watch.monitor._snapshot = MagicMock(side_effect=RuntimeError("blinkpy"))
    await watch.after()
    assert "Could not check camera health" in caplog.text


async def test_nothing_listed_changes_nothing():
    watch = Watch(module(), camera(online=False))
    await watch.after()
    watch.readings = []
    await watch.after(60)
    watch.announce.assert_not_awaited()
    watch.publish.assert_awaited_once()


async def test_without_a_publisher_it_still_alerts():
    watch = Watch(module(), camera(online=False))
    watch.monitor._publish = None
    await watch.after()
    await watch.after(15)
    watch.announce.assert_awaited_once()


def test_the_camera_filter_narrows_cameras_but_not_modules():
    watch = Watch(module(False), camera("Porch"), camera("Yard", online=False))
    watch.filter = ["porch"]
    assert [d["name"] for d in watch.monitor.report()["devices"]] == ["Home", "Porch"]


async def test_a_rename_keeps_the_record_and_uses_the_new_name():
    watch = Watch(module(), camera("Porch", online=False, device_id="77"))
    await watch.after()
    await watch.after(15)
    await watch.after(1, module(), camera("Front", device_id="77"))
    await watch.after(15)
    watch.announce.assert_awaited_once()
    assert watch.titles()[-1] == "Blink Downloader: Front is back online"


async def test_a_removed_camera_is_forgotten_after_an_hour():
    watch = Watch(module(), camera(online=False), camera("Yard"))
    await watch.after()
    await watch.after(15)
    watch.dismiss.side_effect = [False, True]

    await watch.after(1, module(), camera("Yard"))
    await watch.after(59)
    watch.dismiss.assert_not_awaited()
    await watch.after(1)
    assert watch.state()[0] == "1"
    await watch.after(1)

    assert watch.dismiss.await_count == 2
    assert watch.state()[0] == "0"


async def test_an_unalerted_removed_camera_is_forgotten_quietly():
    watch = Watch(module(), camera(online=False), alerts_enabled=False)
    await watch.after()
    await watch.after(15)
    await watch.after(1, module())
    await watch.after(60)
    watch.dismiss.assert_not_awaited()
    assert watch.state()[0] == "0"


async def test_a_camera_is_not_forgotten_while_a_module_is_not_online():
    watch = Watch(module(), camera(online=False))
    await watch.after()
    await watch.after(15)
    await watch.after(1, module(False))
    await watch.after(120)
    assert watch.state()[1]["offline"] == ["Porch"]


# ---------------------------------------------------------------------------
# Restarts and the state file
# ---------------------------------------------------------------------------


async def test_a_restart_does_not_announce_again():
    watch = Watch(module(), camera(online=False))
    await watch.after()
    await watch.after(15)

    restarted = Watch(module(), camera(online=False))
    restarted.now = watch.now
    await restarted.after()
    await restarted.after(60)

    restarted.announce.assert_not_awaited()
    restarted.send.assert_not_awaited()
    assert restarted.state()[0] == "1"
    since = restarted.monitor.report()["devices"][1]["since"]
    assert since == START.isoformat()


async def test_turning_alerts_on_tells_about_a_problem_already_there():
    quiet = Watch(module(), camera(online=False), alerts_enabled=False)
    await quiet.after()
    await quiet.after(15)

    loud = Watch(module(), camera(online=False))
    await loud.after()
    loud.announce.assert_awaited_once()


async def test_a_saved_problem_the_channels_never_got_is_sent_to_them_only():
    record = {
        "kind": CAMERA,
        "name": "Porch",
        "problem": OFFLINE,
        "since": START.isoformat(),
        "notified": True,
        "sent": False,
    }
    camera_health.STATE_FILE.write_text(
        json.dumps({"problems": {"camera:porch": record}})
    )
    watch = Watch(module(), camera(online=False))

    await watch.after()

    watch.announce.assert_not_awaited()
    assert watch.titles() == ["Blink Downloader: Porch is offline"]


@pytest.mark.parametrize(
    "content",
    ["not json", "[]", '{"problems": {"camera:a": {"nope": 1}}}', "{}"],
)
def test_an_unreadable_state_file_starts_empty(content, caplog):
    camera_health.STATE_FILE.write_text(content)
    with caplog.at_level(logging.WARNING):
        watch = Watch(module(), camera())
    assert "Could not load the camera health state" in caplog.text
    assert watch.monitor._problems == {}


async def test_a_state_file_that_cannot_be_written_is_only_logged(
    monkeypatch, tmp_path, caplog
):
    monkeypatch.setattr(camera_health, "STATE_FILE", tmp_path / "no" / "state.json")
    watch = Watch(module(), camera(online=False))
    await watch.after()
    await watch.after(15)
    assert "Could not save the camera health state" in caplog.text
    watch.announce.assert_awaited_once()


async def test_the_state_file_is_only_rewritten_when_it_changes():
    watch = Watch(module(), camera(online=False))
    await watch.after()
    await watch.after(15)
    saved = json.loads(camera_health.STATE_FILE.read_text())
    assert saved["problems"]["camera:porch"]["problem"] == OFFLINE
    camera_health.STATE_FILE.unlink()
    await watch.after(1)
    assert not camera_health.STATE_FILE.exists()


# ---------------------------------------------------------------------------
# The Status tab's report
# ---------------------------------------------------------------------------


async def test_report_says_since_when_before_and_after_the_alert():
    watch = Watch(module(), camera(online=False), camera("Yard", wifi=None))
    devices = watch.monitor.report()["devices"]
    assert devices[1] == {
        "kind": CAMERA,
        "name": "Porch",
        "status": OFFLINE,
        "since": None,
        "wifi": "-55 dBm",
    }
    assert devices[2]["wifi"] is None

    await watch.after()
    assert watch.monitor.report()["devices"][1]["since"] == START.isoformat()
    await watch.after(15)
    report = watch.monitor.report()
    assert report["devices"][1]["since"] == START.isoformat()
    assert report["alerts_enabled"] is True
    assert report["wait_minutes"] == 15


async def test_the_route_answers_with_the_report():
    watch = Watch(module(), camera())
    server = MediaServer(db=MagicMock(), port=0, get_camera_health=watch.monitor.report)
    async with TestClient(TestServer(server._build_app())) as client:
        answer = await client.get("/api/camera-health")
        assert answer.status == 200
        assert (await answer.json())["devices"][1]["status"] == HEALTHY


async def test_the_route_is_empty_without_a_watcher():
    server = MediaServer(db=MagicMock(), port=0)
    async with TestClient(TestServer(server._build_app())) as client:
        answer = await client.get("/api/camera-health")
        assert (await answer.json())["devices"] == []


async def test_the_sensor_is_published_under_its_own_name():
    notifier = MagicMock()
    notifier.update_sensor = AsyncMock(return_value=True)
    assert await HAEntityPublisher(notifier).publish_camera_health("1", {"a": 1})
    notifier.update_sensor.assert_awaited_once_with(CAMERA_HEALTH_SENSOR, "1", {"a": 1})


# ---------------------------------------------------------------------------
# What the downloader reads, against real blinkpy objects
# ---------------------------------------------------------------------------


@pytest.fixture
def downloader(base_config, tmp_path) -> BlinkDownloader:
    storage = StorageManager(
        base_path=tmp_path / "clips",
        max_storage_gb=10,
        retention_days=30,
        organize_by_camera=True,
        organize_by_date=True,
        filename_format="{camera}_{timestamp}",
    )
    return BlinkDownloader(base_config, storage, ClipTracker(tmp_path / "state.json"))


def _add_camera(sync, cls, name: str, camera_id: int, **config: object) -> None:
    device = cls(sync)
    device.extract_config_info(
        {"name": name, "id": camera_id, "network_id": sync.network_id, **config}
    )
    sync.cameras[name] = device


def _account() -> Blink:
    blink = Blink(session=MagicMock())
    blink.urls = MagicMock(base_url="https://rest.example")
    blink.auth = MagicMock()
    blink.auth.account_id = 1

    home = BlinkSyncModule(blink, "Home", "100", [])
    home.status = "online"
    _add_camera(home, BlinkCamera, "Porch", 1, status="done", wifi_strength=-62)
    # A model that reports neither a status nor a signal.
    _add_camera(home, BlinkCamera, "Yard", 2)

    mini = BlinkOwl(blink, "Mini", "300", {"id": 7, "serial": "S1", "enabled": False})
    _add_camera(mini, BlinkCameraMini, "Mini", 7, status="online", wifi_strength=4)
    bell = BlinkLotus(blink, "Bell", "400", {"id": 8, "serial": "S2", "enabled": True})
    _add_camera(
        bell,
        BlinkDoorbell,
        "Bell",
        8,
        status="offline",
        wifi_strength=True,
        fw_version="12.1",
    )

    blink.sync.update({"Home": home, "Mini": mini, "Bell": bell})
    blink.cameras = blink.merge_cameras()
    return blink


def test_a_newer_model_listed_as_offline_with_no_details_is_not_reported(downloader):
    blink = _account()
    _add_camera(
        blink.sync["Mini"],
        BlinkCameraMini,
        "G8T1",
        9,
        status="offline",
        wifi_strength=-100,
        fw_version=None,
    )
    downloader._blink = blink
    reading = next(r for r in downloader.get_health_snapshot() if r.name == "G8T1")
    assert (reading.online, reading.wifi) == (None, None)


def test_a_camera_whose_details_were_never_fetched_keeps_its_name_as_id(downloader):
    blink = _account()
    blink.sync["Home"].cameras["Shed"] = BlinkCamera(blink.sync["Home"])
    downloader._blink = blink
    shed = next(r for r in downloader.get_health_snapshot() if r.name == "Shed")
    assert (shed.device_id, shed.online, shed.wifi) == ("Shed", None, None)


def test_health_snapshot_before_connect_is_empty(downloader):
    assert downloader.get_health_snapshot() == []


def test_health_snapshot_of_a_real_account(downloader):
    downloader._blink = _account()
    readings = {(r.kind, r.name): r for r in downloader.get_health_snapshot()}

    # A sync-less Mini or doorbell has no module of its own to report.
    assert [name for kind, name in readings if kind == SYNC_MODULE] == ["Home"]
    assert readings[SYNC_MODULE, "Home"].online is True
    porch = readings[CAMERA, "Porch"]
    assert (porch.online, porch.via_module) == (True, True)
    assert porch.wifi == pytest.approx(-62)
    assert porch.device_id == "1"
    yard = readings[CAMERA, "Yard"]
    assert (yard.online, yard.wifi) == (None, None)
    mini = readings[CAMERA, "Mini"]
    assert (mini.online, mini.via_module) == (True, False)
    assert mini.wifi == pytest.approx(4)
    bell = readings[CAMERA, "Bell"]
    assert (bell.online, bell.wifi, bell.via_module) == (False, None, False)


@pytest.mark.parametrize(
    ("homescreen", "expected"),
    [
        # The home screen is newer than the module's own start-up status.
        ({"sync_modules": [{"network_id": 100, "status": "offline"}]}, False),
        ({"sync_modules": [{"network_id": 999, "status": "offline"}]}, True),
        ({"sync_modules": [None]}, True),
        ({"sync_modules": None}, True),
        ({}, True),
        (None, True),
    ],
)
def test_sync_module_status_comes_from_the_home_screen(
    downloader, homescreen, expected
):
    blink = _account()
    blink.homescreen = homescreen
    downloader._blink = blink
    home = downloader.get_health_snapshot()[0]
    assert (home.kind, home.online) == (SYNC_MODULE, expected)
