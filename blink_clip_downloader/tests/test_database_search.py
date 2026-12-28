"""The Library's search over stored descriptions, objects, events and tags."""

from __future__ import annotations

import time
from typing import Any

import pytest

from blink_downloader.database import _MIGRATIONS, ClipDatabase, ClipFilters
from blink_downloader.database.search import (
    MAX_SEARCH_CHARS,
    SEARCH_SCHEMA,
    choose_snippet,
    clean_search,
    mark_cuts,
    split_hits,
)
from blink_downloader.security.events import (
    SecurityEvent,
    SecurityEventType,
    Severity,
)
from blink_downloader.vision.detection import DetectedObject


async def _clip(
    db: ClipDatabase, clip_id: str, camera: str = "Front Door", day: int = 1
) -> None:
    await db.add_clip(
        {
            "id": clip_id,
            "camera": camera,
            "path": f"/media/{clip_id}.mp4",
            "timestamp": f"2026-12-{day:02d}T08:00:00+00:00",
        }
    )


async def _analyze(
    db: ClipDatabase, clip_id: str, summary: str, at: str = "2026-12-01T08:01:00"
) -> None:
    await db.add_analysis_result(
        {
            "clip_id": clip_id,
            "camera": "Front Door",
            "model": "m",
            "summary": summary,
            "analyzed_at": at,
        }
    )


def _object(label: str) -> DetectedObject:
    return DetectedObject(label, 0.9, (0.0, 0.0, 1.0, 1.0), 1, 0)


def _event(event_type: SecurityEventType) -> SecurityEvent:
    return SecurityEvent(event_type, Severity.ROUTINE, 0.9, "detail")


async def _found(db: ClipDatabase, text: str, **kwargs: Any) -> list[str]:
    return [c["id"] for c in await db.get_clips(ClipFilters(search=text), **kwargs)]


async def _execute(db: ClipDatabase, sql: str, *args: Any) -> None:
    assert db._pool is not None
    await db._pool.execute(sql, *args)


# ---------------------------------------------------------------------------
# The user's own note
# ---------------------------------------------------------------------------


async def test_a_note_is_searched_and_quoted(db: ClipDatabase) -> None:
    await _clip(db, "noted")
    await _analyze(db, "noted", "A person walks past the gate.")
    assert await db.set_note("noted", "The neighbour returning our ladder")

    clips = await db.get_clips(ClipFilters(search="ladders"))
    assert [c["id"] for c in clips] == ["noted"]
    assert clips[0]["note"] == "The neighbour returning our ladder"
    snippet = clips[0]["search_snippet"]
    assert "".join(p["text"] for p in snippet).startswith("Note: The neighbour")
    assert [p["text"] for p in snippet if p["hit"]] == ["ladder"]

    # A word of the description still quotes the description.
    by_summary = await db.get_clips(ClipFilters(search="gate"), sort="relevance")
    assert "".join(p["text"] for p in by_summary[0]["search_snippet"]).startswith(
        "A person"
    )


async def test_a_changed_or_removed_note_is_no_longer_found(db: ClipDatabase) -> None:
    await _clip(db, "noted")
    await db.set_note("noted", "ladder")
    await db.set_note("noted", "wheelbarrow")
    assert await _found(db, "ladder") == []
    assert await _found(db, "wheelbarrow") == ["noted"]
    await db.set_note("noted", "")
    assert await _found(db, "wheelbarrow") == []
    assert not await db.set_note("no-such-clip", "hello")


async def test_a_note_cannot_be_set_without_a_database() -> None:
    assert not await ClipDatabase("postgresql://unused").set_note("c1", "hi")


async def test_a_tag_change_keeps_the_note_searchable(db: ClipDatabase) -> None:
    await _clip(db, "noted")
    await db.set_note("noted", "ladder")
    await db.set_tags("noted", ["porch"])
    assert await _found(db, "ladder porch") == ["noted"]


