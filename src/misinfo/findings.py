"""Print what the classifier found in a run, account by account.

    misinfo findings 15                  catalog claims found, per account
    misinfo findings 15 --review         only findings a person should check
    misinfo findings 15 --claim V2       one claim (code from the review PDF, or slug)
    misinfo findings 15 --account NAME   one account
    misinfo findings 15 --gaps           claims NOT in the catalog (possible gaps)

Read-only and free. Every quote is the exact stored sentence, with a link
to its post. Only authored posts are split into sentences, so every finding
is in the account's own words, never a repost.
"""
from __future__ import annotations

import html

from misinfo.classify.rules import CONFIDENT_CLAIM, HEALTH_CLAIM_CUTOFF
from misinfo.references import claim_codes, real_catalog_claims
from misinfo.show import WIDTH, _date, wrap

STANCE_ORDER = ["endorses", "questions", "reports", "rebuts", "unclear"]


def _codes(conn, run_id: int) -> dict[str, str]:
    """Short codes (V2, C1, ...) for the real catalog; demo claims keep slugs."""
    mode = conn.execute("SELECT mode FROM runs WHERE id = %s", (run_id,)).fetchone()["mode"]
    return {} if mode == "demo" else claim_codes(real_catalog_claims())


def _rows(conn, run_id: int, account: str | None, claim: str | None,
          review_only: bool, gaps: bool) -> list[dict]:
    return conn.execute(
        """
        SELECT ac.selection_rank, a.username, a.follower_count,
               c.slug, c.label, m.stance, m.needs_review, m.review_reason,
               s.text AS sentence, p.url, p.posted_at,
               h.probability AS p_health, w.probability AS p_claim
        FROM claim_mentions m
        JOIN segments s  ON s.id = m.segment_id
        JOIN posts p     ON p.id = s.post_id
        JOIN accounts a  ON a.id = p.account_id
        JOIN account_collections ac ON ac.run_id = m.run_id AND ac.account_id = a.id
        LEFT JOIN catalog_claims c  ON c.id = m.catalog_claim_id
        JOIN classifications h ON h.run_id = m.run_id AND h.segment_id = m.segment_id
                              AND h.model = m.model AND h.question = 'is_health_claim'
        JOIN classifications w ON w.run_id = m.run_id AND w.segment_id = m.segment_id
                              AND w.model = m.model AND w.question = 'which_claim'
        WHERE m.run_id = %(run_id)s
          AND (%(account)s::text IS NULL OR lower(a.username) = lower(%(account)s::text))
          AND (%(claim)s::text IS NULL OR c.slug = %(claim)s::text)
          AND (NOT %(review)s OR m.needs_review)
          AND ((%(gaps)s AND m.catalog_claim_id IS NULL)
               OR (NOT %(gaps)s AND m.catalog_claim_id IS NOT NULL))
        ORDER BY ac.selection_rank, c.label, p.posted_at, s.post_id, s.position
        """,
        {"run_id": run_id, "account": account, "claim": claim, "review": review_only,
         "gaps": gaps},
    ).fetchall()


def _stance_counts(rows: list[dict]) -> str:
    counts = {s: sum(1 for r in rows if r["stance"] == s) for s in STANCE_ORDER}
    return ", ".join(f"{n} {s}" for s, n in counts.items() if n)


