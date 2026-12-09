"""Tests for the X adapter using fake HTTP responses.

No network, no money, no real waiting: the adapter accepts a fake
`session`, `sleep`, and `now`, which these tests supply.
"""
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from misinfo.platforms.base import FETCH_ACCOUNT, SEARCH, PlatformAccount, PlatformError, PlatformFatalError
from misinfo.platforms.x import XPlatform, build_query, classify_references

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.headers = headers or {}
        self.text = str(self._body)

    def json(self):
        return self._body


class FakeSession:
    """Returns queued responses in order and records every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params, headers, timeout):
        self.calls.append({"url": url, "params": dict(params)})
        return self.responses.pop(0)


def make_platform(*responses, language=None):
    session = FakeSession(*responses)
    slept = []
    platform = XPlatform("TEST-TOKEN", language=language, session=session,
                         sleep=slept.append, now=lambda: NOW)
    return platform, session, slept


def tweet(id_, author="u1", text="hello #health", refs=None, **extra):
    t = {"id": id_, "author_id": author, "text": text, "created_at": "2026-12-05T10:00:00.000Z"}
    if refs:
        t["referenced_tweets"] = refs
    t.update(extra)
    return t


USERS = [{"id": "u1", "username": "alice", "name": "Alice", "public_metrics": {"followers_count": 120}},
         {"id": "u2", "username": "bob", "name": "Bob", "public_metrics": {"followers_count": 7}}]


# --- Query building and reference types ---

def test_query_excludes_reposts_and_adds_language():
    assert build_query("#vaccines", "en") == "#vaccines -is:retweet lang:en"
    assert build_query("raw milk", None) == '"raw milk" -is:retweet'


@pytest.mark.parametrize("refs, expected", [
    ([], ("original", None)),
    ([{"type": "retweeted", "id": "9"}], ("repost", "9")),
    ([{"type": "quoted", "id": "8"}], ("quote", "8")),
    ([{"type": "replied_to", "id": "7"}], ("reply", "7")),
    ([{"type": "replied_to", "id": "7"}, {"type": "quoted", "id": "8"}], ("quote", "8")),
    ([{"type": "something_new", "id": "6"}], ("unknown", "6")),
])
def test_reference_types(refs, expected):
    assert classify_references(refs) == expected


# --- Search ---

def test_search_parses_posts_authors_and_billing():
    body = {
        "data": [
            tweet("1", "u1"),
            tweet("2", "u2", refs=[{"type": "quoted", "id": "99"}]),
            tweet("3", "u1", text="short version", note_tweet={"text": "the full long text"}),
        ],
        "includes": {"users": USERS},
        "meta": {"result_count": 3},
    }
    platform, session, _ = make_platform(FakeResponse(body=body), language="en")
    result = platform.search_posts("#health", date(2026, 12, 4), date(2026, 12, 7), 10)

    assert [p.platform_post_id for p in result.posts] == ["1", "2", "3"]
    assert result.posts[0].author.username == "alice"
    assert result.posts[0].author.follower_count == 120
    assert result.posts[0].url == "https://x.com/alice/status/1"
    assert result.posts[1].post_type == "quote"
    assert result.posts[1].referenced_platform_post_id == "99"
    assert result.posts[2].text == "the full long text"       # long-form text wins
    assert (result.post_reads, result.user_reads) == (3, 2)

    call = session.calls[0]
    assert call["url"].endswith("/tweets/search/recent")
    assert call["params"]["query"] == "#health -is:retweet lang:en"
    assert call["params"]["start_time"] == "2026-12-04T00:00:00Z"
    assert call["params"]["max_results"] == 10


def test_old_date_range_uses_full_archive_search():
    platform, session, _ = make_platform(FakeResponse(body={"meta": {"result_count": 0}}))
    platform.search_posts("#health", date(2026, 10, 1), date(2026, 11, 30), 10)
    assert session.calls[0]["url"].endswith("/tweets/search/all")


def test_end_date_is_clamped_to_now():
    platform, session, _ = make_platform(FakeResponse(body={"meta": {}}))
    platform.search_posts("#health", date(2026, 12, 6), date(2026, 12, 31), 10)
    assert session.calls[0]["params"]["end_time"] == "2026-12-08T11:59:30Z"


def test_pagination_keeps_limit_but_bills_everything_returned():
    page1 = {"data": [tweet(str(i)) for i in range(10)],
             "includes": {"users": USERS[:1]}, "meta": {"next_token": "NEXT"}}
    page2 = {"data": [tweet(str(i)) for i in range(10, 20)],
             "includes": {"users": USERS[:1]}, "meta": {}}
    platform, session, _ = make_platform(FakeResponse(body=page1), FakeResponse(body=page2))

    result = platform.search_posts("#health", date(2026, 12, 4), date(2026, 12, 7), 15)

    assert len(result.posts) == 15                     # we keep only the limit...
    assert result.post_reads == 20                     # ...but paid for all 20
    assert session.calls[1]["params"]["next_token"] == "NEXT"
    assert session.calls[1]["params"]["max_results"] == 10   # X's minimum page size


# --- Account timelines ---

def test_timeline_uses_pagination_token_and_no_user_reads():
    page1 = {"data": [tweet("1"), tweet("2", refs=[{"type": "retweeted", "id": "50"}])],
             "meta": {"next_token": "T2"}}
    page2 = {"data": [tweet("3")], "meta": {}}
    platform, session, _ = make_platform(FakeResponse(body=page1), FakeResponse(body=page2))
    account = PlatformAccount("u1", "alice", "Alice", "https://x.com/alice", 120)

    result = platform.fetch_account_posts(account, date(2026, 12, 1), date(2026, 12, 7), 5)

    assert [p.post_type for p in result.posts] == ["original", "repost", "original"]
    assert result.user_reads == 0
    assert session.calls[0]["url"].endswith("/users/u1/tweets")
    assert session.calls[1]["params"]["pagination_token"] == "T2"


# --- Errors and rate limits ---

def test_rate_limit_waits_then_retries():
    platform, session, slept = make_platform(
        FakeResponse(429, {"title": "Too Many Requests"}, {"retry-after": "12"}),
        FakeResponse(body={"data": [tweet("1")], "includes": {"users": USERS}, "meta": {}}),
    )
    result = platform.search_posts("#health", date(2026, 12, 4), date(2026, 12, 7), 10)
    assert len(result.posts) == 1
    assert 12.0 in slept


@pytest.mark.parametrize("status", [400, 401, 402, 403])
def test_account_wide_errors_stop_the_run(status):
    platform, _, _ = make_platform(FakeResponse(status, {"title": "Unauthorized"}))
    with pytest.raises(PlatformFatalError):
        platform.search_posts("#health", date(2026, 12, 4), date(2026, 12, 7), 10)


def test_missing_account_fails_only_that_account():
    platform, _, _ = make_platform(FakeResponse(404, {"title": "Not Found Error"}))
    account = PlatformAccount("gone", "gone", None, "https://x.com/gone", None)
    with pytest.raises(PlatformError):
        platform.fetch_account_posts(account, date(2026, 12, 1), date(2026, 12, 7), 5)


def test_error_inside_a_200_response():
    body = {"errors": [{"title": "Authorization Error", "detail": "Sorry, you are not authorized."}]}
    platform, _, _ = make_platform(FakeResponse(200, body))
    account = PlatformAccount("p", "private", None, "https://x.com/private", None)
    with pytest.raises(PlatformError, match="not authorized"):
        platform.fetch_account_posts(account, date(2026, 12, 1), date(2026, 12, 7), 5)


# --- Costs and secrets ---

def test_worst_case_cost_includes_page_overshoot():
    platform, _, _ = make_platform()
    # Asking for 3 posts still returns up to 10 posts + 10 authors.
    assert platform.worst_case_cost(SEARCH, 3) == Decimal("0.150")
    # Timeline minimum page is 5; no user reads.
    assert platform.worst_case_cost(FETCH_ACCOUNT, 3) == Decimal("0.025")
    # Above the minimum, the last page can overshoot by up to 9: 15 + 9 = 24.
    assert platform.worst_case_cost(SEARCH, 15) == Decimal("0.360")


def test_token_is_never_shown():
    platform, _, _ = make_platform()
    assert "TEST-TOKEN" not in repr(platform)


# --- Post counts ---

def bucket(day, n, key="tweet_count"):
    return {"start": f"{day}T00:00:00.000Z", "end": f"{day}T23:59:59.000Z", key: n}


def test_counts_accept_both_field_names_and_paginate():
    page1 = {"data": [bucket("2026-11-08", 5), bucket("2026-11-09", 7)],
             "meta": {"next_token": "MORE"}}
    page2 = {"data": [bucket("2026-11-10", 3, key="post_count")], "meta": {}}
    platform, session, _ = make_platform(FakeResponse(body=page1), FakeResponse(body=page2),
                                         language="en")
    result = platform.count_posts("#fluoride", date(2026, 11, 8), date(2026, 12, 7))

    assert result.total == 15
    assert result.daily == {"2026-11-08": 5, "2026-11-09": 7, "2026-11-10": 3}
    assert result.query == "#fluoride -is:retweet lang:en"
    assert result.requests == 2
    assert result.cost_usd == Decimal("0.020")         # full archive: $0.01 per request
    assert result.complete
    assert session.calls[0]["url"].endswith("/tweets/counts/all")
    assert session.calls[0]["params"]["granularity"] == "day"
    assert session.calls[1]["params"]["next_token"] == "MORE"


def test_recent_counts_are_cheaper():
    platform, session, _ = make_platform(FakeResponse(body={"data": [], "meta": {}}))
    result = platform.count_posts("#detox", date(2026, 12, 4), date(2026, 12, 7))
    assert session.calls[0]["url"].endswith("/tweets/counts/recent")
    assert result.cost_usd == Decimal("0.005")


def test_counting_stops_at_page_limit_and_says_so():
    endless = [FakeResponse(body={"data": [bucket("2026-11-08", 1)], "meta": {"next_token": "X"}})
               for _ in range(10)]
    platform, session, _ = make_platform(*endless)
    result = platform.count_posts("#detox", date(2026, 11, 8), date(2026, 12, 7))
    assert result.requests == 4 and len(session.calls) == 4
    assert not result.complete


def test_worst_case_count_cost():
    platform, _, _ = make_platform()
    assert platform.worst_case_count_cost(date(2026, 11, 8), date(2026, 12, 7)) == Decimal("0.040")
    assert platform.worst_case_count_cost(date(2026, 12, 4), date(2026, 12, 7)) == Decimal("0.020")


def test_count_page_limit_grows_with_the_window():
    from misinfo.platforms.x import max_count_pages
    assert max_count_pages(date(2026, 11, 8), date(2026, 12, 7)) == 4      # 30 days: the minimum
    assert max_count_pages(date(2025, 12, 8), date(2026, 12, 7)) == 15     # 365 days: 13 + 2 spare
    platform, _, _ = make_platform()
    assert platform.worst_case_count_cost(date(2025, 12, 8), date(2026, 12, 7)) == Decimal("0.150")


def test_year_long_count_follows_all_pages():
    pages = [FakeResponse(body={"data": [bucket(f"2026-{m:02d}-01", 10)],
                                "meta": {"next_token": "N"} if m < 12 else {}})
             for m in range(1, 13)]
    platform, session, _ = make_platform(*pages)
    result = platform.count_posts("#vaccines", date(2025, 12, 8), date(2026, 12, 7))
    assert result.requests == 12 and result.complete and result.total == 120
