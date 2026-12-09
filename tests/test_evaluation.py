"""Tests for the evaluation sample, label parsing, and agreement metrics (no database)."""
import pytest

from misinfo.evaluation import draw, parse_sheet, readable, stratify
from misinfo.metrics import (Case, Rate, claim_match, claim_match_by_confidence, detection,
                             stance_confusion, stance_match)
from misinfo.references import claim_codes

CODES = {"vaccines-autism-link": "V1", "vaccines-ineffective": "V2", "herbs-cure-cancer": "C1"}


def row(item, health="", claim="", stance="", notes=""):
    return {"item": str(item), "sentence": "s", "post": "p", "health_claim": health,
            "claim": claim, "stance": stance, "notes": notes}


# --- claim codes -------------------------------------------------------

def test_claim_codes_number_within_each_topic_in_file_order():
    claims = [{"slug": "a", "topic": "vaccines"}, {"slug": "b", "topic": "cancer"},
              {"slug": "c", "topic": "vaccines"}, {"slug": "d", "topic": "general"}]
    assert claim_codes(claims) == {"a": "V1", "b": "C1", "c": "V2", "d": "G1"}


# --- sampling ----------------------------------------------------------

def rows(n, text):
    return [{"segment_id": i, "sentence": f"{text} {i}"} for i in range(n)]


def test_stratify_uses_health_words_after_unescaping():
    strata = stratify([{"segment_id": 1, "sentence": "The vaccine &amp; you"},
                       {"segment_id": 2, "sentence": "Great game last night"}])
    assert [r["segment_id"] for r in strata["health-words"]] == [1]
    assert [r["segment_id"] for r in strata["other"]] == [2]


def test_draw_is_reproducible_and_sized_per_stratum():
    strata = {"health-words": rows(40, "cancer"), "other": rows(30, "hello")}
    sizes = {"health-words": 5, "other": 3}
    first, second = draw(strata, sizes, seed=7), draw(strata, sizes, seed=7)
    assert first == second
    assert sum(1 for _, s in first if s == "health-words") == 5
    assert sum(1 for _, s in first if s == "other") == 3
    assert draw(strata, sizes, seed=8) != first


def test_draw_refuses_more_than_the_stratum_holds():
    with pytest.raises(ValueError, match="only 2"):
        draw({"health-words": rows(2, "x"), "other": rows(5, "y")},
             {"health-words": 3, "other": 1}, seed=1)


def test_readable_decodes_entities_and_collapses_whitespace():
    assert readable("A &amp; B\n\n  C") == "A & B C"


# --- parsing the labeling sheet -------------------------------------------

def test_parse_accepts_codes_slugs_other_and_any_case():
    labels, errors = parse_sheet([
        row(1, "Y", "v1", "Endorses", "sure"),
        row(2, "yes", "herbs-cure-cancer", "rebuts"),
        row(3, "y", "OTHER", "unclear"),
        row(4, "n"),
        row(5),                                   # unlabeled: skipped, not an error
    ], CODES)
    assert errors == []
    assert labels[1].claim == "vaccines-autism-link" and labels[1].stance == "endorses"
    assert labels[1].notes == "sure"
    assert labels[2].claim == "herbs-cure-cancer"
    assert labels[3].claim == "other"
    assert labels[4].is_health_claim is False and labels[4].claim is None
    assert 5 not in labels


def test_parse_accepts_short_stance_forms():
    labels, errors = parse_sheet([row(1, "y", "V1", "Endorse"), row(2, "y", "V1", "rebut"),
                                  row(3, "y", "V1", "question")], CODES)
    assert errors == []
    assert [labels[i].stance for i in (1, 2, 3)] == ["endorses", "rebuts", "questions"]


