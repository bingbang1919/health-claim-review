"""Jev (TypeSafe AI) classifier, called directly over HTTP.

Two requests per sentence:

    POST https://api.typesafe.ai/v1/systemone
    1. {"model": "jev-1.14.0",
        "state": {"sentence": "...", "post": "..."},
        "questions": {"is_health_claim": {"type": "noul", ...},
                      "which_claim":     {"type": "choice", "criteria": {...}}}}
    2. {"state": {"sentence": "...", "post": "...", "claim": "<the claim picked in 1>"},
        "questions": {"stance": {"type": "choice", "criteria": {...}}}}

Why two: stance only means something relative to a claim. Asked in the
same request, Jev had to guess which claim, and on hostile anti-vaccine
posts it often judged the author's stance on the OPPONENT's view (that
vaccines are safe) and answered "rebuts" (6 of 32 hand-labeled claims).
Naming the catalog claim fixes the question to the one people label.

* "noul" is a yes/no question; Jev answers with P(yes).
* "choice" picks exactly one option ID and gives probabilities for all.
* The question IDs never reach the model, so each question's full
  meaning is in its `instructions`. Backticked names point at state fields.
* The post is included as CONTEXT only: a sentence like "vaccines cause
  autism" means the opposite inside a post that refutes it.

Only the sentence and post text are sent: never usernames or IDs.
The Jev version is pinned, so answers don't shift if Jev is updated. The
stored model name is "<jev version>+<method>", so answers from another
Jev version or an earlier question design are kept apart, not overwritten.
"""
from __future__ import annotations

import json
import time
from decimal import Decimal

import requests

from misinfo.classify.base import (IS_HEALTH_CLAIM, NO, OTHER_CLAIM, STANCE, STANCES,
                                   WHICH_CLAIM, YES, Answer, CatalogOption, Classifier,
                                   ClassifierError, ClassifierFatalError, ClassifierResult,
                                   SentenceInput)

BASE_URL = "https://api.typesafe.ai/v1"
PINNED_MODEL = "jev-1.14.0"   # what jev-latest resolved to on 2026-12-09
# The question design. Answers stored before this existed (one request,
# stance not tied to a claim) are under the bare name "jev-1.14.0".
METHOD = "claim-stance"
DEFAULT_NAME = f"{PINNED_MODEL}+{METHOD}"
# USD per input token ($0.042 per million, as listed for Jev). Output tokens
# are free. Check the TypeSafe console; update here if the price changes.
PRICE_PER_INPUT_TOKEN = Decimal("0.042") / Decimal(1_000_000)
MAX_ATTEMPTS = 4

INSTRUCTIONS = {
    IS_HEALTH_CLAIM: (
        "Does `sentence` state or imply a claim about health that could be true or false: "
        "about disease, medicine, vaccines, treatments, cures, nutrition, toxins, or how the "
        "body works? Use `post` only as context for what `sentence` means. A health topic "
        "mentioned without any claim (a recipe, a product name alone, a political opinion) "
        "is not a health claim."
    ),
    WHICH_CLAIM: (
        "Which of these claims is the health claim in `sentence` about? Pick the claim it "
        "asserts, questions, reports, or argues against. Use `post` only as context. Pick "
        "other if `sentence` makes no health claim or its claim is not in the list."
    ),
    STANCE: (
        "What is the author's position on the health claim in `sentence`? Read `post` for "
        "context: a sentence that repeats a claim inside a post refuting it rebuts the claim."
    ),
}
# Used when a catalog claim was picked: stance on THAT claim.
STANCE_ON_CLAIM = (
    "What is the author's position on `claim`, as shown by `sentence`? Judge the position "
    "on `claim` itself, not on the people or opinions the author argues with. Read `post` "
    "for context: a sentence that repeats `claim` inside a post refuting it rebuts `claim`."
)
OTHER_DESCRIPTION = "None of the claims above fits, or there is no health claim."


def claim_text(option: CatalogOption) -> str:
    return f"{option.label}. {option.description}" if option.description else option.label


def build_claim_request(item: SentenceInput, catalog: list[CatalogOption], model: str) -> dict:
    """Request 1: is it a health claim, and which catalog claim?"""
    claims = {c.slug: claim_text(c) for c in catalog}
    claims[OTHER_CLAIM] = OTHER_DESCRIPTION
    return {
        "model": model,
        "state": {"sentence": item.sentence, "post": item.post_text},
        "questions": {
            IS_HEALTH_CLAIM: {"type": "noul", "instructions": INSTRUCTIONS[IS_HEALTH_CLAIM]},
            WHICH_CLAIM: {"type": "choice", "instructions": INSTRUCTIONS[WHICH_CLAIM],
                          "criteria": claims},
        },
    }


def build_stance_request(item: SentenceInput, claim: CatalogOption | None, model: str) -> dict:
    """Request 2: the author's stance on the claim from request 1. With no
    catalog claim ("other"), the stance is on whatever claim the sentence makes."""
    state = {"sentence": item.sentence, "post": item.post_text}
    if claim is None:
        instructions = INSTRUCTIONS[STANCE]
    else:
        state["claim"] = claim_text(claim)
        instructions = STANCE_ON_CLAIM
    return {
        "model": model,
        "state": state,
        "questions": {STANCE: {"type": "choice", "instructions": instructions,
                               "criteria": dict(STANCES)}},
    }


