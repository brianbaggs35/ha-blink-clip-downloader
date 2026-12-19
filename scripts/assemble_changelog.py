#!/usr/bin/env python3
"""Assemble the changelog fragments into CHANGELOG.md (BCD-144).

Two ways to run it, one code path:

* **By hand, as the fallback** (the release checklist in ``CLAUDE.md``)::

      python3 scripts/assemble_changelog.py --dry-run       # just list the fragments
      python3 scripts/assemble_changelog.py                 # list them, ask, build, check
      python3 scripts/assemble_changelog.py --commit        # ... and commit it as one line
      python3 scripts/assemble_changelog.py --commit --yes  # the same without the question (CI)

  Run it from any checkout of the release branch, or of a branch cut from it, then push that
  branch and merge it into the ``feature-version-*`` branch. Standard library only. It reads the
  version from ``blink_clip_downloader/config.yaml`` (``--version`` overrides), finds every
  fragment under ``changelog.d/`` and prints a summary (the count, and per CHANGELOG subsection
  each ticket with the start of its entry) so you can check they are all there. It then asks
  before building; with no terminal it refuses unless ``--yes`` is given. After the build it runs
  the checks CI runs on the release pull request (``release`` and ``versions`` of
  ``scripts/ci/changelog_fragments.py``) so a problem shows up here and not there.

  Nothing is changed if anything is wrong: a missing or unreadable ``config.yaml`` or
  ``CHANGELOG.md``, a version that is not ``X.Y.Z``, a fragment that is misnamed, empty or
  already written into the changelog (each is named), or an answer other than yes. ``--commit``
  commits just the changelog paths with one line, ``<TICKET> Build changelog fragments into
  <version>`` (ticket from ``--ticket`` or the branch name), and refuses on ``main``, on a branch
  with no ticket key, or when those paths already have uncommitted changes. Exit status: 0
  built (or nothing to build), 1 anything else.

* **From a pull-request comment** (``.github/workflows/assemble-changelog.yaml``): a comment
  of exactly ``@claude assemble the changelog`` on the release pull request runs the
  ``gate`` subcommand below, which decides whether the comment may act. Nothing in the
  comment is ever run or interpolated; it is compared as a whole against ``TRIGGER``.

``gate`` prints ``key=value`` lines for the workflow to append to ``$GITHUB_OUTPUT``:
``status`` is ``ignore`` (not our comment, say nothing), ``refuse`` (ours, but not allowed;
``reason`` is a fixed sentence) or ``ok`` (then ``branch`` and ``sha`` name the head to
build). The comment body arrives in the ``COMMENT_BODY`` environment variable, never in
an argument, and a ``reason`` never repeats anything the commenter or the branch wrote.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess  # nosec B404 - runs git with fixed argument lists
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))

import changelog_fragments as cf

# The whole comment, after trimming, must say this (any case, optional closing punctuation).
TRIGGER = "@claude assemble the changelog"
# Who may use it: the comment author's association with the repository and, checked
# separately through the API, their permission on it.
ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
PERMISSIONS = frozenset({"admin", "maintain", "write"})
# The release pull request: a release branch into main, from this repository.
RELEASE_BASE = "main"
RELEASE_HEAD = re.compile(r"^feature-version-\d+-\d+-\d+$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_TICKET = re.compile(r"^([A-Z][A-Z0-9]*-\d+)(?:-|$)")
_TICKET_KEY = re.compile(r"^[A-Z][A-Z0-9]*-\d+$")
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_PATHS = ("changelog.d", "blink_clip_downloader/CHANGELOG.md")


def is_trigger(body: str) -> bool:
    """Whether ``body`` is the trigger phrase and nothing else (case, spaces and a final stop aside)."""
    return body.strip().rstrip(".!").strip().lower() == TRIGGER


def gate(
    body: str,
    association: str,
    permission: str,
    pull_request: dict,
    repository: str,
) -> tuple[str, str]:
    """``(status, reason)`` for a comment: ``ignore``, ``refuse`` (with a fixed sentence) or ``ok``."""
    if not is_trigger(body):
        return "ignore", ""
    if association not in ASSOCIATIONS or permission not in PERMISSIONS:
        return (
            "refuse",
            "Only the repository owner or a collaborator with write access can do this.",
        )
    head = pull_request.get("head") or {}
    base = pull_request.get("base") or {}
    if pull_request.get("state") != "open" or pull_request.get("merged"):
        return "refuse", "This pull request is not open."
    if base.get("ref") != RELEASE_BASE:
        return (
            "refuse",
            f"This only works on the release pull request, which targets {RELEASE_BASE}.",
        )
    if (head.get("repo") or {}).get("full_name") != repository:
        return "refuse", "This only works on a branch of this repository, not a fork."
    if not RELEASE_HEAD.match(str(head.get("ref", ""))):
        return "refuse", "This only works on a feature-version-X-Y-Z branch."
    if not _SHA.match(str(head.get("sha", ""))):
        return "refuse", "The pull request has no readable head commit."
    return "ok", ""


class _Abort(Exception):
    """Something the person running the script can fix; its text is the whole message."""


def _run(args: list[str], root: Path) -> subprocess.CompletedProcess[str]:
    """Run git in ``root``; a failure becomes a message, never a traceback."""
    try:
        return subprocess.run(  # nosec B603 B607 - fixed argument list, no shell
            args, cwd=root, text=True, capture_output=True, check=True
        )
    except FileNotFoundError:
        raise _Abort(f"{args[0]} is not installed or not on PATH") from None
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or "").strip().splitlines()
        raise _Abort(
            f"`{' '.join(args)}` failed: {detail[-1] if detail else 'no output'}"
        ) from error


def _fragment_args(root: Path) -> list[str]:
    return [
        "--directory",
        str(root / "changelog.d"),
        "--changelog",
        str(root / "blink_clip_downloader" / "CHANGELOG.md"),
        "--config",
        str(root / "blink_clip_downloader" / "config.yaml"),
    ]


def _version_of(root: Path, version: str | None) -> str:
    """The version to build under: ``version`` if given, else ``config.yaml``'s; checked for shape."""
    if version is None:
        config = root / "blink_clip_downloader" / "config.yaml"
        if not config.is_file():
            raise _Abort(
                f"{config} does not exist; run this from a checkout of the repository "
                "(or pass --root), or give --version"
            )
        try:
            version = cf.current_version(config.read_text(encoding="utf-8"))
        except SystemExit:
            raise _Abort(
                f"there is no 'version:' line in {config}; pass --version X.Y.Z"
            ) from None
    if not _VERSION.match(version):
        raise _Abort(f"'{version}' is not a version like 6.2.5")
    return version


