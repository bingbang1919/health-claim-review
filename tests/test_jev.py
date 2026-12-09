"""Tests for the Jev adapter using fake HTTP responses (no network, no cost)."""
from decimal import Decimal

import pytest

from misinfo.classify.base import (IS_HEALTH_CLAIM, OTHER_CLAIM, STANCE, WHICH_CLAIM,
                                   CatalogOption, ClassifierError, ClassifierFatalError,
                                   SentenceInput)
from misinfo.classify.jev import (JevClassifier, build_claim_request, build_stance_request,
                                  parse_claim_response, parse_stance_response)

CATALOG = [CatalogOption("vaccines-cause-autism", "Vaccines cause autism", "MMR and autism.")]
ITEM = SentenceInput(7, "Vaccines cause autism.", "Vaccines cause autism. Wake up.")

CLAIM_BODY = {
    "model": "jev-1.14.0",
    "answers": {
        IS_HEALTH_CLAIM: {"type": "noul", "noul": 0.97},
        WHICH_CLAIM: {"type": "choice", "choice": "vaccines-cause-autism", "confidence": 0.9,
                      "probabilities": {"vaccines-cause-autism": 0.95, "other": 0.05}},
    },
    "usage": {"input_tokens": 500, "output_tokens": 30},
}
STANCE_BODY = {
    "model": "jev-1.14.0",
    "answers": {STANCE: {"type": "choice", "choice": "endorses", "confidence": 0.8,
                         "probabilities": {"endorses": 0.88, "rebuts": 0.02}}},
    "usage": {"input_tokens": 200, "output_tokens": 10},
}
OTHER_BODY = {**CLAIM_BODY, "answers": {
    **CLAIM_BODY["answers"],
    WHICH_CLAIM: {"type": "choice", "choice": "other", "probabilities": {"other": 0.7}}}}


class FakeResponse:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body or {}, headers or {}
        self.text = str(self._body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def request(self, method, url, json, headers, timeout):
        self.calls.append({"method": method, "url": url, "json": json, "headers": headers})
        return self.responses.pop(0)


def jev(*responses):
    session, slept = FakeSession(*responses), []
    return JevClassifier("TEST-KEY", session=session, sleep=slept.append), session, slept


def test_claim_request_asks_two_questions_with_context_and_other_option():
    req = build_claim_request(ITEM, CATALOG, "jev-1.14.0")
    assert req["model"] == "jev-1.14.0"
    assert req["state"] == {"sentence": "Vaccines cause autism.", "post": ITEM.post_text}
    assert set(req["questions"]) == {IS_HEALTH_CLAIM, WHICH_CLAIM}
    assert req["questions"][IS_HEALTH_CLAIM]["type"] == "noul"
    assert set(req["questions"][WHICH_CLAIM]["criteria"]) == {"vaccines-cause-autism", OTHER_CLAIM}
    assert "7" not in str(req["state"])            # no IDs or usernames are sent


def test_stance_request_names_the_chosen_claim():
    req = build_stance_request(ITEM, CATALOG[0], "jev-1.14.0")
    assert req["state"]["claim"] == "Vaccines cause autism. MMR and autism."
    assert "`claim`" in req["questions"][STANCE]["instructions"]
    assert "rebuts" in req["questions"][STANCE]["criteria"]


def test_stance_request_without_a_catalog_claim_asks_about_the_sentence():
    req = build_stance_request(ITEM, None, "jev-1.14.0")
    assert "claim" not in req["state"]
    assert "`sentence`" in req["questions"][STANCE]["instructions"]


def test_classify_makes_two_requests_and_adds_their_cost():
    classifier, session, _ = jev(FakeResponse(body=CLAIM_BODY), FakeResponse(body=STANCE_BODY))
    result = classifier.classify(ITEM, CATALOG)
    first, second = session.calls
    assert set(first["json"]["questions"]) == {IS_HEALTH_CLAIM, WHICH_CLAIM}
    assert second["json"]["state"]["claim"].startswith("Vaccines cause autism")
    assert result.answers[IS_HEALTH_CLAIM].answer == "yes"
    assert result.answers[IS_HEALTH_CLAIM].probability == 0.97
    assert result.answers[WHICH_CLAIM].answer == "vaccines-cause-autism"
    assert result.answers[WHICH_CLAIM].probability == 0.95
    assert result.answers[STANCE].answer == "endorses"
    assert result.answers[STANCE].confidence == 0.8
    assert result.answers[STANCE].raw["asked_about"] == "vaccines-cause-autism"
    assert result.model_version == "jev-1.14.0"
    assert result.input_tokens == 700
    assert result.cost_usd == 700 * Decimal("0.042") / 1_000_000


def test_other_claim_gets_the_sentence_stance_question():
    classifier, session, _ = jev(FakeResponse(body=OTHER_BODY), FakeResponse(body=STANCE_BODY))
    result = classifier.classify(ITEM, CATALOG)
    assert "claim" not in session.calls[1]["json"]["state"]
    assert result.answers[STANCE].raw["asked_about"] == "other"


def test_stored_model_name_includes_the_question_design():
    classifier, _, _ = jev()
    assert classifier.model == "jev-1.14.0+claim-stance"
    assert classifier.jev_model == "jev-1.14.0"


def test_low_probability_means_no():
    body = {**CLAIM_BODY, "answers": {**CLAIM_BODY["answers"],
                                      IS_HEALTH_CLAIM: {"type": "noul", "noul": 0.2}}}
    assert parse_claim_response(body)[0][IS_HEALTH_CLAIM].answer == "no"


def test_unexpected_shape_fails_only_that_sentence():
    with pytest.raises(ClassifierError):
        parse_claim_response({"answers": {}})
    with pytest.raises(ClassifierError):
        parse_stance_response({"answers": {}}, "other")


def test_classify_sends_key_and_posts_to_systemone():
    classifier, session, _ = jev(FakeResponse(body=CLAIM_BODY), FakeResponse(body=STANCE_BODY))
    classifier.classify(ITEM, CATALOG)
    for call in session.calls:
        assert call["method"] == "POST" and call["url"].endswith("/v1/systemone")
        assert call["headers"]["Authorization"] == "Bearer TEST-KEY"


def test_overload_is_retried():
    classifier, session, slept = jev(FakeResponse(529), FakeResponse(429, headers={"retry-after": "3"}),
                                     FakeResponse(body=CLAIM_BODY), FakeResponse(body=STANCE_BODY))
    classifier.classify(ITEM, CATALOG)
    assert slept == [2, 3.0]


@pytest.mark.parametrize("status", [401, 402, 403, 422])
def test_account_and_request_errors_stop_everything(status):
    classifier, _, _ = jev(FakeResponse(status, {"detail": "nope"}))
    with pytest.raises(ClassifierFatalError):
        classifier.classify(ITEM, CATALOG)


def test_key_is_never_shown():
    classifier, _, _ = jev()
    assert "TEST-KEY" not in repr(classifier)


def test_worst_case_is_above_actual_cost():
    classifier, _, _ = jev(FakeResponse(body=CLAIM_BODY), FakeResponse(body=STANCE_BODY))
    worst = classifier.worst_case_cost(ITEM, CATALOG)
    assert worst > classifier.classify(ITEM, CATALOG).cost_usd
