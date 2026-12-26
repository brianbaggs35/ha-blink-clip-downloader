"""The evidence package: selected clips with stills, a report and checksums.

Made to be handed to the police or an insurer, so it is strict about three
things. The videos are the add-on's own files, byte for byte, and each is
hashed from the very bytes that go into the ZIP. A selected clip that cannot
be read is listed as missing, never left out quietly. And nothing personal
goes in that was not asked for: AI descriptions and the names of household
members are both off unless ticked, and enrolled face photos never go in.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import tempfile
import zipfile
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__, clip_export
from .alert_media import busiest_frame, extract_frame_at, prominent_moment
from .assistant import redact_names
from .clip_paths import IMPORTED_CLIP_ID_PREFIX
from .evidence_report import (
    Report,
    ReportAi,
    ReportClip,
    ReportEvent,
    offset_text,
    render_report,
)
from .ffmpeg_output import ANALYSIS_FRAME_WIDTH, extract_jpeg_frames
from .log_text import loggable
from .storage import _safe_name

_LOGGER = logging.getLogger(__name__)

#: Longest owner's note a package takes. A longer one is refused, never cut.
MAX_NOTE_CHARS = 4000

REPORT_NAME = "report.html"
CHECKSUMS_NAME = "checksums.txt"

# Stills compared when no detection says which moment matters: one a second.
_MOTION_SAMPLE_FRAMES = 10
_COPY_CHUNK = 1024 * 1024
_SUFFIX = re.compile(r"\.[A-Za-z0-9]{1,8}", re.ASCII)


@dataclass(frozen=True)
class EvidenceOptions:
    """What the person ticked and typed."""

    include_ai: bool = False
    include_names: bool = False
    note: str = ""


@dataclass(frozen=True)
class EvidenceClip:
    """What the library holds about one selected clip.

    *record* is ``None`` for an id the library no longer has.
    """

    clip_id: str
    record: dict[str, Any] | None
    events: Sequence[dict[str, Any]] = field(default_factory=tuple)
    boxes: Sequence[dict[str, Any]] = field(default_factory=tuple)
    analysis: dict[str, Any] | None = None


class _SourceUnreadable(Exception):
    """The clip's video could not be read to its end."""


def _instant(record: dict[str, Any]) -> datetime | None:
    """When the clip was recorded; ``None`` if its record does not say."""
    try:
        when = datetime.fromisoformat(str(record.get("timestamp") or ""))
        return when if when.tzinfo else when.replace(tzinfo=UTC)
    except ValueError:
        return None


def _times(when: datetime) -> tuple[str, str]:
    """*when* as local time with its offset, and as UTC."""
    local = when.astimezone()
    zone = local.tzname()
    text = local.isoformat(sep=" ", timespec="seconds")
    if zone and zone[0].isalpha():
        text = f"{text} ({zone})"
    return text, when.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def _recognized(analysis: dict[str, Any] | None) -> list[str]:
    names = str((analysis or {}).get("face_bypass_names") or "")
    return [name.strip() for name in names.split(",") if name.strip()]


def _member_stem(number: int, when: datetime | None, camera: str) -> str:
    """A name no other clip in the package has, that sorts as a timeline."""
    stamp = f"{when.astimezone():%Y%m%d-%H%M%S}" if when else "unknown-time"
    return f"{number:03d}_{stamp}_{_safe_name(camera)[:60]}"


def _copy_and_hash(source: Path, dest: Path) -> str:
    """Copy *source* to *dest* and return the SHA-256 of what was copied.

    A failure to read the source is one clip's problem; a failure to write
    the copy (a full disk) is raised as it is, for the whole export.
    """
    digest = hashlib.sha256()
    try:
        reader = source.open("rb")
    except OSError as exc:
        raise _SourceUnreadable(str(exc)) from exc
    with reader, dest.open("wb") as writer:
        while True:
            try:
                chunk = reader.read(_COPY_CHUNK)
            except OSError as exc:
                raise _SourceUnreadable(str(exc)) from exc
            if not chunk:
                return digest.hexdigest()
            digest.update(chunk)
            writer.write(chunk)