def _choice(a: dict) -> Answer:
    choice = a["choice"]
    return Answer(choice, (a.get("probabilities") or {}).get(choice), a.get("confidence"), a)


def _tokens(body: dict) -> int:
    return int((body.get("usage") or {}).get("input_tokens") or 0)


def parse_claim_response(body: dict) -> tuple[dict, int]:
    """Request 1's answers (raw kept as-is) and its input tokens."""
    try:
        answers = body["answers"]
        health = answers[IS_HEALTH_CLAIM]
        p_yes = float(health["noul"])
        parsed = {IS_HEALTH_CLAIM: Answer(YES if p_yes >= 0.5 else NO, p_yes, None, health),
                  WHICH_CLAIM: _choice(answers[WHICH_CLAIM])}
    except (KeyError, TypeError, ValueError) as error:
        raise ClassifierError(f"unexpected Jev response shape ({error!r})") from None
    return parsed, _tokens(body)


def parse_stance_response(body: dict, asked_about: str) -> tuple[Answer, int]:
    try:
        answer = _choice(body["answers"][STANCE])
    except (KeyError, TypeError, ValueError) as error:
        raise ClassifierError(f"unexpected Jev response shape ({error!r})") from None
    # Record which claim the stance is about, next to Jev's raw answer.
    answer = Answer(answer.answer, answer.probability, answer.confidence,
                    {**answer.raw, "asked_about": asked_about})
    return answer, _tokens(body)


class JevClassifier(Classifier):
    service = "typesafe"

    def __init__(self, api_key: str, jev_model: str = PINNED_MODEL,
                 session: requests.Session | None = None, sleep=time.sleep) -> None:
        self._headers = {"Authorization": f"Bearer {api_key}",
                         "Content-Type": "application/json"}
        self.jev_model = jev_model                 # sent to the API
        self.model = f"{jev_model}+{METHOD}"       # stored with every answer
        self.session = session or requests.Session()
        self.sleep = sleep

    def __repr__(self) -> str:   # never show the key, even in a traceback
        return f"JevClassifier({self.model}, <key hidden>)"

    def classify(self, item: SentenceInput, catalog: list[CatalogOption]) -> ClassifierResult:
        body = self._post("/systemone", build_claim_request(item, catalog, self.jev_model))
        answers, tokens = parse_claim_response(body)
        picked = answers[WHICH_CLAIM].answer
        claim = next((c for c in catalog if c.slug == picked), None)
        stance_body = self._post("/systemone", build_stance_request(item, claim, self.jev_model))
        answers[STANCE], stance_tokens = parse_stance_response(stance_body, picked)
        tokens += stance_tokens
        return ClassifierResult(answers, body.get("model"), tokens, tokens * PRICE_PER_INPUT_TOKEN)

    def worst_case_cost(self, item: SentenceInput, catalog: list[CatalogOption]) -> Decimal:
        # English averages about 4 characters per token, but emoji and rare
        # scripts can take several tokens per character. Twice the request
        # JSON's length in characters is a generous upper bound on tokens.
        # The stance request is sized for the longest claim it could name.
        size = lambda request: len(json.dumps(request, ensure_ascii=False))  # noqa: E731
        stance = max([size(build_stance_request(item, c, self.jev_model)) for c in catalog]
                     + [size(build_stance_request(item, None, self.jev_model))])
        chars = size(build_claim_request(item, catalog, self.jev_model)) + stance
        return 2 * chars * PRICE_PER_INPUT_TOKEN

    def list_models(self) -> dict:
        return self._get("/models")

    # --- HTTP with retries ---

    def _post(self, path: str, payload: dict) -> dict:
        return self._request("POST", path, payload)

    def _get(self, path: str) -> dict:
        return self._request("GET", path, None)

    def _request(self, method: str, path: str, payload: dict | None) -> dict:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = self.session.request(method, BASE_URL + path, json=payload,
                                                headers=self._headers, timeout=30)
            except requests.RequestException as error:
                if attempt == MAX_ATTEMPTS:
                    raise ClassifierError(f"network error: {type(error).__name__}") from None
                self.sleep(2 ** attempt)
                continue

            status = response.status_code
            if status == 200:
                return response.json()
            # 429 = rate limited, 529 = overloaded, 5xx = server trouble: wait and retry.
            if (status in (429, 529) or status >= 500) and attempt < MAX_ATTEMPTS:
                wait = float(response.headers.get("retry-after") or 2 ** attempt)
                self.sleep(min(wait, 60))
                continue
            detail = (response.text or "")[:300]
            if status in (401, 402, 403):
                # Bad key or no credit: every later request would fail too.
                raise ClassifierFatalError(f"Jev returned {status}: {detail}")
            if status == 422:
                # The request shape is the same for every sentence, so a
                # validation error means a bug to fix, not one bad sentence.
                raise ClassifierFatalError(f"Jev rejected the request (422): {detail}")
            raise ClassifierError(f"Jev returned {status}: {detail}")
        raise ClassifierError("Jev kept failing after retries")
