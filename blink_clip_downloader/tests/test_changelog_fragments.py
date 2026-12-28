"""``scripts/ci/changelog_fragments.py``: changelog fragments, one file per pull request.

The script is not part of the package, so it is loaded by path (like
``scripts/ci/sonar_new_issues.py``). Everything runs against real files in a
temporary directory and, for the headline property, a real git repository: two
branches that each add a fragment merge in either order with no conflict, which
two branches that each edit ``CHANGELOG.md`` do not.
"""

from __future__ import annotations

import importlib.util
import json
import runpy
import shutil
import subprocess  # nosec B404 - the tests drive a throwaway git repository
import sys
from pathlib import Path

import pytest

_SCRIPT = (
    Path(__file__).resolve().parents[2] / "scripts" / "ci" / "changelog_fragments.py"
)
_spec = importlib.util.spec_from_file_location("changelog_fragments", _SCRIPT)
assert _spec is not None
assert _spec.loader is not None
cf = importlib.util.module_from_spec(_spec)
sys.modules["changelog_fragments"] = cf
_spec.loader.exec_module(cf)

_REAL_CHANGELOG = Path(__file__).resolve().parents[1] / "CHANGELOG.md"

CHANGELOG = """# Changelog

## 6.2.4

### Bug fixes

- BCD-67: this release is version 6.2.4.

- BCD-70: fixed a test.

### Dependency Updates

- BCD-68: updated everything.

### Release Workflow

## 6.2.3

### Bug fixes

- BCD-61: an older entry.
"""


def _fragment(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def fragments_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "changelog.d"
    directory.mkdir()
    return directory


# --- loading and validating fragments -------------------------------------------------------


def test_a_missing_directory_has_no_fragments(tmp_path: Path) -> None:
    assert cf.load_fragments(tmp_path / "nope") == ([], [])


def test_fragments_load_in_ticket_order_and_the_readme_is_ignored(
    fragments_dir: Path,
) -> None:
    _fragment(fragments_dir, "README.md", "How this works.")
    _fragment(fragments_dir, "BCD-100.bug.md", "later")
    _fragment(fragments_dir, "BCD-9.bug.md", "earlier\n")
    _fragment(fragments_dir, "BCD-9.bug.2.md", "second of nine")
    (fragments_dir / "subdir").mkdir()

    fragments, problems = cf.load_fragments(fragments_dir)

    assert problems == []
    assert [(f.key, f.index) for f in fragments] == [
        ("BCD-9", 1),
        ("BCD-9", 2),
        ("BCD-100", 1),
    ]
    assert fragments[0].text == "earlier"
    assert fragments[0].kind == "bug"


@pytest.mark.parametrize(
    "name",
    [
        "notes.md",
        "BCD-1.md",
        "BCD-1.fix.md",
        "bcd-1.bug.md",
        "BCD-1.bug.md.txt",
        "BCD-1.bug.x.md",
        "BCD-.bug.md",
    ],
)
def test_a_badly_named_file_is_reported(fragments_dir: Path, name: str) -> None:
    _fragment(fragments_dir, name, "text")
    fragments, problems = cf.load_fragments(fragments_dir)
    assert fragments == []
    assert len(problems) == 1
    assert name in problems[0]
    assert "<KEY>.<feature|notice|improvement|bug|dependency|release>.md" in problems[0]


@pytest.mark.parametrize(
    ("text", "complaint"),
    [
        ("", "empty"),
        ("   \n\n", "empty"),
        ("- starts with a dash", "leading '- '"),
        ("* starts with a star", "leading '- '"),
        ("BCD-3: repeats the key", "leave the ticket key out"),
        ("BCD-3 repeats the key", "leave the ticket key out"),
        ("## a heading", "heading"),
        ("#### four hashes is not an outline heading", None),
    ],
)
def test_bad_content_is_reported(
    fragments_dir: Path, text: str, complaint: str | None
) -> None:
    _fragment(fragments_dir, "BCD-3.bug.md", text)
    fragments, problems = cf.load_fragments(fragments_dir)
    if complaint is None:
        # Only one to three '#' followed by a space are headings in the CHANGELOG's outline.
        assert problems == []
        assert len(fragments) == 1
    else:
        assert fragments == []
        assert complaint in problems[0]


def test_another_projects_ticket_key_is_accepted(fragments_dir: Path) -> None:
    _fragment(fragments_dir, "AR-12.bug.md", "text")
    fragments, problems = cf.load_fragments(fragments_dir)
    assert problems == []
    assert fragments[0].key == "AR-12"


def test_a_windows_line_ending_is_not_a_second_line(fragments_dir: Path) -> None:
    (fragments_dir / "BCD-3.bug.md").write_bytes(b"one\r\n")
    fragments, problems = cf.load_fragments(fragments_dir)
    assert problems == []
    assert fragments[0].text == "one"


def test_an_entry_written_twice_is_reported(fragments_dir: Path) -> None:
    # 'BCD-3.bug.md' and 'BCD-3.bug.1.md' are both index 1 of the same ticket and type.
    _fragment(fragments_dir, "BCD-3.bug.1.md", "one")
    _fragment(fragments_dir, "BCD-3.bug.md", "two")
    fragments, problems = cf.load_fragments(fragments_dir)
    assert len(fragments) == 1
    assert "already has this ticket, type and index" in problems[0]


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("fixed a thing", "- fixed a thing (BCD-3)"),
        # one trailing full stop goes, so the key does not sit after it
        ("fixed a thing.", "- fixed a thing (BCD-3)"),
        ("**Live View**: fixed it", "- **Live View**: fixed it (BCD-3)"),
    ],
)
def test_a_fragment_renders_as_one_bullet_ending_in_its_key(
    fragments_dir: Path, text: str, line: str
) -> None:
    _fragment(fragments_dir, "BCD-3.bug.md", text)
    fragments, _ = cf.load_fragments(fragments_dir)
    assert fragments[0].render() == line


