"""The Library's search over what was stored about each clip.

``clip_search`` holds one row of text per clip: the camera name, tags and note,
the summary of the clip's **latest** analysis, the labels of the objects detected
in it and the types of its security events. PostgreSQL keeps it as a
``tsvector`` under a GIN index, so a search costs no AI request and stays fast
on a large library.

Database triggers keep the table in step, not the code that writes the other
tables: a download, an analysis, a tag or note edit, a camera rename, a deletion and a
backup restore all reach it without having to remember to. It holds nothing
that cannot be rebuilt, so a backup leaves it out.

The text is read with the ``english`` configuration, which lets "packages" find
"package" and "walking" find "walks". Words in another language still match as
they are written.

Changing what ``document`` is made of, or what a trigger writes, needs the
existing rows rebuilt: the statement that fills the table at start-up only adds
the clips that have no row yet.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import asyncpg

from .sql import _like_literal

# Longer than anything a person types, and short enough to stay cheap.
MAX_SEARCH_CHARS = 200

# A summary past this is not indexed or quoted: a tsvector is limited in size,
# and saving an analysis must never fail because of this index.
_MAX_INDEXED_CHARS = 20_000

# What marks a matched word inside a headline. Control characters, so no
# stored text can imitate them: they are removed from it first.
_HIT_START = "\x02"
_HIT_END = "\x03"

SEARCH_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS clip_search (
    clip_id  TEXT PRIMARY KEY REFERENCES clips(id) ON DELETE CASCADE,
    heading  TEXT NOT NULL DEFAULT '',
    summary  TEXT NOT NULL DEFAULT '',
    objects  TEXT NOT NULL DEFAULT '',
    events   TEXT NOT NULL DEFAULT '',
    document TSVECTOR GENERATED ALWAYS AS (
        setweight(to_tsvector('english'::regconfig, heading), 'A')
        || setweight(to_tsvector('english'::regconfig,
                                 left(summary, {_MAX_INDEXED_CHARS})), 'B')
        || setweight(to_tsvector('english'::regconfig,
                                 objects || ', ' || events), 'C')
    ) STORED
);

-- The camera name and tags. Tags are stored as a JSON list; text that is not
-- one is indexed as it is rather than stopping the write. The clip's note is
-- added to what this returns.
CREATE OR REPLACE FUNCTION clip_search_heading(camera TEXT, tags TEXT)
RETURNS TEXT LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    RETURN left(concat_ws(', ', camera,
        (SELECT string_agg(tag, ', ') FROM jsonb_array_elements_text(tags::jsonb) AS tag)),
        {_MAX_INDEXED_CHARS});
EXCEPTION WHEN others THEN
    RETURN left(concat_ws(', ', camera, tags), {_MAX_INDEXED_CHARS});
END $$;

CREATE OR REPLACE FUNCTION clip_search_clip() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO clip_search (clip_id, heading)
    VALUES (NEW.id, concat_ws(', ',
        clip_search_heading(NEW.camera, NEW.tags), NULLIF(NEW.note, '')))
    ON CONFLICT (clip_id) DO UPDATE SET heading = EXCLUDED.heading;
    RETURN NULL;
END $$;

-- The three functions below skip a clip that is gone: deleting a clip cascades
-- to its analyses, detections and events, and updating its search row on the
-- way out would fail the foreign key.
CREATE OR REPLACE FUNCTION clip_search_summary() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    target TEXT;
BEGIN
    IF TG_OP = 'DELETE' THEN target := OLD.clip_id; ELSE target := NEW.clip_id; END IF;
    UPDATE clip_search SET summary = COALESCE(
        (SELECT a.summary FROM analysis_results a WHERE a.clip_id = target
         ORDER BY a.analyzed_at DESC, a.id DESC LIMIT 1), '')
    WHERE clip_id = target AND EXISTS (SELECT 1 FROM clips WHERE id = target);
    RETURN NULL;
END $$;

-- A detection is stored per box per frame, so a new one only writes when it
-- brings a label the clip does not have yet.
CREATE OR REPLACE FUNCTION clip_search_add_object() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE clip_search SET objects = concat_ws(', ', NULLIF(objects, ''), NEW.label)
    WHERE clip_id = NEW.clip_id AND NOT NEW.label = ANY(string_to_array(objects, ', '));
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION clip_search_drop_objects() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE clip_search s SET objects = COALESCE(
        (SELECT string_agg(DISTINCT d.label, ', ') FROM detected_objects d
         WHERE d.clip_id = s.clip_id), '')
    WHERE s.clip_id IN (SELECT clip_id FROM gone)
      AND EXISTS (SELECT 1 FROM clips c WHERE c.id = s.clip_id);
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION clip_search_add_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    event TEXT := replace(NEW.event_type, '_', ' ');
BEGIN
    UPDATE clip_search SET events = concat_ws(', ', NULLIF(events, ''), event)
    WHERE clip_id = NEW.clip_id AND NOT event = ANY(string_to_array(events, ', '));
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION clip_search_drop_events() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE clip_search s SET events = COALESCE(
        (SELECT string_agg(DISTINCT replace(e.event_type, '_', ' '), ', ')
         FROM security_events e WHERE e.clip_id = s.clip_id), '')
    WHERE s.clip_id IN (SELECT clip_id FROM gone)
      AND EXISTS (SELECT 1 FROM clips c WHERE c.id = s.clip_id);
    RETURN NULL;
END $$;

CREATE OR REPLACE TRIGGER clip_search_clip
    AFTER INSERT OR UPDATE OF camera, tags, note ON clips
    FOR EACH ROW EXECUTE FUNCTION clip_search_clip();
CREATE OR REPLACE TRIGGER clip_search_summary
    AFTER INSERT OR DELETE OR UPDATE OF clip_id, summary, analyzed_at ON analysis_results
    FOR EACH ROW EXECUTE FUNCTION clip_search_summary();
CREATE OR REPLACE TRIGGER clip_search_add_object
    AFTER INSERT ON detected_objects
    FOR EACH ROW EXECUTE FUNCTION clip_search_add_object();
CREATE OR REPLACE TRIGGER clip_search_drop_objects
    AFTER DELETE ON detected_objects REFERENCING OLD TABLE AS gone
    FOR EACH STATEMENT EXECUTE FUNCTION clip_search_drop_objects();
CREATE OR REPLACE TRIGGER clip_search_add_event
    AFTER INSERT ON security_events
    FOR EACH ROW EXECUTE FUNCTION clip_search_add_event();
CREATE OR REPLACE TRIGGER clip_search_drop_events
    AFTER DELETE ON security_events REFERENCING OLD TABLE AS gone
    FOR EACH STATEMENT EXECUTE FUNCTION clip_search_drop_events();

-- Clips stored before the table existed. The index is made after, so that an
-- upgrade builds it once rather than row by row.
INSERT INTO clip_search (clip_id, heading, summary, objects, events)
SELECT c.id, concat_ws(', ',
        clip_search_heading(c.camera, c.tags), NULLIF(c.note, '')),
    COALESCE((SELECT a.summary FROM analysis_results a WHERE a.clip_id = c.id
              ORDER BY a.analyzed_at DESC, a.id DESC LIMIT 1), ''),
    COALESCE((SELECT string_agg(DISTINCT d.label, ', ') FROM detected_objects d
              WHERE d.clip_id = c.id), ''),
    COALESCE((SELECT string_agg(DISTINCT replace(e.event_type, '_', ' '), ', ')
              FROM security_events e WHERE e.clip_id = c.id), '')
FROM clips c
WHERE NOT EXISTS (SELECT 1 FROM clip_search s WHERE s.clip_id = c.id)
ON CONFLICT (clip_id) DO NOTHING;
CREATE INDEX IF NOT EXISTS idx_clip_search_document ON clip_search USING GIN (document);
"""

