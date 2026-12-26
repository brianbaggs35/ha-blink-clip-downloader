"""The size of every file below a folder, without walking it each time.

A poll used to walk the whole download folder several times over, and once more
for every clip it downloaded. On an SD card or a network share holding a large
library that was most of what a poll cost. The folder is now walked once and
then only now and again, and whoever writes or deletes a file in it says so
with :meth:`FolderIndex.note`.

``note`` looks at the file and records what it finds, so it is safe to call
twice, for a file that never appeared, or while a walk is running. A change
nobody reports (a file deleted or copied in by hand) is seen at the next walk.
"""

from __future__ import annotations

import os
import stat
import threading
import time
from pathlib import Path

#: How old the last walk may be before the folder is walked again.
RECOUNT_SECONDS = 3600.0


class FolderIndex:
    """The regular files below one folder and their sizes. Thread-safe."""

    def __init__(self, base: Path) -> None:
        self._base = base
        self._sizes: dict[str, int] = {}
        self._total = 0
        self._linked: tuple[str, ...] = ()
        #: When the last complete walk began, ``None`` if it cannot be trusted.
        self._walked_at: float | None = None
        #: Bumped by forget(), so a walk already running does not overrule it.
        self._generation = 0
        #: The paths noted while a walk is running, to be looked at again.
        self._noted: set[str] | None = None
        # One walk at a time. _lock guards everything above and is never held
        # for a walk, so note() does not wait for one.
        self._walk_lock = threading.Lock()
        self._lock = threading.Lock()

    def total(self, max_age: float = RECOUNT_SECONDS) -> int:
        """The bytes used, walking first if the last walk is over *max_age* old."""
        self._refresh(max_age)
        with self._lock:
            return self._total

    def bytes_in(self, folder: Path) -> int:
        """The bytes used below *folder*, itself inside the indexed one."""
        self._refresh(RECOUNT_SECONDS)
        prefix = os.path.join(str(folder), "")
        with self._lock:
            return sum(s for path, s in self._sizes.items() if path.startswith(prefix))

    def sizes(self, max_age: float = RECOUNT_SECONDS) -> dict[str, int]:
        """A copy of every file's size by path."""
        self._refresh(max_age)
        with self._lock:
            return dict(self._sizes)

    def linked_folders(self) -> tuple[str, ...]:
        """The linked folders below, which are not indexed, each ending in "/"."""
        self._refresh(RECOUNT_SECONDS)
        with self._lock:
            return self._linked

    def note(self, *paths: Path) -> None:
        """Look again at files that were just written or deleted."""
        for path in paths:
            if not path.is_relative_to(self._base):
                continue
            with self._lock:
                if self._noted is not None:
                    self._noted.add(str(path))
                self._look_at(str(path))

    def forget(self) -> None:
        """Walk again at the next read."""
        with self._lock:
            self._generation += 1
            self._walked_at = None

    def _look_at(self, path: str) -> None:
        """Record *path* as it is now. Called with _lock held."""
        self._total -= self._sizes.pop(path, 0)
        size = _file_size(path)
        if size is not None:
            self._sizes[path] = size
            self._total += size

    def _refresh(self, max_age: float) -> None:
        with self._walk_lock:
            started = time.monotonic()
            with self._lock:
                if self._walked_at is not None and started - self._walked_at < max_age:
                    return
                generation = self._generation
                self._noted = set()
            found, linked, complete = _walk(self._base)
            with self._lock:
                noted, self._noted = self._noted or set(), None
                self._sizes = found
                self._linked = linked
                self._total = sum(found.values())
                for path in noted:
                    self._look_at(path)
                # A folder that could not be listed (a share that is not
                # mounted yet) is tried again at the next read.
                if complete and generation == self._generation:
                    self._walked_at = started
                else:
                    self._walked_at = None


def _walk(base: Path) -> tuple[dict[str, int], tuple[str, ...], bool]:
    """What is below *base*: every file with its size, and every linked folder.

    A linked file counts, a linked folder is not entered. The last value is
    whether *base* itself could be listed.
    """
    top = str(base)
    complete = True

    def failed(error: OSError) -> None:
        nonlocal complete
        if error.filename == top:
            complete = False

    found: dict[str, int] = {}
    linked: list[str] = []
    for folder, folders, names in os.walk(top, onerror=failed):
        for name in folders:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                linked.append(os.path.join(path, ""))
        for name in names:
            path = os.path.join(folder, name)
            size = _file_size(path)
            if size is not None:
                found[path] = size
    return found, tuple(linked), complete


def _file_size(path: str) -> int | None:
    """The size of the file at *path*, ``None`` if there is no file there."""
    try:
        info = os.stat(path)
    except OSError:
        # Gone or unreadable: it takes no part in the total.
        return None
    return info.st_size if stat.S_ISREG(info.st_mode) else None
