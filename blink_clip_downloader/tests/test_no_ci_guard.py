"""``scripts/ci/no_ci_guard.py``: what a ``-no-ci`` pull request may change.

The script is not part of the package, so it is loaded by path (like
``scripts/ci/changelog_fragments.py``).
"""

from __future__ import annotations

import importlib.util
import runpy
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci" / "no_ci_guard.py"
_spec = importlib.util.spec_from_file_location("no_ci_guard", _SCRIPT)
assert _spec is not None
assert _spec.loader is not None
guard = importlib.util.module_from_spec(_spec)
sys.modules["no_ci_guard"] = guard
_spec.loader.exec_module(guard)

REPO = "brianbaggs35/ha-blink-clip-downloader"


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("BCD-1-docs-no-ci", True),
        ("no-ci", False),
        ("BCD-1-docs", False),
        ("no-ci-BCD-1", False),
        ("feature-version-6-2-4", False),
    ],
)
def test_the_branch_name_decides_whether_the_rule_applies(ref: str, expected: bool):
    assert guard.is_no_ci(ref) is expected


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "CLAUDE.md",
        "blink_clip_downloader/DOCS.md",
        "changelog.d/README.md",
        "docs/blinkpy-unused-features.md",
        "docs/anything/at/all.txt",
        ".claude/agents/pr-reviewer.md",
        ".claude/settings.json",
    ],
)
def test_documentation_and_agent_files_are_allowed(path: str):
    assert guard.is_allowed(path)


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/ci.yaml",
        "blink_clip_downloader/blink_downloader/app.py",
        "blink_clip_downloader/Dockerfile",
        "blink_clip_downloader/frontend/package-lock.json",
        "scripts/ci/no_ci_guard.py",
        "changelog.d/BCD-1.bug.txt",
        "docsnot/readme.txt",
        "docs/../.github/workflows/ci.yaml",
        ".claudex/run.sh",
        "",
    ],
)
def test_everything_else_is_refused(path: str):
    assert not guard.is_allowed(path)


def test_a_normal_branch_is_never_looked_at():
    assert guard.problems("BCD-1-fix", "someone/else", REPO, ["app.py"]) == []


def test_a_docs_only_branch_in_this_repository_passes():
    assert guard.problems("BCD-1-no-ci", REPO, REPO, ["README.md", "docs/a.png"]) == []


def test_a_fork_is_refused_even_for_a_docs_change():
    found = guard.problems("BCD-1-no-ci", "someone/else", REPO, ["README.md"])
    assert len(found) == 1
    assert "someone/else" in found[0]


def test_a_fork_with_no_repository_name_is_refused():
    found = guard.problems("BCD-1-no-ci", "", REPO, [])
    assert "an unknown repository" in found[0]


def test_every_file_outside_the_allow_list_is_named():
    found = guard.problems(
        "BCD-1-no-ci",
        REPO,
        REPO,
        ["README.md", "b.py", ".github/workflows/ci.yaml", "a.py"],
    )
    assert len(found) == 1
    listed = found[0]
    assert listed.index("a.py") < listed.index("b.py")
    assert ".github/workflows/ci.yaml" in listed
    assert "README.md" not in listed


def test_a_fork_changing_code_gets_both_reasons():
    found = guard.problems("BCD-1-no-ci", "x/y", REPO, ["app.py"])
    assert len(found) == 2


def _changes(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "changes.txt"
    path.write_text("\n".join(lines) + "\n\n")
    return path


def _run(tmp_path: Path, ref: str, head_repo: str, *lines: str) -> int:
    return guard.main(
        [
            "--head-ref",
            ref,
            "--head-repo",
            head_repo,
            "--repo",
            REPO,
            "--changes",
            str(_changes(tmp_path, *lines)),
        ]
    )


def test_main_passes_a_normal_branch(tmp_path: Path, capsys: pytest.CaptureFixture):
    assert _run(tmp_path, "BCD-1-fix", REPO, "app.py") == 0
    assert "nothing to check" in capsys.readouterr().out


def test_main_passes_a_docs_only_no_ci_branch(
    tmp_path: Path, capsys: pytest.CaptureFixture
):
    assert _run(tmp_path, "BCD-1-no-ci", REPO, "README.md", "") == 0
    assert "only documentation and agent files" in capsys.readouterr().out


def test_main_fails_and_annotates_a_no_ci_branch_that_changes_code(
    tmp_path: Path, capsys: pytest.CaptureFixture
):
    assert _run(tmp_path, "BCD-1-no-ci", REPO, "app.py") == 1
    out = capsys.readouterr().out
    assert out.startswith("::error::")
    assert "app.py" in out


def test_main_fails_a_fork(tmp_path: Path):
    assert _run(tmp_path, "BCD-1-no-ci", "x/y", "README.md") == 1


def test_the_script_runs_as_a_program(tmp_path: Path, monkeypatch):
    changes = _changes(tmp_path, "README.md")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(_SCRIPT),
            "--head-ref",
            "BCD-1-no-ci",
            "--head-repo",
            REPO,
            "--repo",
            REPO,
            "--changes",
            str(changes),
        ],
    )
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(_SCRIPT), run_name="__main__")
    assert exit_info.value.code == 0
