"""The evidence package: what goes in it, what stays out, and what it claims (BCD-182)."""

from __future__ import annotations

import asyncio
import hashlib
import html
import io
import json
import shutil
import subprocess
import time
import zipfile
from collections.abc import AsyncGenerator
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from blink_downloader import __version__, evidence_export
from blink_downloader.alert_media import extract_frame_at
from blink_downloader.clip_paths import IMPORTED_CLIP_ID_PREFIX
from blink_downloader.database import ClipDatabase
from blink_downloader.evidence_report import (
    Report,
    ReportClip,
    offset_text,
    render_report,
)
from blink_downloader.media_server import MediaServer, access_control
from blink_downloader.security.events import (
    SecurityEvent,
    SecurityEventType,
    Severity,
)
from blink_downloader.vision.detection import DetectedObject

_URL = "/api/clips/export-evidence"
_STILL = b"\xff\xd8still\xff\xd9"


@pytest.fixture
async def client(db: ClipDatabase) -> AsyncGenerator[TestClient]:
    tc = TestClient(TestServer(MediaServer(db=db, port=0)._build_app()))
    await tc.start_server()
    yield tc
    await tc.close()


@pytest.fixture(autouse=True)
def stills() -> Any:
    """Stand in for ffmpeg: a still at any asked moment, no sampled frames."""
    with (
        patch.object(
            evidence_export, "extract_frame_at", AsyncMock(return_value=_STILL)
        ) as at,
        patch.object(
            evidence_export, "extract_jpeg_frames", AsyncMock(return_value=[])
        ) as sampled,
    ):
        yield at, sampled


async def _add(
    db: ClipDatabase,
    clip_id: str,
    path: Path,
    content: bytes | None = b"video",
    camera: str = "Front Door",
    timestamp: str = "2024-06-01T08:00:00+00:00",
    duration: int = 12,
) -> None:
    if content is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    await db.add_clip(
        {
            "id": clip_id,
            "camera": camera,
            "path": str(path),
            "timestamp": timestamp,
            "size_bytes": 1,
            "duration": duration,
            "source": "pir",
            "network_id": 1,
        }
    )


async def _analyze(
    db: ClipDatabase,
    clip_id: str,
    summary: str = "A person walked up to the door.",
    names: str = "",
    suspicious: bool = True,
) -> None:
    await db.add_analysis_result(
        {
            "clip_id": clip_id,
            "camera": "Front Door",
            "model": "test-model",
            "summary": summary,
            "is_suspicious": suspicious,
            "confidence": 0.75,
            "analyzed_at": "2024-06-01T08:01:00+00:00",
            "face_bypass_names": names,
        }
    )


async def _event(db: ClipDatabase, clip_id: str, detail: str, **kw: Any) -> None:
    await db.save_security_events(
        clip_id,
        "Front Door",
        [
            SecurityEvent(
                event_type=SecurityEventType.ZONE_ENTERED,
                severity=Severity.NOTEWORTHY,
                confidence=0.9,
                detail=detail,
                **kw,
            )
        ],
    )


async def _export(
    client: TestClient, ids: list[str], **body: Any
) -> tuple[dict[str, str], dict[str, bytes]]:
    resp = await client.post(_URL, json={"ids": ids, **body})
    assert resp.status == 200, await resp.text()
    with zipfile.ZipFile(io.BytesIO(await resp.read())) as zf:
        assert zf.testzip() is None
        members = {name: zf.read(name) for name in zf.namelist()}
    return dict(resp.headers), members


def _report(members: dict[str, bytes]) -> str:
    return members["report.html"].decode()


def _checksums(members: dict[str, bytes]) -> dict[str, str]:
    lines = members["checksums.txt"].decode().splitlines()
    return {
        name: sha
        for sha, name in (
            line.split("  ", 1) for line in lines if not line.startswith("#")
        )
    }


# ---------------------------------------------------------------------------
# What is in the package
# ---------------------------------------------------------------------------


