"""Collection statistics for a run, always shown with explicit denominators.

"60%" alone hides how small a sample is; "3 of 5 (60.0%)" does not.
Claim findings follow the classifier's raw answers.
"""
from __future__ import annotations

from datetime import date

from misinfo import db
from misinfo.sampling import date_slices, slice_index, split_evenly


def ratio(part: int, whole: int) -> str:
    if whole == 0:
        return f"{part} of 0 (n/a)"
    return f"{part} of {whole} ({100 * part / whole:.1f}%)"


def print_run_stats(conn, run_id: int) -> None:
    run = conn.execute(
        """
        SELECT r.*, s.spent_usd
        FROM runs r JOIN run_spending s ON s.run_id = r.id
        WHERE r.id = %s
        """,
        (run_id,),
    ).fetchone()
    if run is None:
        print(f"Run {run_id} does not exist.")
        return
    config = run["config"]
    simulated = " (simulated)" if run["mode"] == "demo" else ""

    print(f"\n=== Run {run_id} statistics ===")
    print(f"Mode: {run['mode']}   Status: {run['status']}")
    if run.get("discovery_source_run_id"):
        print(f"Discovery: reused from run {run['discovery_source_run_id']} (not searched again)")
    print(f"Spent: ${run['spent_usd']:.4f} of ${run['budget_cap_usd']:.2f} cap{simulated}")
    if run["error"]:
        print(f"Stop reason: {run['error']}")

    # --- Discovery ---
    # The time slice of each discovery is not stored: it is computed from
    # the post's date and the run's config, so it can never disagree with them.
    slices = date_slices(date.fromisoformat(config["start_date"]),
                         date.fromisoformat(config["end_date"]),
                         config.get("discovery_slices", 1))
    shares = split_evenly(config["max_discovery_posts_per_term"], len(slices))
    rows = conn.execute(
        """
        SELECT d.search_term, (p.posted_at AT TIME ZONE 'UTC')::date AS day
        FROM discoveries d JOIN posts p ON p.id = d.post_id
        WHERE d.run_id = %s
        """,
        (run_id,),
    ).fetchall()
    per_term: dict[str, list[int]] = {}
    totals_by_term: dict[str, int] = {}
    for row in rows:
        term = row["search_term"]
        counts = per_term.setdefault(term, [0] * len(slices))
        totals_by_term[term] = totals_by_term.get(term, 0) + 1
        index = slice_index(row["day"], slices) if row["day"] else None
        if index is not None:
            counts[index] += 1

    print("\nDiscovery posts per search term "
          f"(limit {config['max_discovery_posts_per_term']} each):")
    if len(slices) > 1:
        ranges = ", ".join(f"{s:%b %d}–{e:%b %d}" for s, e in slices)
        print(f"  time slices: {ranges}; share per slice: {'/'.join(map(str, shares))}")
    for term in sorted(per_term):
        counts = per_term[term]
        detail = f"  (per slice: {' / '.join(map(str, counts))})" if len(slices) > 1 else ""
        print(f"  {term}: {totals_by_term[term]}{detail}")

    totals = conn.execute(
        """
        SELECT COUNT(*) AS discovery_rows,
               COUNT(DISTINCT d.post_id) AS distinct_posts,
               COUNT(DISTINCT p.account_id) AS distinct_accounts
        FROM discoveries d JOIN posts p ON p.id = d.post_id
        WHERE d.run_id = %s
        """,
        (run_id,),
    ).fetchone()

    # An account "overlaps" when two or more different terms led to it.
    overlap = conn.execute(
        """
        SELECT COUNT(*) AS n FROM (
            SELECT p.account_id
            FROM discoveries d JOIN posts p ON p.id = d.post_id
            WHERE d.run_id = %s
            GROUP BY p.account_id
            HAVING COUNT(DISTINCT d.search_term) >= 2
        ) AS overlapping
        """,
        (run_id,),
    ).fetchone()["n"]

    print(f"Search results: {totals['discovery_rows']} total, "
          f"{totals['distinct_posts']} distinct posts")
    print(f"Distinct accounts discovered: {totals['distinct_accounts']}")
    print(f"Accounts found by 2+ terms: {ratio(overlap, totals['distinct_accounts'])}")

    # --- Collection ---
    rows = conn.execute(
        """
        SELECT ac.selection_rank, a.username, ac.status, ac.posts_requested, ac.error,
               COUNT(sp.post_id) AS collected,
               COUNT(sp.post_id) FILTER (WHERE p.text IS NULL) AS missing_text,
               COUNT(sp.post_id) FILTER (WHERE pa.authorship = 'authored') AS authored
        FROM account_collections ac
        JOIN accounts a ON a.id = ac.account_id
        LEFT JOIN sampled_posts sp ON sp.account_collection_id = ac.id
        LEFT JOIN posts p ON p.id = sp.post_id
        LEFT JOIN post_authorship pa ON pa.post_id = p.id
        WHERE ac.run_id = %s
        GROUP BY ac.id, a.username
        ORDER BY ac.selection_rank
        """,
        (run_id,),
    ).fetchall()

    selected = len(rows)
    completed = sum(1 for r in rows if r["status"] == "completed")
    failed = sum(1 for r in rows if r["status"] == "failed")
    collected = sum(r["collected"] for r in rows)
    missing = sum(r["missing_text"] for r in rows)

    min_followers = config.get("min_followers", 0)
    if min_followers:
        below = db.count_below_min_followers(conn, run_id, min_followers)
        print(f"\nAccounts below {min_followers:,} followers (or unknown): "
              f"{ratio(below, totals['distinct_accounts'])}")
        print(f"Accounts selected: {ratio(selected, totals['distinct_accounts'])} "
              f"(max_accounts = {config['max_accounts']}, "
              f"eligible = {totals['distinct_accounts'] - below})")
    else:
        print(f"\nAccounts selected: {ratio(selected, totals['distinct_accounts'])} "
              f"(max_accounts = {config['max_accounts']})")
    print(f"Collections completed: {ratio(completed, selected)}")
    print(f"Collections failed: {ratio(failed, selected)}")
    mode = config.get("collection_mode", "timeline")
    if mode == "topic":
        terms = len(config["search_terms"]) + len(config.get("topic_keywords", []))
        print(f"Collection mode: topic (own posts mentioning up to {terms} topic terms, "
              f"{config.get('collection_slices', 1)} time slice(s) per account)")
    else:
        print("Collection mode: timeline (most recent posts, reposts included)")
    print("Posts collected per account:")
    for r in rows:
        line = (f"  {r['selection_rank']}. @{r['username']}: {r['collected']} of "
                f"{r['posts_requested']} requested, {r['authored']} authored")
        if r["missing_text"]:
            line += f", {r['missing_text']} without text"
        if r["status"] != "completed":
            line += f"  [{r['status']}{': ' + r['error'] if r['error'] else ''}]"
        print(line)
    print(f"Sampled posts without text: {ratio(missing, collected)}")

    # Authorship: claims are attributed only from authored posts, so an
    # account that mostly reposts has little of its own text to review.
    print("Sampled posts by authorship (authored = the account's own words):")
    for row in conn.execute(
        """
        SELECT pa.authorship, COUNT(*) AS n
        FROM account_collections ac
        JOIN sampled_posts sp ON sp.account_collection_id = ac.id
        JOIN post_authorship pa ON pa.post_id = sp.post_id
        WHERE ac.run_id = %s
        GROUP BY pa.authorship ORDER BY n DESC, pa.authorship
        """,
        (run_id,),
    ):
        print(f"  {row['authorship']}: {ratio(row['n'], collected)}")
    mostly_shared = sum(1 for r in rows if r["collected"] and r["authored"] * 2 < r["collected"])
    print(f"Accounts where under half the sampled posts are authored: "
          f"{ratio(mostly_shared, selected)}")

    # --- Segmentation (sentences), once `misinfo segment` has run ---
    seg = conn.execute(
        """
        SELECT COUNT(DISTINCT p.id) FILTER (WHERE pa.authorship = 'authored'
                                              AND p.text IS NOT NULL) AS segmentable,
               COUNT(DISTINCT s.post_id) AS segmented_posts,
               COUNT(s.id) AS segments
        FROM account_collections ac
        JOIN sampled_posts sp   ON sp.account_collection_id = ac.id
        JOIN posts p            ON p.id = sp.post_id
        JOIN post_authorship pa ON pa.post_id = p.id
        LEFT JOIN segments s    ON s.post_id = p.id
        WHERE ac.run_id = %s
        """,
        (run_id,),
    ).fetchone()
    if seg["segments"]:
        print(f"Authored posts with at least one sentence: "
              f"{ratio(seg['segmented_posts'], seg['segmentable'])}")
        print(f"Sentences: {seg['segments']} "
              f"({seg['segments'] / seg['segmented_posts']:.1f} per segmented post)")

    print("Sampled post types:")
    for row in conn.execute(
        """
        SELECT p.post_type, COUNT(*) AS n
        FROM account_collections ac
        JOIN sampled_posts sp ON sp.account_collection_id = ac.id
        JOIN posts p ON p.id = sp.post_id
        WHERE ac.run_id = %s
        GROUP BY p.post_type ORDER BY n DESC, p.post_type
        """,
        (run_id,),
    ):
        print(f"  {row['post_type']}: {ratio(row['n'], collected)}")

    _print_classification_stats(conn, run_id)
    _print_mention_stats(conn, run_id)


