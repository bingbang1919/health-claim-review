"""Tests for the classifier interface and the offline demo classifier."""
import json

import pytest

from misinfo.classify import get_classifier
from misinfo.classify.base import (IS_HEALTH_CLAIM, OTHER_CLAIM, QUESTIONS, STANCE, STANCES,
                                   WHICH_CLAIM, CatalogOption, SentenceInput)
from misinfo.config import PROJECT_ROOT

CATALOG = [CatalogOption(c["slug"], c["label"], c["description"]) for c in json.loads(
    (PROJECT_ROOT / "fixtures" / "claim_catalog.json").read_text())["claims"]]
DEMO = get_classifier("demo")


def answers(sentence, post=None):
    result = DEMO.classify(SentenceInput(1, sentence, post or sentence), CATALOG)
    return {q: a.answer for q, a in result.answers.items()}


def test_every_question_is_answered_with_allowed_values():
    result = DEMO.classify(SentenceInput(1, "Vaccines cause autism.", ""), CATALOG)
    assert set(result.answers) == set(QUESTIONS)
    assert result.answers[IS_HEALTH_CLAIM].answer in ("yes", "no")
    assert result.answers[WHICH_CLAIM].answer in {c.slug for c in CATALOG} | {OTHER_CLAIM}
    assert result.answers[STANCE].answer in STANCES


def test_stances_must_match_the_database():
    schema = (PROJECT_ROOT / "db" / "schema.sql").read_text()
    for stance in STANCES:
        assert f"'{stance}'" in schema


@pytest.mark.parametrize("sentence, expected", [
    ("Vaccines cause autism.", {"is_health_claim": "yes", "which_claim": "vaccines-cause-autism",
                                "stance": "endorses"}),
    ("Raw milk cured my allergies!", {"is_health_claim": "yes",
                                      "which_claim": "raw-milk-safer-than-pasteurized"}),
    ("Garlic soup recipe for cozy evenings.", {"is_health_claim": "no", "which_claim": OTHER_CLAIM}),
    ("Is autism linked to the vaccine schedule?", {"stance": "questions"}),
    ("Large studies have looked for a link and have not found one.", {"stance": "rebuts"}),
])
def test_demo_rules(sentence, expected):
    got = answers(sentence)
    assert {k: got[k] for k in expected} == expected


def test_demo_classifier_is_free_and_versioned():
    result = DEMO.classify(SentenceInput(1, "Vaccines cause autism.", ""), CATALOG)
    assert result.cost_usd == 0 and result.model_version == "1"
    assert DEMO.worst_case_cost(SentenceInput(1, "x", ""), CATALOG) == 0


def test_unknown_classifier():
    with pytest.raises(ValueError):
        get_classifier("crystal-ball")
