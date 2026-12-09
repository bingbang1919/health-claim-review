"""Tests for the cutoffs and review rules chosen from the accuracy check."""
from misinfo.classify.rules import CONFIDENT_CLAIM, HEALTH_CLAIM_CUTOFF, is_claim, review_reasons


def test_health_claim_cutoff_is_inclusive():
    assert is_claim(HEALTH_CLAIM_CUTOFF)
    assert not is_claim(HEALTH_CLAIM_CUTOFF - 0.01)


def test_confident_catalog_match_with_clear_stance_needs_no_review():
    assert review_reasons("vaccines-autism-link", 0.93, "endorses") == []


def test_low_confidence_or_other_claim_is_reviewed():
    assert review_reasons("vaccines-autism-link", CONFIDENT_CLAIM - 0.01, "endorses")
    assert review_reasons("vaccines-autism-link", None, "endorses")
    assert review_reasons("other", 0.99, "endorses") == ["claim not in the catalog"]


def test_rebuts_and_unclear_are_always_reviewed():
    assert review_reasons("vaccines-autism-link", 0.95, "rebuts") == ["stance 'rebuts' is often wrong"]
    assert review_reasons("vaccines-autism-link", 0.95, "unclear")
    assert len(review_reasons("other", 0.4, "rebuts")) == 2