# ``websearch_to_tsquery`` accepts any text without raising: words are ANDed,
# "quotes" are a phrase, ``or`` and a leading ``-`` mean what they say.
_QUERY = "websearch_to_tsquery('english', ?)"

# The camera name and clip id are still matched as typed, so part of either
# finds its clips as it always has.
_AS_TYPED = "LOWER(camera) LIKE LOWER(?) ESCAPE '\\' OR {id} LIKE ? ESCAPE '\\'"

# By date and the other sorts: the matching ids first, through the index.
_MATCHING_IDS = (
    "clips.id IN ("
    f"SELECT clip_id FROM clip_search WHERE document @@ {_QUERY} "
    f"UNION ALL SELECT id FROM clips WHERE {_AS_TYPED.format(id='id')})"
)

# By relevance every match has to be scored, however many there are, and
# reading the stored text alongside each clip is several times quicker then
# than looking it up again clip by clip.
_WITH_TEXT = "LEFT JOIN clip_search ON clip_search.clip_id = clips.id"
_MATCHING_ROWS = (
    f"(clip_search.document @@ {_QUERY} OR {_AS_TYPED.format(id='clips.id')})"
)
_BEST_FIRST = (
    f"ts_rank(clip_search.document, (SELECT {_QUERY})) DESC NULLS LAST, timestamp DESC"
)


@dataclass(frozen=True)
class SearchOrder:
    """What a search adds to the listing besides its condition."""

    join: str = ""
    order: str = ""
    params: tuple[str, ...] = ()


