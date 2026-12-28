"""Changelog fragments: one small file per pull request instead of one shared file.

Every pull request used to add its bullet to the same spot in
``blink_clip_downloader/CHANGELOG.md``, so each merge made the next pull request
conflict. Now a pull request adds its own file under ``changelog.d/`` and nothing
else, and this script assembles the files into ``CHANGELOG.md`` once, at release
time.

A fragment is named ``<KEY>.<type>.md`` (``BCD-82.bug.md``), or
``<KEY>.<type>.<n>.md`` for a second entry of the same type for one ticket. The
type is ``feature`` (New features), ``notice`` (Before you update), ``improvement``
(Improvements), ``bug`` (Bug fixes), ``dependency`` (Dependency Updates) or
``release`` (Release Workflow). The file holds the text of the entry, without the
leading ``- `` and without the ticket key; the key comes from the file name.

The changelog is what users read before updating, so an entry is one line of at most
``MAX_ENTRY_LENGTH`` characters (the detail belongs in the pull request). It may start
with what it is about in bold, ``**Live View**: ...``, which keeps entries about the
same thing together; a new feature must.

Commands (standard library only, so CI needs no install)::

    changelog_fragments.py check
    changelog_fragments.py require --base BRANCH --changes FILE [--labels-json JSON]
    changelog_fragments.py start [--version X.Y.Z]
    changelog_fragments.py heading --base BRANCH --previous-config FILE
    changelog_fragments.py build [--version X.Y.Z]
    changelog_fragments.py release [--version X.Y.Z] [--advisory]
    changelog_fragments.py versions [--root DIR]

``check`` validates every fragment, and fails for one whose entry is already in
``CHANGELOG.md`` (it would be written a second time at release). ``require`` is the pull-request gate: it fails
a pull request into a ``feature-version-*`` branch that adds no fragment, unless it
only changes CI files, carries the ``skip-changelog`` label, or is the release
assembly itself (it deletes fragments). ``--changes`` is a file of
``git diff --name-status`` lines. ``start`` is the version-bump step: it adds an empty
``## <version>`` heading above the newest one (nothing happens if it is already there), so
``CHANGELOG.md`` has the section from the moment the version moves. ``heading`` is the pull-request
check behind it: a pull request into a ``feature-version-*`` branch that changes the version in
``config.yaml`` (``--previous-config`` is the base branch's copy) fails unless ``CHANGELOG.md``
has that version's heading. ``build`` writes the fragments into
``CHANGELOG.md`` under the version's heading (adding to the section if it already
exists) and deletes the fragments it used. ``release`` is the gate a release must pass
(a pull request into ``main``, and the image publish): no fragment may be left over, and
``CHANGELOG.md``, which is what Home Assistant shows when the add-on is updated, must have
its newest section for the version being released and something written in it. With ``--advisory``
(the release pull request) the leftovers are only a warning, because fragments merged after the last
``build`` are normal there: ``build`` is tried in memory instead, and what it could not fix still fails. ``versions``
checks that every place the add-on's version is written (``config.yaml``, ``pyproject.toml``,
the package's ``__version__``, the About dialog and the npm files) says the same thing, so the
version the changelog is checked against is the one that is being shipped.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FRAGMENT_DIR = REPO_ROOT / "changelog.d"
CHANGELOG = REPO_ROOT / "blink_clip_downloader" / "CHANGELOG.md"
CONFIG_YAML = REPO_ROOT / "blink_clip_downloader" / "config.yaml"
ADDON_DIR = "blink_clip_downloader"

# Fragment type -> the CHANGELOG subsection it is written under, in the order the
# subsections appear in a release: what is new comes first, internal work last.
SECTIONS = {
    "feature": "New features",
    "notice": "Before you update",
    "improvement": "Improvements",
    "bug": "Bug fixes",
    "dependency": "Dependency Updates",
    "release": "Release Workflow",
}

# Pull requests into branches with this prefix need a fragment.
RELEASE_BRANCH_PREFIX = "feature-version-"
SKIP_LABEL = "skip-changelog"

_NAME = re.compile(
    rf"^(?P<key>[A-Z][A-Z0-9]*-(?P<number>\d+))\.(?P<kind>{'|'.join(SECTIONS)})(?:\.(?P<index>\d+))?\.md$"
)
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_CONFIG_VERSION = re.compile(r'^version:\s*"?v?(\d+\.\d+\.\d+)"?\s*$', re.MULTILINE)
_HEADING = re.compile(r"^#{1,3} ")
# What an entry is about, in bold at its start ('**Live View**: ...'), with or without '- '.
_AREA = re.compile(r"^(?:- )?\*\*(?P<area>[^*]+)\*\*: ")
# Before the 'feature' type existed, a new feature was a 'bug' fragment starting like this.
_OLD_FEATURE_PREFIX = "New: "
# An entry longer than this is one nobody reads in the update dialog.
MAX_ENTRY_LENGTH = 220
_TYPES = "|".join(SECTIONS)
# Not a fragment: the directory's own readme.
_IGNORED = {"README.md"}


@dataclass(frozen=True)
class Fragment:
    """One changelog entry waiting to be assembled."""

    path: Path
    key: str
    number: int
    kind: str
    index: int
    text: str

    @property
    def sort_key(self) -> tuple[int, str, int, int]:
        """Order inside a subsection: ticket number, then key, then the entry's index."""
        return (self.number, self.key, self.index, 0)

    def render(self) -> str:
        """The entry as its CHANGELOG line: ``- text (KEY)``, the words first."""
        return f"- {self.text.removesuffix('.')} ({self.key})"


