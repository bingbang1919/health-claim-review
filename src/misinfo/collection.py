"""Step 3: collect a consistent sample of posts from each selected account.

Two ways to sample (config: collection_mode):

* timeline: the account's most recent posts in the window, reposts
  included. Simple, but recency-biased: for an active account, 30 posts
  can cover a few hours, mostly about the day's news (run 10).

* topic: the account's OWN posts (no reposts) that mention any topic
  term, spread across time slices like discovery. This samples what the
  reports are about, from across the whole window.

Each account is handled independently: one failing account is recorded
as 'failed' and the run moves on. Rerunning only retries accounts that
are not yet 'completed', and topic collection skips slices it already has.
"""
from __future__ import annotations

from misinfo import db
from misinfo.budget import Budget
from misinfo.config import RunConfig
from misinfo.platforms.base import (FETCH_ACCOUNT, SEARCH_ACCOUNT, FetchResult, Platform,
                                    PlatformAccount, PlatformError)
from misinfo.sampling import date_slices, split_evenly


def collect(conn, platform: Platform, budget: Budget, run_id: int, config: RunConfig) -> None:
    if config.collection_mode == "topic":
        print(f"  topic search: {len(config.topic_terms)} terms, "
              f"{config.collection_slices} time slice(s) per account")

    for row in db.unfinished_collections(conn, run_id):
        account = PlatformAccount(
            platform_account_id=row["platform_account_id"],
            username=row["username"],
            display_name=row["display_name"],
            profile_url=row["profile_url"],
            follower_count=row["follower_count"],
            raw=row["raw"] or {},
        )
        limit = row["posts_requested"]
        db.start_collection(conn, row["collection_id"])

        # BudgetExceeded is deliberately NOT caught here: it stops the
        # whole run, and the remaining accounts stay 'pending' for a resume.
        # PlatformError = this one account failed: record it, move on.
        # PlatformFatalError (bad credentials, no credits) is NOT caught:
        # every remaining account would fail too, so the run stops.
        try:
            if config.collection_mode == "topic":
                found = _collect_topic(conn, platform, budget, row, account, config, limit)
            else:
                found = _collect_timeline(conn, platform, budget, row, account, config, limit)
        except PlatformError as error:
            db.finish_collection(conn, row["collection_id"], "failed", str(error))
            print(f"  @{account.username}: FAILED ({error})")
            continue

        db.finish_collection(conn, row["collection_id"], "completed")
        total = db.count_sampled_posts(conn, row["collection_id"])
        print(f"  @{account.username}: {total} of {limit} requested posts{found}")


# Each collector returns extra detail for the progress line ("" if none).

def _collect_timeline(conn, platform, budget, row, account, config, limit) -> str:
    budget.ensure_can_spend(platform.worst_case_cost(FETCH_ACCOUNT, limit))
    result = platform.fetch_account_posts(account, config.start_date, config.end_date, limit)
    budget.record_fetch(FETCH_ACCOUNT, result, platform)
    _store(conn, platform, row, result)
    return ""


def _collect_topic(conn, platform, budget, row, account, config, limit) -> str:
    slices = date_slices(config.start_date, config.end_date, config.collection_slices)
    shares = split_evenly(limit, len(slices))
    per_slice = []
    for (start, end), share in zip(slices, shares):
        if db.has_sampled_posts_between(conn, row["collection_id"], start, end):
            per_slice.append("done")          # resuming: already collected
            continue
        budget.ensure_can_spend(platform.worst_case_cost(SEARCH_ACCOUNT, share))
        result = platform.search_account_posts(account, config.topic_terms, start, end, share)
        # Cost first, in its own statement: the money is spent once X answers.
        budget.record_fetch(SEARCH_ACCOUNT, result, platform)
        _store(conn, platform, row, result)
        per_slice.append(str(len(result.posts)))

    return f" (per slice: {' / '.join(per_slice)})" if len(slices) > 1 else ""


def _store(conn, platform: Platform, row: dict, result: FetchResult) -> None:
    """Save one call's posts as a unit: all of them, or none."""
    with conn.transaction():
        for post in result.posts:
            post_id = db.upsert_post(conn, platform.name, post, row["account_id"])
            db.add_sampled_post(conn, row["collection_id"], post_id)
