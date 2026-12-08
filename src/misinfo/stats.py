"""Collection statistics for a run, always shown with explicit denominators.

"60%" alone hides how small a sample is; "3 of 5 (60.0%)" does not.
Later milestones add claim and report statistics here.
"""
from __future__ import annotations

from misinfo import db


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
    print(f"Spent: ${run['spent_usd']:.4f} of ${run['budget_cap_usd']:.2f} cap{simulated}")
    if run["error"]:
        print(f"Stop reason: {run['error']}")

    # --- Discovery ---
    print("\nDiscovery posts per search term "
          f"(limit {config['max_discovery_posts_per_term']} each):")
    for row in conn.execute(
        """
        SELECT search_term, COUNT(*) AS posts
        FROM discoveries WHERE run_id = %s
        GROUP BY search_term ORDER BY search_term
        """,
        (run_id,),
    ):
        print(f"  {row['search_term']}: {row['posts']}")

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
               COUNT(sp.post_id) FILTER (WHERE p.text IS NULL) AS missing_text
        FROM account_collections ac
        JOIN accounts a ON a.id = ac.account_id
        LEFT JOIN sampled_posts sp ON sp.account_collection_id = ac.id
        LEFT JOIN posts p ON p.id = sp.post_id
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
    print("Posts collected per account:")
    for r in rows:
        line = f"  {r['selection_rank']}. @{r['username']}: {r['collected']} of {r['posts_requested']} requested"
        if r["missing_text"]:
            line += f", {r['missing_text']} without text"
        if r["status"] != "completed":
            line += f"  [{r['status']}{': ' + r['error'] if r['error'] else ''}]"
        print(line)
    print(f"Sampled posts without text: {ratio(missing, collected)}")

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