def _area_of(line: str) -> str | None:
    """What a CHANGELOG bullet or a fragment's text is about, lower-cased, or ``None``."""
    match = _AREA.match(line)
    return match["area"].lower() if match else None


def _problem_with(name: str, text: str, key: str, kind: str) -> str | None:
    """Why a fragment's content is unusable, or ``None``."""
    if not text:
        return f"{name}: the file is empty"
    if text.startswith(("- ", "* ")):
        return f"{name}: write the entry without a leading '- ' (the script adds it)"
    if text.startswith((f"{key}:", f"{key} ")) or text.removesuffix(".").endswith(
        f"({key})"
    ):
        return f"{name}: leave the ticket key out of the text (the script adds '({key})' from the file name)"
    if _HEADING.match(text):
        return (
            f"{name}: a line starting with '#' would become a heading in CHANGELOG.md"
        )
    if "\n" in text:
        return f"{name}: write one line; the detail belongs in the pull request"
    if len(text) > MAX_ENTRY_LENGTH:
        return (
            f"{name}: {len(text)} characters is too long for the changelog; say what a user "
            f"notices in at most {MAX_ENTRY_LENGTH} and leave the detail to the pull request"
        )
    if kind == "feature" and _area_of(text) is None:
        return f"{name}: start a new feature with its name in bold, for example '**Dashboard**: ...'"
    return None


def load_fragments(directory: Path) -> tuple[list[Fragment], list[str]]:
    """Read every fragment under ``directory``; return them in order with any problems found."""
    fragments: list[Fragment] = []
    problems: list[str] = []
    if not directory.is_dir():
        return fragments, problems
    seen: set[tuple[str, str, int]] = set()
    for path in sorted(directory.iterdir()):
        if path.name in _IGNORED or not path.is_file():
            continue
        match = _NAME.match(path.name)
        if match is None:
            problems.append(
                f"{path.name}: the name must be <KEY>.<{_TYPES}>.md, for example BCD-82.bug.md "
                "(or BCD-82.bug.2.md for a second entry)"
            )
            continue
        text = path.read_text(encoding="utf-8").strip()
        index = int(match["index"] or 1)
        identity = (match["key"], match["kind"], index)
        problem = _problem_with(path.name, text, match["key"], match["kind"])
        if problem is None and identity in seen:
            problem = (
                f"{path.name}: another fragment already has this ticket, type and index"
            )
        if problem is not None:
            problems.append(problem)
            continue
        seen.add(identity)
        kind = match["kind"]
        if kind == "bug" and text.startswith(_OLD_FEATURE_PREFIX):
            kind, text = "feature", text.removeprefix(_OLD_FEATURE_PREFIX)
            text = text[:1].upper() + text[1:]
        fragments.append(
            Fragment(path, match["key"], int(match["number"]), kind, index, text)
        )
    fragments.sort(key=lambda fragment: fragment.sort_key)
    return fragments, problems