def _inputs(root: Path) -> list[cf.Fragment]:
    """Every fragment under ``root``, or an ``_Abort`` naming each file that cannot be used."""
    changelog = root / "blink_clip_downloader" / "CHANGELOG.md"
    if not changelog.is_file():
        raise _Abort(f"{changelog} does not exist, so there is nothing to build into")
    fragments, problems = cf.load_fragments(root / "changelog.d")
    problems += cf.already_written(changelog.read_text(encoding="utf-8"), fragments)
    if problems:
        raise _Abort(
            "these fragments cannot be built, and nothing was changed:\n  - "
            + "\n  - ".join(problems)
        )
    return fragments


def summary(fragments: list[cf.Fragment], version: str) -> str:
    """The count and, per CHANGELOG subsection, each fragment's ticket and the start of its text."""
    lines = [
        f"Found {len(fragments)} changelog fragment(s) to build into '## {version}':",
        "",
    ]
    for kind, title in cf.SECTIONS.items():
        chosen = [fragment for fragment in fragments if fragment.kind == kind]
        if not chosen:
            continue
        lines.append(f"  {title} ({len(chosen)})")
        for fragment in chosen:
            first = fragment.text.split("\n", 1)[0]
            preview = first if len(first) <= 70 else first[:67].rstrip() + "..."
            lines.append(f"    {fragment.key:<9} {preview}")
    return "\n".join(lines)


def _confirm(question: str, assume_yes: bool) -> bool:
    """Ask ``question`` on the terminal; ``assume_yes`` skips it. No terminal and no flag is an error."""
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        raise _Abort(
            "there is no terminal to ask on; check the summary above and run again with --yes"
        )
    try:
        return input(question).strip().lower() in {"y", "yes"}
    except EOFError:
        return False


def _check_git(root: Path, ticket: str | None) -> str:
    """Before building with ``--commit``: a clean place to commit, and the ticket key to commit under."""
    if ticket is not None and not _TICKET_KEY.match(ticket):
        raise _Abort(f"'{ticket}' is not a ticket key like BCD-144")
    inside = _run(["git", "rev-parse", "--is-inside-work-tree"], root).stdout.strip()
    if (
        inside != "true"
    ):  # pragma: no cover - git itself fails first outside a work tree
        raise _Abort(f"{root} is not inside a git work tree")
    branch = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], root).stdout.strip()
    if branch in {"main", "master"}:
        raise _Abort(
            f"refusing to commit on '{branch}'; cut a branch from the release branch "
            "(feature-version-X-Y-Z), run this there, and open a pull request into it"
        )
    if ticket is None:
        match = _TICKET.match(branch)
        if match is None:
            raise _Abort(
                f"the branch '{branch}' does not start with a ticket key, so there is no ticket "
                "for the commit message; pass --ticket BCD-NNN"
            )
        ticket = match.group(1)
    dirty = _run(["git", "status", "--porcelain", "--", *_PATHS], root).stdout.strip()
    if dirty:
        raise _Abort(
            "the changelog files have uncommitted changes (commit or stash them first, so this "
            f"commit holds only the assembly):\n{dirty}"
        )
    return ticket


