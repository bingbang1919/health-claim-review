"""Step 2: search each term, store matching posts and their authors,
and record which term led to which post. Then pick accounts to collect.

Discovery is stratified over time (see sampling.py): the date range is
split into `discovery_slices` equal slices, and each slice gets an equal
share of the term's posts. With discovery_slices = 1 it is one search.

Platform-neutral: works with any Platform adapter.
"""
from __future__ import annotations

from misinfo import db
from misinfo.budget import Budget
from misinfo.config import RunConfig
from misinfo.platforms.base import SEARCH, Platform
from misinfo.sampling import date_slices, split_evenly


def discover(conn, platform: Platform, budget: Budget, run_id: int, config: RunConfig) -> None:
    slices = date_slices(config.start_date, config.end_date, config.discovery_slices)
    shares = split_evenly(config.max_discovery_posts_per_term, len(slices))
    if len(slices) > 1:
        print(f"  {len(slices)} time slices, up to {'/'.join(map(str, shares))} posts each per term")

    for term in config.search_terms:
        found_per_slice = []
        for (slice_start, slice_end), share in zip(slices, shares):
            # Resuming: a slice that already has results was paid for; skip it.
            if db.has_discoveries_between(conn, run_id, term, slice_start, slice_end):
                found_per_slice.append("done")
                continue

            budget.ensure_can_spend(platform.worst_case_cost(SEARCH, share))
            result = platform.search_posts(term, slice_start, slice_end, share)

            # Log the cost in its own statement FIRST. The money is spent the
            # moment the API answers, so the record must survive even if
            # storing the results below fails.
            budget.record_fetch(SEARCH, result, platform)

            # Store this slice's results as one unit: all rows, or none.
            with conn.transaction():
                for post in result.posts:
                    account_id = db.upsert_account(conn, platform.name, post.author)
                    post_id = db.upsert_post(conn, platform.name, post, account_id)
                    db.add_discovery(conn, run_id, term, post_id)
            found_per_slice.append(str(len(result.posts)))

        total = sum(int(n) for n in found_per_slice if n != "done")
        label = "new posts" if "done" in found_per_slice else "posts"
        detail = f" (per slice: {' / '.join(found_per_slice)})" if len(slices) > 1 else ""
        print(f"  {term}: {total} {label}{detail}")


def select_accounts(conn, run_id: int, config: RunConfig) -> None:
    """Choose up to max_accounts discovered accounts, once per run."""
    if db.has_selection(conn, run_id):
        print("  accounts already selected for this run")
        return

    ranked = db.rank_discovered_accounts(conn, run_id, config.max_accounts,
                                         config.min_followers)
    with conn.transaction():
        for rank, row in enumerate(ranked, start=1):
            db.add_account_collection(conn, run_id, row["account_id"], rank,
                                      config.max_posts_per_account)

    if config.min_followers:
        below = db.count_below_min_followers(conn, run_id, config.min_followers)
        print(f"  {below} discovered accounts skipped: fewer than "
              f"{config.min_followers:,} followers (or count unknown)")
    for rank, row in enumerate(ranked, start=1):
        followers = f"{row['follower_count']:,}" if row["follower_count"] is not None else "?"
        repeats = row["post_count"] - row["distinct_post_count"]
        posts = f"{row['distinct_post_count']} distinct discovered posts" + (
            f" (+{repeats} repeats)" if repeats else "")
        print(f"  {rank}. @{row['username']} ({row['term_count']} terms, {posts}, "
              f"{followers} followers)")
    if not ranked:
        print("  no accounts met the selection rules; nothing to collect")