def already_written(changelog: str, fragments: list[Fragment]) -> list[str]:
    """Problems for fragments whose entry is already a bullet in ``changelog``.

    Building such a fragment would write the entry a second time, which is what
    happens when a pull request moves its entry to a fragment but leaves the
    original bullet behind. Releases up to 6.3.0 wrote ``- KEY: text``, so that form
    counts too.
    """
    lines = {line.rstrip() for line in changelog.split("\n")}
    return [
        f"{fragment.path.name}: CHANGELOG.md already has this entry ({fragment.render()[:60]!r}...); "
        "remove the bullet from CHANGELOG.md or delete this fragment"
        for fragment in fragments
        if {fragment.render(), f"- {fragment.key}: {fragment.text}"} & lines
    ]


def _split_section(lines: list[str]) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """Split a version section into its heading lines and its ``### `` subsections."""
    head: list[str] = []
    subsections: list[tuple[str, list[str]]] = []
    for line in lines:
        if line.startswith("### "):
            subsections.append((line[4:].strip(), []))
        elif subsections:
            subsections[-1][1].append(line)
        else:
            head.append(line)
    return head, subsections


def _trim(lines: list[str]) -> list[str]:
    """``lines`` without leading and trailing blank lines."""
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def _canonical_position(title: str, titles: list[str]) -> int:
    """Where a new subsection belongs among ``titles``: before the first one that follows it."""
    order = list(SECTIONS.values())
    rank = order.index(title)
    for position, existing in enumerate(titles):
        if existing in order and order.index(existing) > rank:
            return position
    return len(titles)


def _insert_entry(body: list[str], entry: str) -> None:
    """Add ``entry`` to a subsection: after the last one about the same thing, else at the end."""
    area = _area_of(entry)
    position = len(body)
    if area is not None:
        for index, line in enumerate(body):
            if _area_of(line) == area:
                position = index + 1
                # Past the indented lines of an older, longer bullet.
                while position < len(body) and body[position].startswith("  "):
                    position += 1
    body.insert(position, entry)


def merge_section(section: list[str], fragments: list[Fragment]) -> list[str]:
    """Add ``fragments`` to a version section (its heading line first) and return the new lines."""
    head, subsections = _split_section(section)
    for kind, title in SECTIONS.items():
        entries = [fragment.render() for fragment in fragments if fragment.kind == kind]
        if not entries:
            continue
        titles = [existing for existing, _ in subsections]
        if title not in titles:
            subsections.insert(_canonical_position(title, titles), (title, []))
            titles = [existing for existing, _ in subsections]
        index = titles.index(title)
        body = _trim(subsections[index][1])
        for entry in entries:
            _insert_entry(body, entry)
        subsections[index] = (title, body)
    out = _trim(head) + [""]
    for title, body in subsections:
        out += [f"### {title}", ""]
        trimmed = _trim(body)
        out += trimmed + [""] if trimmed else []
    return out


def assemble(changelog: str, version: str, fragments: list[Fragment]) -> str:
    """The text of ``CHANGELOG.md`` with ``fragments`` written under ``## <version>``."""
    lines = changelog.split("\n")
    heading = f"## {version}"
    start = next((i for i, line in enumerate(lines) if line.strip() == heading), None)
    if start is None:
        # A new release goes above the newest one, i.e. before the first '## ' heading.
        first = next(
            (i for i, line in enumerate(lines) if line.startswith("## ")), len(lines)
        )
        section = merge_section([heading], fragments)
        return "\n".join(lines[:first] + section + lines[first:]).rstrip("\n") + "\n"
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
        len(lines),
    )
    section = merge_section(lines[start:end], fragments)
    tail = lines[end:]
    # Keep one blank line between this section and the next release's heading.
    return "\n".join(lines[:start] + section + tail).rstrip("\n") + "\n"


