"""Add a file to a ZIP so that a power cut or a forced stop never damages it.

Files are stored as they are: video is already compressed, so deflating it
would cost CPU and save next to nothing. A ZIP from an earlier release holds
deflated members, and one ZIP may hold both.

Appending to a ZIP writes over its index (the central directory, at the end of
the file) and writes a new one after the added file. A process that dies in
between leaves a ZIP that will not open, taking every earlier member with it.
The index is all of the old file an append touches, so it is first saved in a
small journal beside the ZIP and put back if the append never finished. Copying
the whole ZIP instead would rewrite gigabytes every time one clip is added.

A ZIP that does not exist yet is written under a ``.part`` name and renamed.
"""

from __future__ import annotations

import hashlib
import logging
import os
import struct
import zipfile
from contextlib import suppress
from pathlib import Path

_LOGGER = logging.getLogger(__name__)

JOURNAL_SUFFIX = ".journal"
PART_SUFFIX = ".part"

_MAGIC = b"BLNKZIP1"
# Magic, where the index starts, how long it is, and a digest of what is just
# before it -- which an append never changes, so it tells whether a journal
# still belongs to the file beside it.
_HEADER = struct.Struct("<8sQQ32s")
_DIGEST_SIZE = hashlib.sha256().digest_size
_ANCHOR_BYTES = 64 * 1024


def journal_path(zip_path: Path) -> Path:
    """Where the journal of an unfinished append to *zip_path* is kept."""
    return zip_path.with_name(zip_path.name + JOURNAL_SUFFIX)


def is_readable(zip_path: Path) -> bool:
    """Whether *zip_path* opens as a ZIP, index and all.

    ``zipfile.is_zipfile`` is not enough: a file cut short mid-append can still
    end in the previous index's closing record.
    """
    try:
        with zipfile.ZipFile(zip_path):
            return True
    except Exception:  # noqa: BLE001 -- a damaged file fails in many ways
        return False


def append_member(zip_path: Path, src: Path, arcname: str) -> None:
    """Add *src* to *zip_path* as *arcname*, leaving the ZIP whole whatever
    happens. Returns once the data is on disk.

    Raises ``zipfile.BadZipFile`` rather than write into an existing file that
    does not open as a ZIP: ``ZipFile(path, "a")`` would silently start a new
    index after it, dropping every member.
    """
    roll_back_unfinished(zip_path)
    if not zip_path.exists():
        _write_new(zip_path, src, arcname)
        return

    _save_index(zip_path)
    try:
        with zipfile.ZipFile(zip_path, "a", zipfile.ZIP_STORED) as zf:
            zf.write(src, arcname)
        _sync(zip_path)
    except BaseException:
        roll_back_unfinished(zip_path)
        raise
    _discard(journal_path(zip_path))


def roll_back_unfinished(zip_path: Path) -> None:
    """Return *zip_path* to how it was before an append that never finished.

    Does nothing without a journal. Safe to interrupt and run again. Must not
    be called while an append to the same ZIP is running.
    """
    journal = journal_path(zip_path)
    if not journal.exists():
        return
    saved = _read_journal(journal)
    # An incomplete journal means the ZIP was not touched: the append starts
    # only once the whole journal is on disk.
    if saved is not None and zip_path.exists():
        offset, anchor, index = saved
        if _anchor(zip_path, offset) == anchor:
            with zip_path.open("r+b") as zf:
                zf.truncate(offset)
                zf.seek(offset)
                zf.write(index)
                zf.flush()
                os.fsync(zf.fileno())
            _LOGGER.info("Rolled back an unfinished write to %s", zip_path.name)
        else:
            _LOGGER.warning(
                "%s was replaced since an unfinished write to it; leaving it as it is",
                zip_path.name,
            )
    _discard(journal)


def _write_new(zip_path: Path, src: Path, arcname: str) -> None:
    part = zip_path.with_name(zip_path.name + PART_SUFFIX)
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as zf:
            zf.write(src, arcname)
        _sync(part)
        part.replace(zip_path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    _sync_directory(zip_path.parent)


def _save_index(zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path) as zf:
        offset = zf.start_dir
    with zip_path.open("rb") as raw:
        raw.seek(offset)
        index = raw.read()
    body = _HEADER.pack(_MAGIC, offset, len(index), _anchor(zip_path, offset)) + index
    journal = journal_path(zip_path)
    with journal.open("wb") as out:
        out.write(body)
        out.write(hashlib.sha256(body).digest())
        out.flush()
        os.fsync(out.fileno())
    _sync_directory(zip_path.parent)


def _read_journal(journal: Path) -> tuple[int, bytes, bytes] | None:
    """``(index offset, anchor, index)``, or None for an incomplete journal."""
    data = journal.read_bytes()
    body, digest = data[:-_DIGEST_SIZE], data[-_DIGEST_SIZE:]
    if len(body) < _HEADER.size or hashlib.sha256(body).digest() != digest:
        return None
    magic, offset, length, anchor = _HEADER.unpack_from(body)
    index = body[_HEADER.size :]
    if magic != _MAGIC or len(index) != length:
        return None
    return offset, anchor, index


def _anchor(zip_path: Path, offset: int) -> bytes:
    """A digest of the bytes just before *offset*; empty if the file is shorter."""
    if zip_path.stat().st_size < offset:
        return b""
    start = max(0, offset - _ANCHOR_BYTES)
    with zip_path.open("rb") as raw:
        raw.seek(start)
        return hashlib.sha256(raw.read(offset - start)).digest()


def _discard(journal: Path) -> None:
    """Remove a journal for good. It is emptied and synced first: one that came
    back after a power cut would undo an append whose source is since deleted."""
    with journal.open("r+b") as out:
        out.truncate(0)
        os.fsync(out.fileno())
    journal.unlink()


def _sync(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def _sync_directory(directory: Path) -> None:
    """Make a new or renamed entry durable, where the filesystem allows it."""
    with suppress(OSError):
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
