"""The parts of the add-on package no Python imports: how Home Assistant backs
it up and how s6 starts and stops its two services.

Each is a plain file whose mistake shows only on a real install, long after the
build passed: a backup of a running database, or a database killed instead of
shut down.
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

import pytest
import yaml

ADDON_DIR = Path(__file__).resolve().parent.parent
S6_DIR = ADDON_DIR / "rootfs" / "etc" / "s6-overlay"
SERVICES = S6_DIR / "s6-rc.d"

MANIFEST = yaml.safe_load((ADDON_DIR / "config.yaml").read_text(encoding="utf-8"))

# Where Supervisor keeps an add-on's /data: the store's prefix is "local" or a
# hash of the repository URL, and older installs use addons/ rather than apps/.
DATA_ROOTS = [
    "/mnt/data/supervisor/apps/data/local_blink_clip_downloader",
    "/mnt/data/supervisor/addons/data/0a1b2c3d_blink_clip_downloader",
]


def _excluded(path: str) -> bool:
    """Supervisor's own test: ``PurePath.match`` against the host path."""
    return any(PurePosixPath(path).match(glob) for glob in MANIFEST["backup_exclude"])


def test_the_add_on_is_stopped_while_home_assistant_copies_its_data() -> None:
    assert MANIFEST["backup"] == "cold"


@pytest.mark.parametrize("root", DATA_ROOTS)
@pytest.mark.parametrize("name", ["model_cache", "archive_cache"])
def test_rebuildable_caches_are_left_out_of_a_backup(root: str, name: str) -> None:
    assert _excluded(f"{root}/{name}")


@pytest.mark.parametrize("root", DATA_ROOTS)
@pytest.mark.parametrize(
    "name",
    [
        # The library itself: with a cold backup this is the only copy.
        "postgresql",
        "postgresql/17/main",
        "camera_configs.json",
        "moondream_packages",
        # A directory of the same name inside an installed package.
        "moondream_packages/somelib/model_cache",
    ],
)
def test_the_library_and_settings_stay_in_a_backup(root: str, name: str) -> None:
    assert not _excluded(f"{root}/{name}")


def test_the_app_is_stopped_before_the_database() -> None:
    """s6-rc stops a service before the ones it depends on."""
    assert (SERVICES / "blink-downloader" / "dependencies.d" / "postgresql").is_file()


@pytest.mark.parametrize("service", ["postgresql", "blink-downloader"])
def test_each_service_is_a_long_running_one_started_at_boot(service: str) -> None:
    assert (SERVICES / service / "type").read_text().strip() == "longrun"
    assert (SERVICES / service / "dependencies.d" / "base").is_file()
    assert (S6_DIR / "user-bundles.d" / "user" / "contents.d" / service).is_file()


@pytest.mark.parametrize(
    "script",
    [
        "etc/s6-overlay/s6-rc.d/postgresql/run",
        "etc/s6-overlay/s6-rc.d/blink-downloader/run",
        "etc/s6-overlay/s6-rc.d/blink-downloader/finish",
        "etc/cont-init.d/01-postgres-init.sh",
        "usr/bin/blink-db-ensure",
    ],
)
def test_scripts_are_executable(script: str) -> None:
    assert os.access(ADDON_DIR / "rootfs" / script, os.X_OK)


def test_no_service_is_left_where_shutdown_order_is_ignored() -> None:
    """``/etc/services.d`` services are all stopped at once."""
    assert not (ADDON_DIR / "rootfs" / "etc" / "services.d").exists()


def test_postgresql_is_asked_for_a_fast_shutdown() -> None:
    """SIGTERM, the default, waits for every client to disconnect."""
    assert (SERVICES / "postgresql" / "down-signal").read_text().strip() == "SIGINT"


def test_the_container_outlives_the_app_long_enough_to_close_the_database() -> None:
    """A stuck app is killed with time left for PostgreSQL to shut down."""
    app_limit_ms = int((SERVICES / "blink-downloader" / "timeout-kill").read_text())

    assert MANIFEST["timeout"] - app_limit_ms / 1000 >= 30
