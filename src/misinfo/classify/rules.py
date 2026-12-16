"""How raw classifier answers become findings. Chosen from the accuracy
check on sample run15-v1 (80 hand-labeled sentences, 2026-12-09); see LOG.md.

Kept apart from the classifier on purpose: answers are stored raw, so these
cutoffs can change later without asking Jev anything again.
"""
from __future__ import annotations

from misinfo.classify.base import OTHER_CLAIM

# p(health claim) at or above this counts as a claim. Set low to miss less:
# on the sample, 0.4 catches 30 of 32 real claims (0.6 caught 28), but false
# alarms rise from 6 to 13 of 48 non-claims.
HEALTH_CLAIM_CUTOFF = 0.4

# Claims from the cutoff up to here are borderline: counted, but marked
# uncertain, so the extra false alarms stay out of the confident totals.
CONFIDENT_HEALTH_CLAIM = 0.6

# Jev's claim choice was right 16 of 16 times at p >= 0.8, and much less
# often below it, so a match below this is uncertain.
CONFIDENT_CLAIM = 0.8

# Jev's "rebuts" was right only 2 of 8 times: on hostile or sarcastic
# anti-vaccine replies it said "rebuts" when the author endorsed the claim.
# Reporting a spreader as a debunker is the worst error, so always check.
ALWAYS_REVIEW_STANCES = frozenset({"rebuts", "unclear"})


def is_claim(p_health_claim: float) -> bool:
    return p_health_claim >= HEALTH_CLAIM_CUTOFF


def review_reasons(p_health_claim: float, claim: str, p_claim: float | None,
                   stance: str) -> list[str]:
    """Why a found claim is uncertain (empty: it's confident).

    Claims not in the catalog ("other") are only marked when they are
    borderline health claims. Their match score and stance don't matter: they
    are never counted as misinformation, just listed as possible catalog gaps."""
    reasons = []
    if p_health_claim < CONFIDENT_HEALTH_CLAIM:
        reasons.append(f"health claim below {CONFIDENT_HEALTH_CLAIM:.0%} confidence")
    if claim == OTHER_CLAIM:
        return reasons
    if p_claim is None or p_claim < CONFIDENT_CLAIM:
        reasons.append(f"claim match below {CONFIDENT_CLAIM:.0%} confidence")
    if stance in ALWAYS_REVIEW_STANCES:
        reasons.append(f"stance '{stance}' is often wrong")
    return reasons
