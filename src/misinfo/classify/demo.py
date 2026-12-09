"""Offline keyword classifier for demo mode and tests.

Deliberately simple and fully predictable: it exists so the pipeline can
run end to end with no API key and no cost. Its answers are NOT a
judgment of anything and must never be used on real data (the pipeline
refuses to use it on live runs).
"""
from __future__ import annotations

import re

from misinfo.classify.base import (IS_HEALTH_CLAIM, NO, OTHER_CLAIM, STANCE, WHICH_CLAIM, YES,
                                   Answer, CatalogOption, Classifier, ClassifierResult,
                                   SentenceInput)

HEALTH_WORDS = re.compile(
    r"vaccin|autism|cancer|tumou?r|chemo|detox|toxin|cleanse|cure|vitamin|milk|fluorid|"
    r"sunscreen|liver|kidney|allerg|flu\b|iq\b|disease|immun|supplement", re.IGNORECASE)
REBUT_CUES = re.compile(r"\bnot found\b|\bno evidence\b|\bmyth\b|\bhave not\b|\bmostly just\b|"
                        r"\balready remove\b|\bdebunked\b|\bfalse\b", re.IGNORECASE)
REPORT_CUES = re.compile(r"\bI read\b|\baccording to\b|\bstudies say\b|\bthey say\b", re.IGNORECASE)
STOPWORDS = {"that", "with", "from", "this", "your", "they", "their", "than", "have", "will",
             "claims", "claim", "such", "often", "body", "remove", "cannot", "large", "doses"}
MIN_OVERLAP = 2


def _stems(text: str) -> set[str]:
    """Crude word stems: lowercase words of 4+ letters, cut to 5 letters."""
    return {w[:5] for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in STOPWORDS}


class DemoClassifier(Classifier):
    model = "demo-keywords"
    service = "demo"

    def classify(self, item: SentenceInput, catalog: list[CatalogOption]) -> ClassifierResult:
        sentence = item.sentence
        is_health = bool(HEALTH_WORDS.search(sentence))

        words = _stems(sentence)
        scored = sorted(((len(words & _stems(f"{c.label} {c.description or ''}")), c.slug)
                         for c in catalog), reverse=True)
        best_overlap, best_slug = scored[0] if scored else (0, OTHER_CLAIM)
        claim = best_slug if best_overlap >= MIN_OVERLAP else OTHER_CLAIM

        if REBUT_CUES.search(sentence):
            stance = "rebuts"
        elif REPORT_CUES.search(sentence):
            stance = "reports"
        elif sentence.rstrip().endswith("?"):
            stance = "questions"
        else:
            stance = "endorses"

        return ClassifierResult(
            answers={
                IS_HEALTH_CLAIM: Answer(YES if is_health else NO, 0.9 if is_health else 0.05,
                                        None, {"rule": "health keyword"}),
                WHICH_CLAIM: Answer(claim, 0.8 if claim != OTHER_CLAIM else 0.5, None,
                                    {"rule": "word overlap", "overlap": best_overlap}),
                STANCE: Answer(stance, 0.7, None, {"rule": "cue words"}),
            },
            model_version="1",
        )
