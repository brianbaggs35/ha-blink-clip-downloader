"""The Library tab's API: clips, their media, and their metadata.

Listing and filtering, the video stream and thumbnail a player asks for,
starring and tagging, the ZIP export, and deleting a clip — including its
Google Drive copy, which is the one piece of deletion that reaches outside
this container.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import zipfile
from collections.abc import Awaitable, Callable, Mapping
from datetime import date
from pathlib import Path
from typing import Any

import aiofiles
from aiohttp import web

from .. import archive_cache, clip_export, evidence_export
from ..archiver import extract_archive_member, find_archive_member
from ..database import ClipFilters, local_date_bounds
from ..log_text import loggable
from .storage import StorageRoutesMixin
from .support import (
    _CLIP_NOT_FOUND,
    _INVALID_JSON_BODY,
    _INVALID_REQUEST_BODY,
    _json_object,
    _paging,
)

_LOGGER = logging.getLogger(__name__)

# The file app.TRIGGER_FILE polls for between cycles — touched by Download
# Now when no trigger_download callback was wired in. A copy rather than an
# import because app.py imports this package, not the other way round.
_TRIGGER_FILE = Path("/data/trigger_download")
# How many clips taken out of a monthly ZIP are kept (see archive_cache.py):
# the oldest-opened are deleted past this.
_ARCHIVE_CACHE_KEEP = 20
# Footage: the browser may keep it, a proxy or CDN in front of Home Assistant
# may not.
_CLIP_CACHE_CONTROL = "private, max-age=3600"


# A note is a line or two, shown on the clip and in the search results.
MAX_NOTE_CHARS = 500


def _clean_note(value: Any) -> str:
    """The note to store for *value*, or a 400 saying why it can't be."""
    if not isinstance(value, str):
        raise web.HTTPBadRequest(text="The note must be text")
    # PostgreSQL text holds neither NULs nor unpaired surrogates.
    note = value.encode("utf-8", "replace").decode("utf-8").replace("\x00", "")
    note = note.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(note) > MAX_NOTE_CHARS:
        raise web.HTTPBadRequest(
            text=f"A note can be at most {MAX_NOTE_CHARS} characters"
        )
    return note


class _FileNotRemoved(Exception):
    """A clip's video is still on disk, so its record was left in place."""


def _selected_ids(body: Mapping[str, Any]) -> list[str]:
    """The clip ids a bulk request names, each once, in the order given."""
    ids = body.get("ids")
    if not isinstance(ids, list) or not ids:
        raise web.HTTPBadRequest(text="No clip IDs provided")
    return list(dict.fromkeys(str(c) for c in ids))


def _export_ids(body: Mapping[str, Any]) -> list[str]:
    """The clips an export was asked for, refused if more than it can hold."""
    ids = _selected_ids(body)
    if len(ids) > clip_export.MAX_CLIPS:
        raise web.HTTPBadRequest(
            text=f"A ZIP holds at most {clip_export.MAX_CLIPS} clips and "
            f"{len(ids)} are selected. Select fewer and try again."
        )
    return ids


def _time_window(q: Mapping[str, str]) -> tuple[str | None, str | None]:
    """The ``since``/``until`` bounds a clip listing asked for, if any.

    ``date=YYYY-MM-DD`` is one whole day in the add-on's own time zone, the one
    the Status tab's activity chart counts in. It replaces ``since``/``until``,
    whatever zone the browser is in.
    """
    day = q.get("date")
    if not day:
        return q.get("since") or None, q.get("until") or None
    try:
        return local_date_bounds(date.fromisoformat(day))
    except (ValueError, OverflowError) as exc:
        raise web.HTTPBadRequest(text="date must be YYYY-MM-DD") from exc


