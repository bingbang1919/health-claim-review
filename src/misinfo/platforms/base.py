"""What every platform adapter must provide.

The rest of the pipeline only ever talks to the `Platform` interface and
the data classes below. It never sees X's (or anyone's) raw API format.
Adding a platform means writing one new adapter file; discovery,
collection, and the database code stay the same.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

# The post types the database accepts (see posts.post_type in schema.sql).
POST_TYPES = ("original", "repost", "quote", "reply", "unknown")

SEARCH = "search_posts"
FETCH_ACCOUNT = "fetch_account_posts"
SEARCH_ACCOUNT = "search_account_posts"   # one account's posts matching topic terms


class PlatformError(Exception):
    """One request failed (account deleted or private, one bad response...).

    The run records the failure and carries on with the next item.
    """


class PlatformFatalError(Exception):
    """The platform cannot be used at all right now (bad credentials, out of
    credits, invalid request format). Retrying other items would fail too,
    so the whole run stops and can be resumed after the cause is fixed.

    Deliberately NOT a subclass of PlatformError, so code that catches
    PlatformError for one account does not accidentally swallow it.
    """


@dataclass(frozen=True)
class PlatformAccount:
    platform_account_id: str        # stable ID, or canonical URL if no ID exists
    username: str | None
    display_name: str | None
    profile_url: str
    follower_count: int | None
    raw: dict = field(default_factory=dict)   # original API data, kept for traceability


@dataclass(frozen=True)
class PlatformPost:
    platform_post_id: str
    author: PlatformAccount
    text: str | None                # None when the post has no text (e.g. image only)
    url: str
    posted_at: datetime | None
    post_type: str                  # one of POST_TYPES
    referenced_platform_post_id: str | None   # the reposted/quoted/replied-to post
    raw: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.post_type not in POST_TYPES:
            raise ValueError(f"unknown post_type {self.post_type!r}")


@dataclass(frozen=True)
class FetchResult:
    """Posts returned by a call, plus what the platform billed for it.

    These can differ: X has a minimum page size, so asking for 3 posts
    still returns (and charges for) 10. We keep 3 but pay for 10.
    """
    posts: list[PlatformPost]
    post_reads: int                 # billed post reads
    user_reads: int                 # billed user reads


@dataclass(frozen=True)
class CountResult:
    """How many posts matched a query, per day, without fetching any posts."""
    query: str                      # exact query sent, so the result is reproducible
    total: int
    daily: dict[str, int]           # "2026-11-08" -> 41
    requests: int                   # billed requests
    cost_usd: Decimal
    complete: bool = True           # False if a page limit stopped counting early


def stable_id(platform_id: str | None, canonical_url: str | None) -> str:
    """Prefer the platform's own ID; fall back to the canonical URL."""
    if platform_id:
        return platform_id
    if canonical_url:
        return canonical_url
    raise PlatformError("item has neither a platform ID nor a canonical URL")


class Platform(ABC):
    """Base class for platform adapters."""

    name: str                       # stored in accounts.platform / posts.platform
    service: str                    # label used in usage_log.service
    price_per_post_read: Decimal
    price_per_user_read: Decimal
    min_page_size: dict[str, int] = {SEARCH: 1, FETCH_ACCOUNT: 1, SEARCH_ACCOUNT: 1}

    @abstractmethod
    def search_posts(self, term: str, start: date, end: date,
                     max_results: int) -> FetchResult:
        """Posts matching a hashtag or keyword, newest first, with authors."""

    @abstractmethod
    def fetch_account_posts(self, account: PlatformAccount, start: date, end: date,
                            max_results: int) -> FetchResult:
        """An account's own posts in the date range, newest first."""

    # --- Optional: topic search within one account (collection_mode "topic") ---

    def search_account_posts(self, account: PlatformAccount, terms: list[str],
                             start: date, end: date, max_results: int) -> FetchResult:
        """The account's own posts (no reposts) matching ANY of the terms,
        newest first. The author is already known, so no user reads."""
        raise NotImplementedError(f"{self.name} cannot search within an account")

    # --- Optional: post counts (used to choose search terms) ---

    def count_posts(self, term: str, start: date, end: date) -> CountResult:
        """Daily number of posts matching a term, without fetching posts."""
        raise NotImplementedError(f"{self.name} cannot count posts")

    def worst_case_count_cost(self, start: date, end: date) -> Decimal:
        """Most counting one term over this date range could cost."""
        raise NotImplementedError(f"{self.name} cannot count posts")

    # --- Cost helpers, used by the budget before and after each call ---

    def worst_case_cost(self, operation: str, max_results: int) -> Decimal:
        """Most a call could cost. Checked BEFORE calling, so we never overspend.

        If the limit is below the minimum page size, one minimum-size page
        comes back. Otherwise the last page can overshoot by up to
        (minimum page size - 1) posts. A search can also return one author
        per post.
        """
        smallest = self.min_page_size[operation]
        posts = smallest if max_results <= smallest else max_results + smallest - 1
        users = posts if operation == SEARCH else 0
        return posts * self.price_per_post_read + users * self.price_per_user_read

    def cost_of(self, result: FetchResult) -> Decimal:
        """What a completed call cost, from what the platform billed."""
        return (result.post_reads * self.price_per_post_read
                + result.user_reads * self.price_per_user_read)
