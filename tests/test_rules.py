"""Tests for the cutoffs and review rules chosen from the accuracy check."""
from misinfo.classify.rules import CONFIDENT_CLAIM, HEALTH_CLAIM_CUTOFF, is_claim, review_reasons


def test_health_claim_cutoff_is_inclusive():
    assert is_claim(HEALTH_CLAIM_CUTOFF)
    assert not is_claim(HEALTH_CLAIM_CUTOFF - 0.01)


def test_confident_catalog_match_with_clear_stance_needs_no_review():
    assert review_reasons("vaccines-autism-link", 0.93, "endorses") == []


def test_low_confidence_catalog_match_is_reviewed():
    assert review_reasons("vaccines-autism-link", CONFIDENT_CLAIM - 0.01, "endorses")
    assert review_reasons("vaccines-autism-link", None, "endorses")


def test_claims_not_in_the_catalog_are_never_queued():
    assert review_reasons("other", 0.3, "endorses") == []
    assert review_reasons("other", 0.99, "rebuts") == []


def test_rebuts_and_unclear_are_always_reviewed():
    assert review_reasons("vaccines-autism-link", 0.95, "rebuts") == ["stance 'rebuts' is often wrong"]
    assert review_reasons("vaccines-autism-link", 0.95, "unclear")
    assert len(review_reasons("vaccines-autism-link", 0.4, "rebuts")) == 2


# --- turning answers into findings ---------------------------------------

from misinfo.mentions import mention_from  # noqa: E402


def answers(p_health=0.9, claim="vaccines-autism-link", p_claim=0.9, stance="endorses"):
    return {"segment_id": 5, "p_health_claim": p_health, "claim": claim,
            "p_claim": p_claim, "stance": stance}


def test_not_a_claim_gives_no_mention():
    assert mention_from(answers(p_health=0.59)) is None
    assert mention_from(answers(p_health=None)) is None


def test_confident_claim_is_a_mention_without_review():
    m = mention_from(answers())
    assert m == {"segment_id": 5, "claim": "vaccines-autism-link", "stance": "endorses",
                 "review_reason": None}


def test_review_reasons_are_joined():
    m = mention_from(answers(p_claim=0.5, stance="rebuts"))
    assert m["review_reason"] == "claim match below 80% confidence; stance 'rebuts' is often wrong"


def test_other_claim_is_a_mention_without_review():
    m = mention_from(answers(claim="other", p_claim=0.4, stance="rebuts"))
    assert m["claim"] == "other" and m["review_reason"] is None
