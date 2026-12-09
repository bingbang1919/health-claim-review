"""Command-line interface: the only place that parses arguments.

Each command opens a database connection and calls into the other
modules. No pipeline logic lives here.

    misinfo demo                      set up and run the full synthetic demo
    misinfo init-db                   create tables (safe to repeat)
    misinfo reset-db --yes            delete ALL data and recreate tables
    misinfo load-references           load claim catalog + reference passages
    misinfo run --config FILE         start a new run
    misinfo resume RUN_ID             continue a stopped or failed run
    misinfo stats RUN_ID              print run statistics
    misinfo show RUN_ID               print the posts a run found and collected
    misinfo count-terms --terms FILE  measure post volume for candidate search terms
"""
from __future__ import annotations

import argparse
import sys
from decimal import Decimal

from misinfo import db
from misinfo.config import PROJECT_ROOT, ConfigError, RunConfig
from misinfo.pipeline import resume_run, start_run
from misinfo.references import load_references
from misinfo.show import show_run
from misinfo.volume import check_volumes, load_terms_file
from misinfo.volume import worst_case_cost as volume_worst_case
from misinfo.stats import print_run_stats

DEMO_CONFIG = PROJECT_ROOT / "configs" / "demo.json"


def confirm_spend(worst_case: Decimal, assume_yes: bool) -> bool:
    """Show the most a command could cost, and ask before spending real money."""
    if worst_case == 0:
        return True
    print(f"This could cost up to ${worst_case:.3f} of real API credits.")
    if assume_yes:
        print("Continuing (--yes given).")
        return True
    if not sys.stdin.isatty():
        print("No interactive terminal to ask in. Rerun with --yes to confirm.")
        return False
    return input("Continue? [y/N] ").strip().lower() in ("y", "yes")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="misinfo", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("demo", help="set up and run the synthetic demo end to end")
    commands.add_parser("init-db", help="create tables (safe to repeat)")
    reset = commands.add_parser("reset-db", help="DELETE ALL DATA and recreate tables")
    reset.add_argument("--yes", action="store_true", help="confirm deleting everything")
    commands.add_parser("load-references", help="load the demo catalog and references")

    run = commands.add_parser("run", help="start a new run")
    run.add_argument("--config", default=str(DEMO_CONFIG), help="run config JSON file")

    resume = commands.add_parser("resume", help="continue an unfinished run")
    resume.add_argument("run_id", type=int)
    resume.add_argument("--budget-cap", type=Decimal, help="raise the run's budget cap")

    stats = commands.add_parser("stats", help="print run statistics")
    stats.add_argument("run_id", type=int)

    show = commands.add_parser("show", help="print the posts a run found and collected")
    show.add_argument("run_id", type=int)
    show.add_argument("--account", help="only this collected account (username, no @)")

    count = commands.add_parser("count-terms", help="measure post volume for candidate terms")
    count.add_argument("--terms", default=str(PROJECT_ROOT / "configs" / "candidate_terms.json"),
                       help="terms file (JSON)")
    count.add_argument("--yes", action="store_true", help="skip the cost confirmation")

    args = parser.parse_args(argv)

    try:
        with db.connect() as conn:
            if args.command == "demo":
                db.apply_schema(conn)
                load_references(conn)
                run_id = start_run(conn, RunConfig.from_file(DEMO_CONFIG))
                print_run_stats(conn, run_id)
            elif args.command == "init-db":
                db.apply_schema(conn)
                print("Schema is up to date.")
            elif args.command == "reset-db":
                if not args.yes:
                    sys.exit("Refusing to delete all data without --yes.")
                db.reset_schema(conn)
                print("All data deleted; empty schema recreated.")
            elif args.command == "load-references":
                load_references(conn)
            elif args.command == "run":
                run_id = start_run(conn, RunConfig.from_file(args.config))
                print_run_stats(conn, run_id)
            elif args.command == "resume":
                resume_run(conn, args.run_id, args.budget_cap)
                print_run_stats(conn, args.run_id)
            elif args.command == "stats":
                print_run_stats(conn, args.run_id)
            elif args.command == "show":
                show_run(conn, args.run_id, args.account.lstrip("@") if args.account else None)
            elif args.command == "count-terms":
                terms = load_terms_file(args.terms)
                if confirm_spend(volume_worst_case(terms), args.yes):
                    db.apply_schema(conn)
                    check_volumes(conn, terms)
                else:
                    print("Cancelled. Nothing was spent.")
    except ConfigError as error:
        sys.exit(f"Configuration error: {error}")


if __name__ == "__main__":
    main()
