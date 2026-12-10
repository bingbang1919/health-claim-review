"""Command-line interface: the only place that parses arguments.

Each command opens a database connection and calls into the other
modules. No pipeline logic lives here.

    misinfo demo                      set up and run the full synthetic demo
    misinfo init-db                   create tables (safe to repeat)
    misinfo reset-db --yes            delete ALL data and recreate tables
    misinfo load-references           load claim catalog + reference passages
    misinfo load-catalog              load the real claim catalog (catalog/claims.json)
    misinfo run --config FILE         preview the cost, confirm, start a new run
    misinfo resume RUN_ID             preview the cost, confirm, continue a run
    misinfo stats RUN_ID              print run statistics
    misinfo show RUN_ID               print the posts a run found and collected
    misinfo coverage RUN_ID           share of each hashtag's yearly posts from the run's accounts
    misinfo count-terms --terms FILE  measure post volume for candidate search terms
    misinfo segment RUN_ID            split a run's authored posts into sentences (free)
    misinfo classify RUN_ID           answer the three questions for every sentence
    misinfo mentions RUN_ID           apply the review rules to stored answers (free)
    misinfo findings RUN_ID           show what the classifier found, account by account
    misinfo page RUN_ID               write the findings as a web page (reports/run-N-findings.html)
    misinfo eval-sample RUN_ID --name N   draw sentences to hand-label; writes eval/N.csv
    misinfo eval-import N             read hand labels from eval/N.csv
    misinfo eval-report N             compare the classifier with the hand labels
"""
from __future__ import annotations

import argparse
import signal
import sys
from decimal import Decimal

from misinfo import db
from misinfo.config import PROJECT_ROOT, ConfigError, RunConfig
from misinfo.estimate import estimate, estimate_remaining, print_preview
from misinfo.pipeline import check_discovery_reusable, resume_run, start_run
from misinfo.platforms import get_platform
from misinfo.references import REAL_CATALOG, load_catalog, load_references
from misinfo.segment import segment_run
from misinfo.classify import get_classifier
from misinfo.classify.run import classify_run
from misinfo.classify.base import ClassifierFatalError
from misinfo.budget import BudgetExceeded
from misinfo import evaluation
from misinfo.mentions import build_mentions
from misinfo.show import show_run
from misinfo.findings import show_findings
from misinfo.volume import check_volumes, load_terms_file
from misinfo.volume import worst_case_cost as volume_worst_case
from misinfo.stats import print_run_stats

DEMO_CONFIG = PROJECT_ROOT / "configs" / "demo.json"


def confirm_redo(count: int, model: str, assume_yes: bool) -> bool:
    """Deleting answers is cheap to redo but still a deletion: ask."""
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        print("Refusing to delete answers without a terminal; pass --yes.")
        return False
    reply = input(f"Delete {model}'s answers for {count} sample sentences and ask again? [y/N] ")
    return reply.strip().lower() in ("y", "yes")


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


def preview_new_run(config: RunConfig, assume_yes: bool, reusing_discovery: bool = False) -> bool:
    """Cost preview before a new run; asks for confirmation in live mode."""
    platform = get_platform(config.platform, language=config.language)
    if reusing_discovery:
        est = estimate(config, platform, slice_done=lambda term, start, end: True)
    else:
        est = estimate(config, platform)
    most = print_preview(est, config.budget_cap_usd,
                         Decimal("0"), live=config.mode == "live")
    return config.mode != "live" or confirm_spend(most, assume_yes)


def preview_resume(conn, run_id: int, new_cap: Decimal | None, assume_yes: bool) -> bool:
    """Cost preview for the rest of an existing run."""
    run = db.get_run(conn, run_id)
    if run is None:
        sys.exit(f"Run {run_id} does not exist.")
    config = RunConfig.from_dict(run["config"])
    platform = get_platform(config.platform, language=config.language)
    cap = new_cap if new_cap is not None else run["budget_cap_usd"]
    most = print_preview(estimate_remaining(conn, run_id, config, platform), cap,
                         db.run_spent(conn, run_id), live=config.mode == "live")
    return config.mode != "live" or confirm_spend(most, assume_yes)


