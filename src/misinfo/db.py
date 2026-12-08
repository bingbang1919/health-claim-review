"""All SQL lives in this file.

Keeping every query in one module means:
* the rest of the code never builds SQL strings, and
* you can review the whole data-access layer in one place.

Conventions:
* The connection uses autocommit: each single statement is saved
  immediately. When several statements must succeed or fail TOGETHER,
  the caller wraps them in `with conn.transaction():`.
* Values are always passed as parameters (%s), never pasted into the SQL
  string. That prevents SQL injection, which matters here because post
  text comes from strangers on the internet.
"""
from __future__ import annotations

from decimal import Decimal

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from misinfo.config import PROJECT_ROOT, RunConfig, database_url
from misinfo.platforms.base import PlatformAccount, PlatformPost

SCHEMA_FILE = PROJECT_ROOT / "db" / "schema.sql"


# ---------------------------------------------------------------------
# Connection and schema
# ---------------------------------------------------------------------

def connect() -> psycopg.Connection:
    """Open a connection whose rows come back as dicts: row['username']."""
    return psycopg.connect(database_url(), autocommit=True, row_factory=dict_row)


def apply_schema(conn: psycopg.Connection) -> None:
    """Create any missing tables. Safe to run repeatedly."""
    conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))


def reset_schema(conn: psycopg.Connection) -> None:
    """DELETE EVERYTHING, then recreate the empty schema. Local development only."""
    with conn.transaction():
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    apply_schema(conn)


# ---------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------

def create_run(conn, config: RunConfig) -> int:
    row = conn.execute(
        """
        INSERT INTO runs (mode, platform, config, budget_cap_usd)
        VALUES (%s, %s, %s, %s)
        RETURNING id
        """,
        (config.mode, config.platform, Jsonb(config.to_dict()), config.budget_cap_usd),
    ).fetchone()
    return row["id"]


def get_run(conn, run_id: int) -> dict | None:
    return conn.execute("SELECT * FROM runs WHERE id = %s", (run_id,)).fetchone()


def set_run_status(conn, run_id: int, status: str, error: str | None = None) -> None:
    finished = status != "running"
    conn.execute(
        """
        UPDATE runs
        SET status = %s,
            error = %s,
            finished_at = CASE WHEN %s THEN now() ELSE NULL END
        WHERE id = %s
        """,
        (status, error, finished, run_id),
    )


def set_budget_cap(conn, run_id: int, cap: Decimal) -> None:
    conn.execute("UPDATE runs SET budget_cap_usd = %s WHERE id = %s", (cap, run_id))


def mark_discovery_completed(conn, run_id: int) -> None:
    conn.execute("UPDATE runs SET discovery_completed_at = now() WHERE id = %s", (run_id,))


# ---------------------------------------------------------------------
# Spending
# ---------------------------------------------------------------------

def log_usage(conn, run_id: int, service: str, operation: str,
              units: int, cost_usd: Decimal) -> None:
    conn.execute(
        """
        INSERT INTO usage_log (run_id, service, operation, units, cost_usd)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (run_id, service, operation, units, cost_usd),
    )


def run_spent(conn, run_id: int) -> Decimal:
    row = conn.execute(
        "SELECT spent_usd FROM run_spending WHERE run_id = %s", (run_id,)
    ).fetchone()
    return row["spent_usd"] if row else Decimal("0")


# ---------------------------------------------------------------------
# Accounts and posts ("upserts": insert, or update if it already exists)
# ---------------------------------------------------------------------

def upsert_account(conn, platform: str, account: PlatformAccount) -> int:
    """Insert an account, or refresh its profile details if already stored.

    ON CONFLICT relies on UNIQUE (platform, platform_account_id). This is
    what makes collection safe to rerun: the same account found twice is
    one row, not two.
    """
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_account_id, username, display_name,
                              profile_url, follower_count, raw)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (platform, platform_account_id) DO UPDATE SET
            username        = EXCLUDED.username,
            display_name    = EXCLUDED.display_name,
            profile_url     = EXCLUDED.profile_url,
            follower_count  = EXCLUDED.follower_count,
            raw             = EXCLUDED.raw,
            last_updated_at = now()
        RETURNING id
        """,
        (platform, account.platform_account_id, account.username, account.display_name,
         account.profile_url, account.follower_count, Jsonb(account.raw)),
    ).fetchone()
    return row["id"]


