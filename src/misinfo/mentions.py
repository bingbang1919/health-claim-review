"""Turn stored classifier answers into claim mentions (findings).

Free and safe to repeat: it reads answers already paid for, applies the
rules in classify/rules.py, and replaces the run's mentions in one
transaction. Change a rule, rerun `misinfo mentions RUN_ID`, done.
"""
from __future__ import annotations

from misinfo import db
from misinfo.classify.rules import HEALTH_CLAIM_CUTOFF, is_claim, review_reasons


def mention_from(answers: dict) -> dict | None:
    """One sentence's answers -> a mention, or None if it isn't a health claim."""
    if answers["p_health_claim"] is None or not is_claim(answers["p_health_claim"]):
        return None
    reasons = review_reasons(answers["p_health_claim"], answers["claim"],
                             answers["p_claim"], answers["stance"])
    return {"segment_id": answers["segment_id"], "claim": answers["claim"],
            "stance": answers["stance"], "review_reason": "; ".join(reasons) or None}


def build_mentions(conn, run_id: int, model: str | None = None) -> None:
    model = model or db.most_used_model(conn, run_id)
    if model is None:
        print(f"Run {run_id} has no classifier answers yet (misinfo classify {run_id}).")
        return
    answers = db.answers_by_sentence(conn, run_id, model)
    mentions = [m for m in map(mention_from, answers) if m]
    db.replace_mentions(conn, run_id, model, mentions)
    review = sum(1 for m in mentions if m["review_reason"])
    print(f"Findings for run {run_id} from {model}: {len(mentions)} of {len(answers)} sentences "
          f"are health claims (p ≥ {HEALTH_CLAIM_CUTOFF}); {review} need review")