@pytest.mark.parametrize("bad, message", [
    (row(1, "maybe"), "should be y or n"),
    (row(1, "y", "", "endorses"), "needs a claim code"),
    (row(1, "y", "V9", "endorses"), "unknown claim"),
    (row(1, "y", "V1", "agrees"), "stance 'agrees'"),
    (row(1, "y", "V1", "re"), "stance 're'"),
    (row(1, "n", "V1"), "leave claim and stance empty"),
    (row(1, "", "V1"), "health_claim is empty"),
    (row("one", "n"), "not a number"),
])
def test_parse_reports_problems(bad, message):
    labels, errors = parse_sheet([bad], CODES)
    assert labels == {}
    assert any(message in e for e in errors), errors


def test_parse_reports_every_problem_at_once_and_duplicates():
    _, errors = parse_sheet([row(1, "maybe"), row(2, "y", "V9", "agrees"), row(3, "n"),
                             row(3, "n")], CODES)
    assert len(errors) == 4
    assert any("appears twice" in e for e in errors)


# --- metrics -----------------------------------------------------------

def case(item, gold, p, weight=1.0, gold_slug=None, pred_slug="other", p_slug=None,
         gold_stance=None, pred_stance="unclear"):
    return Case(item, "s", weight, gold, gold_slug if gold else None,
                gold_stance if gold else None, p, pred_slug, p_slug, pred_stance)


def test_detection_counts_and_rates():
    cases = [case(1, True, 0.9), case(2, True, 0.4), case(3, False, 0.6), case(4, False, 0.1),
             case(5, False, 0.2)]
    d = detection(cases, 0.5)
    assert (d["tp"], d["fn"], d["fp"], d["tn"]) == (1, 1, 1, 2)
    assert d["sensitivity"].value == 0.5
    assert d["specificity"].value == pytest.approx(2 / 3)
    assert d["precision"].value == 0.5
    assert d["npv"].value == pytest.approx(2 / 3)
    assert detection(cases, 0.3)["tp"] == 2


def test_weights_change_precision_estimate_for_the_whole_run():
    # One true claim from an oversampled stratum (weight 1), one false alarm
    # from an undersampled one (weight 9): the run has far more false alarms.
    cases = [case(1, True, 0.9, weight=1), case(2, False, 0.9, weight=9)]
    precision = detection(cases, 0.5)["precision"]
    assert precision.value == 0.5
    assert precision.weighted == pytest.approx(0.1)


def test_wilson_interval_stays_inside_zero_and_one():
    lo, hi = Rate(10, 10).interval()
    assert hi == 1.0 and 0.6 < lo < 0.8
    lo, hi = Rate(0, 5).interval()
    assert lo == 0.0 and 0.4 < hi < 0.5
    assert Rate(0, 0).interval() is None and Rate(0, 0).value is None


def test_claim_and_stance_match_only_count_gold_health_claims():
    cases = [
        case(1, True, 0.9, gold_slug="v1", pred_slug="v1", p_slug=0.9,
             gold_stance="endorses", pred_stance="endorses"),
        case(2, True, 0.9, gold_slug="other", pred_slug="v1", p_slug=0.6,
             gold_stance="rebuts", pred_stance="endorses"),
        case(3, True, 0.2, gold_slug="other", pred_slug="other", p_slug=0.3,
             gold_stance="reports", pred_stance="reports"),
        case(4, False, 0.1, pred_slug="v1"),       # not a claim: ignored
    ]
    assert (claim_match(cases).hits, claim_match(cases).total) == (2, 3)
    assert (stance_match(cases).hits, stance_match(cases).total) == (2, 3)
    bands = dict(claim_match_by_confidence(cases))
    assert (bands["≥ 0.80"].hits, bands["≥ 0.80"].total) == (1, 1)
    assert (bands["0.50–0.80"].hits, bands["0.50–0.80"].total) == (0, 1)
    assert (bands["< 0.50"].hits, bands["< 0.50"].total) == (1, 1)
    table = stance_confusion(cases, ["endorses", "rebuts", "reports"])
    assert table["rebuts"]["endorses"] == 1 and table["endorses"]["endorses"] == 1