def current_version(config_text: str) -> str:
    """The add-on version from ``config.yaml``'s ``version:`` line."""
    match = _CONFIG_VERSION.search(config_text)
    if match is None:
        raise SystemExit("could not find 'version:' in config.yaml; pass --version")
    return match.group(1)


def requirement_problem(
    changes: list[tuple[str, str]], base: str, labels: list[str]
) -> str | None:
    """Why a pull request is missing its fragment, or ``None`` when it needs none or has one.

    ``changes`` are ``(status, path)`` pairs from ``git diff --name-status``.
    """
    if not base.startswith(RELEASE_BRANCH_PREFIX):
        return None
    if SKIP_LABEL in labels:
        return None
    if all(path.startswith(".github/") for _, path in changes):
        return None
    fragment_dir = f"{FRAGMENT_DIR.name}/"
    in_dir = [
        (status, path) for status, path in changes if path.startswith(fragment_dir)
    ]
    if any(status.startswith("D") for status, _ in in_dir):
        return None  # the release assembly deletes the fragments it wrote into CHANGELOG.md
    for status, path in in_dir:
        if status.startswith("A") and _NAME.match(path[len(fragment_dir) :]):
            return None
    return (
        f"This pull request changes more than CI files but adds no changelog fragment. Add "
        f"{fragment_dir}<TICKET>.<{_TYPES}>.md (for example {fragment_dir}BCD-82.bug.md) "
        "holding the entry's text, and do not edit CHANGELOG.md. A pull request that needs no entry "
        f"can carry the '{SKIP_LABEL}' label."
    )


def release_problems(changelog: str, version: str, leftovers: list[str]) -> list[str]:
    """Why ``changelog`` is not ready for ``version`` to be released, one sentence each.

    Home Assistant shows ``CHANGELOG.md`` when the add-on is updated, so a release whose
    entries are still sitting in ``changelog.d/`` (``leftovers`` are their file names)
    shows users nothing. The newest section must be ``version``'s and must hold at least one
    bullet.
    """
    problems: list[str] = []
    if leftovers:
        problems.append(
            f"{len(leftovers)} changelog fragment(s) are still in {FRAGMENT_DIR.name}/ "
            f"({', '.join(leftovers)}); run `python3 scripts/ci/changelog_fragments.py build "
            f"--version {version}` on the release branch and commit the result, so they appear "
            f"in CHANGELOG.md under '## {version}'"
        )
    lines = changelog.split("\n")
    headings = [
        (i, line.strip()) for i, line in enumerate(lines) if line.startswith("## ")
    ]
    heading = f"## {version}"
    if not headings or headings[0][1] != heading:
        found = f"; the newest is {headings[0][1]!r}" if headings else ""
        problems.append(
            f"CHANGELOG.md's newest section is not '{heading}'{found}; the section for the "
            "version being released must be the first one"
        )
        return problems
    end = headings[1][0] if len(headings) > 1 else len(lines)
    if not any(line.startswith("- ") for line in lines[headings[0][0] + 1 : end]):
        problems.append(f"CHANGELOG.md's '{heading}' section has no entries")
    return problems


# Where the add-on's version is written besides config.yaml: (file under the repository root,
# pattern whose first group is the version). Regular expressions, because one of the files is
# a Vue component and the other two are read as plain text as well.
_VERSION_LINES = (
    (
        f"{ADDON_DIR}/pyproject.toml",
        re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE),
    ),
    (
        f"{ADDON_DIR}/blink_downloader/__init__.py",
        re.compile(r'^__version__\s*=\s*"([^"]+)"', re.MULTILINE),
    ),
    (
        f"{ADDON_DIR}/frontend/src/components/layout/AppSidebar.vue",
        re.compile(r'header="About Blink Clips ([^"]+)"'),
    ),
)
# npm files: the package's own version, and for a lock file the root package's as well.
_NPM_PACKAGES = (f"{ADDON_DIR}/frontend", "e2e")


