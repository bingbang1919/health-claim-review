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


def finding(user, slug, post, stance=0.9, match=0.8, health=0.95, review=False, rank=1):
    return {"username": user, "slug": slug, "label": slug.upper(), "post_id": post,
            "stance": "endorses", "p_stance": stance, "p_claim": match, "p_health": health,
            "needs_review": review, "selection_rank": rank, "follower_count": 5000}


def test_account_profiles_average_per_account_and_per_claim():
    from misinfo.findings import account_profiles
    rows = [finding("a", "v1", 1, stance=0.9, match=0.8), finding("a", "v1", 1, stance=0.7, match=0.6),
            finding("a", "v2", 2, stance=0.5, match=1.0, review=True),
            finding("b", "v1", 9, rank=2)]
    a, b = account_profiles(rows, {"a": 10, "b": 4})
    assert (a["username"], a["sentences"], a["posts"], a["sampled"], a["claim_count"]) == ("a", 3, 2, 10, 2)
    assert a["stance"] == pytest.approx(0.7) and a["match"] == pytest.approx(0.8)
    assert a["review"] == 1
    v1 = a["claims"][0]
    assert (v1["slug"], v1["sentences"], v1["posts"]) == ("v1", 2, 1)
    assert v1["stance"] == pytest.approx(0.8) and v1["match"] == pytest.approx(0.7)
    assert b["posts"] == 1 and b["sampled"] == 4


def test_account_profiles_order_by_posts_with_findings_then_rank():
    from misinfo.findings import account_profiles
    rows = [finding("low", "v1", 1, rank=1), finding("high", "v1", 2, rank=5),
            finding("high", "v1", 3, rank=5)]
    assert [p["username"] for p in account_profiles(rows, {})] == ["high", "low"]