def add_search(
    where: list[str], params: list[Any], text: str, sort: str
) -> SearchOrder:
    """Add the condition for the search *text* to *where* and *params*.

    Returns the join and ``ORDER BY`` the listing needs for it: both empty
    unless *sort* is ``"relevance"``. Does nothing without a search.
    """
    if not text:
        return SearchOrder()
    pattern = f"%{_like_literal(text)}%"
    params.extend((text, pattern, pattern))
    if sort != "relevance":
        where.append(_MATCHING_IDS)
        return SearchOrder()
    where.append(_MATCHING_ROWS)
    return SearchOrder(_WITH_TEXT, _BEST_FIRST, (text,))


# A headline is made for the words one at a time: with the query as asked,
# PostgreSQL marks nothing when one of the words is only in the camera name.
_HEADLINES = f"""
SELECT s.clip_id,
    translate(left(s.summary, {_MAX_INDEXED_CHARS}), $3, '') AS source,
    ts_headline('english',
        translate(left(s.summary, {_MAX_INDEXED_CHARS}), $3, ''), q.words, $4) AS summary,
    ts_headline('english',
        translate(concat_ws(', ', NULLIF(s.objects, ''), NULLIF(s.events, '')), $3, ''),
        q.words, $5) AS seen,
    ts_headline('english', translate(c.note, $3, ''), q.words, $5) AS note
FROM clip_search s
    JOIN clips c ON c.id = s.clip_id,
    (SELECT replace(websearch_to_tsquery('english', $1)::text, ' & ', ' | ')::tsquery
        AS words) q
WHERE s.clip_id = ANY($2::text[])
"""
_MARKS = f'StartSel="{_HIT_START}", StopSel="{_HIT_END}"'
# ShortWord=0 keeps the "A" a sentence starts with.
_SUMMARY_OPTIONS = f"{_MARKS}, MaxFragments=1, MaxWords=22, MinWords=10, ShortWord=0"
_SEEN_OPTIONS = f"{_MARKS}, HighlightAll=true"


def clean_search(text: str | None) -> str:
    """*text* as it can be searched for: no NULs or unpaired surrogates, which
    PostgreSQL text cannot hold, and no longer than ``MAX_SEARCH_CHARS``."""
    if not text:
        return ""
    text = text.encode("utf-8", "replace").decode("utf-8").replace("\x00", "")
    return text[:MAX_SEARCH_CHARS].strip()


def split_hits(headline: str) -> list[dict[str, Any]]:
    """A marked headline as ``{"text", "hit"}`` pieces, in order.

    Pieces rather than markup, so that the page shows every one of them as
    text and nothing stored about a clip can become HTML.
    """
    pieces: list[dict[str, Any]] = []
    for index, chunk in enumerate(headline.split(_HIT_START)):
        if index:
            hit, _, chunk = chunk.partition(_HIT_END)
            pieces.append({"text": " ".join(hit.split()), "hit": True})
        if chunk:
            # One line: runs of white space become a single space.
            spaced = " ".join(chunk.split())
            if chunk[0].isspace():
                spaced = f" {spaced}"
            if chunk[-1].isspace() and not spaced.endswith(" "):
                spaced = f"{spaced} "
            pieces.append({"text": spaced, "hit": False})
    return pieces


def mark_cuts(headline: str, source: str) -> str:
    """*headline* with "…" at each end where it leaves some of *source* out."""
    ends = " .!?"
    quoted = headline.replace(_HIT_START, "").replace(_HIT_END, "").strip(ends)
    if not quoted:
        return headline
    source = source.strip(ends)
    before = "" if source.startswith(quoted) else "… "
    after = "" if source.endswith(quoted) else " …"
    return f"{before}{headline}{after}"


def choose_snippet(summary: str, seen: str, note: str) -> list[dict[str, Any]]:
    """What a result card says about why the clip was found.

    The part of the AI's description with the words in it; else the user's
    note, or what was detected, when a word is there; else how the
    description starts.
    """
    if _HIT_START in summary:
        return split_hits(summary)
    if _HIT_START in note:
        return [{"text": "Note: ", "hit": False}, *split_hits(note)]
    if _HIT_START in seen:
        return [{"text": "Detected: ", "hit": False}, *split_hits(seen)]
    return split_hits(summary)


async def add_snippets(
    pool: asyncpg.Pool, text: str, clips: Sequence[dict[str, Any]]
) -> None:
    """Give each of *clips* its ``search_snippet`` for the search *text*.

    A second query over one page of results, so the cost of quoting does not
    grow with how many clips matched. Does nothing without a search.
    """
    if not text or not clips:
        return
    rows = await pool.fetch(
        _HEADLINES,
        text,
        [clip["id"] for clip in clips],
        _HIT_START + _HIT_END,
        _SUMMARY_OPTIONS,
        _SEEN_OPTIONS,
    )
    snippets = {
        r["clip_id"]: choose_snippet(
            mark_cuts(r["summary"], r["source"]), r["seen"], r["note"]
        )
        for r in rows
    }
    for clip in clips:
        clip["search_snippet"] = snippets.get(clip["id"], [])