def _npm_versions(root: Path) -> dict[str, str | None]:
    """The version each npm ``package.json`` and ``package-lock.json`` carries for the add-on itself."""
    found: dict[str, str | None] = {}
    for folder in _NPM_PACKAGES:
        for name in ("package.json", "package-lock.json"):
            path = root / folder / name
            label = f"{folder}/{name}"
            if not path.is_file():
                found[label] = None
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            found[label] = data.get("version")
            if name == "package-lock.json":
                found[f"{label} (root package)"] = (
                    data.get("packages", {}).get("", {}).get("version")
                )
    return found


def version_problems(root: Path) -> list[str]:
    """Every place under ``root`` whose version differs from ``config.yaml``'s, one sentence each.

    ``config.yaml`` is the version the release gate and ``build`` use, so a file that still
    says the previous release means the version was only half moved: the add-on would publish
    under one number and report another.
    """
    config = root / ADDON_DIR / "config.yaml"
    if not config.is_file():
        return [
            f"{ADDON_DIR}/config.yaml is missing, so there is no version to compare with"
        ]
    expected = current_version(config.read_text(encoding="utf-8"))
    found: dict[str, str | None] = {}
    for relative, pattern in _VERSION_LINES:
        path = root / relative
        match = (
            pattern.search(path.read_text(encoding="utf-8")) if path.is_file() else None
        )
        found[relative] = match.group(1) if match else None
    found.update(_npm_versions(root))
    return [
        f"{place} says {seen or 'no version'}, but {ADDON_DIR}/config.yaml says {expected}; "
        "move every place that holds the version together (see CLAUDE.md, Versioning)"
        for place, seen in found.items()
        if seen != expected
    ]


def add_heading(changelog: str, version: str) -> str:
    """``changelog`` with an empty ``## <version>`` section above the newest one.

    Unchanged when the section is already there, so running it twice does nothing.
    """
    if has_heading(changelog, version):
        return changelog
    return assemble(changelog, version, [])


def has_heading(changelog: str, version: str) -> bool:
    """Whether ``changelog`` has a ``## <version>`` section anywhere."""
    heading = f"## {version}"
    return any(line.strip() == heading for line in changelog.split("\n"))


def heading_problem(
    base: str, previous_config: str, config: str, changelog: str
) -> str | None:
    """Why a version bump left ``CHANGELOG.md`` without the new version's heading, or ``None``.

    Applies only to a pull request into a ``feature-version-*`` branch whose ``config.yaml``
    carries a different version than the base branch's (``previous_config``), i.e. the bump
    itself. Every later pull request is unaffected, so none is red for a bump it did not make.
    """
    if not base.startswith(RELEASE_BRANCH_PREFIX):
        return None
    version = current_version(config)
    if version == current_version(previous_config):
        return None
    if has_heading(changelog, version):
        return None
    return (
        f"This pull request moves the version to {version} but CHANGELOG.md has no '## {version}' "
        "section. Run `python3 scripts/ci/changelog_fragments.py start` from the repository root "
        "and commit the result; the release gate needs the section to be the first one."
    )


def _read_changes(path: Path) -> list[tuple[str, str]]:
    """Parse ``git diff --name-status`` output (status, tab, path) into pairs."""
    changes: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        status, _, name = line.partition("\t")
        if status and name:
            changes.append((status, name))
    return changes


def _duplicate_problems(fragments: list[Fragment], changelog: Path) -> list[str]:
    """Fragments already written into ``changelog`` (none when there is no such file)."""
    if not changelog.is_file():
        return []
    return already_written(changelog.read_text(encoding="utf-8"), fragments)


