"""The Library's ZIP export: what goes in, under which name, and what was left out.

A clip is taken from its own file, or out of its monthly ZIP if it has been
archived. Nothing is dropped quietly: whatever cannot be included is counted
for the caller and listed in the export itself.
"""

from __future__ import annotations

import hashlib
import logging
import tempfile
import zipfile
import zlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .archiver import extract_archive_member, find_archive_member
from .log_text import loggable
from .storage import _safe_name

_LOGGER = logging.getLogger(__name__)

#: Most clips one export may hold. A larger request is refused, never cut short.
MAX_CLIPS = 100

#: The member that lists what an export could not include.
NOT_INCLUDED_NAME = "not-included.txt"

# Why a clip was left out. The web UI words each of these, so keep it in step.
NOT_FOUND = "not_found"
NO_FILE = "no_file"
UNREADABLE = "unreadable"

REASON_TEXT = {
    NOT_FOUND: "no longer in the library",
    NO_FILE: "its video file is missing",
    UNREADABLE: "its video file could not be read",
}


_COPY_CHUNK = 1 << 20


class SourceUnreadable(Exception):
    """A clip's video could not be read all the way through."""


@dataclass
class ExportResult:
    """How many clips an export holds, and how many it left out for each reason."""

    included: int = 0
    left_out: dict[str, int] = field(default_factory=dict)


def _archive_member(clip: dict[str, Any]) -> str | None:
    if not clip.get("archived") or not clip.get("archive_path"):
        return None
    return find_archive_member(
        clip["archive_path"], str(clip.get("camera") or ""), clip["file_path"]
    )


def _unique_name(clip: dict[str, Any], shared: bool, used: set[str]) -> str:
    """A member name no other clip in the export has, whatever the capitals.

    A file name only one of the selected clips has is kept as it is. A shared
    one gets the camera and the clip's time in front, and a number if that
    still is not enough.
    """
    name = Path(clip["file_path"]).name
    if shared:
        camera = _safe_name(str(clip.get("camera") or ""))
        when = str(clip.get("timestamp") or "")[:19].replace(":", "")
        name = f"{camera}_{_safe_name(when)}_{name}"
    stem, suffix = Path(name).stem, Path(name).suffix
    number = 2
    while name.lower() in used:
        name = f"{stem}_{number}{suffix}"
        number += 1
    used.add(name.lower())
    return name


def open_source(clip: dict[str, Any], scratch: Path) -> tuple[Path | None, str | None]:
    """The clip's video file, or why there is none.

    A clip that has been archived is taken out of its monthly ZIP into
    *scratch*; the caller deletes it from there.
    """
    source = Path(clip["file_path"])
    try:
        if source.is_file():
            # Opened first so an unreadable clip is left out, not a failed export.
            source.open("rb").close()
            return source, None
        member = _archive_member(clip)
        if member is None:
            return None, NO_FILE
        extracted = scratch / "archived-clip"
        extract_archive_member(clip["archive_path"], member, extracted)
        return extracted, None
    except (
        zipfile.BadZipFile,
        zlib.error,
        KeyError,
        OSError,
        RuntimeError,  # including NotImplementedError, for an unknown compression
    ) as exc:
        _LOGGER.warning(
            "Could not read clip %s for a ZIP export: %s",
            loggable(str(clip.get("id"))),
            loggable(str(exc)),
        )
        return None, UNREADABLE


def copy_and_hash(source: Path, dest: Path) -> str:
    """Copy *source* to *dest* and return the SHA-256 of what was copied.

    A failure to read the source is one clip's problem; a failure to write
    the copy (a full disk) is raised as it is, for the whole export.
    """
    digest = hashlib.sha256()
    try:
        reader = source.open("rb")
    except OSError as exc:
        raise SourceUnreadable(str(exc)) from exc
    with reader, dest.open("wb") as writer:
        while True:
            try:
                chunk = reader.read(_COPY_CHUNK)
            except OSError as exc:
                raise SourceUnreadable(str(exc)) from exc
            if not chunk:
                return digest.hexdigest()
            digest.update(chunk)
            writer.write(chunk)


def _add_clip(
    zf: zipfile.ZipFile, clip: dict[str, Any], name: str, scratch: Path
) -> str | None:
    """Add one clip as *name*; return why not, if it could not be added.

    A failure to write the export itself (a full disk) is raised, since no
    later clip would fare better.
    """
    source, reason = open_source(clip, scratch)
    if source is None:
        return reason
    copy = scratch / "video"
    try:
        # Read to the end before the ZIP is touched: a clip that fails half-way
        # through a member could not be taken out again.
        copy_and_hash(source, copy)
        zf.write(copy, name)
    except SourceUnreadable as exc:
        _LOGGER.warning(
            "Could not read clip %s for a ZIP export: %s",
            loggable(str(clip.get("id"))),
            loggable(str(exc)),
        )
        return UNREADABLE
    finally:
        copy.unlink(missing_ok=True)
        if source.parent == scratch:
            source.unlink(missing_ok=True)
    return None


def write_export_zip(
    zip_path: Path, clips: Sequence[tuple[str, dict[str, Any] | None]]
) -> ExportResult:
    """Write *clips* into *zip_path*. Runs in a worker thread.

    *clips* pairs each requested id with its record, or ``None`` when the
    library has none.
    """
    result = ExportResult()
    left_out: Counter[str] = Counter()
    notes: list[str] = []
    names = Counter(
        Path(clip["file_path"]).name.lower() for _, clip in clips if clip is not None
    )
    used = {NOT_INCLUDED_NAME}
    with (
        tempfile.TemporaryDirectory(prefix="blink-export-") as scratch,
        # Stored, not deflated: video is already compressed, so deflating a
        # hundred clips would cost a small box minutes and save almost nothing.
        zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf,
    ):
        for clip_id, clip in clips:
            if clip is None:
                reason, label = NOT_FOUND, clip_id
            else:
                shared = names[Path(clip["file_path"]).name.lower()] > 1
                name = _unique_name(clip, shared, used)
                reason = _add_clip(zf, clip, name, Path(scratch))
                label = f"{clip.get('camera')}, {clip.get('timestamp')}, {clip_id}"
            if reason is None:
                result.included += 1
                continue
            left_out[reason] += 1
            notes.append(f"{label}: {REASON_TEXT[reason]}")
        if notes:
            zf.writestr(
                NOT_INCLUDED_NAME,
                "These selected clips are not in this ZIP:\n\n"
                + "\n".join(notes)
                + "\n",
            )
    result.left_out = dict(left_out)
    return result
