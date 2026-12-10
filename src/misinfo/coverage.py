"""How much of each hashtag's yearly volume a run's accounts account for.

`misinfo coverage RUN_ID` puts two numbers side by side for each term:

  - the platform's own count of posts using the term over the run's
    date window (from term_volume_checks, measured by `count-terms`), and
  - how many of those posts we hold from the run's collected accounts
    (same window, same language, reposts excluded, like the count query).

The share is a FLOOR, not an estimate: we read only a sample of each
account's posts, so their hashtag posts we never read aren't counted.

The platform's counts give posts, not posters, so the share of posters
can't be computed. The discovery sample stands in: how many accounts
wrote the posts we sampled for each term, and how many of those posts
the busiest single account wrote.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta

from misinfo import db


def term_pattern(term: str) -> re.Pattern:
    """Match a term the way the platform's search does: a whole token,
    any letter case. '#vaccines' matches '#Vaccines,' but not '#vaccinesafety'
    or 'vaccines'; the keyword 'jab' matches 'jab!' but not 'jabbed'."""
    term = term.strip().strip('"')
    before = r"(?<![\w#])" if term.startswith("#") else r"(?<!\w)"
    return re.compile(before + re.escape(term) + r"(?!\w)", re.IGNORECASE)


def coverage_rows(terms, volumes: dict[str, int], posts, sample: dict[str, list]) -> list[dict]:
    """One row per term.

    terms:   search terms, in display order
    volumes: term (lowercase) -> the platform's post count for the window
    posts:   (account_id, text) for each post we hold from the collected accounts
    sample:  term -> author account_id of each discovery post for that term
    """
    rows = []
    for term in terms:
        pattern = term_pattern(term)
        matched = [account for account, text in posts if text and pattern.search(text)]
        authors = Counter(sample.get(term, []))
        year = volumes.get(term.lower())
        rows.append({
            "term": term,
            "year_posts": year,
            "ours": len(matched),
            "share": None if not year else len(matched) / year,
            "our_accounts": len(set(matched)),
            "sample_posts": sum(authors.values()),
            "sample_accounts": len(authors),
            "top_account_posts": max(authors.values(), default=0),
        })
    return rows


def _num(value) -> str:
    return "—" if value is None else f"{value:,}"


def _pct(share) -> str:
    return "—" if share is None else f"{100 * share:.1f}%"


def _print_table(rows: list[dict], label_width: int) -> None:
    for r in rows:
        sample = (f"{r['sample_posts']:>4} from {r['sample_accounts']:>3}"
                  f"  (top: {r['top_account_posts']})" if r["sample_posts"] else "")
        print(f"  {r['term']:<{label_width}} {_num(r['year_posts']):>9} {r['ours']:>6}"
              f" {_pct(r['share']):>7} {r['our_accounts']:>6}   {sample}".rstrip())


def print_coverage(conn, run_id: int) -> None:
    run = db.get_run(conn, run_id)
    if run is None:
        print(f"Run {run_id} does not exist.")
        return
    config = run["config"]
    start = date.fromisoformat(config["start_date"])
    end = date.fromisoformat(config["end_date"])
    language = config.get("language")
    searched = list(config["search_terms"])

    # The latest count for each term over exactly this window.
    checks = conn.execute(
        """
        SELECT DISTINCT ON (lower(search_term)) search_term, query, total_posts
        FROM term_volume_checks
        WHERE platform = %s AND start_date = %s AND end_date = %s
        ORDER BY lower(search_term), checked_at DESC
        """,
        (run["platform"], start, end),
    ).fetchall()
    volumes = {c["search_term"].lower(): c["total_posts"] for c in checks}
    searched_lower = {t.lower() for t in searched}
    others = sorted((c["search_term"] for c in checks if c["search_term"].lower() not in searched_lower),
                    key=lambda t: -volumes[t.lower()])

    accounts = conn.execute(
        "SELECT count(*) AS n FROM account_collections WHERE run_id = %s AND status = 'completed'",
        (run_id,),
    ).fetchone()["n"]
    posts = conn.execute(
        """
        SELECT p.account_id, p.text
        FROM posts p
        WHERE p.account_id IN (SELECT account_id FROM account_collections
                               WHERE run_id = %(run)s AND status = 'completed')
          AND p.post_type <> 'repost'
          AND p.posted_at >= %(start)s AND p.posted_at < %(after)s
          AND (%(lang)s::text IS NULL OR p.raw->>'lang' = %(lang)s)
        """,
        {"run": run_id, "start": start, "after": end + timedelta(days=1), "lang": language},
    ).fetchall()
    sample: dict[str, list] = {}
    for row in conn.execute(
        """
        SELECT d.search_term, p.account_id
        FROM discoveries d JOIN posts p ON p.id = d.post_id
        WHERE d.run_id = %s
        """,
        (run_id,),
    ).fetchall():
        sample.setdefault(row["search_term"], []).append(row["account_id"])

    pairs = [(p["account_id"], p["text"]) for p in posts]
    rows = coverage_rows(searched, volumes, pairs, sample)
    other_rows = coverage_rows(others, volumes, pairs, sample)
    width = max(len(t) for t in [*searched, *others, "Term"])

    lang_note = f", {language} only" if language else ""
    print(f"\n=== Run {run_id}: share of each term's posts from our accounts ===")
    print(f"{start} to {end}{lang_note}, reposts excluded. "
          f"Our accounts: the {accounts} collected in this run "
          f"({len(posts):,} of their posts in that window are in the database).\n")
    header = (f"  {'Term':<{width}} {'Year':>9} {'Ours':>6} {'Share':>7} {'Accts':>6}"
              f"   Discovery sample: posts from accounts")
    print(header)
    print("  " + "-" * (len(header) - 2))
    _print_table(rows, width)

    counted = [r for r in rows if r["year_posts"]]
    if counted:
        year_total = sum(r["year_posts"] for r in counted)
        ours_total = sum(r["ours"] for r in counted)
        print("  " + "-" * (len(header) - 2))
        print(f"  {'All searched':<{width}} {year_total:>9,} {ours_total:>6} "
              f"{_pct(ours_total / year_total):>7}   (a post using two terms counts twice)")
    if other_rows:
        print(f"\n  Counted but not searched by this run:")
        _print_table(other_rows, width)

    print()
    print("Year:  the platform's count of posts using the term (from `misinfo count-terms`).")
    print("Ours:  those posts we hold from our accounts. Accts: how many of our accounts used it.")
    print(f"Share is a FLOOR: we read at most {config.get('max_posts_per_account', '?')} posts "
          f"per account, so posts we never read aren't counted.")
    print("The platform counts posts, not posters. The discovery sample shows how many accounts "
          "wrote a term's\nsampled posts, and 'top' how many came from its busiest single account.")
    if any(r["year_posts"] is None for r in rows):
        print(f"\n'—' means no count covers exactly {start} to {end}. "
              f"Run `misinfo count-terms` over that window to fill it in.")