def _cmd_check(args: argparse.Namespace) -> int:
    fragments, problems = load_fragments(Path(args.directory))
    problems += _duplicate_problems(fragments, Path(args.changelog))
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"{len(fragments)} changelog fragment(s) are valid.")
    return 0


def _cmd_require(args: argparse.Namespace) -> int:
    labels = json.loads(args.labels_json)
    problem = requirement_problem(_read_changes(Path(args.changes)), args.base, labels)
    if problem is not None:
        print(f"error: {problem}", file=sys.stderr)
        return 1
    print("The changelog fragment requirement is met or does not apply.")
    return 0


def _cmd_start(args: argparse.Namespace) -> int:
    version = args.version or current_version(
        Path(args.config).read_text(encoding="utf-8")
    )
    if not _VERSION.match(version):
        print(f"error: {version!r} is not a version like 6.2.5", file=sys.stderr)
        return 1
    changelog = Path(args.changelog)
    text = changelog.read_text(encoding="utf-8")
    updated = add_heading(text, version)
    if updated == text:
        print(f"CHANGELOG.md already has '## {version}'; nothing to add.")
        return 0
    changelog.write_text(updated, encoding="utf-8")
    print(f"Added an empty '## {version}' section to CHANGELOG.md.")
    return 0


def _cmd_heading(args: argparse.Namespace) -> int:
    changelog = Path(args.changelog)
    problem = heading_problem(
        args.base,
        Path(args.previous_config).read_text(encoding="utf-8"),
        Path(args.config).read_text(encoding="utf-8"),
        changelog.read_text(encoding="utf-8") if changelog.is_file() else "",
    )
    if problem is not None:
        print(f"error: {problem}", file=sys.stderr)
        return 1
    print("The changelog heading is present or the version did not change.")
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    version = args.version or current_version(
        Path(args.config).read_text(encoding="utf-8")
    )
    if not _VERSION.match(version):
        print(f"error: {version!r} is not a version like 6.2.5", file=sys.stderr)
        return 1
    fragments, problems = load_fragments(Path(args.directory))
    problems += _duplicate_problems(fragments, Path(args.changelog))
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        return 1
    if not fragments:
        print("No fragments to assemble; CHANGELOG.md is unchanged.")
        return 0
    changelog = Path(args.changelog)
    changelog.write_text(
        assemble(changelog.read_text(encoding="utf-8"), version, fragments),
        encoding="utf-8",
    )
    for fragment in fragments:
        fragment.path.unlink()
    print(f"Wrote {len(fragments)} fragment(s) under ## {version} and removed them.")
    return 0


def _cmd_release(args: argparse.Namespace) -> int:
    version = args.version or current_version(
        Path(args.config).read_text(encoding="utf-8")
    )
    if not _VERSION.match(version):
        print(f"error: {version!r} is not a version like 6.2.5", file=sys.stderr)
        return 1
    directory = Path(args.directory)
    leftovers = (
        sorted(
            path.name
            for path in directory.iterdir()
            if path.is_file() and path.name not in _IGNORED
        )
        if directory.is_dir()
        else []
    )
    changelog = Path(args.changelog)
    text = changelog.read_text(encoding="utf-8") if changelog.is_file() else ""
    if args.advisory:
        return _release_advisory(args, version, text, leftovers)
    problems = release_problems(text, version, leftovers)
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(
        f"CHANGELOG.md is ready for {version}: it has the section and no fragment is left."
    )
    return 0


