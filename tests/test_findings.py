"""Tests for the findings display helpers (no database)."""
from misinfo.findings import _merge_repeats, _span


def row(username, slug, sentence):
    return {"username": username, "slug": slug, "sentence": sentence}


def test_identical_text_is_merged_per_account_and_claim():
    rows = [row("a", "v1", "Vaccines &amp; autism."), row("a", "v1", "Vaccines  & autism."),
            row("a", "v2", "Vaccines & autism."), row("b", "v1", "Vaccines & autism.")]
    merged = _merge_repeats(rows)
    assert len(merged[("a", "v1", "Vaccines & autism.")]) == 2      # entities and spacing ignored
    assert len(merged) == 3                                         # other claim, other account kept apart


def test_span_shows_one_value_or_a_range():
    assert _span([0.91, 0.912]) == "0.91"
    assert _span([0.65, None, 0.93]) == "0.65–0.93"