@pytest.mark.parametrize(
    ("name", "text", "complaint"),
    [
        ("BCD-3.bug.md", "first line\nsecond line", "write one line"),
        ("BCD-3.bug.md", "x" * (cf.MAX_ENTRY_LENGTH + 1), "221 characters is too long"),
        ("BCD-3.feature.md", "a new page", "name in bold"),
        ("BCD-3.bug.md", "fixed it (BCD-3)", "leave the ticket key out"),
        ("BCD-3.bug.md", "fixed it (BCD-3).", "leave the ticket key out"),
    ],
)
def test_an_entry_nobody_would_skim_is_refused(
    fragments_dir: Path, name: str, text: str, complaint: str
) -> None:
    _fragment(fragments_dir, name, text)
    fragments, problems = cf.load_fragments(fragments_dir)
    assert fragments == []
    assert complaint in problems[0]


@pytest.mark.parametrize(
    ("text", "entry"),
    [
        ("New: **Notes**: on a clip", "**Notes**: on a clip"),
        ("New: you can leave a note", "You can leave a note"),
    ],
)
def test_a_feature_written_as_a_bug_before_there_was_a_feature_type_is_listed_as_new(
    fragments_dir: Path, text: str, entry: str
) -> None:
    _fragment(fragments_dir, "BCD-3.bug.md", text)
    fragments, problems = cf.load_fragments(fragments_dir)
    assert problems == []
    assert (fragments[0].kind, fragments[0].text) == ("feature", entry)


def test_an_entry_of_exactly_the_longest_length_is_accepted(
    fragments_dir: Path,
) -> None:
    _fragment(fragments_dir, "BCD-3.bug.md", "x" * cf.MAX_ENTRY_LENGTH)
    assert cf.load_fragments(fragments_dir)[1] == []


# --- assembling CHANGELOG.md ----------------------------------------------------------------


def _load(directory: Path, **files: str) -> list:
    for name, text in files.items():
        _fragment(directory, name.replace("_", "-", 1).replace("_", ".") + ".md", text)
    fragments, problems = cf.load_fragments(directory)
    assert problems == []
    return fragments


def test_new_entries_are_listed_one_under_the_other(fragments_dir: Path) -> None:
    fragments = _load(
        fragments_dir, BCD_5_bug="fix five", BCD_6_bug="fix six", BCD_7_bug="fix seven"
    )
    out = cf.assemble(CHANGELOG, "6.2.4", fragments)
    assert (
        "- BCD-70: fixed a test.\n- fix five (BCD-5)\n- fix six (BCD-6)\n- fix seven (BCD-7)\n\n### Dependency Updates"
        in out
    )
    # a subsection with nothing in it yet starts straight after its heading
    out = cf.assemble(CHANGELOG, "6.2.4", _load(fragments_dir, BCD_8_release="ship"))
    assert "### Release Workflow\n\n- ship (BCD-8)\n\n## 6.2.3" in out


def test_what_is_new_comes_first_and_internal_work_last(fragments_dir: Path) -> None:
    fragments = _load(
        fragments_dir,
        BCD_1_release="ship it",
        BCD_2_dependency="bump it",
        BCD_3_bug="fix it",
        BCD_4_improvement="better",
        BCD_5_notice="check this",
        BCD_6_feature="**Dashboard**: a first page",
    )
    out = cf.assemble("# Changelog\n", "1.0.0", fragments)
    assert [line for line in out.split("\n") if line.startswith("### ")] == [
        "### New features",
        "### Before you update",
        "### Improvements",
        "### Bug fixes",
        "### Dependency Updates",
        "### Release Workflow",
    ]


def test_entries_about_the_same_thing_are_kept_together(fragments_dir: Path) -> None:
    fragments = _load(
        fragments_dir,
        BCD_1_bug="**Live View**: one",
        BCD_2_bug="**Library**: two",
        BCD_3_bug="**live view**: three",
        BCD_4_bug="four",
    )
    out = cf.assemble("# Changelog\n", "1.0.0", fragments)
    assert out.split("### Bug fixes\n\n")[1] == (
        "- **Live View**: one (BCD-1)\n"
        "- **live view**: three (BCD-3)\n"
        "- **Library**: two (BCD-2)\n"
        "- four (BCD-4)\n"
    )


def test_a_later_build_joins_the_lines_already_there_for_that_thing(
    fragments_dir: Path,
) -> None:
    changelog = (
        "# Changelog\n\n## 6.2.4\n\n### Bug fixes\n\n"
        "- **Live View**: written by hand,\n  over two lines\n"
        "- **Library**: another\n"
    )
    fragments = _load(fragments_dir, BCD_9_bug="**Live View**: added later")
    out = cf.assemble(changelog, "6.2.4", fragments)
    assert out.split("### Bug fixes\n\n")[1] == (
        "- **Live View**: written by hand,\n  over two lines\n"
        "- **Live View**: added later (BCD-9)\n"
        "- **Library**: another\n"
    )