def _release_advisory(
    args: argparse.Namespace, version: str, text: str, leftovers: list[str]
) -> int:
    """The release pull request's check: try ``build`` in memory and only warn about the leftovers.

    Fragments that merged after the last ``build`` are the normal state of a release branch,
    so they are a ``::warning::`` annotation with the exact command to run, never a failure.
    What would still be wrong *after* building fails: a fragment that is malformed or
    already written, and a newest section that is not ``version``'s or has no entries.
    Nothing is written; ``build.yaml`` still refuses to publish an image while fragments
    remain.
    """
    fragments, problems = load_fragments(Path(args.directory))
    problems += already_written(text, fragments)
    if not problems:
        built = assemble(text, version, fragments) if fragments else text
        problems = release_problems(built, version, [])
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        return 1
    if leftovers:
        print(
            f"::warning title=Changelog not assembled::{len(leftovers)} fragment(s) are still in "
            f"{FRAGMENT_DIR.name}/ ({', '.join(leftovers)}). A trial build works, so this is not a "
            "failure, but run `python3 scripts/ci/changelog_fragments.py build "
            f"--version {version}` on the release branch and commit it before publishing the "
            "release: Home Assistant shows CHANGELOG.md, never changelog.d/, and the image "
            "build refuses to publish while fragments remain."
        )
        return 0
    print(
        f"CHANGELOG.md is ready for {version}: it has the section and no fragment is left."
    )
    return 0


def _cmd_versions(args: argparse.Namespace) -> int:
    problems = version_problems(Path(args.root))
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        return 1
    print("Every place that holds the add-on's version agrees with config.yaml.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """The command line."""
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0] if __doc__ else None
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="validate every fragment")
    check.add_argument("--directory", default=str(FRAGMENT_DIR))
    check.add_argument("--changelog", default=str(CHANGELOG))
    check.set_defaults(run=_cmd_check)

    require = sub.add_parser(
        "require", help="fail a pull request that needs a fragment and has none"
    )
    require.add_argument(
        "--base", required=True, help="the branch the pull request targets"
    )
    require.add_argument(
        "--changes", required=True, help="file of `git diff --name-status` lines"
    )
    require.add_argument(
        "--labels-json", default="[]", help="JSON list of the pull request's labels"
    )
    require.set_defaults(run=_cmd_require)

    start = sub.add_parser(
        "start",
        help="add an empty '## <version>' section to CHANGELOG.md (the version-bump step)",
    )
    start.add_argument("--version", help="X.Y.Z; defaults to config.yaml's version")
    start.add_argument("--changelog", default=str(CHANGELOG))
    start.add_argument("--config", default=str(CONFIG_YAML))
    start.set_defaults(run=_cmd_start)

    heading = sub.add_parser(
        "heading",
        help="fail a pull request that moves the version without adding its CHANGELOG.md section",
    )
    heading.add_argument(
        "--base", required=True, help="the branch the pull request targets"
    )
    heading.add_argument(
        "--previous-config", required=True, help="the base branch's config.yaml"
    )
    heading.add_argument("--changelog", default=str(CHANGELOG))
    heading.add_argument("--config", default=str(CONFIG_YAML))
    heading.set_defaults(run=_cmd_heading)

    build = sub.add_parser(
        "build", help="write the fragments into CHANGELOG.md and delete them"
    )
    build.add_argument("--version", help="X.Y.Z; defaults to config.yaml's version")
    build.add_argument("--directory", default=str(FRAGMENT_DIR))
    build.add_argument("--changelog", default=str(CHANGELOG))
    build.add_argument("--config", default=str(CONFIG_YAML))
    build.set_defaults(run=_cmd_build)

    release = sub.add_parser(
        "release",
        help="fail unless CHANGELOG.md is ready for the version being released",
    )
    release.add_argument("--version", help="X.Y.Z; defaults to config.yaml's version")
    release.add_argument(
        "--advisory",
        action="store_true",
        help="try `build` in memory and only warn about fragments not yet assembled "
        "(the release pull request); without it any leftover fragment fails",
    )
    release.add_argument("--directory", default=str(FRAGMENT_DIR))
    release.add_argument("--changelog", default=str(CHANGELOG))
    release.add_argument("--config", default=str(CONFIG_YAML))
    release.set_defaults(run=_cmd_release)

    versions = sub.add_parser(
        "versions",
        help="fail unless every place that holds the add-on's version agrees with config.yaml",
    )
    versions.add_argument("--root", default=str(REPO_ROOT))
    versions.set_defaults(run=_cmd_versions)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command line and return its exit code."""
    args = build_parser().parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