def show_findings(conn, run_id: int, account: str | None = None, claim: str | None = None,
                  review_only: bool = False, gaps: bool = False) -> None:
    run = conn.execute("SELECT id FROM runs WHERE id = %s", (run_id,)).fetchone()
    if run is None:
        print(f"Run {run_id} does not exist.")
        return
    model = conn.execute("SELECT MIN(model) AS m FROM claim_mentions WHERE run_id = %s",
                         (run_id,)).fetchone()["m"]
    if model is None:
        print(f"Run {run_id} has no findings yet (misinfo classify {run_id}).")
        return

    codes = _codes(conn, run_id)
    if claim:
        if gaps:
            print("--claim picks a catalog claim, and --gaps shows claims outside the catalog: "
                  "use one or the other.")
            return
        by_code = {code.lower(): slug for slug, code in codes.items()}
        claim = by_code.get(claim.lower(), claim)
        if not conn.execute("SELECT 1 FROM catalog_claims WHERE slug = %s", (claim,)).fetchone():
            print(f"Unknown claim {claim!r}: use a code from the review PDF (like V2) or a slug.")
            return
    rows = _rows(conn, run_id, account.lstrip("@") if account else None, claim,
                 review_only, gaps)

    what = "claims NOT in the catalog (possible catalog gaps)" if gaps else "catalog claims"
    filters = [f for f in (f"account @{account.lstrip('@')}" if account else None,
                           f"claim {claim}" if claim else None,
                           "needing review only" if review_only else None) if f]
    print(f"=== Run {run_id}: {what}, from {model} ===")
    print(f"A sentence counts as a health claim when p ≥ {HEALTH_CLAIM_CUTOFF}; "
          f"the claim match is 'sure' when p ≥ {CONFIDENT_CLAIM}.")
    if filters:
        print("Showing: " + "; ".join(filters))
    accounts = {r["username"] for r in rows}
    print(f"{len(rows)} sentences from {len(accounts)} accounts"
          + (f"; {sum(1 for r in rows if r['needs_review'])} need review" if not gaps else ""))
    if not rows:
        return

    current_account = current_claim = None
    for key, copies in _merge_repeats(rows).items():
        r = copies[0]
        if r["username"] != current_account:
            current_account, current_claim = r["username"], None
            mine = [x for x in rows if x["username"] == current_account]
            followers = f"{r['follower_count']:,} followers" if r["follower_count"] else "followers unknown"
            print("\n" + "-" * WIDTH)
            print(f"#{r['selection_rank']} @{current_account}  ({followers})")
            print(f"   {len(mine)} sentences: {_stance_counts(mine)}")
            print("-" * WIDTH)
        if not gaps and r["slug"] != current_claim:
            current_claim = r["slug"]
            n = sum(1 for x in rows if x["username"] == current_account and x["slug"] == current_claim)
            code = codes.get(current_claim)
            print(f"\n  {code + ' ' if code else ''}{r['label']}  ({n})")
        print(wrap(f"“{key[2]}”", 4))
        details = ["/".join(dict.fromkeys(c["stance"] for c in copies)),
                   f"claim p={_span(c['p_health'] for c in copies)}"]
        if not gaps and r["p_claim"] is not None:
            details.append(f"match p={_span(c['p_claim'] for c in copies)}")
        if len(copies) == 1:
            details.append(_date(r["posted_at"]))
        else:
            details.append(f"posted {len(copies)} times, {_day(copies[0]['posted_at'])} to "
                           f"{_day(copies[-1]['posted_at'])}")
        print(f"      {' · '.join(details)}  {r['url']}")
        reasons = dict.fromkeys(reason for c in copies if c["needs_review"]
                                for reason in c["review_reason"].split("; "))
        if reasons:
            print(f"      REVIEW: {'; '.join(reasons)}")


def _merge_repeats(rows: list[dict]) -> dict[tuple, list[dict]]:
    """Accounts often post the same text many times. Show it once, with a
    count, instead of once per copy. Rows arrive sorted by account and claim."""
    merged: dict[tuple, list[dict]] = {}
    for r in rows:
        text = " ".join(html.unescape(r["sentence"]).split())   # what readers see on X
        merged.setdefault((r["username"], r["slug"], text), []).append(r)
    return merged


def _span(values) -> str:
    values = [v for v in values if v is not None]
    low, high = min(values), max(values)
    return f"{low:.2f}" if f"{low:.2f}" == f"{high:.2f}" else f"{low:.2f}–{high:.2f}"


def _day(moment) -> str:
    return moment.strftime("%Y-%m-%d") if moment else "?"