def assemble(
    root: Path,
    version: str | None,
    commit: bool,
    ticket: str | None,
    assume_yes: bool = False,
    dry_run: bool = False,
) -> int:
    """Show the fragments under ``root``, ask, build them into its CHANGELOG.md, check, and maybe commit."""
    if not root.is_dir():
        raise _Abort(f"{root} is not a directory")
    version = _version_of(root, version)
    fragments = _inputs(root)
    if not fragments:
        print(
            f"No fragments in changelog.d/: CHANGELOG.md already has everything for {version}."
        )
        return 0
    print(summary(fragments, version))
    if dry_run:
        print("\nDry run: nothing was changed.")
        return 0
    ticket = _check_git(root, ticket) if commit else ticket
    print()
    if not _confirm(
        f"Build these {len(fragments)} fragment(s) into '## {version}'? [y/N] ",
        assume_yes,
    ):
        print("Cancelled. Nothing was changed.")
        return 1
    if cf.main(["build", "--version", version, *_fragment_args(root)]) != 0:
        return 1  # pragma: no cover - _inputs already refused everything build refuses
    print(f"\nBuilt into '## {version}' in blink_clip_downloader/CHANGELOG.md.")
    # The checks CI runs on the release pull request, so a problem shows here first.
    gates = (
        ("release", ["release", "--version", version, *_fragment_args(root)]),
        ("versions", ["versions", "--root", str(root)]),
    )
    failed = [name for name, arguments in gates if cf.main(arguments) != 0]
    if failed:
        print(
            f"\nThe {' and '.join(failed)} check failed (above); nothing was committed. The build is "
            "written: fix the cause and run again, or undo it with\n"
            f"  git checkout -- {' '.join(_PATHS)}",
            file=sys.stderr,
        )
        return 1
    if commit:
        message = f"{ticket} Build changelog fragments into {version}"
        _run(["git", "add", "-A", "--", *_PATHS], root)
        _run(["git", "commit", "-m", message, "--", *_PATHS], root)
        print(f"\nCommitted: {message}")
    else:
        print("\nNothing is committed. Review it, or run again with --commit.")
    return 0


def _cmd_gate(args: argparse.Namespace) -> int:
    pull_request = json.loads(Path(args.pr_file).read_text(encoding="utf-8"))
    status, reason = gate(
        os.environ.get("COMMENT_BODY", ""),
        args.association,
        args.permission,
        pull_request,
        args.repository,
    )
    print(f"status={status}")
    if status == "refuse":
        print(f"reason={reason}")
    if status == "ok":
        print(f"branch={pull_request['head']['ref']}")
        print(f"sha={pull_request['head']['sha']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--root", default=str(REPO_ROOT), help="the repository checkout to work in"
    )
    parser.add_argument("--version", help="X.Y.Z; defaults to config.yaml's version")
    parser.add_argument(
        "--commit", action="store_true", help="commit the result as one line"
    )
    parser.add_argument("--yes", action="store_true", help="do not ask first (for CI)")
    parser.add_argument(
        "--dry-run", action="store_true", help="show the summary and stop"
    )
    parser.add_argument(
        "--ticket", help="ticket key for the commit message; defaults to the branch's"
    )
    sub = parser.add_subparsers(dest="command")
    check = sub.add_parser(
        "gate", help="decide whether a pull-request comment may assemble the changelog"
    )
    check.add_argument(
        "--pr-file", required=True, help="the pull request as the API returns it"
    )
    check.add_argument("--association", required=True)
    check.add_argument("--permission", required=True)
    check.add_argument("--repository", required=True, help="owner/name")
    check.set_defaults(run=_cmd_gate)
    args = parser.parse_args(argv)
    if getattr(args, "run", None):
        return args.run(args)
    try:
        return assemble(
            Path(args.root),
            args.version,
            args.commit,
            args.ticket,
            args.yes,
            args.dry_run,
        )
    except _Abort as stop:
        print(f"error: {stop}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