async def _still(
    video: Path, boxes: Sequence[dict[str, Any]], clip_id: str
) -> tuple[bytes | None, float]:
    """The clip's key frame at the video's own size, and its time in the clip.

    The moment object detection saw the most prominent person or vehicle,
    else the one with the most motion.
    """
    moment = prominent_moment(
        (b["label"], b["confidence"], b["box"], b["offset_seconds"]) for b in boxes
    )
    if moment is not None:
        frame = await extract_frame_at(str(video), moment, width=None)
        if frame:
            return frame, moment
    frames = await extract_jpeg_frames(
        str(video),
        width=ANALYSIS_FRAME_WIDTH,
        interval=1.0,
        count=_MOTION_SAMPLE_FRAMES,
        label=f"the evidence still of {clip_id}",
    )
    if not frames:
        return None, 0.0
    best = await asyncio.to_thread(busiest_frame, frames)
    seconds = float(frames.index(best))
    full = await extract_frame_at(str(video), seconds, width=None)
    return full or best, seconds


def _events(events: Sequence[dict[str, Any]], redact: list[str]) -> list[ReportEvent]:
    out = []
    for event in events:
        start = float(event.get("start_offset") or 0.0)
        end = float(event.get("end_offset") or 0.0)
        at = offset_text(start)
        if offset_text(end) != at and end > start:
            at = f"{at} to {offset_text(end)}"
        kind = str(event.get("event_type") or "").replace("_", " ")
        out.append(
            ReportEvent(
                at=at,
                what=kind[:1].upper() + kind[1:],
                detail=redact_names(str(event.get("detail") or ""), redact),
            )
        )
    return out


def _ai(analysis: dict[str, Any] | None, redact: list[str]) -> ReportAi | None:
    if not analysis:
        return None
    return ReportAi(
        summary=redact_names(str(analysis.get("summary") or ""), redact),
        flagged=bool(analysis.get("is_suspicious")),
        confidence=float(analysis.get("confidence") or 0.0),
        model=str(analysis.get("model") or ""),
        analyzed_at=str(analysis.get("analyzed_at") or ""),
    )


def _tags(record: dict[str, Any], redact: list[str]) -> list[str]:
    raw = record.get("tags")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []
    return [redact_names(str(tag), redact) for tag in raw]


def _add_bytes(zf: zipfile.ZipFile, name: str, data: bytes) -> str:
    """Add *data* as *name*, readable once unpacked; return its SHA-256."""
    info = zipfile.ZipInfo(name, date_time=datetime.now().timetuple()[:6])
    info.external_attr = 0o644 << 16
    zf.writestr(info, data)
    return hashlib.sha256(data).hexdigest()


