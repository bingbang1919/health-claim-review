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
from misinfo.config import RunConfig
from misinfo.discovery import discover, select_accounts
from misinfo.platforms import get_platform
from misinfo.platforms.base import PlatformFatalError


def start_run(conn, config: RunConfig) -> int:
    run_id = db.create_run(conn, config)
    print(f"Run {run_id} started ({config.mode} mode, platform '{config.platform}')")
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