async def test_a_note_is_added_to_a_row_rebuilt_at_start(db: ClipDatabase) -> None:
    await _clip(db, "noted")
    await db.set_note("noted", "ladder")
    await _execute(db, "DELETE FROM clip_search")
    await _execute(db, SEARCH_SCHEMA)
    assert await _found(db, "ladder") == ["noted"]


async def test_the_note_column_is_added_to_an_older_library(db: ClipDatabase) -> None:
    await _clip(db, "old")
    await _execute(db, "DROP TRIGGER clip_search_clip ON clips")
    await _execute(db, "ALTER TABLE clips DROP COLUMN note")
    await _execute(db, _MIGRATIONS)
    await _execute(db, SEARCH_SCHEMA)
    clip = await db.get_clip("old")
    assert clip is not None
    assert clip["note"] == ""
    await db.set_note("old", "ladder")
    assert await _found(db, "ladder") == ["old"]


# ---------------------------------------------------------------------------
# What is searched
# ---------------------------------------------------------------------------


async def test_a_word_in_the_summary_or_a_detected_label_finds_the_clip(
    db: ClipDatabase,
) -> None:
    await _clip(db, "described")
    await _analyze(db, "described", "A courier leaves two packages on the porch.")
    await _clip(db, "detected", day=2)
    await db.save_detected_objects("detected", [_object("package")])
    await _clip(db, "neither", day=3)

    # Plurals match either way, and the newest comes first.
    assert await _found(db, "package") == ["detected", "described"]
    assert await _found(db, "packages") == ["detected", "described"]


async def test_events_tags_camera_names_and_ids_are_searched(
    db: ClipDatabase,
) -> None:
    await _clip(db, "abc123", camera="Driveway")
    await db.save_security_events(
        "abc123", "Driveway", [_event(SecurityEventType.GLASS_BREAK_HEARD)]
    )
    await db.set_tags("abc123", ["delivery", "Café"])

    for text in (
        "glass break",
        "delivery",
        "café",
        "driveway",
        # Part of a camera name or clip id still works.
        "rivew",
        "bc12",
    ):
        assert await _found(db, text) == ["abc123"], text
    assert await _found(db, "garage") == []


async def test_every_word_must_match_and_quotes_match_a_phrase(
    db: ClipDatabase,
) -> None:
    await _clip(db, "van", camera="Driveway")
    await _analyze(db, "van", "A white van stops and a driver walks to the gate.")
    await _clip(db, "car", camera="Driveway", day=2)
    await _analyze(db, "car", "A white car passes a parked van.")

    assert await _found(db, "white van") == ["car", "van"]
    assert await _found(db, '"white van"') == ["van"]
    assert await _found(db, "white bicycle") == []
    # The words may be split between the camera name and the description.
    assert await _found(db, "driveway driver") == ["van"]
    assert await _found(db, "van -driver") == ["car"]
    assert await _found(db, "bicycle or gate") == ["van"]


async def test_only_the_latest_analysis_is_searched(db: ClipDatabase) -> None:
    await _clip(db, "c1")
    await _analyze(db, "c1", "A package is left.", at="2026-12-01T08:01:00")
    await _analyze(db, "c1", "A cat walks by.", at="2026-12-02T08:01:00")

    assert await _found(db, "package") == []
    assert await _found(db, "cat") == ["c1"]

    # Removing the newer one brings the older one back.
    await _execute(db, "DELETE FROM analysis_results WHERE summary LIKE '%cat%'")
    assert await _found(db, "package") == ["c1"]


async def test_reanalysis_replaces_the_objects_and_events_searched(
    db: ClipDatabase,
) -> None:
    await _clip(db, "c1")
    await db.save_detected_objects("c1", [_object("dog"), _object("dog")])
    await db.save_security_events(
        "c1", "Front Door", [_event(SecurityEventType.GLASS_BREAK_HEARD)]
    )
    await db.save_detected_objects("c1", [_object("bicycle")])
    await db.save_security_events("c1", "Front Door", [])

    assert await _found(db, "bicycle") == ["c1"]
    assert await _found(db, "dog") == []
    assert await _found(db, "glass") == []


