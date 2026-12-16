"""Print what the classifier found in a run, account by account.

    misinfo findings 15                  catalog claims found, per account
    misinfo findings 15 --review         only findings a person should check
    misinfo findings 15 --claim V2       one claim (code from the review PDF, or slug)
    misinfo findings 15 --account NAME   one account
    misinfo findings 15 --gaps           claims NOT in the catalog (possible gaps)
    misinfo findings 15 --supporting     only sentences that endorse the claim
    misinfo findings 15 --stance rebuts  only one stance (or several: endorses,questions)
    misinfo findings 15 --summary        one line per claim: how many sentences, which accounts
    misinfo findings 15 --min-stance 0.7 only findings where Jev is at least this sure of the stance
    misinfo findings 15 --by-account     one block per account: each claim with average scores

Read-only and free. Every quote is the exact stored sentence, with a link
to its post. Only authored posts are split into sentences, so every finding
is in the account's own words, never a repost.
"""
from __future__ import annotations

import html

from misinfo.classify.rules import CONFIDENT_CLAIM, CONFIDENT_HEALTH_CLAIM, HEALTH_CLAIM_CUTOFF
from misinfo.references import claim_codes, real_catalog_claims
from misinfo.show import WIDTH, _date, wrap

STANCE_ORDER = ["endorses", "questions", "reports", "rebuts", "unclear"]


def _codes(conn, run_id: int) -> dict[str, str]:
    """Short codes (V2, C1, ...) for the real catalog; demo claims keep slugs."""
    mode = conn.execute("SELECT mode FROM runs WHERE id = %s", (run_id,)).fetchone()["mode"]
    return {} if mode == "demo" else claim_codes(real_catalog_claims())


def _rows(conn, run_id: int, account: str | None, claim: str | None,
          review_only: bool, gaps: bool, stances: list[str] | None,
          min_stance: float | None) -> list[dict]:
    return conn.execute(
        """
        SELECT ac.selection_rank, a.username, a.follower_count,
               c.slug, c.label, m.stance, m.needs_review, m.review_reason,
               s.text AS sentence, p.id AS post_id, p.url, p.posted_at,
               h.probability AS p_health, w.probability AS p_claim, k.probability AS p_stance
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
        JOIN classifications k ON k.run_id = m.run_id AND k.segment_id = m.segment_id
                              AND k.model = m.model AND k.question = 'stance'
        WHERE m.run_id = %(run_id)s
          AND (%(account)s::text IS NULL OR lower(a.username) = lower(%(account)s::text))
          AND (%(claim)s::text IS NULL OR c.slug = %(claim)s::text)
          AND (NOT %(review)s OR m.needs_review)
          AND (%(stances)s::text[] IS NULL OR m.stance = ANY(%(stances)s))
          AND (%(min_stance)s::real IS NULL OR k.probability >= %(min_stance)s::real)
          AND ((%(gaps)s AND m.catalog_claim_id IS NULL)
               OR (NOT %(gaps)s AND m.catalog_claim_id IS NOT NULL))
        ORDER BY ac.selection_rank, c.label, p.posted_at, s.post_id, s.position
        """,
        {"run_id": run_id, "account": account, "claim": claim, "review": review_only,
         "gaps": gaps, "stances": stances, "min_stance": min_stance},
    ).fetchall()


def count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")


def _stance_counts(rows: list[dict]) -> str:
    counts = {s: sum(1 for r in rows if r["stance"] == s) for s in STANCE_ORDER}
    return ", ".join(f"{n} {s}" for s, n in counts.items() if n)


def parse_stances(text: str | None) -> list[str]:
    """'endorses,questions' or short forms like 'endorse' -> stance names.
    Raises ValueError for anything that isn't a stance."""
    from misinfo.evaluation import stance_word
    if not text:
        return []
    stances = [stance_word(part.strip()) for part in text.split(",") if part.strip()]
    unknown = [s for s in stances if s not in STANCE_ORDER]
    if unknown:
        raise ValueError(f"unknown stance {unknown[0]!r}: use {', '.join(STANCE_ORDER)}")
    return list(dict.fromkeys(stances))


