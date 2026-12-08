"""Step 3: collect a consistent sample of posts from each selected account.

Each account is handled independently: one failing account is recorded
as 'failed' and the run moves on. Rerunning only retries accounts that
are not yet 'completed'.
"""
from __future__ import annotations

from misinfo import db
from misinfo.budget import Budget
from misinfo.config import RunConfig
from misinfo.platforms.base import Platform, PlatformAccount, PlatformError


def collect(conn, platform: Platform, budget: Budget, run_id: int, config: RunConfig) -> None:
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

        # BudgetExceeded is deliberately NOT caught here: it stops the
        # whole run, and the remaining accounts stay 'pending' for a resume.
        budget.ensure_can_spend(platform.worst_case_cost(limit, include_authors=False))
        db.start_collection(conn, row["collection_id"])

        try:
            posts = platform.fetch_account_posts(account, config.start_date,
                                                 config.end_date, limit)
        except PlatformError as error:
            db.finish_collection(conn, row["collection_id"], "failed", str(error))
            print(f"  @{account.username}: FAILED ({error})")
            continue

        budget.record("fetch_account_posts", len(posts),
                      platform.actual_cost(posts, include_authors=False))

        with conn.transaction():
            for post in posts:
                post_id = db.upsert_post(conn, platform.name, post, row["account_id"])
                db.add_sampled_post(conn, row["collection_id"], post_id)
            db.finish_collection(conn, row["collection_id"], "completed")

        missing_text = sum(1 for p in posts if not p.text)
        note = f", {missing_text} without text" if missing_text else ""
        print(f"  @{account.username}: {len(posts)} of {limit} requested posts{note}")
