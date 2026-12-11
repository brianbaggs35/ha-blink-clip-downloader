"""Blink's clip list, read through blinkpy's ``request_clips``.

Around 2026-11-19 to 2026-11-23 Blink's cloud stopped putting new recordings
in the list blinkpy 0.25.9 read, ``GET .../media/changed``: it still answered
``200`` with an empty ``media`` list while the Blink app, which reads the v4
list, showed the clips (fronzbot/blinkpy#1354). blinkpy 0.26.0 reads the v4
list itself (``blinkpy.api.request_clips``: ``POST /api/v4/accounts/{id}/media``
with ``start_time`` and ``pagination_key``, entries without a video dropped and
the host taken off ``media``/``thumbnail``), and dropped ``request_videos``'s
old endpoint, so this module no longer makes the request itself. What it keeps
is what blinkpy leaves to its caller:

* paging by the key until the list ends or a whole page is older than *since*
  (blinkpy's ``Blink.get_videos_metadata`` would page a fixed ten pages every
  poll, and ``start_time`` is not trusted to filter -- blinkpy's own
  ``download_videos`` filters on ``created_at`` after the request too);
* putting each entry in the shape the downloader reads (``source`` from
  ``event_type``, ``duration`` in seconds from ``clip_length_ms``);
* telling a list that ended from one that failed part way, so the caller does
  not move its cursor past clips it never saw.

Stdlib and blinkpy's own request helper only, so it loads and is tested
without the rest of the downloader.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from blinkpy import api as blink_api

from .log_text import loggable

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
    page_number: int,
    fatal: tuple[type[BaseException], ...],
) -> dict[str, Any] | None:
    """One page, or ``None`` when it failed or was not a list (*fatal* is raised).

    blinkpy answers ``None`` for a reply that is not a media list; the failure
    is warned about here because that is what a changed or erroring Blink
    reply looks like, and a quiet list must not hide it.
    """
    try:
        page = await blink_api.request_clips(
            blink, time=since.timestamp(), pagination_key=key
        )
    except fatal:
        raise
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning(
            "Blink's clip list (page %d) failed: %s", page_number, loggable(exc)
        )
        return None
    if not isinstance(page, dict) or not isinstance(page.get("media"), list):
        _LOGGER.warning(
            "Blink's clip list (page %d) did not answer with a list of clips",
            page_number,
        )
        return None
    return page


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
    fatal: tuple[type[BaseException], ...] = (),
) -> tuple[list[dict[str, Any]], bool]:
    """Clips created at or after *since*, newest first, and whether the list is complete.

    A list that failed (a request that errored, or a reply that was not a list
    of clips) comes back as ``(clips so far, False)``, so the caller does not
    move its cursor past clips it never saw. Exceptions in *fatal* (a sign-in
    that has expired) are raised, not swallowed.
    """
    clips: list[dict[str, Any]] = []
    key: str | None = None
    empty_pages = 0
    for page_number in range(MAX_PAGES):
        page = await _page_or_none(blink, since, key, page_number, fatal)
        if page is None:
            return clips, False

        kept, any_usable, all_older = _usable_clips(page, since)
        clips.extend(kept)
        empty_pages = 0 if any_usable else empty_pages + 1

        next_key = _next_key(page)
        if _list_is_over(page, key, next_key, all_older, empty_pages):
            return clips, True
        key = next_key

    _LOGGER.warning(
        "Blink's clip list hit the %d-page safety cap; stopping early with "
        "%d clip(s) collected so far",
        MAX_PAGES,
        len(clips),
    )
    return clips, True