def upsert_post(conn, platform: str, post: PlatformPost, account_id: int) -> int:
    """Insert a post, or just note that we saw it again.

    On conflict we deliberately do NOT overwrite the text. Later milestones
    store sentence positions (start_char/end_char) inside posts.text; if the
    text silently changed, those citations would point at the wrong words.

    Why "DO UPDATE" instead of "DO NOTHING"? With DO NOTHING, RETURNING
    gives back no row when the post already exists, and we need its id.
    """
    row = conn.execute(
        """
        INSERT INTO posts (platform, platform_post_id, account_id, text, url, posted_at,
                           post_type, referenced_platform_post_id, raw)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (platform, platform_post_id) DO UPDATE SET
            last_seen_at = now()
        RETURNING id
        """,
        (platform, post.platform_post_id, account_id, post.text, post.url, post.posted_at,
         post.post_type, post.referenced_platform_post_id, Jsonb(post.raw)),
    ).fetchone()
    return row["id"]


# ---------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------

def add_discovery(conn, run_id: int, search_term: str, post_id: int) -> None:
    conn.execute(
        """
        INSERT INTO discoveries (run_id, search_term, post_id)
        VALUES (%s, %s, %s)
        ON CONFLICT (run_id, search_term, post_id) DO NOTHING
        """,
        (run_id, search_term, post_id),
    )


def searched_terms(conn, run_id: int) -> set[str]:
    """Terms that already have results in this run (skipped when resuming)."""
    rows = conn.execute(
        "SELECT DISTINCT search_term FROM discoveries WHERE run_id = %s", (run_id,)
    ).fetchall()
    return {r["search_term"] for r in rows}


# ---------------------------------------------------------------------
# Account selection and collection
# ---------------------------------------------------------------------

def rank_discovered_accounts(conn, run_id: int, limit: int,
                             min_followers: int = 0) -> list[dict]:
    """Pick which discovered accounts to collect from.

    Only accounts with at least `min_followers` are eligible. When a
    minimum is set, accounts whose follower count is unknown (NULL) are
    excluded too: we can't show they meet it. (In SQL, NULL >= 1000 is
    not true, so the WHERE clause drops them without extra code.)

    Eligible accounts found through MORE search terms rank first, then
    those with more discovered posts, then more followers. The final
    tie-breaker (the platform ID) makes the order fully deterministic:
    the same data always gives the same selection.
    """
    return conn.execute(
        """
        SELECT a.id AS account_id,
               a.username,
               a.follower_count,
               COUNT(DISTINCT d.search_term) AS term_count,
               COUNT(DISTINCT d.post_id)     AS post_count
        FROM discoveries d
        JOIN posts p    ON p.id = d.post_id
        JOIN accounts a ON a.id = p.account_id
        WHERE d.run_id = %(run_id)s
          AND (%(min_followers)s = 0 OR a.follower_count >= %(min_followers)s)
        GROUP BY a.id, a.username, a.follower_count, a.platform_account_id
        ORDER BY term_count DESC, post_count DESC,
                 a.follower_count DESC NULLS LAST, a.platform_account_id
        LIMIT %(limit)s
        """,
        {"run_id": run_id, "min_followers": min_followers, "limit": limit},
    ).fetchall()


def count_below_min_followers(conn, run_id: int, min_followers: int) -> int:
    """Discovered accounts in a run that fall below (or lack) a follower minimum."""
    if min_followers == 0:
        return 0
    row = conn.execute(
        """
        SELECT COUNT(DISTINCT a.id) AS n
        FROM discoveries d
        JOIN posts p    ON p.id = d.post_id
        JOIN accounts a ON a.id = p.account_id
        WHERE d.run_id = %s
          AND (a.follower_count IS NULL OR a.follower_count < %s)
        """,
        (run_id, min_followers),
    ).fetchone()
    return row["n"]


def has_selection(conn, run_id: int) -> bool:
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM account_collections WHERE run_id = %s) AS found",
        (run_id,),
    ).fetchone()
    return row["found"]


