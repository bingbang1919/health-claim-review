"""Tests for the Jev adapter using fake HTTP responses (no network, no cost)."""
from decimal import Decimal

import pytest

from misinfo.classify.base import (IS_HEALTH_CLAIM, OTHER_CLAIM, STANCE, WHICH_CLAIM,
                                   CatalogOption, ClassifierError, ClassifierFatalError,
                                   SentenceInput)
from misinfo.classify.jev import JevClassifier, build_request, parse_response

CATALOG = [CatalogOption("vaccines-cause-autism", "Vaccines cause autism", "MMR and autism.")]
ITEM = SentenceInput(7, "Vaccines cause autism.", "Vaccines cause autism. Wake up.")

GOOD = {
    "model": "jev-1.13.0",
    "answers": {
        IS_HEALTH_CLAIM: {"type": "noul", "noul": 0.97},
        WHICH_CLAIM: {"type": "choice", "choice": "vaccines-cause-autism", "confidence": 0.9,
                      "probabilities": {"vaccines-cause-autism": 0.95, "other": 0.05}},
        STANCE: {"type": "choice", "choice": "endorses", "confidence": 0.8,
                 "probabilities": {"endorses": 0.88, "rebuts": 0.02}},
    },
    "usage": {"input_tokens": 500, "output_tokens": 40},
}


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


def test_request_asks_three_questions_with_context_and_other_option():
    req = build_request(ITEM, CATALOG, "jev-1.13.0")
    assert req["model"] == "jev-1.13.0"
    assert req["state"] == {"sentence": "Vaccines cause autism.", "post": ITEM.post_text}
    assert req["questions"][IS_HEALTH_CLAIM]["type"] == "noul"
    assert set(req["questions"][WHICH_CLAIM]["criteria"]) == {"vaccines-cause-autism", OTHER_CLAIM}
    assert "rebuts" in req["questions"][STANCE]["criteria"]
    assert "7" not in str(req["state"])            # no IDs or usernames are sent


def test_response_is_parsed_and_costed():
    result = parse_response(GOOD)
    assert result.answers[IS_HEALTH_CLAIM].answer == "yes"
    assert result.answers[IS_HEALTH_CLAIM].probability == 0.97
    assert result.answers[WHICH_CLAIM].answer == "vaccines-cause-autism"
    assert result.answers[WHICH_CLAIM].probability == 0.95
    assert result.answers[STANCE].confidence == 0.8
    assert result.model_version == "jev-1.13.0"
    assert result.cost_usd == 500 * Decimal("0.042") / 1_000_000


def test_low_probability_means_no():
    body = {**GOOD, "answers": {**GOOD["answers"], IS_HEALTH_CLAIM: {"type": "noul", "noul": 0.2}}}
    assert parse_response(body).answers[IS_HEALTH_CLAIM].answer == "no"


def test_unexpected_shape_fails_only_that_sentence():
    with pytest.raises(ClassifierError):
        parse_response({"answers": {}})


def test_classify_sends_key_and_posts_to_systemone():
    classifier, session, _ = jev(FakeResponse(body=GOOD))
    classifier.classify(ITEM, CATALOG)
    call = session.calls[0]
    assert call["method"] == "POST" and call["url"].endswith("/v1/systemone")
    assert call["headers"]["Authorization"] == "Bearer TEST-KEY"


def test_overload_is_retried():
    classifier, session, slept = jev(FakeResponse(529), FakeResponse(429, headers={"retry-after": "3"}),
                                     FakeResponse(body=GOOD))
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
    classifier, _, _ = jev()
    assert classifier.worst_case_cost(ITEM, CATALOG) > parse_response(GOOD).cost_usd