def _print_classification_stats(conn, run_id: int) -> None:
    """Raw answer counts per classifier model. These are the classifier's
    answers as given, before any threshold or review rule is applied."""
    models = conn.execute(
        "SELECT DISTINCT model FROM classifications WHERE run_id = %s ORDER BY model",
        (run_id,),
    ).fetchall()
    for m in models:
        model = m["model"]
        counts = conn.execute(
            """
            SELECT question, answer, COUNT(*) AS n
            FROM classifications WHERE run_id = %s AND model = %s
            GROUP BY question, answer
            """,
            (run_id, model),
        ).fetchall()
        by_question: dict[str, dict[str, int]] = {}
        for row in counts:
            by_question.setdefault(row["question"], {})[row["answer"]] = row["n"]
        sentences = sum(by_question.get("is_health_claim", {}).values())

        print(f"\nClassifier answers ({model}; raw, before review rules):")
        print(f"  Sentences classified: {sentences}")
        print(f"  Health claim: {ratio(by_question.get('is_health_claim', {}).get('yes', 0), sentences)}")
        # Claim and stance only mean something for sentences that ARE claims.
        for question, title in (("which_claim", "Matched claim"), ("stance", "Stance")):
            rows = conn.execute(
                """
                SELECT c.answer, COUNT(*) AS n
                FROM classifications c
                JOIN classifications h ON h.run_id = c.run_id AND h.segment_id = c.segment_id
                                      AND h.model = c.model AND h.question = 'is_health_claim'
                WHERE c.run_id = %s AND c.model = %s AND c.question = %s AND h.answer = 'yes'
                GROUP BY c.answer ORDER BY n DESC, c.answer
                """,
                (run_id, model, question),
            ).fetchall()
            claims = sum(r["n"] for r in rows)
            print(f"  {title} (health-claim sentences only):")
            for r in rows:
                print(f"    {r['answer']}: {ratio(r['n'], claims)}")