class LibraryRoutesMixin(StorageRoutesMixin):
    """Clips: list, fetch, stream, annotate, export, delete.

    Inherits :class:`StorageRoutesMixin` for ``_delete_gdrive_backup``:
    deleting a clip has to remove its Google Drive copy too, and that is
    Drive behaviour rather than library behaviour, so it lives with the
    rest of the Drive code instead of being duplicated here.
    """

    def _register_library_routes(self, app: web.Application) -> None:
        """Register this area's routes on *app*."""
        app.router.add_get("/api/clips", self._handle_list_clips)
        app.router.add_get("/api/clips/{id}", self._handle_get_clip)
        app.router.add_delete("/api/clips/{id}", self._handle_delete_clip)
        app.router.add_put("/api/clips/{id}/star", self._handle_star_clip)
        app.router.add_put("/api/clips/{id}/tags", self._handle_set_tags)
        app.router.add_put("/api/clips/{id}/note", self._handle_set_note)
        app.router.add_get("/api/clips/{id}/stream", self._handle_stream)
        app.router.add_get("/api/clips/{id}/thumb", self._handle_thumbnail)
        app.router.add_post("/api/clips/export-zip", self._handle_export_zip)
        app.router.add_post("/api/clips/export-evidence", self._handle_export_evidence)
        app.router.add_post("/api/clips/bulk-delete", self._handle_bulk_delete)
        app.router.add_post("/api/download-now", self._handle_download_now)

    async def _handle_list_clips(self, request: web.Request) -> web.Response:
        q = request.rel_url.query
        limit, offset = _paging(q, default_limit=48, max_limit=200)

        starred_raw = q.get("starred")
        if starred_raw == "1":
            starred = True
        elif starred_raw == "0":
            starred = False
        else:
            starred = None
        notified_only = q.get("notified") == "1"
        recognized_only = q.get("recognized") == "1"
        # "1": only archived clips (the Storage tab); "all": archived and not
        # (the Library, which must never look empty because a month's clips
        # moved into a ZIP); anything else: clips that are not archived.
        archived_raw = q.get("archived")
        archived = None if archived_raw == "all" else archived_raw == "1"
        min_confidence = (
            self._analysis_queue.min_confidence if self._analysis_queue else 0.0
        )
        since, until = _time_window(q)

        clips = await self._db.get_clips(
            ClipFilters(
                camera=q.get("camera") or None,
                since=since,
                until=until,
                starred=starred,
                source=q.get("source") or None,
                tag=q.get("tag") or None,
                search=q.get("search") or None,
                archived=archived,
                archive_path=q.get("archive_path") or None,
                notified_only=notified_only,
                recognized_only=recognized_only,
                min_confidence=min_confidence,
            ),
            sort=q.get("sort") or "newest",
            limit=limit,
            offset=offset,
        )
        return web.json_response(clips)

    async def _handle_get_clip(self, request: web.Request) -> web.Response:
        clip_id = request.match_info["id"]
        clip = await self._db.get_clip(clip_id)
        if not clip:
            raise web.HTTPNotFound(text=_CLIP_NOT_FOUND)
        return web.json_response(clip)

    async def _handle_delete_clip(self, request: web.Request) -> web.Response:
        clip_id = request.match_info["id"]
        clip = await self._db.get_clip(clip_id)
        if not clip:
            raise web.HTTPNotFound(text=_CLIP_NOT_FOUND)

        try:
            gdrive_deleted = await self._remove_clip(clip)
        except _FileNotRemoved as exc:
            raise web.HTTPInternalServerError(
                text="Could not delete the video file"
            ) from exc
        return web.json_response({"deleted": True, "gdrive_deleted": gdrive_deleted})

    async def _handle_bulk_delete(self, request: web.Request) -> web.Response:
        """Delete several clips, and say what happened to each one."""
        body = await _json_object(request, _INVALID_REQUEST_BODY)
        deleted: list[str] = []
        missing: list[str] = []
        failed: list[dict[str, str]] = []
        drive_failed = 0
        for clip_id in _selected_ids(body):
            try:
                clip = await self._db.get_clip(clip_id)
                if not clip:
                    missing.append(clip_id)
                    continue
                if await self._remove_clip(clip) is False:
                    drive_failed += 1
                deleted.append(clip_id)
            except _FileNotRemoved:
                failed.append({"id": clip_id, "reason": "file"})
            except Exception:  # one clip must not lose the report
                _LOGGER.exception("Could not delete clip %s", loggable(clip_id))
                failed.append({"id": clip_id, "reason": "error"})
        return web.json_response(
            {
                "deleted": deleted,
                "missing": missing,
                "failed": failed,
                "drive_failed": drive_failed,
            }
        )

    async def _remove_clip(self, clip: dict[str, Any]) -> bool | None:
        """Delete one clip's files, Drive copy and record.

        Returns what became of the Drive copy (see ``_delete_gdrive_backup``).
        Raises :class:`_FileNotRemoved`, having changed nothing, when the video
        is still on disk: dropping the record then would report footage as
        deleted that is not.
        """
        file_path = Path(clip["file_path"])
        try:
            file_path.unlink()
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            # Nothing to remove: archived, already gone, or no path recorded.
            pass
        except OSError as exc:
            _LOGGER.warning("Could not delete file %s: %s", file_path, exc)
            raise _FileNotRemoved from exc
        if file_path.name:
            thumb = file_path.with_suffix(".jpg")
            try:
                thumb.unlink(missing_ok=True)
            except OSError as exc:
                _LOGGER.warning("Could not delete file %s: %s", thumb, exc)
            self._files_changed(file_path, thumb)

        # A Drive failure must not block the record's delete: it is reported.
        gdrive_deleted = await self._delete_gdrive_backup(clip)
        await self._db.delete_clip(clip["id"])
        # After the record has gone, so a player cannot have the copy made
        # again while the Drive delete is still running.
        archive_cache.remove_copy(clip)
        if self._archiver is not None and clip.get("archived"):
            await self._archiver.remove_if_emptied(str(clip.get("archive_path") or ""))
        return gdrive_deleted

    async def _handle_star_clip(self, request: web.Request) -> web.Response:
        clip_id = request.match_info["id"]
        try:
            body = await request.json()
            starred = bool(body.get("starred", True))
        except Exception:  # noqa: BLE001
            raise web.HTTPBadRequest(text=_INVALID_JSON_BODY)
        found = await self._db.star_clip(clip_id, starred)
        if not found:
            raise web.HTTPNotFound(text=_CLIP_NOT_FOUND)
        return web.json_response({"id": clip_id, "starred": starred})

    async def _handle_set_tags(self, request: web.Request) -> web.Response:
        clip_id = request.match_info["id"]
        try:
            body = await request.json()
            tags = [str(t) for t in body.get("tags", [])]
        except Exception:  # noqa: BLE001
            raise web.HTTPBadRequest(text=_INVALID_JSON_BODY)
        found = await self._db.set_tags(clip_id, tags)
        if not found:
            raise web.HTTPNotFound(text=_CLIP_NOT_FOUND)
        return web.json_response({"id": clip_id, "tags": tags})

    async def _handle_set_note(self, request: web.Request) -> web.Response:
        """Save the user's note on a clip; an empty note removes it."""
        clip_id = request.match_info["id"]
        body = await _json_object(request)
        note = _clean_note(body.get("note"))
        found = await self._db.set_note(clip_id, note)
        if not found:
            raise web.HTTPNotFound(text=_CLIP_NOT_FOUND)
        return web.json_response({"id": clip_id, "note": note})

    async def _handle_stream(self, request: web.Request) -> web.StreamResponse:
        clip_id = request.match_info["id"]
        clip = await self._db.get_clip(clip_id)
        if not clip:
            raise web.HTTPNotFound(text=_CLIP_NOT_FOUND)

        file_path = Path(clip["file_path"])
        if not file_path.exists():
            file_path = await self._file_from_archive(clip)

        # aiohttp's FileResponse uses the OS sendfile() syscall on Linux,
        # bypassing the Python interpreter for the actual byte transfer.
        # It automatically handles Range requests (206 Partial Content),
        # ETag/Last-Modified caching, and correct Accept-Ranges headers —
        # all of which contribute to stutter-free video seeking on the Pi.
        return web.FileResponse(
            file_path,
            chunk_size=262_144,
            headers={
                "Content-Disposition": f'inline; filename="{file_path.name}"',
                # Allow the browser to cache video segments so re-seeking an
                # already-watched section never round-trips to the server.
                "Cache-Control": _CLIP_CACHE_CONTROL,
            },
        )

    async def _file_from_archive(self, clip: dict) -> Path:
        """Take an archived clip out of its monthly ZIP so it can be played.

        The clip's row says which ZIP holds it; the file is written once to
        ``ARCHIVE_CACHE_DIR`` and reused until pruned. A clip that is not
        archived, or whose ZIP no longer holds it, is a 404 as before.
        """
        missing = web.HTTPNotFound(text="Clip file not found on disk")
        if not clip.get("archived") or not clip.get("archive_path"):
            raise missing
        member = await asyncio.to_thread(
            find_archive_member,
            clip["archive_path"],
            str(clip.get("camera") or ""),
            clip["file_path"],
        )
        if member is None:
            raise missing
        dest = archive_cache.copy_path(clip["id"], Path(member).suffix)
        if not dest.exists():
            try:
                await asyncio.to_thread(
                    extract_archive_member, clip["archive_path"], member, dest
                )
            except (zipfile.BadZipFile, KeyError, OSError) as exc:
                _LOGGER.warning(
                    "Could not take %s out of %s: %s",
                    member,
                    clip["archive_path"],
                    exc,
                )
                raise missing from exc
            # Deleted while it was being taken out: leave no copy behind.
            if not await self._db.get_clip(clip["id"]):
                dest.unlink(missing_ok=True)
                raise missing
            await asyncio.to_thread(self._prune_archive_cache, dest)
        else:
            dest.touch()
        return dest

    @staticmethod
    def _prune_archive_cache(keep: Path) -> None:
        """Delete the oldest cached clips beyond ``_ARCHIVE_CACHE_KEEP``."""
        files = sorted(
            (f for f in archive_cache.ARCHIVE_CACHE_DIR.iterdir() if f.is_file()),
            key=lambda f: f.stat().st_mtime,
            reverse=True,
        )
        for old in files[_ARCHIVE_CACHE_KEEP:]:
            if old != keep:
                old.unlink(missing_ok=True)

    async def _handle_thumbnail(self, request: web.Request) -> web.StreamResponse:
        clip_id = request.match_info["id"]
        clip = await self._db.get_clip(clip_id)
        if not clip:
            raise web.HTTPNotFound()

        thumb = Path(clip["file_path"]).with_suffix(".jpg")
        if thumb.exists():
            return web.FileResponse(
                thumb,
                headers={"Cache-Control": _CLIP_CACHE_CONTROL},
            )

        raise web.HTTPNotFound(text="Thumbnail not available")

    async def _handle_export_zip(self, request: web.Request) -> web.StreamResponse:
        """Package the selected clips into a ZIP and return it.

        ``X-Export-Clips`` says how many clips it holds and
        ``X-Export-Left-Out`` how many it could not, for each reason.
        """
        body = await _json_object(request, _INVALID_REQUEST_BODY)
        clip_ids = _export_ids(body)
        clips = [(cid, await self._db.get_clip(cid)) for cid in clip_ids]

        async def build(path: Path) -> clip_export.ExportResult:
            return await asyncio.to_thread(clip_export.write_export_zip, path, clips)

        return await self._stream_export(request, "blink-clips.zip", build)

    async def _handle_export_evidence(self, request: web.Request) -> web.StreamResponse:
        """Package the selected clips for the police or an insurer.

        The body names the clips (``ids``), what to add (``include_ai``,
        ``include_names``: off unless literally true) and the owner's
        ``note``. Answers like the ZIP export. Deliberately not one of
        ``access_control.TOKEN_ROUTES``: it is footage and what was seen in it.
        """
        body = await _json_object(request, _INVALID_REQUEST_BODY)
        clip_ids = _export_ids(body)
        note = body.get("note") or ""
        if not isinstance(note, str):
            raise web.HTTPBadRequest(text=_INVALID_REQUEST_BODY)
        if len(note) > evidence_export.MAX_NOTE_CHARS:
            raise web.HTTPBadRequest(
                text=f"The note can hold {evidence_export.MAX_NOTE_CHARS} characters. "
                "Shorten it and try again."
            )
        options = evidence_export.EvidenceOptions(
            include_ai=body.get("include_ai") is True,
            include_names=body.get("include_names") is True,
            note=note.strip(),
        )
        clips = [await self._evidence_clip(cid) for cid in clip_ids]
        names = await self._db.get_names_to_redact()

        async def build(path: Path) -> clip_export.ExportResult:
            return await evidence_export.write_evidence_zip(path, clips, options, names)

        return await self._stream_export(request, "blink-evidence.zip", build)

    async def _evidence_clip(self, clip_id: str) -> evidence_export.EvidenceClip:
        """What the library holds about one clip, for an evidence package."""
        record = await self._db.get_clip(clip_id)
        if record is None:
            return evidence_export.EvidenceClip(clip_id, None)
        boxes = await self._db.get_detected_object_boxes(clip_id)
        return evidence_export.EvidenceClip(
            clip_id,
            record,
            events=await self._db.get_security_events(clip_id),
            boxes=boxes["objects"],
            analysis=await self._db.get_analysis_for_clip(clip_id),
        )

    async def _stream_export(
        self,
        request: web.Request,
        filename: str,
        build: Callable[[Path], Awaitable[clip_export.ExportResult]],
    ) -> web.StreamResponse:
        """Have *build* write a ZIP into a scratch file, then stream it.

        A hundred clips can be hundreds of megabytes; assembling that in a
        BytesIO and then copying it again into the response body would hold
        two full copies in memory at once, on a box where the add-on may only
        have a few hundred megabytes to itself.
        """
        fd, tmp_name = tempfile.mkstemp(prefix="blink-export-", suffix=".zip")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            try:
                result = await build(tmp_path)
            except OSError as exc:
                _LOGGER.warning("Could not write a ZIP export: %s", exc)
                raise web.HTTPInternalServerError(
                    text="Could not write the ZIP — check the add-on logs"
                ) from exc
            if not result.included:
                raise web.HTTPNotFound(text="No clip files found on disk")
            response = web.StreamResponse(
                headers={
                    "Content-Disposition": f'attachment; filename="{filename}"',
                    "Content-Length": str(tmp_path.stat().st_size),
                    "X-Export-Clips": str(result.included),
                    "X-Export-Left-Out": json.dumps(result.left_out),
                }
            )
            response.content_type = "application/zip"
            await response.prepare(request)
            async with aiofiles.open(tmp_path, "rb") as fh:
                while chunk := await fh.read(262_144):
                    await response.write(chunk)
            await response.write_eof()
            return response
        finally:
            tmp_path.unlink(missing_ok=True)

    async def _handle_download_now(  # NOSONAR
        self, _request: web.Request
    ) -> web.Response:
        if self._trigger_download:
            self._trigger_download()
            return web.json_response({"triggered": True})
        try:
            _TRIGGER_FILE.touch()
        except OSError:
            # The trigger file is best effort; the next scheduled poll still runs.
            pass
        return web.json_response({"triggered": True})