class _Package:
    """One package being written."""

    def __init__(
        self,
        zf: zipfile.ZipFile,
        scratch: Path,
        options: EvidenceOptions,
        redact: list[str],
    ) -> None:
        self.zf = zf
        self.scratch = scratch
        self.options = options
        self.redact = redact
        self.clips: list[ReportClip] = []
        self.missing: list[tuple[str, str]] = []
        self.left_out: Counter[str] = Counter()
        self.digests: dict[str, str] = {}

    def leave_out(self, label: str, reason: str) -> None:
        self.left_out[reason] += 1
        self.missing.append((label, clip_export.REASON_TEXT[reason]))

    async def add(self, clip: EvidenceClip) -> None:
        """Add one clip's video and still, or record why it is missing."""
        record = clip.record
        if record is None:
            self.leave_out(f"clip {clip.clip_id}", clip_export.NOT_FOUND)
            return
        when = _instant(record)
        camera = str(record.get("camera") or "")
        local, utc = _times(when) if when else (str(record.get("timestamp")), "")
        label = f"{camera}, {local}, {clip.clip_id}"
        source, reason = await asyncio.to_thread(
            clip_export.open_source, record, self.scratch
        )
        if source is None:
            self.leave_out(label, str(reason))
            return
        copy = self.scratch / "video"
        try:
            try:
                sha = await asyncio.to_thread(_copy_and_hash, source, copy)
            except _SourceUnreadable as exc:
                _LOGGER.warning(
                    "Could not read clip %s for an evidence package: %s",
                    loggable(clip.clip_id),
                    loggable(str(exc)),
                )
                self.leave_out(label, clip_export.UNREADABLE)
                return
            number = len(self.clips) + 1
            original = Path(record["file_path"]).name
            suffix = Path(original).suffix
            stem = _member_stem(number, when, camera)
            video_name = (
                f"videos/{stem}{suffix if _SUFFIX.fullmatch(suffix) else '.mp4'}"
            )
            await asyncio.to_thread(self.zf.write, copy, video_name)
            self.digests[video_name] = sha
            frame, seconds = await _still(copy, clip.boxes, clip.clip_id)
            frame_name = ""
            if frame:
                frame_name = f"keyframes/{stem}.jpg"
                self.digests[frame_name] = _add_bytes(self.zf, frame_name, frame)
        finally:
            copy.unlink(missing_ok=True)
            if source.parent == self.scratch:
                source.unlink(missing_ok=True)
        options = self.options
        self.clips.append(
            ReportClip(
                number=number,
                clip_id=clip.clip_id,
                camera=camera,
                local_time=local,
                utc_time=utc,
                original_name=original,
                video_name=video_name,
                video_sha256=sha,
                time_from_device=clip.clip_id.startswith(IMPORTED_CLIP_ID_PREFIX),
                length_seconds=int(record.get("duration") or 0),
                trigger=str(record.get("source") or ""),
                frame=frame,
                frame_name=frame_name,
                frame_seconds=seconds,
                events=_events(clip.events, self.redact),
                tags=_tags(record, self.redact),
                recognized=_recognized(clip.analysis) if options.include_names else [],
                ai=_ai(clip.analysis, self.redact) if options.include_ai else None,
            )
        )

    def finish(self) -> None:
        """Write the report, then the checksums of everything before it."""
        now = datetime.now(UTC)
        made_local, made_utc = _times(now)
        report = render_report(
            Report(
                version=__version__,
                made_local=made_local,
                made_utc=made_utc,
                clips=self.clips,
                missing=self.missing,
                note=self.options.note,
                include_ai=self.options.include_ai,
                include_names=self.options.include_names,
            )
        )
        self.digests[REPORT_NAME] = _add_bytes(
            self.zf, REPORT_NAME, report.encode("utf-8", errors="replace")
        )
        # sha256sum -c skips the lines that begin with "#".
        lines = [
            f"# Blink Clip Downloader {__version__} evidence package, made {made_utc}",
            "# Check with: sha256sum -c checksums.txt",
            *(f"{sha}  {name}" for name, sha in sorted(self.digests.items())),
        ]
        _add_bytes(self.zf, CHECKSUMS_NAME, ("\n".join(lines) + "\n").encode("utf-8"))


async def write_evidence_zip(
    zip_path: Path,
    clips: Sequence[EvidenceClip],
    options: EvidenceOptions,
    enrolled_names: Sequence[str],
) -> clip_export.ExportResult:
    """Write the package for *clips* into *zip_path*, oldest clip first.

    Nothing but the result is useful when it includes no clip at all.
    """
    redact: list[str] = []
    if not options.include_names:
        redact = [*enrolled_names]
        # Someone recognized once and since removed from the Biometrics tab
        # is still named in that clip's stored text.
        for clip in clips:
            redact += _recognized(clip.analysis)
    ordered = sorted(
        clips,
        key=lambda c: (
            (_instant(c.record) if c.record else None)
            or datetime.max.replace(tzinfo=UTC)
        ),
    )
    with (
        tempfile.TemporaryDirectory(prefix="blink-evidence-") as scratch,
        # Stored, not deflated: video is already compressed.
        zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf,
    ):
        package = _Package(zf, Path(scratch), options, redact)
        for clip in ordered:
            await package.add(clip)
        if package.clips:
            await asyncio.to_thread(package.finish)
    return clip_export.ExportResult(len(package.clips), dict(package.left_out))
