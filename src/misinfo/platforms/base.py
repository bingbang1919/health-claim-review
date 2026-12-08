"""What every platform adapter must provide.

The rest of the pipeline only ever talks to the `Platform` interface and
the two data classes below. It never sees X's (or anyone's) raw API
format. Adding a platform means writing one new adapter file; discovery,
collection, and the database code stay the same.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

# The post types the database accepts (see posts.post_type in schema.sql).
POST_TYPES = ("original", "repost", "quote", "reply", "unknown")


class PlatformError(Exception):
    """A platform call failed (network error, deleted account, rate limit...)."""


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

    @abstractmethod
    def search_posts(self, term: str, start: date, end: date,
                     max_results: int) -> list[PlatformPost]:
        """Posts matching a hashtag or keyword, newest first, with authors."""

    @abstractmethod
    def fetch_account_posts(self, account: PlatformAccount, start: date, end: date,
                            max_results: int) -> list[PlatformPost]:
        """An account's own posts in the date range, newest first."""

    # --- Cost helpers, used by the budget before and after each call ---

    def worst_case_cost(self, max_results: int, include_authors: bool) -> Decimal:
        """Most a call could cost. Checked BEFORE calling, so we never overspend."""
        users = max_results if include_authors else 0
        return max_results * self.price_per_post_read + users * self.price_per_user_read

    def actual_cost(self, posts: list[PlatformPost], include_authors: bool) -> Decimal:
        """What a completed call cost, based on what it actually returned."""
        users = len({p.author.platform_account_id for p in posts}) if include_authors else 0
        return len(posts) * self.price_per_post_read + users * self.price_per_user_read