async def test_a_deleted_clip_leaves_nothing_behind(db: ClipDatabase) -> None:
    await _clip(db, "c1")
    await _analyze(db, "c1", "A package is left.")
    await db.save_detected_objects("c1", [_object("person")])
    await db.save_security_events(
        "c1", "Front Door", [_event(SecurityEventType.GLASS_BREAK_HEARD)]
    )

    assert await db.delete_clip("c1")

    assert db._pool is not None
    assert await db._pool.fetchval("SELECT COUNT(*) FROM clip_search") == 0


async def test_clips_stored_before_the_search_existed_are_added_at_start(
    db: ClipDatabase,
) -> None:
    """An upgrade: the library is there, the search table is not."""
    await _execute(
        db,
        "DROP TABLE clip_search; DROP FUNCTION clip_search_heading, clip_search_clip, "
        "clip_search_summary, clip_search_add_object, clip_search_drop_objects, "
        "clip_search_add_event, clip_search_drop_events CASCADE",
    )
    await _clip(db, "old")
    await _analyze(db, "old", "A courier rings.", at="2026-12-01T08:01:00")
    await _analyze(db, "old", "A courier leaves a package.", at="2026-12-02T08:01:00")
    await db.save_detected_objects("old", [_object("truck")])
    await db.save_security_events(
        "old", "Front Door", [_event(SecurityEventType.GLASS_BREAK_HEARD)]
    )
    # A tags value that is not a JSON list must not stop the add-on starting.
    await _clip(db, "odd", day=2)
    await _execute(db, "UPDATE clips SET tags = 'holiday' WHERE id = 'odd'")

    await db.close()
    await db.init()
    # A second start changes nothing.
    await db.close()
    await db.init()

    assert await _found(db, "package") == ["old"]
    assert await _found(db, "truck") == ["old"]
    assert await _found(db, "glass") == ["old"]
    assert await _found(db, "rings") == []
    assert await _found(db, "holiday") == ["odd"]


async def test_a_very_long_description_is_stored_and_searched(
    db: ClipDatabase,
) -> None:
    """A tsvector is limited in size; saving an analysis must not fail."""
    await _clip(db, "c1")
    await _analyze(db, "c1", "package " + " ".join(f"w{n}" for n in range(200_000)))

    assert await _found(db, "package") == ["c1"]


# ---------------------------------------------------------------------------
# Odd input, sorting, filters and pages
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sort", ["newest", "relevance"])
@pytest.mark.parametrize(
    "text",
    [
        '"',
        '""',
        "&",
        "%",
        "_",
        "\\",
        "'); DROP TABLE clips; --",
        "a & b | !c <-> (d):*",
        "-",
        "or",
        "the",
        "a\x00b",
        "\ud800",
        "word " * 20_000,
        "x" * 100_000,
        "日本語 🚗",
    ],
)
async def test_odd_input_is_never_an_error(
    db: ClipDatabase, text: str, sort: str
) -> None:
    await _clip(db, "c1")
    await _analyze(db, "c1", "Nothing unusual.")

    assert isinstance(await _found(db, text, sort=sort), list)
    assert await _found(db, "unusual") == ["c1"]


def test_clean_search_bounds_and_strips_what_postgresql_cannot_hold() -> None:
    assert clean_search(None) == ""
    assert clean_search("  van\x00 ") == "van"
    assert clean_search("a\ud800") == "a?"
    assert len(clean_search("x" * 10_000)) == MAX_SEARCH_CHARS


async def test_a_blank_search_lists_everything(db: ClipDatabase) -> None:
    await _clip(db, "c1")

    clips = await db.get_clips(ClipFilters(search="   "), sort="relevance")

    assert [c["id"] for c in clips] == ["c1"]
    assert "search_snippet" not in clips[0]


