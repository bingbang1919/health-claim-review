"""Run a classifier over every sentence of a run's authored posts.

Safe to repeat and to stop part-way: a sentence already classified by
this model in this run is skipped, and each sentence's answers are
stored together (all three or none).
"""
from __future__ import annotations

import html

from misinfo import db
from misinfo.budget import Budget
from misinfo.classify.base import (WHICH_CLAIM, Answer, CatalogOption, Classifier,
                                   ClassifierError, SentenceInput)

PROGRESS_EVERY = 100


def classify_run(conn, run_id: int, classifier: Classifier) -> None:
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

    todo = db.segments_to_classify(conn, run_id, classifier.model)
    print(f"Classifying run {run_id} with {classifier.model}: {len(todo)} sentences to do, "
          f"{len(catalog)} catalog claims")
    budget = Budget(conn, run_id, run["budget_cap_usd"], classifier.service)

    done = failed = 0
    for row in todo:
        item = SentenceInput(
            segment_id=row["segment_id"],
            # X sends "&amp;" etc.; the classifier should read what a person reads.
            # Stored text keeps the entities, so quote offsets stay exact.
            sentence=html.unescape(row["sentence"]),
            post_text=html.unescape(row["post_text"]),
        )
        budget.ensure_can_spend(classifier.worst_case_cost(item, catalog))
        try:
            result = classifier.classify(item, catalog)
        except ClassifierError as error:
            failed += 1
            print(f"  sentence {row['segment_id']}: FAILED ({error})")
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
        db.insert_classifications(conn, run_id, row["segment_id"], classifier.model,
                                  result.model_version, answers)
        done += 1
        if done % PROGRESS_EVERY == 0:
            print(f"  {done} of {len(todo)} done")

    print(f"  classified {done} sentences" + (f", {failed} failed (rerun to retry)" if failed else ""))
