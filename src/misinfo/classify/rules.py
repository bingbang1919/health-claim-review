"""How raw classifier answers become findings. Chosen from the accuracy
check on sample run15-v1 (80 hand-labeled sentences, 2026-12-09); see LOG.md.

Kept apart from the classifier on purpose: answers are stored raw, so these
cutoffs can change later without asking Jev anything again.
"""
from __future__ import annotations

from misinfo.classify.base import OTHER_CLAIM

# p(health claim) at or above this counts as a claim. At 0.6 the sample
# showed sensitivity 88–91% and specificity 88%; 0.5 added false alarms
# without catching more claims, and 0.7 started missing claims.
HEALTH_CLAIM_CUTOFF = 0.6

# Jev's claim choice was right 16 of 16 times at p >= 0.8, and much less
# often below it, so below this a person should confirm the claim.
CONFIDENT_CLAIM = 0.8

# Jev's "rebuts" was right only 2 of 8 times: on hostile or sarcastic
# anti-vaccine replies it said "rebuts" when the author endorsed the claim.
# Reporting a spreader as a debunker is the worst error, so always check.
ALWAYS_REVIEW_STANCES = frozenset({"rebuts", "unclear"})


def is_claim(p_health_claim: float) -> bool:
    return p_health_claim >= HEALTH_CLAIM_CUTOFF


def review_reasons(claim: str, p_claim: float | None, stance: str) -> list[str]:
    """Why a found claim needs a person to check it (empty: none).

    Claims not in the catalog ("other") are never queued: in run 15 they were
    mostly accurate public-health statements, and they would bury the
    uncertain catalog matches. They are listed separately as possible
    catalog gaps instead (misinfo stats)."""
    if claim == OTHER_CLAIM:
        return []
    reasons = []
    if p_claim is None or p_claim < CONFIDENT_CLAIM:
        reasons.append(f"claim match below {CONFIDENT_CLAIM:.0%} confidence")
    if stance in ALWAYS_REVIEW_STANCES:
        reasons.append(f"stance '{stance}' is often wrong")
    return reasons
