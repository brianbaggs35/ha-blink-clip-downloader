"""Guard for the ``-no-ci`` branch rule: what such a pull request may be.

A branch whose name ends in ``-no-ci`` makes every CI check pass without doing
any work (see ``CLAUDE.md``). That is meant for a pull request that changes only
documentation or agent files, and nothing else stops a pull request that changes
code from using it, or a pull request from a fork, whose branch name is chosen
by its author. This check fails, for a ``-no-ci`` pull request only, when

* the head repository is not this repository, or
* a changed file is outside what the rule is for: any Markdown file, anything
  under ``.claude/`` and anything under ``docs/``.

Usage (standard library only, so CI needs no install)::

    no_ci_guard.py --head-ref BRANCH --head-repo OWNER/NAME --repo OWNER/NAME \\
        --changes FILE

``--changes`` is a file of changed paths, one per line (``git diff --name-only
--no-renames``). A pull request whose branch does not end in ``-no-ci`` passes
without looking at anything else.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path, PurePosixPath

NO_CI_SUFFIX = "-no-ci"
#: Directories whose every file a ``-no-ci`` pull request may change.
ALLOWED_DIRECTORIES = (".claude", "docs")
#: File suffix a ``-no-ci`` pull request may change anywhere.
ALLOWED_SUFFIX = ".md"


def is_no_ci(head_ref: str) -> bool:
    """Whether the branch name asks for CI to be skipped."""
    return head_ref.endswith(NO_CI_SUFFIX)


def is_allowed(path: str) -> bool:
    """Whether a ``-no-ci`` pull request may change *path*."""
    posix = PurePosixPath(path)
    if ".." in posix.parts:
        return False
    if posix.suffix == ALLOWED_SUFFIX:
        return True
    return bool(posix.parts) and posix.parts[0] in ALLOWED_DIRECTORIES


def problems(head_ref: str, head_repo: str, repo: str, changed: list[str]) -> list[str]:
    """What is wrong with this pull request, empty when it may skip CI."""
    if not is_no_ci(head_ref):
        return []
    found = []
    if head_repo != repo:
        found.append(
            f"The pull request comes from {head_repo or 'an unknown repository'}, "
            f"not {repo}. Only a branch in this repository may skip CI."
        )
    outside = sorted(path for path in changed if not is_allowed(path))
    if outside:
        listed = "\n".join(f"  - {path}" for path in outside)
        found.append(
            "A branch ending in -no-ci may change only Markdown files, .claude/ and "
            f"docs/, and this one also changes:\n{listed}\n"
            "Rename the branch so CI runs."
        )
    return found


def read_changes(path: Path) -> list[str]:
    """The non-empty lines of the changed-files list."""
    return [line.strip() for line in path.read_text().splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    """Run the command line and return its exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--head-ref", required=True)
    parser.add_argument("--head-repo", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--changes", type=Path, required=True)
    args = parser.parse_args(argv)

    found = problems(
        args.head_ref, args.head_repo, args.repo, read_changes(args.changes)
    )
    if not found:
        if is_no_ci(args.head_ref):
            print(
                "This -no-ci pull request changes only documentation and agent files."
            )
        else:
            print("The branch does not end in -no-ci; nothing to check.")
        return 0
    for message in found:
        print(f"::error::{message.splitlines()[0]}")
        print(message)
    return 1


if __name__ == "__main__":
    sys.exit(main())
