"""Step 2: search each term, store matching posts and their authors,
and record which term led to which post. Then pick accounts to collect.

Platform-neutral: works with any Platform adapter.
"""
from __future__ import annotations

from misinfo import db
from misinfo.budget import Budget
from misinfo.config import RunConfig
from misinfo.platforms.base import Platform


def discover(conn, platform: Platform, budget: Budget, run_id: int, config: RunConfig) -> None:
    already_done = db.searched_terms(conn, run_id)

    for term in config.search_terms:
        if term in already_done:
            print(f"  {term}: already searched in this run, skipping")
            continue

        limit = config.max_discovery_posts_per_term
        budget.ensure_can_spend(platform.worst_case_cost(limit, include_authors=True))

        posts = platform.search_posts(term, config.start_date, config.end_date, limit)

        # Log the cost in its own statement FIRST. The money is spent the
        # moment the API answers, so the record must survive even if
        # storing the results below fails.
        budget.record("search_posts", len(posts),
                      platform.actual_cost(posts, include_authors=True))

        # Store results as one unit: all of this term's rows, or none.
        with conn.transaction():
            for post in posts:
                account_id = db.upsert_account(conn, platform.name, post.author)
                post_id = db.upsert_post(conn, platform.name, post, account_id)
                db.add_discovery(conn, run_id, term, post_id)

        print(f"  {term}: {len(posts)} posts (limit {limit})")


def select_accounts(conn, run_id: int, config: RunConfig) -> None:
    """Choose up to max_accounts discovered accounts, once per run."""
    if db.has_selection(conn, run_id):
        print("  accounts already selected for this run")
        return

    ranked = db.rank_discovered_accounts(conn, run_id, config.max_accounts)
    with conn.transaction():
        for rank, row in enumerate(ranked, start=1):
            db.add_account_collection(conn, run_id, row["account_id"], rank,
                                      config.max_posts_per_account)
    for rank, row in enumerate(ranked, start=1):
        print(f"  {rank}. @{row['username']} "
              f"({row['term_count']} terms, {row['post_count']} discovered posts)")
