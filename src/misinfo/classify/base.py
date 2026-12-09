"""What every classifier (Jev, or the offline demo one) must provide.

Same idea as platforms/base.py: the rest of the pipeline talks to this
interface only, so swapping the demo classifier for Jev changes nothing
else. Every sentence gets the same three questions:

    is_health_claim  yes/no: does the sentence make a health claim?
    which_claim      which catalog claim it matches, or "other"
    stance           how the author relates to the claim

All three answers are stored exactly as given (classifications table).
Turning them into decisions (thresholds, "needs review") happens later,
in code we can change and rerun without asking the classifier again.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal

# Must match the CHECK constraints on classifications.question and
# claim_mentions.stance in schema.sql.
IS_HEALTH_CLAIM = "is_health_claim"
WHICH_CLAIM = "which_claim"
STANCE = "stance"
QUESTIONS = (IS_HEALTH_CLAIM, WHICH_CLAIM, STANCE)

YES, NO = "yes", "no"
OTHER_CLAIM = "other"      # which_claim answer when no catalog claim fits

STANCES = {
    "endorses": "The author asserts or promotes the claim as true.",
    "questions": "The author raises the claim as a question or insinuation without asserting it.",
    "rebuts": "The author argues the claim is false or misleading.",
    "reports": "The author relays what someone else says, without taking a side.",
    "unclear": "The author's position on the claim can't be determined.",
}


class ClassifierError(Exception):
    """One sentence could not be classified; the rest can continue."""


class ClassifierFatalError(Exception):
    """Every later request would fail too (bad key, no credit): stop."""


@dataclass(frozen=True)
class CatalogOption:
    slug: str
    label: str
    description: str | None


@dataclass(frozen=True)
class SentenceInput:
    segment_id: int
    sentence: str       # the sentence being judged (HTML entities decoded)
    post_text: str      # the whole post, as context only


@dataclass(frozen=True)
class Answer:
    answer: str                 # "yes"/"no", a catalog slug or "other", or a stance
    probability: float | None   # yes/no: P(yes); choices: P(chosen answer)
    confidence: float | None    # the classifier's own confidence, if it gives one
    raw: dict = field(default_factory=dict)   # the classifier's answer object, as-is


@dataclass(frozen=True)
class ClassifierResult:
    answers: dict[str, Answer]          # one per question in QUESTIONS
    model_version: str | None           # e.g. "jev-1.13.0"
    input_tokens: int = 0
    cost_usd: Decimal = Decimal("0")


class Classifier(ABC):
    model: str        # stored in classifications.model, e.g. "jev" or "demo-keywords"
    service: str      # label in usage_log.service

    @abstractmethod
    def classify(self, item: SentenceInput, catalog: list[CatalogOption]) -> ClassifierResult:
        """Answer all three questions for one sentence."""

    def worst_case_cost(self, item: SentenceInput, catalog: list[CatalogOption]) -> Decimal:
        """Most classifying this sentence could cost (checked before calling)."""
        return Decimal("0")
