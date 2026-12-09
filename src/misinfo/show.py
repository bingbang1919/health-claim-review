"""Prints a run's actual content in a readable layout: which posts each
search term found, and every post collected from each selected account.

Read-only. Like stats.py, its reporting queries live here next to the
output they produce; db.py holds the queries the pipeline itself uses.

Post text is written by strangers, so it is treated as untrusted data:
control characters are removed before printing. Otherwise a post could
contain terminal escape codes that change colors, move the cursor, or
hide text in your terminal.
"""
from __future__ import annotations

import re
import textwrap
import unicodedata
from datetime import timezone

WIDTH = 92


def clean_text(text: str | None) -> str:
    """Make untrusted text safe and tidy to print on one logical line."""
    if text is None:
        return "[no text available]"
    text = text.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    # Unicode category "C*" = control/format/unassigned characters,
    # which includes the ESC character that starts terminal escape codes.
    text = "".join(ch for ch in text if not unicodedata.category(ch).startswith("C"))
    return " ".join(text.split()) or "[empty text]"


def wrap(text: str | None, indent: int) -> str:
    pad = " " * indent
    return textwrap.fill(clean_text(text), width=WIDTH, initial_indent=pad,
                         subsequent_indent=pad)


# X writes a repost's text as "RT @original_author: <their text>".
REPOST_PREFIX = re.compile(r"^RT @([A-Za-z0-9_]+):")


def shared_from(text: str | None) -> str | None:
    """The original author's username in an X repost, if the text shows it."""
    match = REPOST_PREFIX.match(text or "")
    return match.group(1) if match else None


def describe_type(post: dict) -> str:
    """One-line label for a post: its type, what it refers to, and whose
    words it is. `authorship` comes from the post_authorship view."""
    if post["post_type"] == "original":
        label = "original"
    else:
        ref = post["referenced_platform_post_id"]
        label = {"repost": "repost of", "quote": "quote of", "reply": "reply to"}.get(
            post["post_type"], post["post_type"])
        label = f"{label} {ref}" if ref else label

    if post["authorship"] == "shared":
        source = shared_from(post.get("text"))
        by = f"@{source}'s words" if source else "someone else's words"
        return f"{label}  ·  SHARED, not authored ({by})"
    if post["authorship"] == "unknown":
        return f"{label}  ·  authorship unknown"
    return label


def show_run(conn, run_id: int, account: str | None = None) -> None:
    run = conn.execute("SELECT * FROM runs WHERE id = %s", (run_id,)).fetchone()
    if run is None:
        print(f"Run {run_id} does not exist.")
        return
    config = run["config"]
    print(f"=== Run {run_id}: {run['mode']} mode, platform '{run['platform']}', "
          f"status {run['status']} ===")
    print(f"Search terms: {', '.join(config['search_terms'])}")
    print(f"Dates: {config['start_date']} to {config['end_date']}"
          + (f"   Language: {config['language']}" if config.get("language") else ""))

    if account is None:
        _show_discoveries(conn, run_id)
    _show_collections(conn, run_id, account)


def _show_discoveries(conn, run_id: int) -> None:
    rows = conn.execute(
        """
        SELECT d.search_term, a.username, p.posted_at, p.post_type,
               p.referenced_platform_post_id, p.text, p.url, pa.authorship
        FROM discoveries d
        JOIN posts p    ON p.id = d.post_id
        JOIN post_authorship pa ON pa.post_id = p.id
        JOIN accounts a ON a.id = p.account_id
        WHERE d.run_id = %s
        ORDER BY d.search_term, p.posted_at DESC
        """,
        (run_id,),
    ).fetchall()

    print("\n" + "-" * WIDTH)
    print("DISCOVERED POSTS (what each search term found)")
    print("-" * WIDTH)
    current_term = None
    for row in rows:
        if row["search_term"] != current_term:
            current_term = row["search_term"]
            count = sum(1 for r in rows if r["search_term"] == current_term)
            print(f"\n{current_term}  ({count} posts)")
        print(f"\n  @{row['username']}  ·  {_date(row['posted_at'])}  ·  {describe_type(row)}")
        print(wrap(row["text"], 4))
        print(f"    {row['url']}")


def _show_collections(conn, run_id: int, account: str | None) -> None:
    collections = conn.execute(
        """
        SELECT ac.id, ac.selection_rank, ac.status, ac.posts_requested, ac.error,
               a.id AS account_id, a.username, a.display_name, a.follower_count,
               a.profile_url,
               (SELECT COUNT(*) FROM sampled_posts sp
                WHERE sp.account_collection_id = ac.id) AS collected,
               (SELECT COUNT(*) FROM sampled_posts sp
                JOIN post_authorship pa ON pa.post_id = sp.post_id
                WHERE sp.account_collection_id = ac.id
                  AND pa.authorship = 'authored') AS authored
        FROM account_collections ac
        JOIN accounts a ON a.id = ac.account_id
        WHERE ac.run_id = %s
          AND (%s::text IS NULL OR lower(a.username) = lower(%s::text))
        ORDER BY ac.selection_rank
        """,
        (run_id, account, account),
    ).fetchall()

    print("\n" + "-" * WIDTH)
    mode = conn.execute("SELECT config->>'collection_mode' AS m FROM runs WHERE id = %s",
                        (run_id,)).fetchone()["m"] or "timeline"
    what = ("own posts about the topic, spread over the window" if mode == "topic"
            else "most recent posts, including reposts")
    print(f"COLLECTED ACCOUNTS (each selected account's {what})")
    print("-" * WIDTH)
    if not collections:
        print("\nNo matching collected accounts"
              + (f" named @{account}." if account else " in this run."))
        return

    for c in collections:
        followers = f"{c['follower_count']:,} followers" if c["follower_count"] is not None \
            else "followers unknown"
        print(f"\n[{c['selection_rank']}] @{c['username']}  ({clean_text(c['display_name'])})"
              f"  ·  {followers}")
        print(f"    {c['profile_url']}")
        print(f"    Found by: {_found_by(conn, run_id, c['account_id'])}")
        status = (f"{c['collected']} of {c['posts_requested']} requested posts "
                  f"({c['authored']} written by this account)  ·  {c['status']}")
        if c["error"]:
            status += f": {clean_text(c['error'])}"
        print(f"    Collected: {status}")

        posts = conn.execute(
            """
            SELECT p.posted_at, p.post_type, p.referenced_platform_post_id, p.text, p.url,
                   pa.authorship
            FROM sampled_posts sp
            JOIN posts p ON p.id = sp.post_id
            JOIN post_authorship pa ON pa.post_id = p.id
            WHERE sp.account_collection_id = %s
            ORDER BY p.posted_at DESC
            """,
            (c["id"],),
        ).fetchall()
        for post in posts:
            print(f"\n    {_date(post['posted_at'])}  ·  {describe_type(post)}")
            print(wrap(post["text"], 6))
            print(f"      {post['url']}")


def _found_by(conn, run_id: int, account_id: int) -> str:
    rows = conn.execute(
        """
        SELECT d.search_term, COUNT(*) AS posts
        FROM discoveries d JOIN posts p ON p.id = d.post_id
        WHERE d.run_id = %s AND p.account_id = %s
        GROUP BY d.search_term ORDER BY d.search_term
        """,
        (run_id, account_id),
    ).fetchall()
    return ", ".join(f"{r['search_term']} ({r['posts']} post{'s' if r['posts'] != 1 else ''})"
                     for r in rows) or "unknown"


def _date(moment) -> str:
    if moment is None:
        return "date unknown"
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