def test_a_new_release_is_added_above_the_newest(fragments_dir: Path) -> None:
    fragments = _load(
        fragments_dir,
        BCD_5_bug="fix five",
        BCD_6_dependency="bump six",
        BCD_7_release="ship seven",
    )
    out = cf.assemble(CHANGELOG, "6.2.5", fragments)
    assert out.startswith(
        "# Changelog\n\n## 6.2.5\n\n"
        "### Bug fixes\n\n- fix five (BCD-5)\n\n"
        "### Dependency Updates\n\n- bump six (BCD-6)\n\n"
        "### Release Workflow\n\n- ship seven (BCD-7)\n\n"
        "## 6.2.4\n"
    )
    assert out.endswith(CHANGELOG.split("# Changelog\n\n", 1)[1])


def test_a_new_release_only_has_the_subsections_it_needs(fragments_dir: Path) -> None:
    out = cf.assemble(
        CHANGELOG, "6.2.5", _load(fragments_dir, BCD_6_dependency="bump six")
    )
    section = out.split("## 6.2.5", 1)[1].split("## 6.2.4", 1)[0]
    assert "### Dependency Updates" in section
    assert "### Bug fixes" not in section
    assert "### Release Workflow" not in section


def test_a_changelog_with_no_releases_gets_the_first(fragments_dir: Path) -> None:
    out = cf.assemble("# Changelog\n", "1.0.0", _load(fragments_dir, BCD_1_bug="first"))
    assert out == "# Changelog\n\n## 1.0.0\n\n### Bug fixes\n\n- first (BCD-1)\n"


def test_fragments_join_the_existing_section_for_that_version(
    fragments_dir: Path,
) -> None:
    fragments = _load(
        fragments_dir, BCD_75_bug="a new bug fix", BCD_82_release="a workflow change"
    )
    out = cf.assemble(CHANGELOG, "6.2.4", fragments)

    assert out.count("## 6.2.4") == 1
    section = out.split("## 6.2.4", 1)[1].split("## 6.2.3", 1)[0]
    # appended after the entries already there, in the right subsection, with the rest left as it was
    assert section.index("- BCD-70: fixed a test.") < section.index(
        "- a new bug fix (BCD-75)"
    )
    assert section.index("- a new bug fix (BCD-75)") < section.index(
        "### Dependency Updates"
    )
    assert section.index("### Release Workflow") < section.index(
        "- a workflow change (BCD-82)"
    )
    assert (
        "- BCD-67: this release is version 6.2.4.\n\n- BCD-70: fixed a test.\n- a new bug fix"
        in section
    )
    assert "- BCD-68: updated everything." in section
    # the next release is untouched and still separated by a blank line
    assert out.endswith("## 6.2.3\n\n### Bug fixes\n\n- BCD-61: an older entry.\n")
    assert "a workflow change (BCD-82)\n\n## 6.2.3" in out


def test_a_missing_subsection_is_added_in_its_place(fragments_dir: Path) -> None:
    changelog = "# Changelog\n\n## 6.2.4\n\n### Bug fixes\n\n- BCD-1: one\n\n### Release Workflow\n\n- BCD-2: two\n"
    fragments = _load(fragments_dir, BCD_3_dependency="three")
    out = cf.assemble(changelog, "6.2.4", fragments)
    titles = [line for line in out.split("\n") if line.startswith("### ")]
    assert titles == ["### Bug fixes", "### Dependency Updates", "### Release Workflow"]


def test_a_missing_subsection_goes_last_when_nothing_follows_it(
    fragments_dir: Path,
) -> None:
    changelog = "# Changelog\n\n## 6.2.4\n\n### Bug fixes\n\n- BCD-1: one\n"
    out = cf.assemble(changelog, "6.2.4", _load(fragments_dir, BCD_3_release="three"))
    assert out == (
        "# Changelog\n\n## 6.2.4\n\n### Bug fixes\n\n- BCD-1: one\n\n### Release Workflow\n\n- three (BCD-3)\n"
    )


def test_an_unknown_subsection_stays_where_it_is(fragments_dir: Path) -> None:
    changelog = "# Changelog\n\n## 6.2.4\n\n### Highlights\n\n- shiny\n\n### Release Workflow\n\n- BCD-2: two\n"
    out = cf.assemble(changelog, "6.2.4", _load(fragments_dir, BCD_3_bug="three"))
    titles = [line for line in out.split("\n") if line.startswith("### ")]
    assert titles == ["### Highlights", "### Bug fixes", "### Release Workflow"]


def test_the_assembly_is_idempotent_once_the_fragments_are_gone(
    fragments_dir: Path, tmp_path: Path
) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    _fragment(fragments_dir, "BCD-5.bug.md", "fix five")
    args = [
        "build",
        "--version",
        "6.2.4",
        "--directory",
        str(fragments_dir),
        "--changelog",
        str(changelog),
    ]

    assert cf.main(args) == 0
    once = changelog.read_text(encoding="utf-8")
    assert "- fix five (BCD-5)" in once
    assert list(fragments_dir.iterdir()) == []

    assert cf.main(args) == 0
    assert changelog.read_text(encoding="utf-8") == once


def test_the_real_changelog_survives_an_assembly_unchanged_apart_from_the_addition(
    fragments_dir: Path,
) -> None:
    original = _REAL_CHANGELOG.read_text(encoding="utf-8")
    fragments = _load(fragments_dir, BCD_999_bug="a new entry")
    top = original.split("\n## ", 2)[1].split("\n", 1)[
        0
    ]  # the newest release's version
    out = cf.assemble(original, top, fragments)
    added = [line for line in out.split("\n") if line not in original.split("\n")]
    assert added == ["- a new entry (BCD-999)"]
    # nothing was lost: every original line is still there, in order
    remaining = iter(out.split("\n"))
    assert all(line in remaining for line in original.split("\n") if line.strip())


