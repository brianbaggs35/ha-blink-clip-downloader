"""Blink's clip list, read through blinkpy's request_clips (BCD-61, BCD-83)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from blink_downloader import clip_list
from blink_downloader.clip_list import fetch_clips, normalise_entry, path_only

BASE = "https://rest-prod.immedia-semi.com"
SINCE = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)


class _Fatal(Exception):
    """Stands in for blinkpy's expired-sign-in exceptions."""


def _blink():
    return SimpleNamespace(urls=SimpleNamespace(base_url=BASE), account_id=376300)


def _entry(n: int, created: datetime | None = None, **extra):
    created = created or SINCE + timedelta(hours=n)
    return {
        "id": 1_000_000_000_000 + n,
        "created_at": created.isoformat(),
        "device_name": "Driveway",
        "deleted": False,
        "source": "pir",
        "media": f"{BASE}/api/v4/accounts/376300/media/EVM-{n}/video/contents",
        "thumbnail": f"{BASE}/api/v4/accounts/376300/media/EVM-{n}/thumbnail/contents",
        "clip_length_ms": 12_400,
        **extra,
    }


def _page(entries, key=None):
    return {"media": entries, "pagination_key": key, "page_size": 200}


# ---------------------------------------------------------------------------
# one entry
# ---------------------------------------------------------------------------


def test_path_only_keeps_the_path_so_the_token_never_leaves_blinks_own_host():
    assert (
        path_only(f"{BASE}/api/v4/x/video/contents?a=1")
        == "/api/v4/x/video/contents?a=1"
    )
    assert path_only("https://elsewhere.example/api/v4/x") == "/api/v4/x"
    assert path_only("/already/a/path") == "/already/a/path"
    for unusable in (None, "", 5, "no-slash-or-host", "https://elsewhere.example"):
        assert path_only(unusable) is None


def test_normalise_entry_maps_to_what_the_downloader_reads():
    clip = normalise_entry(_entry(1))
    assert clip is not None
    assert clip["media"] == "/api/v4/accounts/376300/media/EVM-1/video/contents"
    assert clip["thumbnail"] == "/api/v4/accounts/376300/media/EVM-1/thumbnail/contents"
    assert clip["duration"] == 12
    assert clip["source"] == "pir"
    assert clip["device_name"] == "Driveway"


def test_normalise_entry_uses_event_type_as_source_and_keeps_a_given_duration():
    entry = _entry(1, event_type="pir", duration=9)
    entry["source"] = ""
    del entry["clip_length_ms"]
    clip = normalise_entry(entry)
    assert clip is not None
    assert clip["source"] == "pir"
    assert clip["duration"] == 9
    # No length at all: left out, so the downloader probes the file.
    plain = _entry(2)
    del plain["clip_length_ms"]
    assert "duration" not in (normalise_entry(plain) or {})


@pytest.mark.parametrize(
    "bad",
    [
        "not a dict",
        {**_entry(1), "deleted": True},
        {**_entry(1), "media": None},
        {**_entry(1), "media": "https://elsewhere.example"},
        {**_entry(1), "id": None},
        {**_entry(1), "id": ""},
    ],
)
def test_normalise_entry_drops_what_cannot_be_downloaded(bad):
    assert normalise_entry(bad) is None


def test_normalise_entry_has_an_empty_thumbnail_when_there_is_none():
    entry = _entry(1)
    entry["thumbnail"] = None
    assert (normalise_entry(entry) or {})["thumbnail"] == ""


# ---------------------------------------------------------------------------
# the list
# ---------------------------------------------------------------------------

REQUEST = "blink_downloader.clip_list.blink_api.request_clips"


def _pages(pages: dict):
    """A ``request_clips`` answering each pagination key with its page."""

    async def fake(_blink, time=None, pagination_key=None):
        return pages[pagination_key]

    return fake


async def test_the_list_is_blinkpys_own_request_and_comes_back_newest_first():
    """Only the HTTP call is faked: blinkpy's real ``request_clips`` builds the
    request, drops entries with no video and takes the host off the URLs."""
    reply = _page([_entry(3), _entry(2), {**_entry(9), "media": None}, _entry(1)])
    post = AsyncMock(return_value=reply)
    with patch("blinkpy.api.http_post", post):
        clips, complete = await fetch_clips(_blink(), SINCE)

    assert complete is True
    assert [c["id"] % 10 for c in clips] == [3, 2, 1]
    assert clips[0]["media"] == "/api/v4/accounts/376300/media/EVM-3/video/contents"
    assert post.await_args is not None
    url = post.await_args.args[1]
    assert url == (
        f"{BASE}/api/v4/accounts/376300/media?start_time=2026-11-23T12%3A00%3A00%2B0000"
    )


