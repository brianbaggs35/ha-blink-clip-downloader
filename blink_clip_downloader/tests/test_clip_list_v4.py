"""Blink's current clip list (v4), read since the old list went empty (BCD-61)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from blink_downloader import clip_list_v4
from blink_downloader.clip_list_v4 import fetch_clips, normalise_entry, path_only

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


async def test_post_asks_with_start_time_and_returns_clips_newest_first():
    post = AsyncMock(return_value=_page([_entry(3), _entry(2), _entry(1)]))
    with patch("blink_downloader.clip_list_v4.blink_api.http_post", post):
        result = await fetch_clips(_blink(), SINCE, "post")

    assert result is not None
    clips, complete = result
    assert complete is True
    assert [c["id"] for c in clips] == [
        1_000_000_000_003,
        1_000_000_000_002,
        1_000_000_000_001,
    ]
    url = post.await_args.args[1]
    assert url.startswith(
        f"{BASE}/api/v4/accounts/376300/media?start_time=2026-11-23T12%3A00%3A00%2B0000"
    )


async def test_get_asks_the_plain_path_and_pages_by_key():
    pages = {
        None: _page([_entry(3), _entry(2)], key="k1"),
        "k1": _page([_entry(1)], key=None),
    }
    urls: list[str] = []

    async def fake_get(_blink, url, **_kw):
        urls.append(url)
        key = url.split("pagination_key=")[1] if "pagination_key=" in url else None
        return pages[key]

    with patch("blink_downloader.clip_list_v4.blink_api.http_get", fake_get):
        result = await fetch_clips(_blink(), SINCE, "get")

    assert result is not None
    assert [c["id"] % 10 for c in result[0]] == [3, 2, 1]
    assert urls == [
        f"{BASE}/api/v4/accounts/376300/media",
        f"{BASE}/api/v4/accounts/376300/media?pagination_key=k1",
    ]


async def test_clips_older_than_since_are_left_out_and_a_whole_old_page_ends_the_list():
    old = [_entry(i, created=SINCE - timedelta(hours=i)) for i in range(1, 4)]
    post = AsyncMock(
        side_effect=[
            _page(
                [_entry(2), _entry(1, created=SINCE - timedelta(minutes=1))], key="k1"
            ),
            _page(old, key="k2"),
            _page([_entry(9)], key=None),  # never asked for
        ]
    )
    with patch("blink_downloader.clip_list_v4.blink_api.http_post", post):
        result = await fetch_clips(_blink(), SINCE, "post")

    assert result is not None
    assert [c["id"] % 10 for c in result[0]] == [2]
    assert post.await_count == 2


async def test_a_repeated_or_missing_key_ends_the_list():
    post = AsyncMock(return_value=_page([_entry(1)], key="same"))
    with patch("blink_downloader.clip_list_v4.blink_api.http_post", post):
        result = await fetch_clips(_blink(), SINCE, "post")
    assert result is not None
    assert result[1] is True
    # key "same" is asked for once, comes back as "same" again, and stops.
    assert post.await_count == 2


async def test_an_empty_list_is_a_usable_answer():
    with patch(
        "blink_downloader.clip_list_v4.blink_api.http_post",
        AsyncMock(return_value=_page([])),
    ):
        assert await fetch_clips(_blink(), SINCE, "post") == ([], True)


@pytest.mark.parametrize(
    "answer",
    [None, [], {"message": "Media not found", "code": 700}, {"media": "nope"}],
)
async def test_an_answer_that_is_not_a_media_list_is_not_usable(answer):
    with patch(
        "blink_downloader.clip_list_v4.blink_api.http_post",
        AsyncMock(return_value=answer),
    ):
        assert await fetch_clips(_blink(), SINCE, "post") is None


async def test_a_failed_first_request_is_not_usable_but_a_later_failure_is_incomplete():
    # blinkpy raises for a 404.
    with patch(
        "blink_downloader.clip_list_v4.blink_api.http_post",
        AsyncMock(side_effect=ConnectionError("404")),
    ):
        assert await fetch_clips(_blink(), SINCE, "post") is None

    later = AsyncMock(
        side_effect=[_page([_entry(2)], key="k1"), ConnectionError("boom")]
    )
    with patch("blink_downloader.clip_list_v4.blink_api.http_post", later):
        result = await fetch_clips(_blink(), SINCE, "post")
    assert result is not None
    assert [c["id"] % 10 for c in result[0]] == [2]
    assert result[1] is False

    odd = AsyncMock(side_effect=[_page([_entry(2)], key="k1"), "garbage"])
    with patch("blink_downloader.clip_list_v4.blink_api.http_post", odd):
        result = await fetch_clips(_blink(), SINCE, "post")
    assert result is not None
    assert result[1] is False


async def test_an_expired_sign_in_is_raised_not_swallowed():
    blink = _blink()
    with (
        patch(
            "blink_downloader.clip_list_v4.blink_api.http_post",
            AsyncMock(side_effect=_Fatal()),
        ),
        pytest.raises(_Fatal),
    ):
        await fetch_clips(blink, SINCE, "post", fatal=(_Fatal,))


async def test_pages_with_nothing_usable_end_the_list_after_a_few():
    counter = iter(range(1000))

    async def fake_post(_blink, _url, **_kw):
        # Entries with no video, each page pointing at another page.
        return _page([{**_entry(1), "media": None}], key=f"k{next(counter)}")

    with patch("blink_downloader.clip_list_v4.blink_api.http_post", fake_post):
        result = await fetch_clips(_blink(), SINCE, "post")
    assert result == ([], True)
    assert next(counter) == clip_list_v4._MAX_EMPTY_PAGES


async def test_a_list_that_never_ends_stops_at_the_page_cap(caplog):
    counter = iter(range(1000))

    async def fake_post(_blink, _url, **_kw):
        n = next(counter)
        return _page([_entry(n + 1)], key=f"k{n}")

    with (
        patch("blink_downloader.clip_list_v4.blink_api.http_post", fake_post),
        caplog.at_level("WARNING"),
    ):
        result = await fetch_clips(_blink(), SINCE, "post")
    assert result is not None
    assert result[1] is True
    assert len(result[0]) == clip_list_v4.MAX_PAGES
    assert "safety cap" in caplog.text


def test_created_reads_an_offset_less_stamp_as_utc_and_an_unreadable_one_as_none():
    assert clip_list_v4._created({"created_at": "2026-11-23T12:00:00"}) == SINCE
    assert clip_list_v4._created({"created_at": "garbage"}) is None