def test_an_entry_already_written_in_the_new_form_is_reported(
    fragments_dir: Path,
) -> None:
    fragments = _load(fragments_dir, BCD_5_bug="fix five.")
    assert cf.already_written("## 1.0.0\n\n- fix five (BCD-5)\n", fragments)
    assert not cf.already_written("## 1.0.0\n\n- fix five (BCD-6)\n", fragments)


# --- the version -----------------------------------------------------------------------------


def test_the_version_comes_from_config_yaml() -> None:
    assert cf.current_version('name: x\nversion: "v6.2.4"\nslug: y\n') == "6.2.4"
    assert cf.current_version("version: 7.0.1\n") == "7.0.1"


def test_a_config_without_a_version_stops_the_build() -> None:
    with pytest.raises(SystemExit, match="could not find"):
        cf.current_version("name: x\n")


def test_build_defaults_to_the_version_in_config_yaml(
    fragments_dir: Path, tmp_path: Path
) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text('version: "v6.2.9"\n', encoding="utf-8")
    _fragment(fragments_dir, "BCD-5.bug.md", "fix five")

    code = cf.main(
        [
            "build",
            "--directory",
            str(fragments_dir),
            "--changelog",
            str(changelog),
            "--config",
            str(config),
        ]
    )

    assert code == 0
    assert (
        "## 6.2.9\n\n### Bug fixes\n\n- fix five (BCD-5)\n\n## 6.2.4"
        in changelog.read_text(encoding="utf-8")
    )


