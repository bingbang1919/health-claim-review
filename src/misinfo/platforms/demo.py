"""Synthetic demo platform: serves fixtures/demo_posts.json.

It behaves like a real platform (date filtering, result limits, newest
first, an account that fails) so the real pipeline code is exercised,
but it makes no network calls and spends no money.

Its prices copy X's pay-per-use prices so the budget logic runs exactly
as it would live. Those amounts are SIMULATED: they appear in usage_log
under service 'demo' and runs.mode = 'demo', never as real spending.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from misinfo.config import PROJECT_ROOT
from misinfo.platforms.base import (CountResult, FetchResult, Platform, PlatformAccount,
                                   PlatformError, PlatformPost)

DEFAULT_FIXTURE = PROJECT_ROOT / "fixtures" / "demo_posts.json"
HASHTAG_PATTERN = re.compile(r"#\w+")


class DemoPlatform(Platform):
    name = "demo"
    service = "demo"
    price_per_post_read = Decimal("0.005")   # mirrors X: $0.005 per post read
    price_per_user_read = Decimal("0.010")   # mirrors X: $0.010 per user read

    def __init__(self, fixture_path: Path = DEFAULT_FIXTURE) -> None:
        with open(fixture_path, encoding="utf-8") as f:
            data = json.load(f)
        self._accounts = {a["id"]: self._to_account(a) for a in data["accounts"]}
        self._failing_ids = {a["id"] for a in data["accounts"] if a.get("simulate_failure")}
        self._posts = [self._to_post(p) for p in data["posts"]]

    # --- Platform interface ---

    def search_posts(self, term, start, end, max_results):
        # Reposts are excluded, like X's search query (-is:retweet): a
        # discovery should be something the account wrote, not passed along.
        matches = [p for p in self._posts
                   if p.post_type != "repost"
                   and _in_range(p.posted_at, start, end) and _matches(p.text, term)]
        posts = _newest_first(matches)[:max_results]
        authors = {p.author.platform_account_id for p in posts}
        return FetchResult(posts, post_reads=len(posts), user_reads=len(authors))

    def search_account_posts(self, account, terms, start, end, max_results):
        if account.platform_account_id in self._failing_ids:
            raise PlatformError(
                f"Simulated failure: could not search posts for @{account.username}")
        matches = [p for p in self._posts
                   if p.author.platform_account_id == account.platform_account_id
                   and p.post_type != "repost"
                   and _in_range(p.posted_at, start, end)
                   and any(_matches(p.text, term) for term in terms)]
        posts = _newest_first(matches)[:max_results]
        return FetchResult(posts, post_reads=len(posts), user_reads=0)

    def fetch_account_posts(self, account, start, end, max_results):
        if account.platform_account_id in self._failing_ids:
            raise PlatformError(
                f"Simulated failure: could not load posts for @{account.username}")
        own = [p for p in self._posts
               if p.author.platform_account_id == account.platform_account_id
               and _in_range(p.posted_at, start, end)]
        posts = _newest_first(own)[:max_results]
        return FetchResult(posts, post_reads=len(posts), user_reads=0)

    def count_posts(self, term, start, end):
        """Counts from the fixtures; free. Mirrors X's query (reposts excluded)."""
        daily: dict[str, int] = {}
        day = start
        while day <= end:
            daily[day.isoformat()] = 0
            day += timedelta(days=1)
        for post in self._posts:
            if (post.post_type != "repost" and _in_range(post.posted_at, start, end)
                    and _matches(post.text, term)):
                daily[post.posted_at.date().isoformat()] += 1
        return CountResult(query=f"{term} -is:retweet", total=sum(daily.values()),
                           daily=daily, requests=1, cost_usd=Decimal("0"))

    def worst_case_count_cost(self, start, end):
        return Decimal("0")

    # --- Converting fixture JSON into the shared data classes ---
    # A real adapter (x.py) does the same job for X's API responses.

    @staticmethod
    def _to_account(a: dict) -> PlatformAccount:
        return PlatformAccount(
            platform_account_id=a["id"],
            username=a["username"],
            display_name=a.get("display_name"),
            profile_url=f"https://example.org/demo/{a['username']}",
            follower_count=a.get("follower_count"),
            raw=a,
        )

    def _to_post(self, p: dict) -> PlatformPost:
        author = self._accounts[p["author_id"]]
        return PlatformPost(
            platform_post_id=p["id"],
            author=author,
            text=p.get("text"),
            url=f"https://example.org/demo/{author.username}/posts/{p['id']}",
            posted_at=datetime.fromisoformat(p["created_at"].replace("Z", "+00:00")),
            post_type=p.get("type", "unknown"),
            referenced_platform_post_id=p.get("referenced_id"),
            raw=p,
        )


def _in_range(posted_at: datetime | None, start: date, end: date) -> bool:
    return posted_at is not None and start <= posted_at.date() <= end


def _matches(text: str | None, term: str) -> bool:
    """Hashtag terms match hashtags exactly; other terms match as substrings."""
    if not text:
        return False
    if term.startswith("#"):
        return term.lower() in {tag.lower() for tag in HASHTAG_PATTERN.findall(text)}
    return term.lower() in text.lower()


def _newest_first(posts: list[PlatformPost]) -> list[PlatformPost]:
    # Ties broken by ID so the order (and so the sample) is always the same.
    return sorted(posts, key=lambda p: (p.posted_at, p.platform_post_id), reverse=True)