def _print_mention_stats(conn, run_id: int) -> None:
    """Findings: answers after the review rules (classify/rules.py)."""
    from misinfo.classify.rules import CONFIDENT_CLAIM, HEALTH_CLAIM_CUTOFF

    summary = conn.execute(
        """
        SELECT MIN(m.model) AS model, COUNT(*) AS mentions,
               COUNT(*) FILTER (WHERE m.needs_review AND m.catalog_claim_id IS NOT NULL) AS review,
               COUNT(*) FILTER (WHERE m.catalog_claim_id IS NULL) AS other,
               COUNT(DISTINCT p.account_id) AS accounts
        FROM claim_mentions m JOIN segments s ON s.id = m.segment_id
        JOIN posts p ON p.id = s.post_id
        WHERE m.run_id = %s
        """,
        (run_id,),
    ).fetchone()
    if not summary["mentions"]:
        return
    n = summary["mentions"]
    classified = conn.execute(
        """SELECT COUNT(*) AS n FROM classifications
           WHERE run_id = %s AND model = %s AND question = 'is_health_claim'""",
        (run_id, summary["model"]),
    ).fetchone()["n"]
    collected_accounts = conn.execute(
        "SELECT COUNT(*) AS n FROM account_collections WHERE run_id = %s", (run_id,)
    ).fetchone()["n"]

    print(f"\nClaim findings ({summary['model']}; health claim when p ≥ {HEALTH_CLAIM_CUTOFF}):")
    print(f"  Sentences with a health claim: {ratio(n, classified)}")
    print(f"  Accounts with at least one: {ratio(summary['accounts'], collected_accounts)}")
    print(f"  Not in the catalog ('other'; possible catalog gaps): "
          f"{ratio(summary['other'], n)}")
    in_catalog = n - summary["other"]
    print(f"  Catalog matches that need review (uncertain): {ratio(summary['review'], in_catalog)}")
    reasons = conn.execute(
        """
        SELECT reason, COUNT(*) AS k
        FROM claim_mentions m, unnest(string_to_array(m.review_reason, '; ')) AS reason
        WHERE m.run_id = %s AND m.catalog_claim_id IS NOT NULL GROUP BY reason ORDER BY k DESC, reason
        """,
        (run_id,),
    ).fetchall()
    for r in reasons:
        print(f"    {r['reason']}: {r['k']}")

    print("  By topic:")
    for r in conn.execute(
        """
        SELECT COALESCE(c.topic, 'not in catalog') AS topic, COUNT(*) AS k
        FROM claim_mentions m LEFT JOIN catalog_claims c ON c.id = m.catalog_claim_id
        WHERE m.run_id = %s GROUP BY 1 ORDER BY k DESC, 1
        """,
        (run_id,),
    ):
        print(f"    {r['topic']}: {ratio(r['k'], n)}")

    print("  Stance:")
    for r in conn.execute(
        """SELECT stance, COUNT(*) AS k FROM claim_mentions WHERE run_id = %s
           GROUP BY stance ORDER BY k DESC, stance""",
        (run_id,),
    ):
        print(f"    {r['stance']}: {ratio(r['k'], n)}")

    print(f"  Catalog claims found (sentences / accounts; 'sure' = match p ≥ {CONFIDENT_CLAIM}):")
    for r in conn.execute(
        """
        SELECT c.label, COUNT(*) AS k, COUNT(DISTINCT p.account_id) AS accounts,
               COUNT(*) FILTER (WHERE w.probability >= %s) AS sure
        FROM claim_mentions m
        JOIN catalog_claims c ON c.id = m.catalog_claim_id
        JOIN segments s ON s.id = m.segment_id
        JOIN posts p ON p.id = s.post_id
        JOIN classifications w ON w.run_id = m.run_id AND w.segment_id = m.segment_id
                              AND w.model = m.model AND w.question = 'which_claim'
        WHERE m.run_id = %s
        GROUP BY c.label ORDER BY k DESC, c.label
        """,
        (CONFIDENT_CLAIM, run_id),
    ):
        print(f"    {r['label']}: {r['k']} / {r['accounts']} ({r['sure']} sure)")