async def test_package_holds_the_videos_stills_report_and_checksums(
    client: TestClient, db: ClipDatabase, tmp_path: Path, stills: Any
) -> None:
    stills[1].return_value = [_STILL]
    await _add(
        db,
        "late",
        tmp_path / "late.mp4",
        b"second video",
        camera="Back Yard",
        timestamp="2024-06-01T09:30:00+00:00",
    )
    await _add(db, "early", tmp_path / "early.mp4", b"first video")

    headers, members = await _export(client, ["late", "early", "late"])

    videos = sorted(n for n in members if n.startswith("videos/"))
    # Numbered oldest first, whatever order they were picked in.
    assert [n.split("_", 1)[0] for n in videos] == ["videos/001", "videos/002"]
    assert videos[0].endswith("_Front_Door.mp4")
    assert videos[1].endswith("_Back_Yard.mp4")
    assert members[videos[0]] == b"first video"
    assert members[videos[1]] == b"second video"
    stills = sorted(n for n in members if n.startswith("keyframes/"))
    assert [n[len("keyframes/") : -4] for n in stills] == [
        n[len("videos/") : -4] for n in videos
    ]
    assert all(members[n] == _STILL for n in stills)
    assert headers["X-Export-Clips"] == "2"
    assert json.loads(headers["X-Export-Left-Out"]) == {}
    assert 'filename="blink-evidence.zip"' in headers["Content-Disposition"]

    report = _report(members)
    assert report.index("early.mp4") < report.index("late.mp4")
    assert hashlib.sha256(b"first video").hexdigest() in report
    assert f"Blink Clip Downloader {__version__}" in report
    assert "data:image/jpeg;base64," in report
    assert "12 seconds" in report
    assert "motion sensor" in report
    assert "As reported by Blink" in report
    assert "2024-06-01 08:00:00 UTC" in report

    sums = _checksums(members)
    assert sorted(sums) == sorted(n for n in members if n != "checksums.txt")
    for name, sha in sums.items():
        assert hashlib.sha256(members[name]).hexdigest() == sha
    assert __version__ in members["checksums.txt"].decode()