async def test_relevance_puts_the_best_match_first(db: ClipDatabase) -> None:
    await _clip(db, "much", day=1)
    await _analyze(db, "much", "A package, then another package, and a third package.")
    await _clip(db, "once", day=2)
    await _analyze(db, "once", "Someone walks past a package and a long hedge.")
    await _clip(db, "named", camera="Package Room", day=3)

    assert await _found(db, "package", sort="newest") == ["named", "once", "much"]
    assert await _found(db, "package", sort="relevance") == ["named", "much", "once"]
    # Matched only by part of its id: listed, after anything the words found.
    assert await _found(db, "uc", sort="relevance") == ["much"]


async def test_relevance_without_a_search_is_newest_first(db: ClipDatabase) -> None:
    await _clip(db, "older", day=1)
    await _clip(db, "newer", day=2)

    clips = await db.get_clips(sort="relevance")

    assert [c["id"] for c in clips] == ["newer", "older"]


@pytest.mark.parametrize("sort", ["newest", "relevance"])
async def test_search_works_with_filters_and_pages(db: ClipDatabase, sort: str) -> None:
    for day in range(1, 8):
        clip_id = f"c{day}"
        await _clip(db, clip_id, camera="Driveway" if day % 2 else "Garage", day=day)
        await _analyze(db, clip_id, "A package is left.")
    await db.star_clip("c3", True)

    filters = ClipFilters(search="package", camera="Driveway")
    pages = [
        [c["id"] for c in await db.get_clips(filters, sort=sort, limit=3, offset=n)]
        for n in (0, 3)
    ]
    assert sorted(pages[0] + pages[1]) == ["c1", "c3", "c5", "c7"]
    starred = ClipFilters(
        search="package", starred=True, since="2026-12-02T00:00:00+00:00"
    )
    assert [c["id"] for c in await db.get_clips(starred, sort=sort)] == ["c3"]
    # The listing carries the clip's columns, not the search table's.
    clip = (await db.get_clips(starred, sort=sort))[0]
    assert "summary" not in clip
    assert "document" not in clip


# ---------------------------------------------------------------------------
# The snippet on a result card
# ---------------------------------------------------------------------------


def _marked(snippet: list[dict[str, Any]]) -> list[str]:
    return [p["text"] for p in snippet if p["hit"]]


def _text(snippet: list[dict[str, Any]]) -> str:
    return "".join(p["text"] for p in snippet)


async def _snippet(db: ClipDatabase, text: str) -> list[dict[str, Any]]:
    clips = await db.get_clips(ClipFilters(search=text))
    return clips[0]["search_snippet"]


async def test_the_snippet_quotes_the_description_and_marks_the_words(
    db: ClipDatabase,
) -> None:
    await _clip(db, "c1", camera="Driveway")
    await _analyze(db, "c1", "A courier leaves two packages on the porch.")

    snippet = await _snippet(db, "package courier")

    assert _text(snippet) == "A courier leaves two packages on the porch"
    assert _marked(snippet) == ["courier", "packages"]
    # A word found only in the camera name does not stop the others being marked.
    assert _marked(await _snippet(db, "driveway package")) == ["packages"]


async def test_the_snippet_of_a_long_description_is_the_part_that_matched(
    db: ClipDatabase,
) -> None:
    await _clip(db, "c1")
    filler = "Leaves move in the wind across the yard. " * 20
    await _analyze(db, "c1", f"{filler}A courier brings a parcel. {filler}")

    snippet = await _snippet(db, "parcel")

    assert _marked(snippet) == ["parcel"]
    assert _text(snippet).startswith("… ")
    assert _text(snippet).endswith(" …")
    assert len(_text(snippet)) < 250