def show_findings(conn, run_id: int, account: str | None = None, claim: str | None = None,
                  review_only: bool = False, gaps: bool = False,
                  stances: list[str] | None = None, summary: bool = False,
                  min_stance: float | None = None, by_account: bool = False) -> None:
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
                 review_only, gaps, stances or None, min_stance)

    what = "claims NOT in the catalog (possible catalog gaps)" if gaps else "catalog claims"
    filters = [f for f in (f"account @{account.lstrip('@')}" if account else None,
                           f"claim {claim}" if claim else None,
                           "stance " + " or ".join(stances) if stances else None,
                           f"stance score ≥ {min_stance:.2f}" if min_stance is not None else None,
                           "needing review only" if review_only else None) if f]
    print(f"=== Run {run_id}: {what}, from {model} ===")
    print(f"Scores are Jev's confidence (0–1). A sentence counts as a health claim when "
          f"claim ≥ {HEALTH_CLAIM_CUTOFF}.\n"
          f"It needs review when claim < {CONFIDENT_HEALTH_CLAIM}, match < {CONFIDENT_CLAIM}, "
          f"or the stance is rebuts or unclear.")
    if filters:
        print("Showing: " + "; ".join(filters))
    accounts = {r["username"] for r in rows}
    print(f"{count(len(rows), 'sentence')} from {count(len(accounts), 'account')}"
          + (f"; {sum(1 for r in rows if r['needs_review'])} need review" if not gaps else ""))
    if stances and "endorses" in stances and "rebuts" not in stances:
        print("Note: Jev sometimes labels hostile anti-vaccine replies 'rebuts' when they endorse "
              "(6 of 25 in the accuracy check), so this can miss some supporters. "
              "Check: --stance rebuts")
    if not rows:
        return
    if by_account:
        _print_account_summary(account_profiles(rows, _sampled_posts(conn, run_id)), codes, gaps)
        return
    if summary:
        _print_summary(rows, codes, gaps)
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
        stance = "/".join(dict.fromkeys(c["stance"] for c in copies))
        details = [f"{stance} {_span(c['p_stance'] for c in copies)}",
                   f"claim {_span(c['p_health'] for c in copies)}"]
        if not gaps and r["p_claim"] is not None:
            details.append(f"match {_span(c['p_claim'] for c in copies)}")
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


def _print_summary(rows: list[dict], codes: dict[str, str], gaps: bool) -> None:
    """One block per claim, most-mentioned first: counts, then who said it.
    Use it to look up which accounts support which claims."""
    by_claim: dict[str | None, list[dict]] = {}
    for r in rows:
        by_claim.setdefault(r["slug"], []).append(r)
    print()
    for slug, items in sorted(by_claim.items(), key=lambda kv: (-len(kv[1]), kv[0] or "")):
        distinct = len(_merge_repeats(items))
        accounts: dict[str, int] = {}
        for r in items:
            accounts[r["username"]] = accounts.get(r["username"], 0) + 1
        who = ", ".join(f"@{name} {n}" for name, n in
                        sorted(accounts.items(), key=lambda kv: (-kv[1], kv[0].lower())))
        review = sum(1 for r in items if r["needs_review"])
        title = "Not in the catalog" if gaps else f"{codes.get(slug, '')} {items[0]['label']}".strip()
        print(title)
        print(wrap(f"{count(len(items), 'sentence')} ({distinct} distinct) from "
                   f"{count(len(accounts), 'account')}"
                   + (f", {review} {'needs' if review == 1 else 'need'} review" if review else "")
                   + f": {who}", 4))


def _sampled_posts(conn, run_id: int) -> dict[str, int]:
    """How many of each account's own posts were collected in the run: the
    denominator for 'share of posts with a finding'."""
    rows = conn.execute(
        """
        SELECT a.username, COUNT(*) AS n
        FROM account_collections ac
        JOIN sampled_posts sp   ON sp.account_collection_id = ac.id
        JOIN post_authorship pa ON pa.post_id = sp.post_id
        JOIN accounts a         ON a.id = ac.account_id
        WHERE ac.run_id = %s AND pa.authorship = 'authored'
        GROUP BY a.username
        """, (run_id,)).fetchall()
    return {r["username"]: r["n"] for r in rows}


