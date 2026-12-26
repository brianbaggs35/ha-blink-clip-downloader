"""The report inside an evidence package: one HTML file that opens offline.

It may be read by the police or an insurer, who know nothing about this
add-on, so it says where each thing came from and does not claim more than
it can. Every piece of text in it is escaped, it holds no script, and its
content security policy lets it load nothing from anywhere: the stills are
inside the file.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import dataclass, field
from html import escape

#: What a clip was recorded by, for the trigger values Blink sends.
_TRIGGERS = {
    "pir": "motion sensor",
    "cv_motion": "motion detection",
    "button_press": "doorbell button",
    "liveview": "live view",
    "snapshot": "snapshot",
}


@dataclass(frozen=True)
class ReportEvent:
    """One automatic detection within a clip."""

    at: str
    what: str
    detail: str = ""


@dataclass(frozen=True)
class ReportAi:
    """What an AI model wrote about a clip. Only present when asked for."""

    summary: str
    flagged: bool
    confidence: float
    model: str
    analyzed_at: str


@dataclass(frozen=True)
class ReportClip:
    """One clip whose video is in the package."""

    number: int
    clip_id: str
    camera: str
    local_time: str
    utc_time: str
    original_name: str
    video_name: str
    video_sha256: str
    time_from_device: bool = False
    length_seconds: int = 0
    trigger: str = ""
    frame: bytes | None = None
    frame_name: str = ""
    frame_seconds: float = 0.0
    events: Sequence[ReportEvent] = field(default_factory=tuple)
    tags: Sequence[str] = field(default_factory=tuple)
    recognized: Sequence[str] = field(default_factory=tuple)
    ai: ReportAi | None = None


@dataclass(frozen=True)
class Report:
    """Everything the report says."""

    version: str
    made_local: str
    made_utc: str
    clips: Sequence[ReportClip]
    #: ``(what was selected, why it is not here)``.
    missing: Sequence[tuple[str, str]] = field(default_factory=tuple)
    note: str = ""
    include_ai: bool = False
    include_names: bool = False


def offset_text(seconds: float) -> str:
    """Seconds into a clip as ``m:ss``."""
    whole = max(0, round(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


_STYLE = """
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:#111;
background:#fff;max-width:60rem;margin:0 auto;padding:1.5rem;line-height:1.45}
h1{font-size:1.5rem;margin:0 0 .5rem}h2{font-size:1.15rem;margin:2rem 0 .5rem}
h3{font-size:1rem;margin:1rem 0 .25rem}
table{border-collapse:collapse;width:100%}
th,td{border:1px solid #bbb;padding:.3rem .5rem;text-align:left;vertical-align:top}
td{overflow-wrap:anywhere}
th{background:#eee}
dl{display:grid;grid-template-columns:max-content minmax(0,1fr);
gap:.15rem .75rem;margin:.5rem 0}
dt{font-weight:600}dd{margin:0;overflow-wrap:anywhere}
code{overflow-wrap:anywhere}
img{max-width:100%;height:auto;border:1px solid #bbb;display:block}
.pre{white-space:pre-wrap;overflow-wrap:anywhere}
.sha{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.8rem}
.auto{border:2px solid #7a5200;background:#fff6e0;padding:.5rem .75rem;margin:.75rem 0}
.clip{border-top:2px solid #444;margin-top:2rem}
.note{color:#333;font-size:.9rem}
@media print{.clip{break-inside:avoid}}
@media(max-width:32rem){body{padding:.75rem}th,td{padding:.2rem .25rem;font-size:.8rem}
dl{grid-template-columns:minmax(0,1fr)}dd{margin-bottom:.35rem}}
"""


def _row(cells: Sequence[str], tag: str = "td") -> str:
    return "<tr>" + "".join(f"<{tag}>{escape(c)}</{tag}>" for c in cells) + "</tr>"


def _table(headings: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    body = "".join(_row(row) for row in rows)
    return "<table>" + _row(headings, "th") + body + "</table>"


def _facts(pairs: Sequence[tuple[str, str]], classes: dict[str, str]) -> str:
    parts = []
    for name, value in pairs:
        css = f' class="{classes[name]}"' if name in classes else ""
        parts.append(f"<dt>{escape(name)}</dt><dd{css}>{escape(value)}</dd>")
    return "<dl>" + "".join(parts) + "</dl>"


def _length(seconds: int) -> str:
    return f"{seconds} seconds" if seconds > 0 else "not recorded"


def _ai_block(ai: ReportAi | None) -> str:
    if ai is None:
        return '<p class="note">No automatic description is stored for this clip.</p>'
    verdict = "flagged as suspicious" if ai.flagged else "not flagged"
    return (
        '<div class="auto"><strong>Automatic description, written by an AI model. '
        "It can be wrong.</strong>"
        f'<p class="pre">{escape(ai.summary) or "No summary was stored."}</p>'
        f'<p class="note">The model {verdict} this clip '
        f"(its own confidence: {round(ai.confidence * 100)}%). "
        f"Model: {escape(ai.model)}. Written {escape(ai.analyzed_at)}.</p></div>"
    )


def _events_block(events: Sequence[ReportEvent]) -> str:
    if not events:
        return (
            '<p class="note">No security events are stored for this clip. '
            "That does not mean nothing happened.</p>"
        )
    return _table(
        ("Into the clip", "Event", "Detail"),
        [(e.at, e.what, e.detail) for e in events],
    )


def _clip_block(clip: ReportClip, include_ai: bool) -> str:
    time_source = (
        "Read from the video file on the recording device, not from Blink"
        if clip.time_from_device
        else "As reported by Blink"
    )
    facts = [
        ("Camera", clip.camera),
        ("Local time", clip.local_time),
        ("UTC", clip.utc_time),
        ("Time source", time_source),
        ("Length", _length(clip.length_seconds)),
    ]
    if clip.trigger:
        facts.append(("Recorded by", _TRIGGERS.get(clip.trigger, clip.trigger)))
    facts += [
        ("Video file", clip.video_name),
        ("Original file name", clip.original_name),
        ("SHA-256", clip.video_sha256),
        ("Clip ID", clip.clip_id),
    ]
    if clip.tags:
        facts.append(("Owner's tags", ", ".join(clip.tags)))
    if clip.recognized:
        facts.append(("Recognized by face recognition", ", ".join(clip.recognized)))
    parts = [
        '<section class="clip">',
        f"<h2>Clip {clip.number}: {escape(clip.camera)}, {escape(clip.local_time)}</h2>",
        _facts(facts, {"SHA-256": "sha"}),
    ]
    if clip.frame:
        data = base64.b64encode(clip.frame).decode("ascii")
        at = offset_text(clip.frame_seconds)
        parts.append(
            f'<img alt="Still from clip {clip.number}" src="data:image/jpeg;base64,{data}">'
            f'<p class="note">Still taken by the add-on about {at} into the video, '
            f"also saved as {escape(clip.frame_name)}. The video is the record; "
            "this picture is a copy of one moment of it.</p>"
        )
    else:
        parts.append('<p class="note">No still could be taken from this video.</p>')
    parts.extend(
        (
            "<h3>Security events</h3>",
            (
                '<p class="note">Found automatically by software from a few still '
                "frames. They can be wrong or miss things, so check them against "
                "the video.</p>"
            ),
            _events_block(clip.events),
        )
    )
    if include_ai:
        parts.append(_ai_block(clip.ai))
    parts.append("</section>")
    return "".join(parts)


def _timeline(clips: Sequence[ReportClip]) -> str:
    return "<h2>Timeline</h2>" + _table(
        ("Clip", "Local time", "UTC", "Camera", "Length"),
        [
            (
                str(c.number),
                c.local_time,
                c.utc_time,
                c.camera,
                _length(c.length_seconds),
            )
            for c in clips
        ],
    )


def render_report(report: Report) -> str:
    """The whole report as one HTML document."""
    parts = [
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">',
        (
            '<meta http-equiv="Content-Security-Policy" '
            "content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">"
        ),
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>Camera recording evidence package</title>",
        f"<style>{_STYLE}</style></head><body>",
        "<h1>Camera recording evidence package</h1>",
        _facts(
            (
                ("Made, local time", report.made_local),
                ("Made, UTC", report.made_utc),
                ("Made with", f"Blink Clip Downloader {report.version}"),
                ("Clips in this package", str(len(report.clips))),
            ),
            {},
        ),
        (
            '<p class="note">This package holds only the clips that were selected '
            "for it. It is not a complete record of what the cameras saw.</p>"
        ),
    ]
    if report.note:
        parts.append(
            f'<h2>Notes from the owner</h2><p class="pre">{escape(report.note)}</p>'
        )
    if report.missing:
        parts.append(
            "<h2>Selected but not included</h2>"
            + _table(("Selected clip", "Why it is missing"), report.missing)
        )
    parts.append(_timeline(report.clips))
    parts.extend(_clip_block(c, report.include_ai) for c in report.clips)
    hidden = (
        ""
        if report.include_names
        else " Names of enrolled household members have been replaced with "
        "&ldquo;a household member&rdquo; in the text the add-on wrote."
    )
    parts.append(
        "<h2>About the files</h2>"
        "<p>The video files are copies, byte for byte, of the files the add-on "
        "holds. <strong>checksums.txt</strong> lists a SHA-256 checksum for every "
        "file in this package; after unpacking, "
        "<code>sha256sum -c checksums.txt</code> checks them.</p>"
        "<p>A matching checksum shows that a file has not changed since this "
        "package was made. It does not show who made the recording, that nothing "
        "happened outside it, or that it was not changed before the package was "
        "made. Someone who can change a file can also rewrite checksums.txt.</p>"
        f'<p class="note">Enrolled face photos are not part of this package.{hidden}</p>'
        "</body></html>"
    )
    return "".join(parts)