def main(argv: list[str] | None = None) -> None:
    # `misinfo findings 15 | head` should stop quietly, not print a traceback.
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    parser = argparse.ArgumentParser(prog="misinfo", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("demo", help="set up and run the synthetic demo end to end")
    commands.add_parser("init-db", help="create tables (safe to repeat)")
    reset = commands.add_parser("reset-db", help="DELETE ALL DATA and recreate tables")
    reset.add_argument("--yes", action="store_true", help="confirm deleting everything")
    commands.add_parser("load-references", help="load the demo catalog and references")
    load_cat = commands.add_parser("load-catalog", help="load the real claim catalog")
    load_cat.add_argument("--file", default=str(REAL_CATALOG), help="catalog JSON file")

    run = commands.add_parser("run", help="start a new run")
    run.add_argument("--config", default=str(DEMO_CONFIG), help="run config JSON file")
    run.add_argument("--yes", action="store_true", help="skip the cost confirmation")
    run.add_argument("--reuse-discovery", type=int, metavar="RUN_ID",
                     help="copy this earlier run's discovery instead of searching again")

    resume = commands.add_parser("resume", help="continue an unfinished run")
    resume.add_argument("run_id", type=int)
    resume.add_argument("--budget-cap", type=Decimal, help="raise the run's budget cap")
    resume.add_argument("--yes", action="store_true", help="skip the cost confirmation")

    stats = commands.add_parser("stats", help="print run statistics")
    stats.add_argument("run_id", type=int)

    cover = commands.add_parser("coverage",
                                help="share of each term's posts that came from the run's accounts")
    cover.add_argument("run_id", type=int)

    show = commands.add_parser("show", help="print the posts a run found and collected")
    show.add_argument("run_id", type=int)
    show.add_argument("--account", help="only this collected account (username, no @)")

    count = commands.add_parser("count-terms", help="measure post volume for candidate terms")
    count.add_argument("--terms", default=str(PROJECT_ROOT / "configs" / "candidate_terms.json"),
                       help="terms file (JSON)")
    count.add_argument("--yes", action="store_true", help="skip the cost confirmation")

    segment = commands.add_parser("segment", help="split a run's authored posts into sentences")
    segment.add_argument("run_id", type=int)

    classify = commands.add_parser("classify", help="classify every sentence of a run")
    classify.add_argument("run_id", type=int)
    classify.add_argument("--classifier", choices=["demo", "jev"],
                          help="default: demo for demo runs, jev for live runs")
    classify.add_argument("--yes", action="store_true", help="skip the cost confirmation")
    classify.add_argument("--sample", metavar="NAME", help="only the sentences of this eval sample")
    classify.add_argument("--redo", action="store_true",
                          help="with --sample: replace this model's earlier answers (after a catalog change)")

    mentions = commands.add_parser("mentions", help="rebuild claim findings from stored answers (free)")
    mentions.add_argument("run_id", type=int)
    mentions.add_argument("--model", help="whose answers to use (default: the one that classified most)")

    page = commands.add_parser("page", help="write the findings as a web page to open in a browser")
    page.add_argument("run_id", type=int)
    page.add_argument("--out", help="file to write (default: reports/run-N-findings.html)")

    found = commands.add_parser("findings", help="show what the classifier found, per account")
    found.add_argument("run_id", type=int)
    found.add_argument("--account", help="only this account (username)")
    found.add_argument("--claim", help="only this claim: a code like V2, or a slug")
    found.add_argument("--review", action="store_true", help="only findings that need review")
    found.add_argument("--gaps", action="store_true",
                       help="claims NOT in the catalog instead (possible catalog gaps)")
    found.add_argument("--stance", help="only these stances, e.g. endorses or endorses,questions")
    found.add_argument("--supporting", action="store_true",
                       help="only sentences that endorse the claim (same as --stance endorses)")
    found.add_argument("--summary", action="store_true",
                       help="one line per claim: sentence counts and which accounts")
    found.add_argument("--by-account", action="store_true",
                       help="one block per account: each claim with average scores")
    found.add_argument("--min-stance", type=float, metavar="P",
                       help="only findings where Jev's stance confidence is at least P (0-1)")

    sample = commands.add_parser("eval-sample", help="draw sentences to hand-label")
    sample.add_argument("run_id", type=int)
    sample.add_argument("--name", required=True, help="a name for the sample, e.g. run15-v1")
    sample.add_argument("--health-words", type=int, default=evaluation.DEFAULT_SIZES["health-words"],
                        help="sentences to draw that contain health words")
    sample.add_argument("--other", type=int, default=evaluation.DEFAULT_SIZES["other"],
                        help="sentences to draw from the rest")
    sample.add_argument("--seed", type=int, default=evaluation.DEFAULT_SEED)

    eval_import = commands.add_parser("eval-import", help="read hand labels from a sheet")
    eval_import.add_argument("name")
    eval_import.add_argument("--file", help="default: eval/NAME.csv")
    eval_import.add_argument("--labeler", default=evaluation.DEFAULT_LABELER)

    report = commands.add_parser("eval-report", help="compare the classifier with hand labels")
    report.add_argument("name")
    report.add_argument("--model", default=None,
                        help="stored model name to compare (default: the current Jev design)")
    report.add_argument("--labeler", default=evaluation.DEFAULT_LABELER)

    args = parser.parse_args(argv)

    try:
        with db.connect() as conn:
            if args.command == "demo":
                db.apply_schema(conn)
                load_references(conn)
                run_id = start_run(conn, RunConfig.from_file(DEMO_CONFIG))
                print()
                segment_run(conn, run_id)
                classify_run(conn, run_id, get_classifier("demo"))
                build_mentions(conn, run_id, "demo-keywords")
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
            elif args.command == "load-catalog":
                db.apply_schema(conn)
                try:
                    load_catalog(conn, args.file)
                except ValueError as error:
                    sys.exit(f"Catalog not loaded: {error}")
            elif args.command == "run":
                config = RunConfig.from_file(args.config)
                db.apply_schema(conn)
                if args.reuse_discovery is not None:
                    check_discovery_reusable(conn, args.reuse_discovery, config)
                if not preview_new_run(config, args.yes, args.reuse_discovery is not None):
                    print("Cancelled. Nothing was spent and no run was created.")
                    return
                run_id = start_run(conn, config, reuse_discovery_from=args.reuse_discovery)
                print_run_stats(conn, run_id)
            elif args.command == "resume":
                if not preview_resume(conn, args.run_id, args.budget_cap, args.yes):
                    print("Cancelled. Nothing was spent; the run is unchanged.")
                    return
                resume_run(conn, args.run_id, args.budget_cap)
                print_run_stats(conn, args.run_id)
            elif args.command == "stats":
                print_run_stats(conn, args.run_id)
            elif args.command == "coverage":
                from misinfo.coverage import print_coverage
                print_coverage(conn, args.run_id)
            elif args.command == "show":
                show_run(conn, args.run_id, args.account.lstrip("@") if args.account else None)
            elif args.command == "segment":
                db.apply_schema(conn)
                segment_run(conn, args.run_id)
            elif args.command == "classify":
                run = db.get_run(conn, args.run_id)
                if run is None:
                    sys.exit(f"Run {args.run_id} does not exist.")
                name = args.classifier or ("demo" if run["mode"] == "demo" else "jev")
                try:
                    classifier = get_classifier(name)
                except ValueError:
                    sys.exit(f"The {name} classifier isn't available yet.")
                db.apply_schema(conn)
                only = None
                if args.redo and not args.sample:
                    sys.exit("--redo only works with --sample.")
                if args.sample:
                    sample = db.get_eval_sample(conn, args.sample)
                    if sample is None or sample["run_id"] != args.run_id:
                        sys.exit(f"Run {args.run_id} has no eval sample named {args.sample!r}.")
                    only = [row["segment_id"] for row in db.eval_items(conn, sample["id"])]
                    if args.redo:
                        if not confirm_redo(len(only), classifier.model, args.yes):
                            sys.exit("Cancelled.")
                        removed = db.delete_classifications(conn, args.run_id, only, classifier.model)
                        print(f"Removed {removed} earlier answers from {classifier.model}.")
                try:
                    classify_run(conn, args.run_id, classifier,
                                 confirm=lambda worst: confirm_spend(worst, args.yes), only=only)
                    if only is None:
                        build_mentions(conn, args.run_id, classifier.model)
                except (ClassifierFatalError, BudgetExceeded) as stop:
                    sys.exit(f"Classification stopped: {stop}\n"
                             f"Answers stored so far are kept; rerun to continue.")
            elif args.command == "mentions":
                db.apply_schema(conn)
                build_mentions(conn, args.run_id, args.model)
            elif args.command == "page":
                from misinfo.webpage import write_page
                try:
                    write_page(conn, args.run_id, args.out)
                except ValueError as error:
                    sys.exit(str(error))
            elif args.command == "findings":
                from misinfo.findings import parse_stances
                try:
                    stances = parse_stances(args.stance)
                except ValueError as error:
                    sys.exit(str(error))
                if args.min_stance is not None and not 0 <= args.min_stance <= 1:
                    sys.exit("--min-stance is a confidence between 0 and 1, like 0.7.")
                if args.supporting and "endorses" not in stances:
                    stances.append("endorses")
                show_findings(conn, args.run_id, args.account, args.claim, args.review, args.gaps,
                              stances, args.summary, args.min_stance, args.by_account)
            elif args.command == "eval-sample":
                db.apply_schema(conn)
                sizes = {"health-words": args.health_words, "other": args.other}
                try:
                    evaluation.create_sample(conn, args.run_id, args.name, sizes, args.seed)
                except ValueError as error:
                    sys.exit(f"No sample made: {error}")
            elif args.command == "eval-import":
                try:
                    if not evaluation.import_labels(conn, args.name, args.file, args.labeler):
                        sys.exit(1)
                except (ValueError, FileNotFoundError) as error:
                    sys.exit(f"Nothing imported: {error}")
            elif args.command == "eval-report":
                from misinfo.classify.jev import DEFAULT_NAME
                evaluation.print_report(conn, args.name, args.model or DEFAULT_NAME, args.labeler)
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
