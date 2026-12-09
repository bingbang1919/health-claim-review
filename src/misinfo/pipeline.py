"""Runs the steps in order and records the outcome on the run.

A run can stop part-way (budget cap, crash, Ctrl+C). Every step checks
what is already in the database and skips finished work, so
`resume_run` simply runs the same steps again.
"""
from __future__ import annotations

from decimal import Decimal

from misinfo import db
from misinfo.budget import Budget, BudgetExceeded
from misinfo.collection import collect
from misinfo.config import ConfigError, RunConfig
from misinfo.discovery import discover, select_accounts
from misinfo.platforms import get_platform
from misinfo.platforms.base import PlatformFatalError


# Settings that decide WHAT discovery finds. A run may reuse another
# run's discovery only if all of these match; otherwise the copied
# discoveries wouldn't be what this run's config says it searched for.
DISCOVERY_SETTINGS = ("mode", "platform", "search_terms", "start_date", "end_date",
                      "language", "max_discovery_posts_per_term", "discovery_slices")


def check_discovery_reusable(conn, source_run_id: int, config: RunConfig) -> None:
    """Raise ConfigError unless `config` can reuse that run's discovery."""
    source = db.get_run(conn, source_run_id)
    if source is None:
        raise ConfigError(f"run {source_run_id} does not exist")
    if source["discovery_completed_at"] is None:
        raise ConfigError(f"run {source_run_id} never finished discovery")
    theirs = RunConfig.from_dict(source["config"]).to_dict()
    ours = config.to_dict()
    different = [key for key in DISCOVERY_SETTINGS if theirs[key] != ours[key]]
    if different:
        raise ConfigError(f"cannot reuse run {source_run_id}'s discovery: these settings "
                          f"differ: {', '.join(different)}")


def start_run(conn, config: RunConfig, reuse_discovery_from: int | None = None) -> int:
    if reuse_discovery_from is not None:
        check_discovery_reusable(conn, reuse_discovery_from, config)
    run_id = db.create_run(conn, config)
    print(f"Run {run_id} started ({config.mode} mode, platform '{config.platform}')")
    if reuse_discovery_from is not None:
        copied = db.copy_discoveries(conn, reuse_discovery_from, run_id)
        print(f"Reused {copied} discoveries from run {reuse_discovery_from} (no cost)")
    _execute(conn, run_id, config)
    return run_id


def resume_run(conn, run_id: int, new_cap: Decimal | None = None) -> None:
    run = db.get_run(conn, run_id)
    if run is None:
        raise ValueError(f"run {run_id} does not exist")
    # A "completed" run can still have failed accounts worth retrying.
    if run["status"] == "completed" and not db.unfinished_collections(conn, run_id):
        print(f"Run {run_id} is already completed; nothing to resume.")
        return
    if new_cap is not None:
        db.set_budget_cap(conn, run_id, new_cap)
    db.set_run_status(conn, run_id, "running")
    print(f"Resuming run {run_id}")
    _execute(conn, run_id, RunConfig.from_dict(run["config"]))


def _execute(conn, run_id: int, config: RunConfig) -> None:
    platform = get_platform(config.platform, language=config.language)
    run = db.get_run(conn, run_id)
    budget = Budget(conn, run_id, run["budget_cap_usd"], platform.service)

    try:
        if run["discovery_completed_at"] is None:
            print("Discovery:")
            discover(conn, platform, budget, run_id, config)
            db.mark_discovery_completed(conn, run_id)
        else:
            print("Discovery: already completed, skipping")

        print("Selecting accounts:")
        select_accounts(conn, run_id, config)

        print("Collecting account posts:")
        collect(conn, platform, budget, run_id, config)

        db.set_run_status(conn, run_id, "completed")
        print(f"Run {run_id} completed. Spent ${budget.spent():.4f}"
              + (" (simulated)" if config.mode == "demo" else ""))

    except BudgetExceeded as stop:
        db.set_run_status(conn, run_id, "stopped_budget", str(stop))
        print(f"Run {run_id} stopped by budget: {stop}")
        print(f"Resume with a higher cap:  misinfo resume {run_id} --budget-cap <dollars>")

    except PlatformFatalError as stop:
        db.set_run_status(conn, run_id, "failed", str(stop))
        print(f"Run {run_id} stopped: {stop}")
        print(f"After fixing the cause, resume with:  misinfo resume {run_id}")

    except BaseException as error:   # includes Ctrl+C
        db.set_run_status(conn, run_id, "failed", repr(error))
        raise
