"""Agreement between a classifier and hand labels. Pure math, no database.

Each labeled sentence carries a weight: how many sentences of the whole run
it stands for. The sample oversamples health-word sentences, so unweighted
rates describe the sample and weighted rates estimate the whole run.
Sensitivity is mostly unaffected by oversampling; precision (PPV) and
specificity are not, just as a case-control study can't read PPV directly.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

OTHER = "other"


@dataclass(frozen=True)
class Case:
    """One hand-labeled sentence with the classifier's answers."""
    item: int
    sentence: str
    weight: float
    gold_claim: bool
    gold_slug: str | None          # a catalog slug or "other"; None when not a claim
    gold_stance: str | None
    p_claim: float                 # classifier's probability that it is a health claim
    pred_slug: str
    p_slug: float | None
    pred_stance: str


@dataclass(frozen=True)
class Rate:
    hits: int
    total: int
    weighted: float | None = None  # estimate for the whole run

    @property
    def value(self) -> float | None:
        return self.hits / self.total if self.total else None

    def interval(self, z: float = 1.96) -> tuple[float, float] | None:
        """Wilson 95% interval. Better than value ± 1.96·SE for small n or
        rates near 0 or 1, which is exactly our situation."""
        if not self.total:
            return None
        n, p = self.total, self.hits / self.total
        centre = (p + z * z / (2 * n)) / (1 + z * z / n)
        half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
        return max(0.0, centre - half), min(1.0, centre + half)


def rate(cases: list[Case], hit) -> Rate:
    hits = [c for c in cases if hit(c)]
    weight = sum(c.weight for c in cases)
    weighted = sum(c.weight for c in hits) / weight if weight else None
    return Rate(len(hits), len(cases), weighted)


def detection(cases: list[Case], threshold: float) -> dict:
    """Health-claim detection at a probability cutoff, against the hand labels."""
    says_yes = lambda c: c.p_claim >= threshold  # noqa: E731
    positives = [c for c in cases if c.gold_claim]
    negatives = [c for c in cases if not c.gold_claim]
    flagged = [c for c in cases if says_yes(c)]
    cleared = [c for c in cases if not says_yes(c)]
    return {
        "tp": sum(1 for c in positives if says_yes(c)),
        "fn": sum(1 for c in positives if not says_yes(c)),
        "fp": sum(1 for c in negatives if says_yes(c)),
        "tn": sum(1 for c in negatives if not says_yes(c)),
        "sensitivity": rate(positives, says_yes),
        "specificity": rate(negatives, lambda c: not says_yes(c)),
        "precision": rate(flagged, lambda c: c.gold_claim),
        "npv": rate(cleared, lambda c: not c.gold_claim),
    }


def claim_match(cases: list[Case]) -> Rate:
    """Of the sentences a person called health claims, how often the
    classifier picked the same catalog claim (or 'other' for both)."""
    return rate([c for c in cases if c.gold_claim], lambda c: c.pred_slug == c.gold_slug)


def claim_match_by_confidence(cases: list[Case], cutoffs=(0.8, 0.5)) -> list[tuple[str, Rate]]:
    """Is a confident claim choice more often right? Decides when to flag for review."""
    claims = [c for c in cases if c.gold_claim and c.p_slug is not None]
    bands, upper = [], None
    for cutoff in cutoffs:
        band = [c for c in claims if c.p_slug >= cutoff and (upper is None or c.p_slug < upper)]
        label = f"≥ {cutoff:.2f}" if upper is None else f"{cutoff:.2f}–{upper:.2f}"
        bands.append((label, rate(band, lambda c: c.pred_slug == c.gold_slug)))
        upper = cutoff
    low = [c for c in claims if c.p_slug < upper]
    bands.append((f"< {upper:.2f}", rate(low, lambda c: c.pred_slug == c.gold_slug)))
    return bands


def stance_match(cases: list[Case]) -> Rate:
    return rate([c for c in cases if c.gold_claim], lambda c: c.pred_stance == c.gold_stance)


def stance_confusion(cases: list[Case], stances: list[str]) -> dict[str, dict[str, int]]:
    """rows: the person's stance; columns: the classifier's."""
    table = {g: {p: 0 for p in stances} for g in stances}
    for c in cases:
        if c.gold_claim and c.gold_stance in table and c.pred_stance in table:
            table[c.gold_stance][c.pred_stance] += 1
    return table

