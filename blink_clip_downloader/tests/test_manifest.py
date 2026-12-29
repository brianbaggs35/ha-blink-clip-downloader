"""Tests for blink_downloader.manifest."""

from __future__ import annotations

from pathlib import Path

from blink_downloader.manifest import ClipManifest


def make_manifest(tmp_path: Path) -> ClipManifest:
    return ClipManifest(tmp_path / "manifest.json")


def test_append_and_read(tmp_path):
    m = make_manifest(tmp_path)
    m.append({"id": "1", "camera": "Front Door"})
    records = m.read_all()
    assert len(records) == 1
    assert records[0]["id"] == "1"
    assert records[0]["camera"] == "Front Door"
    assert "recorded_at" in records[0]


def test_multiple_appends(tmp_path):
    m = make_manifest(tmp_path)
    for i in range(5):
        m.append({"id": str(i)})
    assert m.count() == 5


def test_read_empty_when_no_file(tmp_path):
    m = make_manifest(tmp_path)
    assert m.read_all() == []
    assert m.count() == 0


def test_append_is_idempotent_on_repeat(tmp_path):
    m = make_manifest(tmp_path)
    m.append({"id": "dup"})
    m.append({"id": "dup"})
    # Manifest does not deduplicate — that's the caller's job.
    assert m.count() == 2


def test_corrupt_line_is_skipped(tmp_path):
    f = tmp_path / "manifest.json"
    f.write_text('{"id":"ok"}\nNOT_JSON\n{"id":"also_ok"}\n')
    m = ClipManifest(f)
    records = m.read_all()
    assert len(records) == 2
    assert records[0]["id"] == "ok"
    assert records[1]["id"] == "also_ok"


def test_blank_line_is_skipped(tmp_path):
    f = tmp_path / "manifest.json"
    f.write_text('{"id":"ok"}\n\n{"id":"also_ok"}\n')
    m = ClipManifest(f)
    records = m.read_all()
    assert len(records) == 2
    assert records[0]["id"] == "ok"
    assert records[1]["id"] == "also_ok"


def test_append_adds_recorded_at(tmp_path):
    m = make_manifest(tmp_path)
    m.append({"id": "x"})
    record = m.read_all()[0]
    # recorded_at should be a valid ISO datetime string
    from datetime import datetime

    dt = datetime.fromisoformat(record["recorded_at"])
    assert dt is not None


def test_append_oserror_is_logged(tmp_path):
    """When the manifest file cannot be written, OSError is caught and logged."""
    from unittest.mock import patch

    m = ClipManifest(tmp_path / "manifest.json")
    # Path.open() is used internally, so patch that (not builtins.open).
    with patch.object(Path, "open", side_effect=OSError("disk full")):
        m.append({"id": "x"})  # must not raise


def _listed(manifest: ClipManifest, tmp_path: Path, clip_id: str, video: bool) -> None:
    path = tmp_path / f"{clip_id}.mp4"
    if video:
        path.write_bytes(b"video")
    manifest.append({"id": clip_id, "path": str(path)})


def _ids(manifest: ClipManifest) -> list[str]:
    return [r["id"] for r in manifest.read_all() if isinstance(r, dict)]


def test_gone_means_no_record_and_no_video(tmp_path):
    m = make_manifest(tmp_path)
    _listed(m, tmp_path, "recorded", video=False)
    _listed(m, tmp_path, "same-path", video=False)
    _listed(m, tmp_path, "on-disk", video=True)
    _listed(m, tmp_path, "deleted", video=False)
    m.append({"id": "no-path"})
    with (tmp_path / "manifest.json").open("a", encoding="utf-8") as fh:
        fh.write("not json\n[1]\n")

    gone = m.find_gone({"recorded"}, {str(tmp_path / "same-path.mp4")})

    removed = m.remove(gone)
    assert removed == 1
    assert _ids(m) == ["recorded", "same-path", "on-disk", "no-path"]
    # Damaged lines are left as they are.
    assert "not json\n[1]\n" in (tmp_path / "manifest.json").read_text()


def test_without_a_library_missing_storage_removes_nothing(tmp_path):
    m = make_manifest(tmp_path)
    _listed(m, tmp_path, "a", video=False)
    _listed(m, tmp_path, "b", video=False)

    assert m.find_gone(None, set()) == set()

    _listed(m, tmp_path, "c", video=True)
    removed = m.remove(m.find_gone(None, set()))
    assert removed == 2
    assert _ids(m) == ["c"]


def test_an_empty_library_with_missing_storage_removes_nothing(tmp_path):
    """A new database with the video share offline (BCD-295)."""
    m = make_manifest(tmp_path)
    _listed(m, tmp_path, "a", video=False)
    _listed(m, tmp_path, "b", video=False)

    assert m.find_gone(set(), set()) == set()

    _listed(m, tmp_path, "c", video=True)
    removed = m.remove(m.find_gone(set(), set()))
    assert removed == 2
    assert _ids(m) == ["c"]


def test_an_entry_added_while_looking_is_kept(tmp_path):
    m = make_manifest(tmp_path)
    _listed(m, tmp_path, "deleted", video=False)
    gone = m.find_gone({"other"}, set())
    _listed(m, tmp_path, "new", video=False)

    removed = m.remove(gone)
    assert removed == 1
    assert _ids(m) == ["new"]


def test_nothing_to_remove_leaves_the_file_alone(tmp_path):
    m = make_manifest(tmp_path)
    assert m.find_gone(set(), set()) == set()
    removed = m.remove(set())
    assert removed == 0
    removed = m.remove({b"never there"})
    assert removed == 0
    assert not (tmp_path / "manifest.json").exists()
