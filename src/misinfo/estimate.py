"""Cost preview: the most a run (or the rest of a resumed run) could cost,
worked out BEFORE any API call is made.

The estimate is a worst case, built from the same per-call worst cases
the budget checks during the run (Platform.worst_case_cost), so the
preview and the budget can't disagree. Real runs usually cost less:
a search may find fewer posts than its share, and an author who shows
up several times is billed once per day.

Two separate limits apply, and the smaller one wins:
  * the worst case of the work still to do
  * what is left of the run's budget cap (the budget stops the run
    before any call that could take it past the cap)
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Callable

from misinfo import db
from misinfo.config import RunConfig
from misinfo.platforms.base import FETCH_ACCOUNT, SEARCH, SEARCH_ACCOUNT, Platform
from misinfo.sampling import date_slices, split_evenly


@dataclass(frozen=True)
class CostEstimate:
    searches: int               # search calls still to make (term x slice)
    discovery_usd: Decimal
    accounts: int               # accounts still to collect
    collection_usd: Decimal
    accounts_known: bool        # False = not selected yet, so max_accounts is assumed

    @property
    def total_usd(self) -> Decimal:
        return self.discovery_usd + self.collection_usd


def estimate(config: RunConfig, platform: Platform,
             slice_done: Callable[[str, object, object], bool] = lambda term, start, end: False,
             pending_collections: list[int] | None = None) -> CostEstimate:
    """Worst-case cost of the work still to do.

    slice_done(term, start, end): has this search already been done? (resuming)
    pending_collections: posts requested for each account still to collect,
        or None if accounts haven't been selected yet (assume max_accounts).
    """
    slices = date_slices(config.start_date, config.end_date, config.discovery_slices)
    shares = split_evenly(config.max_discovery_posts_per_term, len(slices))

    searches, discovery = 0, Decimal("0")
    for term in config.search_terms:
        for (start, end), share in zip(slices, shares):
            if not slice_done(term, start, end):
                searches += 1
                discovery += platform.worst_case_cost(SEARCH, share)

    accounts_known = pending_collections is not None
    if not accounts_known:
        pending_collections = [config.max_posts_per_account] * config.max_accounts
    collection = sum((_collection_worst_case(config, platform, n) for n in pending_collections),
                     Decimal("0"))

    return CostEstimate(searches, discovery, len(pending_collections), collection, accounts_known)


def _collection_worst_case(config: RunConfig, platform: Platform, posts: int) -> Decimal:
    """Worst case for collecting one account (all slices, in topic mode)."""
    if config.collection_mode == "topic":
        shares = split_evenly(posts, config.collection_slices)
        return sum((platform.worst_case_cost(SEARCH_ACCOUNT, n) for n in shares), Decimal("0"))
    return platform.worst_case_cost(FETCH_ACCOUNT, posts)


def estimate_remaining(conn, run_id: int, config: RunConfig, platform: Platform) -> CostEstimate:
    """Worst-case cost of resuming an existing run: skips work already done."""
    run = db.get_run(conn, run_id)
    if run["discovery_completed_at"] is not None:
        def slice_done(term, start, end):
            return True
    else:
        def slice_done(term, start, end):
            return db.has_discoveries_between(conn, run_id, term, start, end)

    pending = None
    if db.has_selection(conn, run_id):
        pending = [row["posts_requested"] for row in db.unfinished_collections(conn, run_id)]
    return estimate(config, platform, slice_done, pending)


def print_preview(est: CostEstimate, cap: Decimal, spent: Decimal, live: bool) -> Decimal:
    """Print the preview and return the most the run can actually spend."""
    left_in_cap = max(cap - spent, Decimal("0"))
    most = min(est.total_usd, left_in_cap)

    print("Cost preview (worst case" + ("" if live else ", simulated: no real money") + "):")
    print(f"  Discovery:  {est.searches} searches, up to ${est.discovery_usd:.2f}")
    note = "" if est.accounts_known else " (not selected yet, so max_accounts is assumed)"
    print(f"  Collection: {est.accounts} accounts{note}, up to ${est.collection_usd:.2f}")
    print(f"  Total worst case: ${est.total_usd:.2f}")
    print(f"  Budget cap: ${cap:.2f}" + (f" (${spent:.2f} already spent)" if spent else ""))
    if est.total_usd > left_in_cap:
        print(f"  The cap is lower than the worst case, so the run may stop early "
              f"(resumable with a higher cap).")
    print(f"  Most this can spend: ${most:.2f}")
    if live and most > 0:
        print("  Check that your API account's own spend limit allows this; otherwise "
              "the platform refuses requests part-way (the run can be resumed).")
    return most