async def test_the_snippet_says_what_was_detected(db: ClipDatabase) -> None:
    await _clip(db, "c1")
    await _analyze(db, "c1", "Someone waits outside.")
    await db.save_detected_objects("c1", [_object("dog")])

    snippet = await _snippet(db, "dog")

    assert _text(snippet) == "Detected: dog"
    assert _marked(snippet) == ["dog"]


async def test_the_snippet_of_a_match_on_the_name_alone(db: ClipDatabase) -> None:
    await _clip(db, "c1", camera="Driveway")
    assert await _snippet(db, "driveway") == []

    await _analyze(db, "c1", "A cat sits.")
    snippet = await _snippet(db, "driveway")
    assert _text(snippet).startswith("A cat sits")
    assert _marked(snippet) == []


async def test_stored_text_is_returned_as_text_and_cannot_mark_itself(
    db: ClipDatabase,
) -> None:
    await _clip(db, "c1")
    await _analyze(db, "c1", "A \x02<img src=x onerror=alert(1)>\x03 package\nhere.")

    snippet = await _snippet(db, "package")

    assert _marked(snippet) == ["package"]
    assert "\x02" not in _text(snippet)
    assert "\x03" not in _text(snippet)
    assert "\n" not in _text(snippet)


def test_split_hits_keeps_the_spaces_between_pieces() -> None:
    assert split_hits("\x02a\x03 and \x02b\x03\n c") == [
        {"text": "a", "hit": True},
        {"text": " and ", "hit": False},
        {"text": "b", "hit": True},
        {"text": " c", "hit": False},
    ]
    assert split_hits("") == []
    assert choose_snippet("", "", "") == []


def test_mark_cuts_leaves_a_whole_sentence_alone() -> None:
    assert mark_cuts("A \x02cat\x03 sits", "A cat sits.") == "A \x02cat\x03 sits"
    assert mark_cuts("", "A cat sits.") == ""


# ---------------------------------------------------------------------------
# Speed
# ---------------------------------------------------------------------------

_MANY_CLIPS = """
INSERT INTO clips (id, camera, timestamp, file_path, downloaded_at)
SELECT 'b' || n, (ARRAY['Front Door','Driveway','Back Yard','Garage'])[1 + n % 4],
    to_char(TIMESTAMP '2025-01-01' + n * INTERVAL '10 minutes',
            'YYYY-MM-DD"T"HH24:MI:SS"+00:00"'),
    '/media/b' || n, ''
FROM generate_series(1, 50000) n;
INSERT INTO analysis_results (clip_id, camera, model, summary, analyzed_at)
SELECT 'b' || n, 'x', 'm',
    (ARRAY[
        'A person walks up the driveway carrying a grocery bag and rings the bell.',
        'A white van stops at the kerb and a driver walks to the gate.',
        'Leaves move in the wind across the yard while a cat sits on the fence.',
        'A car passes slowly on the street and nobody approaches the house.',
        'A courier sets a package down by the front door and leaves.'
    ])[1 + n % 5] || CASE WHEN n % 5000 = 0 THEN ' A unicycle appears.' ELSE '' END,
    '2025-01-01'
FROM generate_series(1, 50000) n;
INSERT INTO detected_objects (clip_id, label)
SELECT 'b' || n, (ARRAY['person','car','cat','truck','dog'])[1 + n % 5]
FROM generate_series(1, 50000) n;
ANALYZE clips, analysis_results, clip_search;
"""


async def test_searching_50000_clips_takes_under_300_ms(db: ClipDatabase) -> None:
    await _execute(db, _MANY_CLIPS)

    slow = []
    for text in ("unicycle", "package", "white van", "front door", "nothingatall"):
        for sort in ("newest", "relevance"):
            took = []
            for _ in range(3):
                started = time.perf_counter()
                await db.get_clips(ClipFilters(search=text), sort=sort, limit=48)
                took.append(time.perf_counter() - started)
            if min(took) >= 0.3:
                slow.append((text, sort, round(min(took), 3)))

    assert slow == []
    assert len(await _found(db, "unicycle", sort="relevance")) == 10