def add_account_collection(conn, run_id: int, account_id: int, rank: int,
                           posts_requested: int) -> None:
    conn.execute(
        """
        INSERT INTO account_collections (run_id, account_id, selection_rank, posts_requested)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (run_id, account_id) DO NOTHING
        """,
        (run_id, account_id, rank, posts_requested),
    )


def unfinished_collections(conn, run_id: int) -> list[dict]:
    """Selected accounts not yet collected successfully, in priority order."""
    return conn.execute(
        """
        SELECT ac.id AS collection_id, ac.account_id, ac.posts_requested, ac.status,
               a.platform_account_id, a.username, a.display_name, a.profile_url,
               a.follower_count, a.raw
        FROM account_collections ac
        JOIN accounts a ON a.id = ac.account_id
        WHERE ac.run_id = %s AND ac.status <> 'completed'
        ORDER BY ac.selection_rank
        """,
        (run_id,),
    ).fetchall()


def start_collection(conn, collection_id: int) -> None:
    conn.execute(
        "UPDATE account_collections SET started_at = now(), error = NULL WHERE id = %s",
        (collection_id,),
    )


def add_sampled_post(conn, collection_id: int, post_id: int) -> None:
    conn.execute(
        """
        INSERT INTO sampled_posts (account_collection_id, post_id)
        VALUES (%s, %s)
        ON CONFLICT DO NOTHING
        """,
        (collection_id, post_id),
    )


def finish_collection(conn, collection_id: int, status: str, error: str | None = None) -> None:
    conn.execute(
        """
        UPDATE account_collections
        SET status = %s, error = %s, finished_at = now()
        WHERE id = %s
        """,
        (status, error, collection_id),
    )


# ---------------------------------------------------------------------
# Reference material (catalog claims and sources)
# ---------------------------------------------------------------------

def upsert_catalog_claim(conn, claim: dict, is_synthetic: bool) -> int:
    row = conn.execute(
        """
        INSERT INTO catalog_claims (slug, label, description, topic, is_synthetic)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (slug) DO UPDATE SET
            label = EXCLUDED.label,
            description = EXCLUDED.description,
            topic = EXCLUDED.topic,
            is_synthetic = EXCLUDED.is_synthetic
        RETURNING id
        """,
        (claim["slug"], claim["label"], claim.get("description"), claim["topic"], is_synthetic),
    ).fetchone()
    return row["id"]


def upsert_reference_document(conn, doc: dict, is_synthetic: bool) -> int:
    row = conn.execute(
        """
        INSERT INTO reference_documents (slug, title, publisher, url, published_date,
                                         accessed_date, is_synthetic)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (slug) DO UPDATE SET
            title = EXCLUDED.title,
            publisher = EXCLUDED.publisher,
            url = EXCLUDED.url,
            published_date = EXCLUDED.published_date,
            accessed_date = EXCLUDED.accessed_date,
            is_synthetic = EXCLUDED.is_synthetic
        RETURNING id
        """,
        (doc["slug"], doc["title"], doc["publisher"], doc["url"], doc.get("published_date"),
         doc.get("accessed_date"), is_synthetic),
    ).fetchone()
    return row["id"]


def upsert_passage(conn, document_id: int, passage_number: int, text: str) -> int:
    row = conn.execute(
        """
        INSERT INTO reference_passages (document_id, passage_number, text)
        VALUES (%s, %s, %s)
        ON CONFLICT (document_id, passage_number) DO UPDATE SET text = EXCLUDED.text
        RETURNING id
        """,
        (document_id, passage_number, text),
    ).fetchone()
    return row["id"]


def link_claim_reference(conn, claim_id: int, passage_id: int, relation: str) -> None:
    conn.execute(
        """
        INSERT INTO claim_references (catalog_claim_id, passage_id, relation)
        VALUES (%s, %s, %s)
        ON CONFLICT (catalog_claim_id, passage_id) DO UPDATE SET relation = EXCLUDED.relation
        """,
        (claim_id, passage_id, relation),
    )


def claim_ids_by_slug(conn) -> dict[str, int]:
    rows = conn.execute("SELECT id, slug FROM catalog_claims").fetchall()
    return {r["slug"]: r["id"] for r in rows}