@pytest.mark.skipif(shutil.which("sha256sum") is None, reason="needs sha256sum")
async def test_checksums_verify_with_sha256sum(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _add(db, "a", tmp_path / "a.mp4", camera="Porte d'entrée")
    resp = await client.post(_URL, json={"ids": ["a"]})
    out = tmp_path / "unpacked"
    with zipfile.ZipFile(io.BytesIO(await resp.read())) as zf:
        zf.extractall(out)

    done = await asyncio.to_thread(
        subprocess.run,
        ["sha256sum", "--strict", "-c", "checksums.txt"],
        cwd=out,
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout.count(": OK") == 2


async def test_archived_clip_is_taken_out_of_its_zip(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    archive = tmp_path / "blink_archive_2024-06.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Front Door/old.mp4", b"archived video")
    await _add(db, "old", tmp_path / "old.mp4", None)
    await db.mark_archived("old", str(archive))

    _, members = await _export(client, ["old"])

    (video,) = [n for n in members if n.startswith("videos/")]
    assert members[video] == b"archived video"


async def test_clips_that_cannot_be_included_are_listed(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    await _add(db, "good", tmp_path / "good.mp4")
    await _add(db, "gone", tmp_path / "gone.mp4", None)
    await _add(db, "damaged", tmp_path / "damaged.mp4", None)
    await db.mark_archived("damaged", str(broken))

    headers, members = await _export(client, ["good", "gone", "damaged", "<nobody>"])

    assert headers["X-Export-Clips"] == "1"
    assert json.loads(headers["X-Export-Left-Out"]) == {
        "no_file": 2,
        "not_found": 1,
    }
    report = _report(members)
    assert "Selected but not included" in report
    assert "clip &lt;nobody&gt;" in report
    assert "no longer in the library" in report
    assert "its video file is missing" in report


@pytest.mark.parametrize("fails_on", ["open", "read"])
async def test_video_that_fails_to_read_is_listed_not_half_written(
    client: TestClient,
    db: ClipDatabase,
    tmp_path: Path,
    fails_on: str,
) -> None:
    await _add(db, "good", tmp_path / "good.mp4")
    await _add(db, "bad", tmp_path / "bad.mp4", timestamp="2024-06-01T09:00:00+00:00")
    real = Path.open
    reads = {"n": 0}

    class _Failing(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            raise OSError("I/O error")

    def opened(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self.name == "bad.mp4":
            reads["n"] += 1
            # The first open is the check that the file can be opened at all.
            if reads["n"] > 1:
                if fails_on == "open":
                    raise OSError("vanished")
                return _Failing()
        return real(self, *args, **kwargs)

    with patch.object(Path, "open", opened):
        headers, members = await _export(client, ["good", "bad"])

    assert json.loads(headers["X-Export-Left-Out"]) == {"unreadable": 1}
    assert len([n for n in members if n.startswith("videos/")]) == 1
    assert "its video file could not be read" in _report(members)


async def test_nothing_readable_is_an_error_not_an_empty_package(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _add(db, "gone", tmp_path / "gone.mp4", None)
    resp = await client.post(_URL, json={"ids": ["gone"]})
    assert resp.status == 404


async def test_package_that_cannot_be_written_says_so(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _add(db, "c", tmp_path / "c.mp4")
    with patch.object(zipfile.ZipFile, "write", side_effect=OSError("disk full")):
        resp = await client.post(_URL, json={"ids": ["c"]})
    assert resp.status == 500
    assert "Could not write the ZIP" in await resp.text()


async def test_odd_file_names_and_suffixes_stay_safe(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _add(db, "odd", tmp_path / "we ird\\name", camera="..")
    _, members = await _export(client, ["odd"])
    (video,) = [n for n in members if n.startswith("videos/")]
    assert video.endswith("_unknown.mp4")
    assert video.count("/") == 1


# ---------------------------------------------------------------------------
# Only what was asked for
# ---------------------------------------------------------------------------


async def _personal(db: ClipDatabase, tmp_path: Path) -> None:
    """A clip with a name in everything the add-on wrote about it."""
    await db.add_face_enrollment("Alice", [1.0, 0.0])
    await _add(db, "c", tmp_path / "c.mp4")
    await _analyze(db, "c", summary="Alice and Bob unlocked the door.", names="Bob")
    await _event(
        db, "c", "A person reached Alice's car.", start_offset=2.0, end_offset=7.0
    )
    await db.set_tags("c", ["alice was here", "delivery"])


@pytest.mark.parametrize("flags", [{}, {"include_ai": "yes", "include_names": 1}])
async def test_descriptions_and_names_are_off_unless_ticked(
    client: TestClient, db: ClipDatabase, tmp_path: Path, flags: dict[str, Any]
) -> None:
    await _personal(db, tmp_path)

    _, members = await _export(client, ["c"], **flags)
    report = _report(members)

    assert "unlocked the door" not in report
    assert "Automatic description" not in report
    assert "alice" not in report.lower()
    assert "Bob" not in report
    assert "Recognized by face recognition" not in report
    assert "a household member&#x27;s car" in report
    assert "a household member was here, delivery" in report
    assert "have been replaced with" in report
    assert "0:02 to 0:07" in report
    assert "Zone entered" in report


async def test_ticked_description_is_labelled_automatic_and_still_nameless(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _personal(db, tmp_path)

    _, members = await _export(client, ["c"], include_ai=True)
    report = _report(members)

    assert "Automatic description, written by an AI model. It can be wrong." in report
    # Bob is not enrolled any more, but the clip recorded recognizing them.
    assert "a household member and a household member unlocked the door." in report
    assert "flagged as suspicious" in report
    assert "75%" in report
    assert "test-model" in report


async def test_ticked_names_are_shown(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _personal(db, tmp_path)

    _, members = await _export(client, ["c"], include_ai=True, include_names=True)
    report = _report(members)

    assert "Alice and Bob unlocked the door." in report
    assert "Recognized by face recognition</dt><dd>Bob</dd>" in report
    assert "have been replaced with" not in report


async def test_clip_with_nothing_stored_says_so(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _add(db, "c", tmp_path / "c.mp4", duration=0)

    _, members = await _export(client, ["c"], include_ai=True)
    report = _report(members)

    assert "No automatic description is stored for this clip." in report
    assert "No security events are stored for this clip." in report
    assert "not recorded" in report


async def test_every_stored_text_and_the_note_are_escaped(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    attack = "<script>alert(1)</script>"
    await _add(db, "c", tmp_path / "c.mp4", camera=attack)
    await _analyze(db, "c", summary=attack)
    await _event(db, "c", attack)
    await db.set_tags("c", [attack])

    _, members = await _export(client, ["c"], include_ai=True, note=f"  {attack}\n2nd ")
    report = _report(members)

    assert "<script" not in report
    assert html.escape(attack) in report
    assert (
        f'Notes from the owner</h2><p class="pre">{html.escape(attack)}\n2nd</p>'
        in report
    )
    assert "default-src 'none'" in report


async def test_note_is_refused_when_too_long_or_not_text(
    client: TestClient,
) -> None:
    limit = evidence_export.MAX_NOTE_CHARS
    resp = await client.post(_URL, json={"ids": ["x"], "note": "n" * (limit + 1)})
    assert resp.status == 400
    assert f"{limit} characters" in await resp.text()
    resp = await client.post(_URL, json={"ids": ["x"], "note": 5})
    assert resp.status == 400


@pytest.mark.parametrize("body", [{}, {"ids": []}, {"ids": "abc"}, []])
async def test_request_needs_a_list_of_ids(client: TestClient, body: Any) -> None:
    resp = await client.post(_URL, json=body)
    assert resp.status == 400


async def test_more_clips_than_a_zip_holds_is_refused(client: TestClient) -> None:
    resp = await client.post(_URL, json={"ids": [str(n) for n in range(101)]})
    assert resp.status == 400
    assert "101 are selected" in await resp.text()


def test_the_access_token_does_not_open_it() -> None:
    assert ("POST", _URL) not in access_control.TOKEN_ROUTES


# ---------------------------------------------------------------------------
# Stills and times
# ---------------------------------------------------------------------------


async def test_still_is_taken_where_the_most_prominent_person_was_seen(
    client: TestClient, db: ClipDatabase, tmp_path: Path, stills: Any
) -> None:
    at, sampled = stills
    await _add(db, "c", tmp_path / "c.mp4")
    await db.save_detected_objects(
        "c",
        [
            DetectedObject("car", 0.9, (0, 0, 600, 300), None, 1),
            DetectedObject("person", 0.9, (10, 10, 100, 200), None, 3),
        ],
        times=[0.0, 2.0, 4.0, 6.0],
        frame_size=(640.0, 360.0),
    )

    _, members = await _export(client, ["c"])

    (call,) = at.await_args_list
    assert call.args[1] == 6.0
    assert call.kwargs == {"width": None}
    sampled.assert_not_awaited()
    assert "about 0:06 into the video" in _report(members)


async def test_still_falls_back_to_the_frame_with_the_most_motion(
    client: TestClient, db: ClipDatabase, tmp_path: Path, stills: Any
) -> None:
    at, sampled = stills
    sampled.return_value = [b"a", b"b", b"c"]
    await _add(db, "c", tmp_path / "c.mp4")

    with patch.object(evidence_export, "busiest_frame", return_value=b"c"):
        _, members = await _export(client, ["c"])

    assert at.await_args_list[-1].args[1] == 2.0
    (still,) = [n for n in members if n.startswith("keyframes/")]
    assert members[still] == _STILL


async def test_sampled_frame_is_used_when_the_full_one_cannot_be_taken(
    client: TestClient, db: ClipDatabase, tmp_path: Path, stills: Any
) -> None:
    at, sampled = stills
    at.return_value = None
    sampled.return_value = [b"only"]
    await _add(db, "c", tmp_path / "c.mp4")
    await db.save_detected_objects(
        "c",
        [DetectedObject("person", 0.9, (10, 10, 100, 200), None, 3)],
        times=[0.0, 2.0, 4.0, 6.0],
        frame_size=(640.0, 360.0),
    )

    _, members = await _export(client, ["c"])

    (still,) = [n for n in members if n.startswith("keyframes/")]
    assert members[still] == b"only"


async def test_video_no_still_can_be_taken_from_is_still_included(
    client: TestClient, db: ClipDatabase, tmp_path: Path, stills: Any
) -> None:
    await _add(db, "c", tmp_path / "c.mp4")

    _, members = await _export(client, ["c"])

    assert not [n for n in members if n.startswith("keyframes/")]
    assert "No still could be taken from this video." in _report(members)


async def test_time_read_from_the_file_is_said_to_be(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    clip_id = f"{IMPORTED_CLIP_ID_PREFIX}abc"
    await _add(db, clip_id, tmp_path / "c.mp4", timestamp="2024-06-01T08:00:00")

    _, members = await _export(client, [clip_id])
    report = _report(members)

    assert "Read from the video file on the recording device, not from Blink" in report
    # A time with no offset is UTC, as every stored time is.
    assert "2024-06-01 08:00:00 UTC" in report


async def test_clip_with_no_usable_time_is_shown_as_stored(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    await _add(db, "bad", tmp_path / "bad.mp4", timestamp="yesterday")
    await _add(db, "good", tmp_path / "good.mp4")

    _, members = await _export(client, ["bad", "good"])

    videos = sorted(n for n in members if n.startswith("videos/"))
    assert videos[1].startswith("videos/002_unknown-time_")
    assert "yesterday" in _report(members)


def test_local_time_carries_its_offset() -> None:
    local, utc = evidence_export._times(
        datetime.fromisoformat("2024-06-01T08:00:00+00:00")
    )
    assert local[19] in "+-"
    assert utc == "2024-06-01 08:00:00 UTC"


@pytest.fixture
def numbered_zone(monkeypatch: pytest.MonkeyPatch) -> Any:
    """A time zone that has a number where others have a name."""
    monkeypatch.setenv("TZ", "America/Sao_Paulo")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_a_zone_with_no_name_is_not_repeated_after_the_offset(
    numbered_zone: None,
) -> None:
    local, _ = evidence_export._times(
        datetime.fromisoformat("2024-06-01T08:00:00+00:00")
    )
    assert local == "2024-06-01 05:00:00-03:00"


async def test_clip_with_no_stored_trigger_has_no_recorded_by_line(
    client: TestClient, db: ClipDatabase, tmp_path: Path
) -> None:
    video = tmp_path / "c.mp4"
    video.write_bytes(b"video")
    await db.add_clip(
        {
            "id": "c",
            "camera": "Front Door",
            "path": str(video),
            "timestamp": "2024-06-01T08:00:00+00:00",
            "size_bytes": 5,
            "duration": 12,
            "source": "",
            "network_id": 1,
        }
    )

    _, members = await _export(client, ["c"])

    assert "Recorded by" not in _report(members)


@pytest.mark.parametrize(
    ("tags", "expected"),
    [(None, []), ("not json", []), ('{"a": 1}', []), (["x"], ["x"]), ('["y"]', ["y"])],
)
def test_tags_in_any_stored_form(tags: Any, expected: list[str]) -> None:
    assert evidence_export._tags({"tags": tags}, []) == expected


def test_report_without_a_still_or_events_renders() -> None:
    report = render_report(
        Report(
            version="1",
            made_local="now",
            made_utc="now",
            clips=[ReportClip(1, "c", "Cam", "l", "u", "o", "v", "s", trigger="new")],
        )
    )
    assert "<dt>Recorded by</dt><dd>new</dd>" in report
    assert offset_text(-1) == "0:00"
    assert offset_text(75.4) == "1:15"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
async def test_still_from_a_real_video_keeps_its_own_size(tmp_path: Path) -> None:
    video = tmp_path / "real.mp4"
    await asyncio.to_thread(
        subprocess.run,
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i"]
        + ["testsrc=size=800x450:rate=5:duration=2", str(video)],
        check=True,
    )

    frame = await extract_frame_at(str(video), 1.0, width=None)

    assert frame is not None
    with Image.open(io.BytesIO(frame)) as still:
        size = still.size
    assert size == (800, 450)
