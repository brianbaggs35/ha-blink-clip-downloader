"""Which file a clip is saved as, when ``filename_format`` names several alike.

``filename_format`` is free text, so two different recordings can render to one
path: ``{camera}_{date}`` does it for every clip of a day, and even the default
does in the hour the clocks repeat. A file that already exists is therefore
only taken to be a clip when something says it is that recording. Otherwise the
clip is saved beside it, with its Blink ID added to the name.
"""

from __future__ import annotations

import asyncio
import filecmp
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .database import ClipDatabase
from .storage import StorageManager, _safe_name
from .tracker import as_utc

_LOGGER = logging.getLogger(__name__)

#: Every clip the library scan creates has an id starting with this. Such a
#: record was rebuilt from a file name alone, so it does not say which
#: recording the file is.
IMPORTED_CLIP_ID_PREFIX = "import-"

#: The end of a file name :func:`with_clip_id` made (cloud and local-storage
#: ids), for reading a camera name back out of it.
CLIP_ID_SUFFIX_RE = re.compile(r"_id(?:local_)?\d+$")

# Paths handed out this run that are remembered; far more than can be in flight.
_MAX_CLAIMS = 10_000


@dataclass(frozen=True)
class Recording:
    """What tells one recording from another, whatever id Blink lists it under.

    A clip saved both in Blink's cloud and on a Sync Module's USB drive has an
    id in each, but one camera and one moment of recording.
    """

    clip_id: str
    camera: str
    timestamp: datetime
    network_id: int = 0

    def same_as(self, other: Recording) -> bool:
        """Whether *other* is this recording."""
        if self.clip_id == other.clip_id:
            return True
        # Camera names are not unique across sync modules, so two networks
        # that are both known keep two cameras apart.
        if self.network_id and other.network_id and self.network_id != other.network_id:
            return False
        return self.camera.casefold() == other.camera.casefold() and int(
            as_utc(self.timestamp).timestamp()
        ) == int(as_utc(other.timestamp).timestamp())


@dataclass(frozen=True)
class Destination:
    """Where one clip goes."""

    path: Path
    #: True when *path* already holds this recording: nothing to download.
    present: bool = False
    #: A file of the same name that nothing identifies. If the download turns
    #: out to be byte for byte that file, it is that file.
    lookalike: Path | None = None


class ClipDestinations:
    """Hands each clip a path no other recording is using."""

    def __init__(self) -> None:
        # Downloads run side by side, so choosing a path and claiming it has
        # to be one step, or two clips with one name write the same file.
        self._lock = asyncio.Lock()
        self._claims: dict[Path, Recording] = {}

    async def claim(
        self,
        storage: StorageManager,
        db: ClipDatabase | None,
        recording: Recording,
    ) -> Destination:
        """Choose the path for *recording* and keep other clips off it."""
        # Clips are filed by local day and time, like the Drive backup folders.
        local = recording.timestamp.astimezone()
        plain = storage.resolve_path(recording.camera, local, recording.clip_id)
        async with self._lock:
            destination = await self._choose(storage, db, recording, plain)
            self._claims.pop(destination.path, None)
            self._claims[destination.path] = recording
            while len(self._claims) > _MAX_CLAIMS:
                del self._claims[next(iter(self._claims))]
        return destination

    def release(self, destination: Destination) -> None:
        """Give up a claimed path nothing was saved to."""
        self._claims.pop(destination.path, None)

    async def drop_if_copy(self, destination: Destination) -> Path:
        """Return the path the downloaded clip ended up at.

        That is its lookalike, and the download is removed, when the two are
        byte for byte the same: the clip was on disk already, with no record
        saying so (after a reinstall, say).
        """
        lookalike = destination.lookalike
        if lookalike is None or not await asyncio.to_thread(
            _same_content, lookalike, destination.path
        ):
            return destination.path
        destination.path.unlink()
        self.release(destination)
        return lookalike

    async def _choose(
        self,
        storage: StorageManager,
        db: ClipDatabase | None,
        recording: Recording,
        plain: Path,
    ) -> Destination:
        mine = with_clip_id(plain, recording.clip_id)
        rows = await db.get_clips_sharing_name(str(plain)) if db else []
        records = [
            (Path(str(row["file_path"])), owner)
            for row in rows
            if (owner := _recorded(row)) is not None
        ]
        # What this run has handed the name to counts too: it may not have a
        # library row yet, or there may be no library.
        claimant = self._claims.get(plain)
        if claimant is not None:
            records.append((plain, claimant))
        # This recording may be on disk already, under either name.
        for path, owner in records:
            if recording.same_as(owner) and path.exists():
                return Destination(path, present=True)
        if mine.exists():
            return Destination(mine, present=True)

        in_flight = (
            claimant is not None
            and claimant.clip_id != recording.clip_id
            and not plain.exists()
        )
        if in_flight or any(
            path == plain and not recording.same_as(owner) for path, owner in records
        ):
            # Another clip's, even if its file has since gone to an archive.
            _LOGGER.info(
                "%s is another clip's file name; saving clip %s as %s",
                plain.name,
                recording.clip_id,
                mine.name,
            )
            return Destination(mine)

        if not plain.exists():
            return Destination(plain)
        if _names_one_recording(storage, recording, plain):
            return Destination(plain, present=True)
        return Destination(mine, lookalike=plain)


def with_clip_id(path: Path, clip_id: str) -> Path:
    """*path* with the clip's Blink ID added to the file name."""
    return path.with_name(f"{path.stem}_id{_safe_name(clip_id)}{path.suffix}")


def _names_one_recording(
    storage: StorageManager, recording: Recording, path: Path
) -> bool:
    """Whether no other recording could have been saved as *path*.

    True when the name carries the clip ID, or the camera, day and second.
    """
    local = recording.timestamp.astimezone()

    def moves(
        camera: str = recording.camera,
        when: datetime = local,
        clip_id: str = recording.clip_id,
    ) -> bool:
        return storage.resolve_path(camera, when, clip_id) != path

    return moves(clip_id=f"{recording.clip_id}0") or (
        moves(camera=f"{recording.camera}0")
        and moves(when=local + timedelta(seconds=1))
        and moves(when=local + timedelta(days=1))
    )


def _recorded(row: Mapping[str, Any]) -> Recording | None:
    """The recording a library row describes, if the row can say."""
    clip_id = str(row["id"])
    if clip_id.startswith(IMPORTED_CLIP_ID_PREFIX):
        return None
    try:
        timestamp = datetime.fromisoformat(str(row["timestamp"]))
    except ValueError:
        # Unreadable: still that clip's file, but matched by id alone.
        return Recording(clip_id, "", datetime.min)
    return Recording(
        clip_id, str(row["camera"]), timestamp, int(row["network_id"] or 0)
    )


def _same_content(first: Path, second: Path) -> bool:
    try:
        return filecmp.cmp(first, second, shallow=False)
    except OSError:
        return False
