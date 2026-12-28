"""The release images are built natively, never under emulation.

``build.yaml`` only runs when a release is published, so no pull request check
runs it. It has to build each architecture on the same kind of runner that
``ci.yaml`` does, which is the build every pull request has proved. Under QEMU,
``npm ci`` crashed with an illegal instruction and v6.3.0 had no ARM image.
"""

from __future__ import annotations

from pathlib import Path

import yaml

_WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _runners(workflow: str) -> dict[str, str]:
    job = yaml.safe_load((_WORKFLOWS / workflow).read_text())["jobs"]["build"]
    assert job["runs-on"] == "${{ matrix.runner }}", f"{workflow} picks by matrix"
    return {
        entry["platform"]: entry.get("runner", "")
        for entry in job["strategy"]["matrix"]["include"]
    }


def test_the_release_builds_each_platform_on_the_runner_ci_proved() -> None:
    assert _runners("build.yaml") == _runners("ci.yaml")
    assert _runners("build.yaml")["linux/arm64"].endswith("-arm")
