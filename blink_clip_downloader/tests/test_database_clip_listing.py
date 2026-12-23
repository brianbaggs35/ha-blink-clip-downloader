"""Paging and text filters of ``ClipDatabase.get_clips`` (BCD-163)."""

from __future__ import annotations

from typing import Any

import pytest

from blink_downloader.database import ClipDatabase, ClipFilters

_ARCHIVE = "/archives/2024-06.zip"

# Sorts whose key can be equal for many clips. Each entry turns a clip into the
# tuple its page order has to follow, ascending.
_EARLY = "2024-06-01T08:00:00+00:00"
_LATE = "2024-06-02T08:00:00+00:00"


def _newest_first(clip: dict[str, Any]) -> tuple[bool, str]:
    return clip["timestamp"] != _LATE, clip["id"]


_EXPECTED_ORDER = {
    "newest": _newest_first,
    "oldest": lambda c: (c["timestamp"] != _EARLY, c["id"]),
    "camera": _newest_first,
    "size": _newest_first,
    "duration": _newest_first,
}


async def _add(db: ClipDatabase, clip_id: str, **values: Any) -> None:
    clip = {
        "id": clip_id,
        "camera": "Front Door",
        "path": f"/share/blink-clips/{clip_id}.mp4",
        "timestamp": _EARLY,
        "size_bytes": 1024,
        "duration": 5,
    }
    await db.add_clip(clip | values)


async def _add_tied_clips(db: ClipDatabase) -> list[dict[str, Any]]:
    """100 clips that share camera, size and duration, and one of two times.

    Inserted out of id order, so that the order rows happen to sit in the
    table is never the order a page is expected in.
    """
    clips = []
    for n in range(100):
        clip = {
            "id": f"clip-{(n * 37) % 100:03d}",
            "timestamp": _LATE if n % 2 else _EARLY,
        }
        await _add(db, clip["id"], timestamp=clip["timestamp"])
        clips.append(clip)
    return clips


@pytest.mark.parametrize("sort", sorted(_EXPECTED_ORDER))
async def test_pages_of_tied_clips_hold_every_clip_once(
    db: ClipDatabase, sort: str
) -> None:
    clips = await _add_tied_clips(db)

    seen = []
    for offset in range(0, 100, 7):
        page = await db.get_clips(sort=sort, limit=7, offset=offset)
        seen += [c["id"] for c in page]

    assert seen == [c["id"] for c in sorted(clips, key=_EXPECTED_ORDER[sort])]


async def test_archive_pages_of_tied_clips_hold_every_clip_once(
    db: ClipDatabase,
) -> None:
    clips = await _add_tied_clips(db)
    for clip in clips:
        await db.mark_archived(clip["id"], _ARCHIVE)

    seen = []
    for offset in range(0, 100, 7):
        page = await db.get_archive_clips(_ARCHIVE, limit=7, offset=offset)
        seen += [c["id"] for c in page["items"]]

    assert seen == [c["id"] for c in sorted(clips, key=_newest_first)]


@pytest.mark.parametrize(
    ("search", "expected"),
    [
        # Also read as the words "front door", which is how the stored
        # descriptions are searched.
        ("front_door", {"underscore", "space"}),
        # Part of a name is matched as typed: "_" stands only for itself.
        ("nt_do", {"underscore"}),
        ("_", {"underscore"}),
        ("%", {"percent"}),
        ("\\", {"backslash"}),
        ("100%", {"percent"}),
        ("front", {"underscore", "space"}),
    ],
)
async def test_search_takes_wildcard_characters_literally(
    db: ClipDatabase, search: str, expected: set[str]
) -> None:
    await _add(db, "underscore", camera="front_door")
    await _add(db, "space", camera="Front Door")
    await _add(db, "percent", camera="100% Garage")
    await _add(db, "backslash", camera="Shed\\Gate")

    found = await db.get_clips(ClipFilters(search=search))

    assert {c["id"] for c in found} == expected


@pytest.mark.parametrize(
    "tag",
    ["a_b", "50%", "a\\b", 'the "good" one', "café"],
)
async def test_tag_filter_matches_the_tag_as_written(
    db: ClipDatabase, tag: str
) -> None:
    # What each tag would also match, were any of it read as a pattern.
    for clip_id, other in enumerate(["axb", "500", "ab", "the good one", "cafe"]):
        await _add(db, f"other-{clip_id}")
        await db.set_tags(f"other-{clip_id}", [other])
    await _add(db, "wanted")
    await db.set_tags("wanted", ["first", tag])

    found = await db.get_clips(ClipFilters(tag=tag))

    assert [c["id"] for c in found] == ["wanted"]