def test_build_refuses_a_version_that_is_not_one(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    _fragment(fragments_dir, "BCD-5.bug.md", "fix five")
    code = cf.main(["build", "--version", "v6.2", "--directory", str(fragments_dir)])
    assert code == 1
    assert "not a version" in capsys.readouterr().err
    assert (fragments_dir / "BCD-5.bug.md").exists()


def test_build_stops_on_a_bad_fragment_and_changes_nothing(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    _fragment(fragments_dir, "BCD-5.bug.md", "fix five")
    _fragment(fragments_dir, "oops.md", "x")

    code = cf.main(
        [
            "build",
            "--version",
            "6.2.5",
            "--directory",
            str(fragments_dir),
            "--changelog",
            str(changelog),
        ]
    )

    assert code == 1
    assert "oops.md" in capsys.readouterr().err
    assert changelog.read_text(encoding="utf-8") == CHANGELOG
    assert (fragments_dir / "BCD-5.bug.md").exists()


def test_build_with_nothing_to_do_says_so(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    code = cf.main(
        [
            "build",
            "--version",
            "6.2.5",
            "--directory",
            str(fragments_dir),
            "--changelog",
            str(changelog),
        ]
    )
    assert code == 0
    assert "unchanged" in capsys.readouterr().out
    assert changelog.read_text(encoding="utf-8") == CHANGELOG


# --- check -----------------------------------------------------------------------------------


def test_check_passes_for_good_fragments(fragments_dir: Path, capsys) -> None:
    _fragment(fragments_dir, "BCD-5.bug.md", "fix five")
    assert cf.main(["check", "--directory", str(fragments_dir)]) == 0
    assert "1 changelog fragment(s) are valid" in capsys.readouterr().out


def test_check_fails_and_names_every_problem(fragments_dir: Path, capsys) -> None:
    _fragment(fragments_dir, "BCD-5.bug.md", "")
    _fragment(fragments_dir, "junk.md", "x")
    assert cf.main(["check", "--directory", str(fragments_dir)]) == 1
    err = capsys.readouterr().err
    assert "BCD-5.bug.md" in err
    assert "junk.md" in err


def test_the_repositorys_own_fragments_are_valid() -> None:
    _, problems = cf.load_fragments(cf.FRAGMENT_DIR)
    assert problems == []


def test_no_fragment_is_already_written_in_the_real_changelog() -> None:
    # Building would write it a second time: BCD-74 and BCD-84 once left their bullet behind.
    fragments, _ = cf.load_fragments(cf.FRAGMENT_DIR)
    assert (
        cf.already_written(_REAL_CHANGELOG.read_text(encoding="utf-8"), fragments) == []
    )


def test_an_entry_already_in_the_changelog_is_reported(fragments_dir: Path) -> None:
    fragments = _load(fragments_dir, BCD_70_bug="fixed a test.", BCD_71_bug="new")
    problems = cf.already_written(CHANGELOG, fragments)
    assert len(problems) == 1
    assert problems[0].startswith("BCD-70.bug.md: CHANGELOG.md already has this entry")


def test_check_fails_for_an_entry_already_in_the_changelog(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    _fragment(fragments_dir, "BCD-70.bug.md", "fixed a test.")
    args = ["check", "--directory", str(fragments_dir), "--changelog", str(changelog)]
    assert cf.main(args) == 1
    assert (
        "BCD-70.bug.md: CHANGELOG.md already has this entry" in capsys.readouterr().err
    )
    # without a changelog to compare with there is nothing to report
    changelog.unlink()
    assert cf.main(args) == 0


def test_build_refuses_an_entry_already_in_the_changelog_and_changes_nothing(
    fragments_dir: Path, tmp_path: Path
) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    fragment = _fragment(fragments_dir, "BCD-70.bug.md", "fixed a test.")
    args = [
        "build",
        "--version",
        "6.2.4",
        "--directory",
        str(fragments_dir),
        "--changelog",
        str(changelog),
    ]
    assert cf.main(args) == 1
    assert changelog.read_text(encoding="utf-8") == CHANGELOG
    assert fragment.exists()


# --- require ---------------------------------------------------------------------------------

RELEASE = "feature-version-6-2-4"


@pytest.mark.parametrize(
    ("changes", "base", "labels", "needs_one"),
    [
        # a code change into a release branch with no fragment
        ([("M", "blink_clip_downloader/blink_downloader/app.py")], RELEASE, [], True),
        # ... and with CHANGELOG.md edited by hand instead
        ([("M", "blink_clip_downloader/CHANGELOG.md")], RELEASE, [], True),
        # ... and with a fragment that is only modified, not added
        ([("M", "changelog.d/BCD-1.bug.md"), ("M", "a.py")], RELEASE, [], True),
        # ... and with an added file that is not a fragment
        ([("A", "changelog.d/notes.md"), ("M", "a.py")], RELEASE, [], True),
        # ... and with a fragment named in the wrong place
        ([("A", "docs/BCD-1.bug.md"), ("M", "a.py")], RELEASE, [], True),
        # the fragment is there
        ([("A", "changelog.d/BCD-1.bug.md"), ("M", "a.py")], RELEASE, [], False),
        # only CI files changed
        (
            [("M", ".github/workflows/ci.yaml"), ("A", ".github/scripts/x.sh")],
            RELEASE,
            [],
            False,
        ),
        # CI files plus anything else is not CI-only
        ([("M", ".github/workflows/ci.yaml"), ("M", "a.py")], RELEASE, [], True),
        # the label
        ([("M", "a.py")], RELEASE, ["skip-changelog"], False),
        ([("M", "a.py")], RELEASE, ["something-else"], True),
        # the release assembly deletes fragments and edits CHANGELOG.md
        (
            [
                ("D", "changelog.d/BCD-1.bug.md"),
                ("M", "blink_clip_downloader/CHANGELOG.md"),
            ],
            RELEASE,
            [],
            False,
        ),
        # not a release branch (the release PR into main, or any other base)
        ([("M", "a.py")], "main", [], False),
        ([("M", "a.py")], "some-topic", [], False),
        # nothing changed at all counts as CI-only
        ([], RELEASE, [], False),
    ],
)
def test_requirement(
    changes: list[tuple[str, str]], base: str, labels: list[str], needs_one: bool
) -> None:
    problem = cf.requirement_problem(changes, base, labels)
    assert (problem is not None) is needs_one
    if problem is not None:
        assert (
            "changelog.d/<TICKET>.<feature|notice|improvement|bug|dependency|release>.md"
            in problem
        )
        assert "skip-changelog" in problem


def test_require_reads_a_name_status_file(tmp_path: Path, capsys) -> None:
    changes = tmp_path / "changes.txt"
    changes.write_text(
        "M\tapp.py\n\nA\tchangelog.d/BCD-1.bug.md\nbroken line\n", encoding="utf-8"
    )
    code = cf.main(["require", "--base", RELEASE, "--changes", str(changes)])
    assert code == 0
    assert "requirement is met" in capsys.readouterr().out


def test_require_fails_with_a_message(tmp_path: Path, capsys) -> None:
    changes = tmp_path / "changes.txt"
    changes.write_text("M\tapp.py\n", encoding="utf-8")
    code = cf.main(["require", "--base", RELEASE, "--changes", str(changes)])
    assert code == 1
    assert "adds no changelog fragment" in capsys.readouterr().err


def test_require_reads_the_labels(tmp_path: Path) -> None:
    changes = tmp_path / "changes.txt"
    changes.write_text("M\tapp.py\n", encoding="utf-8")
    labels = json.dumps(["skip-changelog"])
    assert (
        cf.main(
            [
                "require",
                "--base",
                RELEASE,
                "--changes",
                str(changes),
                "--labels-json",
                labels,
            ]
        )
        == 0
    )


# --- running it as a program -----------------------------------------------------------------


def test_the_script_runs_as_a_program(fragments_dir: Path) -> None:
    _fragment(fragments_dir, "BCD-5.bug.md", "fix five")
    result = subprocess.run(  # nosec B603 - fixed argument list, our own script
        [
            sys.executable,
            "-I",
            str(_SCRIPT),
            "check",
            "--directory",
            str(fragments_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "valid" in result.stdout


def test_running_the_file_as_main_exits_with_the_commands_code(
    fragments_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        ["changelog_fragments.py", "check", "--directory", str(fragments_dir)],
    )
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(_SCRIPT), run_name="__main__")
    assert stopped.value.code == 0


# --- release ----------------------------------------------------------------------------------


def _release(
    fragments_dir: Path,
    tmp_path: Path,
    changelog_text: str | None,
    *extra: str,
    config: str = 'version: "v6.2.4"\n',
) -> int:
    changelog = tmp_path / "CHANGELOG.md"
    if changelog_text is not None:
        changelog.write_text(changelog_text, encoding="utf-8")
    config_file = tmp_path / "config.yaml"
    config_file.write_text(config, encoding="utf-8")
    return cf.main(
        [
            "release",
            "--directory",
            str(fragments_dir),
            "--changelog",
            str(changelog),
            "--config",
            str(config_file),
            *extra,
        ]
    )


def test_a_release_with_its_section_and_no_fragments_passes(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    assert _release(fragments_dir, tmp_path, CHANGELOG) == 0
    assert "ready for 6.2.4" in capsys.readouterr().out


def test_a_release_with_fragments_left_over_fails_and_names_them(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    # The 6.2.4 release shipped like this: 20 fragments never reached CHANGELOG.md.
    _fragment(fragments_dir, "BCD-5.bug.md", "fix five")
    _fragment(fragments_dir, "junk.md", "not a fragment, but not assembled either")
    (fragments_dir / "README.md").write_text("the directory's own readme")
    assert _release(fragments_dir, tmp_path, CHANGELOG) == 1
    err = capsys.readouterr().err
    assert "2 changelog fragment(s)" in err
    assert "BCD-5.bug.md" in err
    assert "junk.md" in err
    assert "README.md" not in err
    assert "changelog_fragments.py build --version 6.2.4" in err
    assert "under '## 6.2.4'" in err


def test_advisory_release_only_warns_about_fragments_left_over(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    # What failed the release PR every time something merged after the last `build`.
    _fragment(fragments_dir, "BCD-5.bug.md", "fix five")
    (fragments_dir / "README.md").write_text("the directory's own readme")
    assert _release(fragments_dir, tmp_path, CHANGELOG, "--advisory") == 0
    out = capsys.readouterr().out
    assert out.startswith("::warning title=Changelog not assembled::")
    assert "1 fragment(s)" in out
    assert "BCD-5.bug.md" in out
    assert "README.md" not in out
    assert "changelog_fragments.py build --version 6.2.4" in out
    assert (fragments_dir / "BCD-5.bug.md").exists()  # a trial: nothing is written
    assert (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8") == CHANGELOG


def test_advisory_release_with_everything_assembled_says_ready(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    assert _release(fragments_dir, tmp_path, CHANGELOG, "--advisory") == 0
    out = capsys.readouterr().out
    assert "ready for 6.2.4" in out
    assert "::warning" not in out


def test_advisory_release_still_fails_for_a_malformed_fragment(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    _fragment(fragments_dir, "BCD-5.bug.md", "# a heading is not allowed")
    assert _release(fragments_dir, tmp_path, CHANGELOG, "--advisory") == 1
    assert "BCD-5.bug.md" in capsys.readouterr().err


def test_advisory_release_still_fails_for_an_entry_written_twice(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    _fragment(fragments_dir, "BCD-67.bug.md", "this release is version 6.2.4.")
    assert _release(fragments_dir, tmp_path, CHANGELOG, "--advisory") == 1
    assert "BCD-67" in capsys.readouterr().err


def test_advisory_release_fails_when_there_is_no_section_and_nothing_to_build(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    assert (
        _release(fragments_dir, tmp_path, CHANGELOG, "--advisory", "--version", "6.2.5")
        == 1
    )
    assert "not '## 6.2.5'" in capsys.readouterr().err


def test_advisory_release_accepts_fragments_that_would_create_the_section(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    _fragment(fragments_dir, "BCD-5.bug.md", "fix five")
    assert (
        _release(fragments_dir, tmp_path, CHANGELOG, "--advisory", "--version", "6.2.5")
        == 0
    )
    assert "::warning" in capsys.readouterr().out


def test_advisory_release_still_fails_for_an_empty_section(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    text = cf.add_heading(CHANGELOG, "6.2.5")
    assert (
        _release(
            fragments_dir, tmp_path, text, "--advisory", config='version: "v6.2.5"\n'
        )
        == 1
    )
    assert "no entries" in capsys.readouterr().err


def test_building_then_releasing_passes(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    _fragment(fragments_dir, "BCD-5.bug.md", "fix five")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## 6.2.3\n\n- BCD-1: old.\n", encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text('version: "v6.2.4"\n', encoding="utf-8")
    shared = [
        "--directory",
        str(fragments_dir),
        "--changelog",
        str(changelog),
        "--config",
        str(config),
    ]
    assert cf.main(["release", *shared]) == 1
    assert cf.main(["build", *shared]) == 0
    assert cf.main(["release", *shared]) == 0
    assert "- fix five (BCD-5)" in changelog.read_text(encoding="utf-8")


def test_a_release_whose_section_is_missing_fails(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    assert _release(fragments_dir, tmp_path, CHANGELOG, "--version", "6.2.5") == 1
    err = capsys.readouterr().err
    assert "'## 6.2.5'" in err
    assert "'## 6.2.4'" in err


def test_a_release_whose_section_is_not_the_newest_fails(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    assert _release(fragments_dir, tmp_path, CHANGELOG, "--version", "6.2.3") == 1
    assert "must be the first one" in capsys.readouterr().err


def test_a_release_with_no_changelog_at_all_fails(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    assert _release(fragments_dir, tmp_path, None) == 1
    assert "newest section is not '## 6.2.4'" in capsys.readouterr().err


def test_a_release_section_with_no_entries_fails(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    empty = "# Changelog\n\n## 6.2.4\n\n### Bug fixes\n\n## 6.2.3\n\n- BCD-61: older.\n"
    assert _release(fragments_dir, tmp_path, empty) == 1
    assert "has no entries" in capsys.readouterr().err


def test_a_release_section_that_is_the_last_one_counts_its_entries(
    fragments_dir: Path, tmp_path: Path
) -> None:
    assert _release(fragments_dir, tmp_path, "## 6.2.4\n\n- BCD-67: x.\n") == 0


def test_release_takes_the_version_from_config_yaml(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    assert (
        _release(fragments_dir, tmp_path, CHANGELOG, config='version: "v6.2.3"\n') == 1
    )
    assert "must be the first one" in capsys.readouterr().err


def test_release_refuses_a_version_that_is_not_a_version(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    assert _release(fragments_dir, tmp_path, CHANGELOG, "--version", "6.2") == 1
    assert "is not a version" in capsys.readouterr().err


def test_release_with_no_fragment_directory_is_only_about_the_changelog(
    tmp_path: Path,
) -> None:
    assert _release(tmp_path / "missing", tmp_path, CHANGELOG) == 0


# --- versions ---------------------------------------------------------------------------------


def _add_on_tree(root: Path, version: str = "6.2.5") -> Path:
    """A repository skeleton with the version written everywhere it is kept."""
    addon = root / "blink_clip_downloader"
    files = {
        "config.yaml": f'name: x\nversion: "v{version}"\n',
        "pyproject.toml": f'[project]\nname = "x"\nversion = "{version}"\n',
        "blink_downloader/__init__.py": f'__version__ = "{version}"\n',
        "frontend/src/components/layout/AppSidebar.vue": (
            f'<Dialog header="About Blink Clips {version}" />\n'
        ),
    }
    for relative, text in files.items():
        (addon / relative).parent.mkdir(parents=True, exist_ok=True)
        (addon / relative).write_text(text, encoding="utf-8")
    for folder in (addon / "frontend", root / "e2e"):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "package.json").write_text(
            json.dumps({"name": "x", "version": version}), encoding="utf-8"
        )
        (folder / "package-lock.json").write_text(
            json.dumps(
                {
                    "name": "x",
                    "version": version,
                    "packages": {"": {"name": "x", "version": version}},
                }
            ),
            encoding="utf-8",
        )
    return root


def test_versions_agree_when_every_place_says_the_same(tmp_path: Path, capsys) -> None:
    root = _add_on_tree(tmp_path)
    assert cf.version_problems(root) == []
    assert cf.main(["versions", "--root", str(root)]) == 0
    assert "agrees with config.yaml" in capsys.readouterr().out


def test_a_place_still_on_the_previous_version_is_named(tmp_path: Path, capsys) -> None:
    root = _add_on_tree(tmp_path)
    sidebar = (
        root / "blink_clip_downloader/frontend/src/components/layout/AppSidebar.vue"
    )
    sidebar.write_text(
        '<Dialog header="About Blink Clips 6.2.4" />\n', encoding="utf-8"
    )
    lock = root / "e2e/package-lock.json"
    data = json.loads(lock.read_text(encoding="utf-8"))
    data["packages"][""]["version"] = "6.2.4"
    lock.write_text(json.dumps(data), encoding="utf-8")
    assert cf.main(["versions", "--root", str(root)]) == 1
    err = capsys.readouterr().err
    assert (
        "AppSidebar.vue says 6.2.4, but blink_clip_downloader/config.yaml says 6.2.5"
        in err
    )
    assert "e2e/package-lock.json (root package) says 6.2.4" in err
    assert err.count("error:") == 2


def test_a_place_that_has_lost_its_version_is_reported(tmp_path: Path) -> None:
    root = _add_on_tree(tmp_path)
    (root / "blink_clip_downloader/pyproject.toml").write_text("[project]\n")
    (root / "e2e/package.json").unlink()
    problems = cf.version_problems(root)
    assert any("pyproject.toml says no version" in p for p in problems)
    assert any("e2e/package.json says no version" in p for p in problems)


def test_versions_need_a_config_yaml(tmp_path: Path, capsys) -> None:
    assert cf.main(["versions", "--root", str(tmp_path)]) == 1
    assert "config.yaml is missing" in capsys.readouterr().err


def test_this_repository_keeps_its_version_in_step() -> None:
    assert cf.version_problems(cf.REPO_ROOT) == []


# --- the reason for all of this --------------------------------------------------------------


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # nosec B603 B607 - fixed git arguments in a throwaway repository
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_two_branches_that_each_add_a_fragment_merge_without_a_conflict(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / "changelog.d").mkdir(parents=True)
    (repo / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    _fragment(repo / "changelog.d", "README.md", "How this works.")
    assert _git(repo, "init", "-q", "-b", "release").returncode == 0
    _git(repo, "add", "-A")
    assert _git(repo, "commit", "-q", "-m", "base").returncode == 0

    for branch, name in (("one", "BCD-1.bug.md"), ("two", "BCD-2.bug.md")):
        _git(repo, "checkout", "-q", "-b", branch, "release")
        _fragment(repo / "changelog.d", name, f"fix from {branch}")
        _git(repo, "add", "-A")
        assert _git(repo, "commit", "-q", "-m", branch).returncode == 0

    _git(repo, "checkout", "-q", "release")
    assert _git(repo, "merge", "-q", "--no-edit", "one").returncode == 0
    merged = _git(repo, "merge", "-q", "--no-edit", "two")
    assert merged.returncode == 0, merged.stdout + merged.stderr

    fragments, problems = cf.load_fragments(repo / "changelog.d")
    assert problems == []
    assert [f.key for f in fragments] == ["BCD-1", "BCD-2"]


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_the_same_two_branches_editing_the_changelog_do_conflict(
    tmp_path: Path,
) -> None:
    """The control: without fragments the second merge fails, which is the problem being solved."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    assert _git(repo, "init", "-q", "-b", "release").returncode == 0
    _git(repo, "add", "-A")
    assert _git(repo, "commit", "-q", "-m", "base").returncode == 0

    for branch in ("one", "two"):
        _git(repo, "checkout", "-q", "-b", branch, "release")
        text = CHANGELOG.replace(
            "- BCD-70: fixed a test.\n", f"- BCD-70: fixed a test.\n- from {branch}\n"
        )
        (repo / "CHANGELOG.md").write_text(text, encoding="utf-8")
        _git(repo, "commit", "-q", "-am", branch)

    _git(repo, "checkout", "-q", "release")
    assert _git(repo, "merge", "-q", "--no-edit", "one").returncode == 0
    assert _git(repo, "merge", "-q", "--no-edit", "two").returncode != 0


# --- the heading, created when the version moves (BCD-135) ----------------------------------------


def test_add_heading_puts_an_empty_section_above_the_newest() -> None:
    out = cf.add_heading(CHANGELOG, "6.2.5")
    assert out.startswith("# Changelog\n\n## 6.2.5\n\n## 6.2.4\n")
    assert out.split("## 6.2.4", 1)[1] == CHANGELOG.split("## 6.2.4", 1)[1]


def test_add_heading_twice_changes_nothing() -> None:
    once = cf.add_heading(CHANGELOG, "6.2.5")
    assert cf.add_heading(once, "6.2.5") == once
    # An existing section is left exactly as written, even one the assembler would reflow.
    odd = "# Changelog\n\n## 6.2.5\n- BCD-1: x\n## 6.2.4\n"
    assert cf.add_heading(odd, "6.2.5") == odd


def test_has_heading_matches_whole_headings_only() -> None:
    assert cf.has_heading(CHANGELOG, "6.2.4")
    assert not cf.has_heading(CHANGELOG, "6.2.5")
    assert not cf.has_heading(CHANGELOG, "6.2")


def test_an_empty_heading_is_filled_by_build_and_then_passes_the_gate(
    fragments_dir: Path, tmp_path: Path
) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(cf.add_heading(CHANGELOG, "6.2.5"), encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text('version: "v6.2.5"\n', encoding="utf-8")
    _fragment(fragments_dir, "BCD-5.bug.md", "fix five")
    args = ["--directory", str(fragments_dir), "--changelog", str(changelog)]
    args += ["--config", str(config)]

    assert cf.main(["build", *args]) == 0
    assert cf.main(["release", *args]) == 0
    text = changelog.read_text(encoding="utf-8")
    assert "## 6.2.5\n\n### Bug fixes\n\n- fix five (BCD-5)\n\n## 6.2.4" in text
    assert text.count("## 6.2.5") == 1


def test_an_empty_heading_alone_still_fails_the_release_gate(
    fragments_dir: Path, tmp_path: Path, capsys
) -> None:
    text = cf.add_heading(CHANGELOG, "6.2.5")
    config = 'version: "v6.2.5"\n'
    assert _release(fragments_dir, tmp_path, text, config=config) == 1
    assert "'## 6.2.5' section has no entries" in capsys.readouterr().err


def test_start_adds_the_heading_from_config_yaml(tmp_path: Path, capsys) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text('version: "v6.2.5"\n', encoding="utf-8")
    args = ["start", "--changelog", str(changelog), "--config", str(config)]

    assert cf.main(args) == 0
    assert "Added an empty '## 6.2.5'" in capsys.readouterr().out
    first = changelog.read_text(encoding="utf-8")
    assert first.startswith("# Changelog\n\n## 6.2.5\n\n## 6.2.4")

    assert cf.main(args) == 0  # a second run has nothing to do
    assert "nothing to add" in capsys.readouterr().out
    assert changelog.read_text(encoding="utf-8") == first


def test_start_takes_an_explicit_version_and_refuses_a_bad_one(
    tmp_path: Path, capsys
) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    base = ["start", "--changelog", str(changelog)]
    assert cf.main([*base, "--version", "7.0.0"]) == 0
    assert "## 7.0.0\n\n## 6.2.4" in changelog.read_text(encoding="utf-8")
    assert cf.main([*base, "--version", "seven"]) == 1
    assert "not a version" in capsys.readouterr().err


_FEATURE = "feature-version-6-2-5"


def test_a_version_bump_without_its_heading_is_reported() -> None:
    problem = cf.heading_problem(
        _FEATURE, 'version: "v6.2.4"\n', 'version: "v6.2.5"\n', CHANGELOG
    )
    assert problem is not None
    assert "6.2.5" in problem
    assert "changelog_fragments.py start" in problem


@pytest.mark.parametrize(
    ("base", "previous", "config", "changelog"),
    [
        # the version moved and its heading is there
        (_FEATURE, "6.2.4", "6.2.5", cf.add_heading(CHANGELOG, "6.2.5")),
        # a later pull request: the version did not move, so a missing heading is not its fault
        (_FEATURE, "6.2.5", "6.2.5", CHANGELOG),
        # the release pull request is the release gate's business, not this check's
        ("main", "6.2.4", "6.2.5", CHANGELOG),
    ],
)
def test_the_heading_check_asks_only_of_the_pull_request_that_moves_the_version(
    base: str, previous: str, config: str, changelog: str
) -> None:
    assert (
        cf.heading_problem(
            base, f'version: "v{previous}"\n', f'version: "v{config}"\n', changelog
        )
        is None
    )


def test_heading_command_reads_the_files(tmp_path: Path, capsys) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    previous = tmp_path / "previous.yaml"
    previous.write_text('version: "v6.2.4"\n', encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text('version: "v6.2.5"\n', encoding="utf-8")
    args = ["heading", "--base", _FEATURE, "--previous-config", str(previous)]
    args += ["--changelog", str(changelog), "--config", str(config)]

    assert cf.main(args) == 1
    assert "no '## 6.2.5' section" in capsys.readouterr().err

    assert (
        cf.main(["start", "--changelog", str(changelog), "--config", str(config)]) == 0
    )
    assert cf.main(args) == 0
    assert "present" in capsys.readouterr().out


def test_heading_command_with_no_changelog_file_fails_for_a_bump(
    tmp_path: Path,
) -> None:
    previous = tmp_path / "previous.yaml"
    previous.write_text('version: "v6.2.4"\n', encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text('version: "v6.2.5"\n', encoding="utf-8")
    args = ["heading", "--base", _FEATURE, "--previous-config", str(previous)]
    args += ["--changelog", str(tmp_path / "missing.md"), "--config", str(config)]
    assert cf.main(args) == 1
