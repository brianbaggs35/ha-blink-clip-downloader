"""JSON clip manifest — keeps a record of every downloaded clip with metadata."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .atomic_write import write_atomic

_LOGGER = logging.getLogger(__name__)

DEFAULT_MANIFEST_FILE = Path("/data/clip_manifest.json")


def _entry(line: bytes) -> dict[str, Any]:
    """The record on *line*; empty for a damaged one."""
    try:
        record = json.loads(line)
    except ValueError:
        return {}
    return record if isinstance(record, dict) else {}


class ClipManifest:
    """Appends clip metadata to a line-delimited JSON file (one object per line).

    Using newline-delimited JSON means we can append without re-writing the
    entire file, which keeps the operation O(1) regardless of file size.
    """

    def __init__(self, manifest_file: Path | None = None) -> None:
        # None looks the module default up at call time, so tests can redirect it.
        self._file = manifest_file or DEFAULT_MANIFEST_FILE

    def append(self, clip_result: dict[str, Any]) -> None:
        """Append one clip record to the manifest file."""
        record = {
            **clip_result,
            "recorded_at": datetime.now(UTC).isoformat(),
        }
        try:
            with self._file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record) + "\n")
        except OSError as exc:
            _LOGGER.warning("Could not write to manifest %s: %s", self._file, exc)

    def _lines(self) -> list[bytes]:
        try:
            return self._file.read_bytes().splitlines()
        except FileNotFoundError:
            return []

    def find_gone(
        self, known_ids: set[str] | None, known_paths: set[str]
    ) -> set[bytes]:
        """The entries of clips that are gone: no library record and no video.

        *known_ids* and *known_paths* are what the library holds, ``None`` and
        empty without one. Without a library, or with one that holds no clips,
        the videos are all there is to go by, so when not one listed video is
        there, nothing is called gone: that is also what storage that is not
        mounted looks like. Only reads, so it is safe to run in a thread.
        """
        gone: set[bytes] = set()
        any_video = False
        for line in self._lines():
            record = _entry(line)
            clip_id, path = record.get("id"), record.get("path")
            if not isinstance(clip_id, str) or not isinstance(path, str):
                continue
            if known_ids is not None and (clip_id in known_ids or path in known_paths):
                continue
            if Path(path).exists():
                any_video = True
            else:
                gone.add(line)
        if not known_ids and not any_video:
            return set()
        return gone

    def remove(self, gone: set[bytes]) -> int:
        """Drop the *gone* entries; returns how many lines went.

        The file is read again here, so an entry added since :meth:`find_gone`
        looked is kept.
        """
        if not gone:
            return 0
        lines = self._lines()
        kept = [line for line in lines if line not in gone]
        if len(kept) < len(lines):
            write_atomic(self._file, b"".join(line + b"\n" for line in kept))
        return len(lines) - len(kept)

    def read_all(self) -> list[dict[str, Any]]:
        """Return all manifest records as a list (for inspection / testing)."""
        if not self._file.exists():
            return []
        records = []
        for line in self._file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    # Skip a damaged line rather than lose the rest of the manifest.
                    pass
        return records

    def count(self) -> int:
        """Return the number of records in the manifest."""
        return len(self.read_all())