def _mean(values) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _scores(items: list[dict]) -> dict:
    return {"sentences": len(items),
            "posts": len({r["post_id"] for r in items}),
            "stances": _stance_counts(items),
            "claim": _mean(r["p_health"] for r in items),
            "stance": _mean(r["p_stance"] for r in items),
            "match": _mean(r["p_claim"] for r in items),
            "review": sum(1 for r in items if r["needs_review"])}


def account_profiles(rows: list[dict], sampled: dict[str, int]) -> list[dict]:
    """Per account: totals and average scores, then the same for each claim.

    Averages are over sentences (repeats included), and 'stance' is Jev's
    confidence in whichever stance it chose, so filter by stance first
    (--supporting) to make it an average endorse score. Accounts are ordered
    by how many of their posts had a finding, then by selection rank."""
    by_account: dict[str, list[dict]] = {}
    for r in rows:
        by_account.setdefault(r["username"], []).append(r)
    profiles = []
    for name, items in by_account.items():
        by_claim: dict[str | None, list[dict]] = {}
        for r in items:
            by_claim.setdefault(r["slug"], []).append(r)
        claims = [{"slug": slug, "label": group[0]["label"], **_scores(group)}
                  for slug, group in by_claim.items()]
        claims.sort(key=lambda c: (-c["posts"], -c["sentences"], c["slug"] or ""))
        total = _scores(items)
        profiles.append({"username": name, "rank": items[0]["selection_rank"],
                         "followers": items[0]["follower_count"],
                         "sampled": sampled.get(name), "claim_count": len(by_claim),
                         **total, "claims": claims})
    profiles.sort(key=lambda a: (-a["posts"], a["rank"]))
    return profiles


def _fmt(label: str, value: float | None) -> str:
    return f"{label} {value:.2f}" if value is not None else f"{label} -"


def _print_account_summary(profiles: list[dict], codes: dict[str, str], gaps: bool) -> None:
    print("Averages are Jev's mean confidence over each account's sentences; 'stance' is its "
          "confidence in the stance it chose.")
    label_width = WIDTH - 5 - 6 - 33      # indent, code, and the five number columns
    for a in profiles:
        followers = f"{a['followers']:,} followers" if a["followers"] else "followers unknown"
        share = (f" in {a['posts']} of {a['sampled']} sampled posts "
                 f"({100 * a['posts'] / a['sampled']:.0f}%)") if a["sampled"] else \
                f" in {count(a['posts'], 'post')}"
        parts = [f"{count(a['sentences'], 'sentence')}{share}"]
        if not gaps:
            parts.append(count(a["claim_count"], "claim"))
        parts.append(a["stances"])
        if a["review"]:
            parts.append(f"{a['review']} {'needs' if a['review'] == 1 else 'need'} review")
        averages = [_fmt("claim", a["claim"]), _fmt("stance", a["stance"])]
        if not gaps:
            averages.append(_fmt("match", a["match"]))
        print("\n" + "-" * WIDTH)
        print(f"#{a['rank']} @{a['username']}  ({followers})")
        print(wrap(" · ".join(parts), 3))
        print(f"   average {' · '.join(averages)}")
        if gaps:
            continue
        print(f"\n     {'':<6}{'claim':<{label_width}}{'sent':>6}{'posts':>6}{'stance':>7}"
              f"{'match':>7}{'review':>7}")
        for c in a["claims"]:
            label = c["label"] if len(c["label"]) <= label_width - 1 else \
                c["label"][:label_width - 2] + "…"
            print(f"     {codes.get(c['slug'], ''):<6}{label:<{label_width}}{c['sentences']:>6}"
                  f"{c['posts']:>6}{c['stance']:>7.2f}{c['match']:>7.2f}"
                  f"{c['review'] or '':>7}")