async def test_pages_follow_the_pagination_key():
    pages = {
        None: _page([_entry(3), _entry(2)], key="k1"),
        "k1": _page([_entry(1)], key=None),
    }
    with patch(REQUEST, _pages(pages)):
        clips, complete = await fetch_clips(_blink(), SINCE)

    assert complete is True
    assert [c["id"] % 10 for c in clips] == [3, 2, 1]


async def test_clips_older_than_since_are_left_out_and_a_whole_old_page_ends_the_list():
    old = [_entry(i, created=SINCE - timedelta(hours=i)) for i in range(1, 4)]
    request = AsyncMock(
        side_effect=[
            _page(
                [_entry(2), _entry(1, created=SINCE - timedelta(minutes=1))], key="k1"
            ),
            _page(old, key="k2"),
            _page([_entry(9)], key=None),  # never asked for
        ]
    )
    with patch(REQUEST, request):
        clips, complete = await fetch_clips(_blink(), SINCE)

    assert complete is True
    assert [c["id"] % 10 for c in clips] == [2]
    assert request.await_count == 2


async def test_a_repeated_or_missing_key_ends_the_list():
    request = AsyncMock(return_value=_page([_entry(1)], key="same"))
    with patch(REQUEST, request):
        _, complete = await fetch_clips(_blink(), SINCE)
    assert complete is True
    # key "same" is asked for once, comes back as "same" again, and stops.
    assert request.await_count == 2


async def test_an_empty_list_is_a_complete_answer():
    with patch(REQUEST, AsyncMock(return_value=_page([]))):
        assert await fetch_clips(_blink(), SINCE) == ([], True)


@pytest.mark.parametrize(
    "answer",
    [None, [], {"message": "Media not found", "code": 700}, {"media": "nope"}],
)
async def test_an_answer_that_is_not_a_media_list_is_an_incomplete_list(answer, caplog):
    with (
        patch(REQUEST, AsyncMock(return_value=answer)),
        caplog.at_level("WARNING"),
    ):
        assert await fetch_clips(_blink(), SINCE) == ([], False)
    assert "did not answer with a list of clips" in caplog.text


async def test_a_failure_part_way_keeps_the_clips_so_far_and_is_incomplete(caplog):
    later = AsyncMock(
        side_effect=[_page([_entry(2)], key="k1"), ConnectionError("boom\nforged")]
    )
    with patch(REQUEST, later), caplog.at_level("WARNING"):
        clips, complete = await fetch_clips(_blink(), SINCE)
    assert [c["id"] % 10 for c in clips] == [2]
    assert complete is False
    # The error text is written out on one line, not able to start a log line.
    assert "boom\\nforged" in caplog.text

    odd = AsyncMock(side_effect=[_page([_entry(2)], key="k1"), "garbage"])
    with patch(REQUEST, odd):
        clips, complete = await fetch_clips(_blink(), SINCE)
    assert [c["id"] % 10 for c in clips] == [2]
    assert complete is False


async def test_an_expired_sign_in_is_raised_not_swallowed():
    blink = _blink()
    expired = AsyncMock(side_effect=_Fatal())
    with patch(REQUEST, expired), pytest.raises(_Fatal):
        await fetch_clips(blink, SINCE, fatal=(_Fatal,))


async def test_pages_with_nothing_usable_end_the_list_after_a_few():
    counter = iter(range(1000))

    async def fake(_blink, time=None, pagination_key=None):
        # Entries with no usable video, each page pointing at another page.
        return _page([{**_entry(1), "media": None}], key=f"k{next(counter)}")

    with patch(REQUEST, fake):
        assert await fetch_clips(_blink(), SINCE) == ([], True)
    assert next(counter) == clip_list._MAX_EMPTY_PAGES


async def test_a_list_that_never_ends_stops_at_the_page_cap(caplog):
    counter = iter(range(1000))

    async def fake(_blink, time=None, pagination_key=None):
        n = next(counter)
        return _page([_entry(n + 1)], key=f"k{n}")

    with patch(REQUEST, fake), caplog.at_level("WARNING"):
        clips, complete = await fetch_clips(_blink(), SINCE)
    assert complete is True
    assert len(clips) == clip_list.MAX_PAGES
    assert "safety cap" in caplog.text


def test_created_reads_an_offset_less_stamp_as_utc_and_an_unreadable_one_as_none():
    assert clip_list._created({"created_at": "2026-11-23T12:00:00"}) == SINCE
    assert clip_list._created({"created_at": "garbage"}) is None
