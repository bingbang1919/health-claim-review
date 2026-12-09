"""Run a classifier over every sentence of a run's authored posts.

Safe to repeat and to stop part-way: a sentence already classified by
this model in this run is skipped, and each sentence's answers are
stored together (all three or none).
"""
from __future__ import annotations

import html
from decimal import Decimal
from typing import Callable

from misinfo import db
from misinfo.budget import Budget
from misinfo.classify.base import (WHICH_CLAIM, Answer, CatalogOption, Classifier,
                                   ClassifierError, SentenceInput)

PROGRESS_EVERY = 100


def classify_run(conn, run_id: int, classifier: Classifier,
                 confirm: Callable[[Decimal], bool] | None = None,
                 only: list[int] | None = None) -> None:
    """confirm(worst_case_usd) is asked before any paid call; returning
    False cancels with nothing spent. None means no question (demo).
    only: classify just these segment ids (an evaluation sample)."""
    run = db.get_run(conn, run_id)
    if run is None:
        print(f"Run {run_id} does not exist.")
        return
    is_demo_run = run["mode"] == "demo"
    if not is_demo_run and classifier.service == "demo":
        print("The demo classifier is for demo runs only; its answers mean nothing on real posts.")
        return

    catalog = [CatalogOption(**row) for row in db.catalog_options(conn, synthetic=is_demo_run)]
    if not catalog:
        kind = "synthetic (load-references)" if is_demo_run else "real"
        print(f"No {kind} catalog claims are loaded, so there is nothing to match against.")
        return
    slugs = [c.slug for c in catalog]

    todo = db.segments_to_classify(conn, run_id, classifier.model, only)
    print(f"Classifying run {run_id} with {classifier.model}: {len(todo)} sentences to do, "
          f"{len(catalog)} catalog claims")
    # X sends "&amp;" etc.; the classifier should read what a person reads.
    # Stored text keeps the entities, so quote offsets stay exact.
    items = [SentenceInput(row["segment_id"], html.unescape(row["sentence"]),
                           html.unescape(row["post_text"])) for row in todo]

    worst = sum((classifier.worst_case_cost(item, catalog) for item in items), Decimal("0"))
    budget = Budget(conn, run_id, run["budget_cap_usd"], classifier.service)
    if items and worst > 0:
        print(f"  Worst case: ${worst:.4f} (run budget: ${budget.spent():.2f} of "
              f"${run['budget_cap_usd']:.2f} spent)")
        if confirm is not None and not confirm(worst):
            print("  Cancelled. Nothing was spent.")
            return

    done = failed = 0
    for item in items:
        budget.ensure_can_spend(classifier.worst_case_cost(item, catalog))
        try:
            result = classifier.classify(item, catalog)
        except ClassifierError as error:
            failed += 1
            print(f"  sentence {item.segment_id}: FAILED ({error})")
            continue

        if result.cost_usd or result.input_tokens:
            # Cost first, in its own statement: it is spent once the API answers.
            budget.record("classify:input_tokens", result.input_tokens, result.cost_usd)

        answers = dict(result.answers)
        # Record which options were offered, so a later catalog change can't
        # make an old "which_claim" answer ambiguous.
        claim = answers[WHICH_CLAIM]
        answers[WHICH_CLAIM] = Answer(claim.answer, claim.probability, claim.confidence,
                                      {**claim.raw, "options": slugs})
        db.insert_classifications(conn, run_id, item.segment_id, classifier.model,
                                  result.model_version, answers)
        done += 1
        if done % PROGRESS_EVERY == 0:
            print(f"  {done} of {len(items)} done")

    spent = f", ${budget.spent():.4f} run total" if worst > 0 else ""
    print(f"  classified {done} sentences" + (f", {failed} failed (rerun to retry)" if failed else "")
          + spent)
