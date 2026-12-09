"""Jev (TypeSafe AI) classifier, called directly over HTTP.

One request per sentence asks all three questions at once:

    POST https://api.typesafe.ai/v1/systemone
    {"model": "jev-1.13.0",
     "state": {"sentence": "...", "post": "..."},
     "questions": {"is_health_claim": {"type": "noul", ...},
                   "which_claim":     {"type": "choice", "criteria": {...}},
                   "stance":          {"type": "choice", "criteria": {...}}}}

* "noul" is a yes/no question; Jev answers with P(yes).
* "choice" picks exactly one option ID and gives probabilities for all.
* The question IDs never reach the model, so each question's full
  meaning is in its `instructions`. Backticked names point at state fields.
* The post is included as CONTEXT only: a sentence like "vaccines cause
  autism" means the opposite inside a post that refutes it.

Only the sentence and post text are sent: never usernames or IDs.
The model version is pinned, so answers don't shift if Jev is updated;
it is part of `model`, so answers from two versions can coexist.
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
OTHER_DESCRIPTION = "None of the claims above fits, or there is no health claim."


def build_request(item: SentenceInput, catalog: list[CatalogOption], model: str) -> dict:
    claims = {c.slug: f"{c.label}. {c.description}" if c.description else c.label
              for c in catalog}
    claims[OTHER_CLAIM] = OTHER_DESCRIPTION
    return {
        "model": model,
        "state": {"sentence": item.sentence, "post": item.post_text},
        "questions": {
            IS_HEALTH_CLAIM: {"type": "noul", "instructions": INSTRUCTIONS[IS_HEALTH_CLAIM]},
            WHICH_CLAIM: {"type": "choice", "instructions": INSTRUCTIONS[WHICH_CLAIM],
                          "criteria": claims},
            STANCE: {"type": "choice", "instructions": INSTRUCTIONS[STANCE],
                     "criteria": dict(STANCES)},
        },
    }


def parse_response(body: dict) -> ClassifierResult:
    """Turn Jev's JSON into our Answer objects (raw kept as-is)."""
    try:
        answers = body["answers"]
        health = answers[IS_HEALTH_CLAIM]
        p_yes = float(health["noul"])
        parsed = {IS_HEALTH_CLAIM: Answer(YES if p_yes >= 0.5 else NO, p_yes, None, health)}
        for question in (WHICH_CLAIM, STANCE):
            a = answers[question]
            choice = a["choice"]
            parsed[question] = Answer(choice, (a.get("probabilities") or {}).get(choice),
                                      a.get("confidence"), a)
    except (KeyError, TypeError, ValueError) as error:
        raise ClassifierError(f"unexpected Jev response shape ({error!r})") from None
    tokens = int((body.get("usage") or {}).get("input_tokens") or 0)
    return ClassifierResult(parsed, body.get("model"), tokens, tokens * PRICE_PER_INPUT_TOKEN)


class JevClassifier(Classifier):
    service = "typesafe"

    def __init__(self, api_key: str, model: str = PINNED_MODEL,
                 session: requests.Session | None = None, sleep=time.sleep) -> None:
        self._headers = {"Authorization": f"Bearer {api_key}",
                         "Content-Type": "application/json"}
        self.model = model
        self.session = session or requests.Session()
        self.sleep = sleep

    def __repr__(self) -> str:   # never show the key, even in a traceback
        return f"JevClassifier({self.model}, <key hidden>)"

    def classify(self, item: SentenceInput, catalog: list[CatalogOption]) -> ClassifierResult:
        body = self._post("/systemone", build_request(item, catalog, self.model))
        return parse_response(body)

    def worst_case_cost(self, item: SentenceInput, catalog: list[CatalogOption]) -> Decimal:
        # English averages about 4 characters per token, but emoji and rare
        # scripts can take several tokens per character. Twice the request
        # JSON's length in characters is a generous upper bound on tokens.
        chars = len(json.dumps(build_request(item, catalog, self.model), ensure_ascii=False))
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
