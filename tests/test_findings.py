"""Tests for the findings display helpers (no database)."""
import pytest

from misinfo.findings import _merge_repeats, _span, count, parse_stances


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


def test_count_uses_singular_for_one():
    assert count(1, "account") == "1 account" and count(2, "account") == "2 accounts"


def test_parse_stances_accepts_lists_and_short_forms():
    assert parse_stances("endorse, questions,endorses") == ["endorses", "questions"]
    assert parse_stances(None) == []
    with pytest.raises(ValueError, match="unknown stance"):
        parse_stances("agree")
