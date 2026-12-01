"""Blink's current clip list, ``/api/v4/accounts/{id}/media``.

Around 2026-11-19 to 2026-11-23 Blink's cloud stopped putting new recordings
in the list the add-on and blinkpy 0.25.9 read, ``GET .../media/changed``: it
still answers ``200`` with an empty ``media`` list while the Blink app, which
reads the v4 list, shows the clips (fronzbot/blinkpy#1354; the fix there,
#1339, was unreleased when this was written). This is the same request, made
here so the add-on does not wait for a blinkpy release.

Two things about the request are taken from those reports rather than from a
call this repository could make: the app's own call is a ``POST`` with a
``start_time`` query, and a plain ``GET`` of the same path is reported to
work too, so the caller may try both (``fetch_clips`` takes the method). The
list is newest first and pages by an opaque ``pagination_key``.

TEMPORARY (BCD-61): once a blinkpy release reads the v4 list itself
(fronzbot/blinkpy#1339), switch ``BlinkDownloader._fetch_clip_list`` to blinkpy's
call and delete this module.

REMOVAL CHECKLIST -- every place carries the marker ``BLINKPY-1354``
(``grep -rn BLINKPY-1354 .`` from the repo root lists them all):
  1. Raise ``blinkpy>=`` in ``pyproject.toml`` and ``requirements.txt`` to the fixed release.
  2. Delete this module and ``tests/test_clip_list_v4.py``.
  3. ``downloader.py``: drop ``_fetch_v4_clips``, ``_v4_backfill_since``, the ``_v4_*`` /
     ``_list_api_in_use`` state and constants, and the ``set_list_api`` call; make
     ``_fetch_clip_list`` use blinkpy's own list only (keep ``_unique_by_id`` and ``_note_clip_list``).
  4. ``tracker.py``: ``list_api`` / ``set_list_api`` may go (an old ``list_api`` key in
     ``downloaded_clips.json`` is ignored by the loader).
  5. Delete the v4 tests in ``tests/test_downloader.py`` and ``tests/test_tracker.py``.
  6. KEEP the quiet-feed warning, the Status banner, the HA notice, the Library widening and
     the archived-clip browsing: they guard against any future silent feed.
  7. CHANGELOG entry, and remove the "Blink stops listing new clips" workaround wording in DOCS.md.

Stdlib and blinkpy's own request helpers only, so it loads and is tested
without the rest of the downloader.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode, urlsplit

from blinkpy import api as blink_api
from blinkpy.helpers.util import get_time

_LOGGER = logging.getLogger(__name__)

# A page holds up to 200 clips, so this reaches 10,000 in one list: far past any
# backlog, and it stops an API that never ends a list from looping forever.
MAX_PAGES = 50
# Pages in a row with nothing we can use, after which the list is taken as over.
_MAX_EMPTY_PAGES = 10


def path_only(url: Any) -> str | None:
    """*url* without its scheme and host, or ``None`` when that leaves no path.

    The download sends the account's login token, so it must go to the
    account's own Blink host and never to whichever host a list entry names.
    """
    if not isinstance(url, str) or not url:
        return None
    path = urlsplit(url)._replace(scheme="", netloc="").geturl()
    return path if path.startswith("/") else None


def normalise_entry(entry: Any) -> dict[str, Any] | None:
    """One v4 entry in the shape the downloader reads, or ``None`` if unusable.

    Entries with no video (a snapshot, a clip not yet uploaded) and ones Blink
    marks deleted are dropped. ``duration`` is in seconds, as before, and
    ``source`` falls back to ``event_type`` (``pir`` for a motion clip).
    """
    if not isinstance(entry, dict) or entry.get("deleted"):
        return None
    media = path_only(entry.get("media"))
    if media is None or entry.get("id") in (None, ""):
        return None
    clip = dict(entry)
    clip["media"] = media
    clip["thumbnail"] = path_only(entry.get("thumbnail")) or ""
    if not clip.get("source") and entry.get("event_type"):
        clip["source"] = entry["event_type"]
    length_ms = entry.get("clip_length_ms")
    if "duration" not in clip and isinstance(length_ms, int | float) and length_ms > 0:
        clip["duration"] = round(length_ms / 1000)
    return clip


def _created(entry: dict[str, Any]) -> datetime | None:
    try:
        created = datetime.fromisoformat(str(entry.get("created_at")))
    except ValueError:
        return None
    return created if created.tzinfo else created.replace(tzinfo=UTC)


async def _request_page(
    blink: Any, since: datetime, pagination_key: str | None, method: str
) -> dict[str, Any] | None:
    """One page of the list, or ``None`` when the answer is not a list of media."""
    query: dict[str, str] = {}
    if method == "post":
        query["start_time"] = get_time(since.timestamp())
    if pagination_key:
        query["pagination_key"] = pagination_key
    url = f"{blink.urls.base_url}/api/v4/accounts/{blink.account_id}/media"
    if query:
        url = f"{url}?{urlencode(query)}"
    if method == "post":
        response = await blink_api.http_post(blink, url)
    else:
        response = await blink_api.http_get(blink, url)
    if not isinstance(response, dict) or not isinstance(response.get("media"), list):
        return None
    return response


def _usable_clips(
    page: dict[str, Any], since: datetime
) -> tuple[list[dict[str, Any]], bool, bool]:
    """The page's clips at or after *since*, whether any entry was usable, and
    whether the whole page is older than *since* (which ends the list)."""
    entries = [e for e in page["media"] if isinstance(e, dict)]
    usable = [c for e in entries if (c := normalise_entry(e)) is not None]
    stamps = [t for e in entries if (t := _created(e)) is not None]
    kept = [c for c in usable if (_created(c) or since) >= since]
    # Newest first, but pages are not strictly ordered across their edges, so
    # only a whole page older than *since* ends the list early.
    all_older = bool(stamps) and len(stamps) == len(entries) and max(stamps) < since
    return kept, bool(usable), all_older


def _next_key(page: dict[str, Any]) -> str | None:
    key = page.get("pagination_key")
    return str(key) if key not in (None, "") else None


async def _page_or_none(
    blink: Any,
    since: datetime,
    key: str | None,
    method: str,
    page_number: int,
    fatal: tuple[type[BaseException], ...],
) -> dict[str, Any] | None:
    """One page, or ``None`` when it failed or was not a list (*fatal* is raised)."""
    try:
        return await _request_page(blink, since, key, method)
    except fatal:
        raise
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("v4 clip list (%s, page %d) failed: %s", method, page_number, exc)
        return None


def _list_is_over(
    page: dict[str, Any],
    key: str | None,
    next_key: str | None,
    all_older: bool,
    empty_pages: int,
) -> bool:
    """Whether this page ends the list."""
    return (
        not any(isinstance(e, dict) for e in page["media"])
        or next_key is None
        or next_key == key
        or all_older
        or empty_pages >= _MAX_EMPTY_PAGES
    )


async def fetch_clips(
    blink: Any,
    since: datetime,
    method: str,
    fatal: tuple[type[BaseException], ...] = (),
) -> tuple[list[dict[str, Any]], bool] | None:
    """Clips created at or after *since*, newest first, or ``None``.

    ``None`` means this request is not usable (a 404, an error body, a changed
    format) and the caller should try another method or the old list. A list
    that began well and then failed comes back as ``(clips so far, False)``,
    so the caller does not move its cursor past clips it never saw. Exceptions
    in *fatal* (a sign-in that has expired) are raised, not swallowed.
    """
    clips: list[dict[str, Any]] = []
    key: str | None = None
    empty_pages = 0
    for page_number in range(MAX_PAGES):
        page = await _page_or_none(blink, since, key, method, page_number, fatal)
        if page is None:
            return (clips, False) if page_number else None

        kept, any_usable, all_older = _usable_clips(page, since)
        clips.extend(kept)
        empty_pages = 0 if any_usable else empty_pages + 1

        next_key = _next_key(page)
        if _list_is_over(page, key, next_key, all_older, empty_pages):
            return clips, True
        key = next_key

    _LOGGER.warning(
        "Blink's v4 clip list hit the %d-page safety cap; stopping early with "
        "%d clip(s) collected so far",
        MAX_PAGES,
        len(clips),
    )
    return clips, True
