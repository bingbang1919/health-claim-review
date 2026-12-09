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


def copy_discoveries(conn, source_run_id: int, target_run_id: int) -> int:
    """Give a new run the same discoveries as an earlier run, at no cost.

    The rows keep their original discovered_at, and the new run records
    where they came from (runs.discovery_source_run_id), so provenance is
    preserved: nothing looks newly searched when it wasn't.
    """
    with conn.transaction():
        copied = conn.execute(
            """
            INSERT INTO discoveries (run_id, search_term, post_id, discovered_at)
            SELECT %s, search_term, post_id, discovered_at
            FROM discoveries WHERE run_id = %s
            ON CONFLICT (run_id, search_term, post_id) DO NOTHING
            """,
            (target_run_id, source_run_id),
        ).rowcount
        conn.execute(
            """
            UPDATE runs
            SET discovery_source_run_id = %s, discovery_completed_at = now()
            WHERE id = %s
            """,
            (source_run_id, target_run_id),
        )
    return copied


def mark_discovery_completed(conn, run_id: int) -> None:
    conn.execute("UPDATE runs SET discovery_completed_at = now() WHERE id = %s", (run_id,))


# ---------------------------------------------------------------------
# Spending
# ---------------------------------------------------------------------

def log_usage(conn, run_id: int | None, service: str, operation: str,
              units: int, cost_usd: Decimal) -> None:
    """run_id is None for paid calls made outside a pipeline run."""
    conn.execute(
        """
        INSERT INTO usage_log (run_id, service, operation, units, cost_usd)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (run_id, service, operation, units, cost_usd),
    )


def total_real_spending(conn) -> Decimal:
    row = conn.execute("SELECT COALESCE(SUM(spent_usd), 0) AS total FROM real_spending").fetchone()
    return row["total"]


def insert_volume_check(conn, platform: str, topic: str | None, term: str, result,
                        start_date, end_date) -> None:
    conn.execute(
        """
        INSERT INTO term_volume_checks (platform, topic, search_term, query, start_date,
                                        end_date, total_posts, daily_counts)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (platform, topic, term, result.query, start_date, end_date, result.total,
         Jsonb(result.daily)),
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


def has_discoveries_between(conn, run_id: int, search_term: str, start, end) -> bool:
    """Does this run already have results for this term in this date slice?

    Used when resuming: a slice with results was already searched (and
    paid for), so it is skipped. A slice whose search found nothing is
    searched again, which costs nothing because X bills per result.
    Dates are compared in UTC, the same way the slices were searched.
    """
    row = conn.execute(
        """
        SELECT EXISTS (
            SELECT 1
            FROM discoveries d JOIN posts p ON p.id = d.post_id
            WHERE d.run_id = %s AND d.search_term = %s
              AND (p.posted_at AT TIME ZONE 'UTC')::date BETWEEN %s AND %s
        ) AS found
        """,
        (run_id, search_term, start, end),
    ).fetchone()
    return row["found"]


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
    those with more DISTINCT discovered posts, then more followers. The
    final tie-breaker (the platform ID) makes the order fully
    deterministic: the same data always gives the same selection.

    Distinct, not total: run 10 showed an account reaching 3rd place by
    publishing one text 15 times. normalized_text() (schema.sql) makes
    copies that differ only by link or spacing count once. A post with
    no text counts as distinct (its ID stands in for the text).
    """
    return conn.execute(
        """
        SELECT a.id AS account_id,
               a.username,
               a.follower_count,
               COUNT(DISTINCT d.search_term) AS term_count,
               COUNT(DISTINCT d.post_id)     AS post_count,
               COUNT(DISTINCT COALESCE(normalized_text(p.text), p.platform_post_id))
                                             AS distinct_post_count
        FROM discoveries d
        JOIN posts p    ON p.id = d.post_id
        JOIN accounts a ON a.id = p.account_id
        WHERE d.run_id = %(run_id)s
          AND (%(min_followers)s = 0 OR a.follower_count >= %(min_followers)s)
        GROUP BY a.id, a.username, a.follower_count, a.platform_account_id
        ORDER BY term_count DESC, distinct_post_count DESC,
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


def count_sampled_posts(conn, collection_id: int) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM sampled_posts WHERE account_collection_id = %s",
        (collection_id,),
    ).fetchone()
    return row["n"]


def has_sampled_posts_between(conn, collection_id: int, start, end) -> bool:
    """Does this account collection already have posts from this date slice?
    (Topic collection resumes slice by slice, like discovery.)"""
    row = conn.execute(
        """
        SELECT EXISTS (
            SELECT 1
            FROM sampled_posts sp JOIN posts p ON p.id = sp.post_id
            WHERE sp.account_collection_id = %s
              AND (p.posted_at AT TIME ZONE 'UTC')::date BETWEEN %s AND %s
        ) AS found
        """,
        (collection_id, start, end),
    ).fetchone()
    return row["found"]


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
# Segments (sentences of posts)
# ---------------------------------------------------------------------

def posts_to_segment(conn, run_id: int) -> list[dict]:
    """Authored posts collected in a run that have text and no segments yet.

    Shared posts (reposts) are never segmented: they are someone else's
    words, so no claim in them can be attributed to the account.
    """
    return conn.execute(
        """
        SELECT DISTINCT p.id, p.text
        FROM account_collections ac
        JOIN sampled_posts sp   ON sp.account_collection_id = ac.id
        JOIN posts p            ON p.id = sp.post_id
        JOIN post_authorship pa ON pa.post_id = p.id
        WHERE ac.run_id = %s
          AND pa.authorship = 'authored'
          AND p.text IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM segments s WHERE s.post_id = p.id)
        ORDER BY p.id
        """,
        (run_id,),
    ).fetchall()


def insert_segments(conn, post_id: int, segments, segmenter: str) -> None:
    """Store all of one post's segments together (all or none)."""
    with conn.transaction():
        for seg in segments:
            conn.execute(
                """
                INSERT INTO segments (post_id, position, start_char, end_char, text, segmenter)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (post_id, seg.position, seg.start_char, seg.end_char, seg.text, segmenter),
            )


# ---------------------------------------------------------------------
# Classifications (answers to the three questions, per sentence)
# ---------------------------------------------------------------------

def catalog_options(conn, synthetic: bool) -> list[dict]:
    """The claims a classifier may choose from, in a fixed order.

    Demo runs use only synthetic claims and live runs only real ones, so
    made-up demo claims can never appear in a report about real people.
    """
    return conn.execute(
        """
        SELECT slug, label, description FROM catalog_claims
        WHERE is_synthetic = %s ORDER BY slug
        """,
        (synthetic,),
    ).fetchall()


def segments_to_classify(conn, run_id: int, model: str,
                         only: list[int] | None = None) -> list[dict]:
    """Sentences of a run's authored posts not yet classified by this model.
    only: limit to these segment ids (an evaluation sample)."""
    return conn.execute(
        """
        SELECT DISTINCT s.id AS segment_id, s.text AS sentence, p.text AS post_text,
               s.post_id, s.position
        FROM account_collections ac
        JOIN sampled_posts sp ON sp.account_collection_id = ac.id
        JOIN posts p          ON p.id = sp.post_id
        JOIN segments s       ON s.post_id = p.id
        WHERE ac.run_id = %(run_id)s
          AND NOT EXISTS (SELECT 1 FROM classifications c
                          WHERE c.run_id = %(run_id)s AND c.segment_id = s.id
                            AND c.model = %(model)s)
          AND (%(only)s::bigint[] IS NULL OR s.id = ANY(%(only)s))
        ORDER BY s.post_id, s.position
        """,
        {"run_id": run_id, "model": model, "only": only},
    ).fetchall()


def insert_classifications(conn, run_id: int, segment_id: int, model: str,
                           model_version: str | None, answers: dict) -> None:
    """Store one sentence's answers together: all questions, or none."""
    with conn.transaction():
        for question, answer in answers.items():
            conn.execute(
                """
                INSERT INTO classifications (run_id, segment_id, question, answer,
                                             probability, confidence, model,
                                             model_version, raw)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (run_id, segment_id, question, answer.answer, answer.probability,
                 answer.confidence, model, model_version, Jsonb(answer.raw)),
            )


# ---------------------------------------------------------------------
# Reference material (catalog claims and sources)
# ---------------------------------------------------------------------

def upsert_catalog_claim(conn, claim: dict, is_synthetic: bool) -> int:
    """Insert a claim or update its wording. A slug can never switch between
    synthetic and real: the WHERE makes such a conflict update nothing, so
    no row comes back and we raise instead of silently relabeling."""
    row = conn.execute(
        """
        INSERT INTO catalog_claims (slug, label, description, topic, is_synthetic)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (slug) DO UPDATE SET
            label = EXCLUDED.label,
            description = EXCLUDED.description,
            topic = EXCLUDED.topic
        WHERE catalog_claims.is_synthetic = EXCLUDED.is_synthetic
        RETURNING id
        """,
        (claim["slug"], claim["label"], claim.get("description"), claim["topic"], is_synthetic),
    ).fetchone()
    if row is None:
        kind = "synthetic" if not is_synthetic else "real"
        raise ValueError(f"slug {claim['slug']!r} is already used by a {kind} claim")
    return row["id"]


def retire_catalog_claims(conn, keep_slugs: set[str], is_synthetic: bool) -> tuple[list, list]:
    """Remove claims of this kind that are no longer in the catalog file.

    A claim nothing points at yet is deleted. A claim that classifications,
    mentions, references, or hand labels already use is kept (deleting it would break
    those records) and reported, so the curator can decide.
    """
    rows = conn.execute(
        """
        SELECT c.id, c.slug,
               EXISTS (SELECT 1 FROM claim_mentions m WHERE m.catalog_claim_id = c.id)
            OR EXISTS (SELECT 1 FROM claim_references r WHERE r.catalog_claim_id = c.id)
            OR EXISTS (SELECT 1 FROM gold_labels g WHERE g.catalog_claim_id = c.id)
            OR EXISTS (SELECT 1 FROM classifications k
                       WHERE k.question = 'which_claim' AND k.answer = c.slug) AS in_use
        FROM catalog_claims c
        WHERE c.is_synthetic = %s AND NOT (c.slug = ANY(%s))
        """,
        (is_synthetic, list(keep_slugs)),
    ).fetchall()
    deleted = [r["slug"] for r in rows if not r["in_use"]]
    kept = [r["slug"] for r in rows if r["in_use"]]
    if deleted:
        conn.execute("DELETE FROM catalog_claims WHERE slug = ANY(%s)", (deleted,))
    return deleted, kept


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


# ---------------------------------------------------------------------
# Evaluation (hand labels)
# ---------------------------------------------------------------------

def distinct_run_sentences(conn, run_id: int) -> list[dict]:
    """One row per distinct sentence text in a run (repeats would waste labels)."""
    return conn.execute(
        """
        SELECT DISTINCT ON (normalized_text(s.text))
               s.id AS segment_id, s.text AS sentence, p.text AS post_text
        FROM account_collections ac
        JOIN sampled_posts sp ON sp.account_collection_id = ac.id
        JOIN posts p          ON p.id = sp.post_id
        JOIN segments s       ON s.post_id = p.id
        WHERE ac.run_id = %s
        ORDER BY normalized_text(s.text), s.id
        """,
        (run_id,),
    ).fetchall()


def get_eval_sample(conn, name: str) -> dict | None:
    return conn.execute("SELECT * FROM eval_samples WHERE name = %s", (name,)).fetchone()


def create_eval_sample(conn, name: str, run_id: int, seed: int,
                       strata: list[tuple[str, str, int]], items: list[tuple[int, int, str]]) -> int:
    """strata: (stratum, rule, population); items: (item, segment_id, stratum). All or nothing."""
    with conn.transaction():
        sample_id = conn.execute(
            "INSERT INTO eval_samples (name, run_id, seed) VALUES (%s, %s, %s) RETURNING id",
            (name, run_id, seed),
        ).fetchone()["id"]
        for stratum, rule, population in strata:
            conn.execute(
                "INSERT INTO eval_strata (sample_id, stratum, rule, population) VALUES (%s, %s, %s, %s)",
                (sample_id, stratum, rule, population),
            )
        for item, segment_id, stratum in items:
            conn.execute(
                "INSERT INTO eval_items (sample_id, item, segment_id, stratum) VALUES (%s, %s, %s, %s)",
                (sample_id, item, segment_id, stratum),
            )
    return sample_id


def eval_items(conn, sample_id: int) -> list[dict]:
    """The sample's sentences with their post and stratum weight, in item order."""
    return conn.execute(
        """
        SELECT i.item, i.segment_id, i.stratum, s.text AS sentence, p.text AS post_text,
               st.population::float / COUNT(*) OVER (PARTITION BY i.stratum) AS weight
        FROM eval_items i
        JOIN eval_strata st ON st.sample_id = i.sample_id AND st.stratum = i.stratum
        JOIN segments s     ON s.id = i.segment_id
        JOIN posts p        ON p.id = s.post_id
        WHERE i.sample_id = %s
        ORDER BY i.item
        """,
        (sample_id,),
    ).fetchall()


def eval_strata(conn, sample_id: int) -> list[dict]:
    return conn.execute(
        """
        SELECT st.stratum, st.rule, st.population, COUNT(i.item) AS drawn
        FROM eval_strata st LEFT JOIN eval_items i
             ON i.sample_id = st.sample_id AND i.stratum = st.stratum
        WHERE st.sample_id = %s GROUP BY st.stratum, st.rule, st.population
        ORDER BY st.stratum
        """,
        (sample_id,),
    ).fetchall()


def upsert_gold_label(conn, segment_id: int, labeler: str, is_health_claim: bool,
                      claim_slug: str | None, stance: str | None, notes: str | None) -> None:
    """claim_slug None (or 'other') on a health claim means a claim not in the catalog."""
    claim_id = None
    if claim_slug and claim_slug != "other":
        claim_id = conn.execute("SELECT id FROM catalog_claims WHERE slug = %s",
                                (claim_slug,)).fetchone()["id"]
    conn.execute(
        """
        INSERT INTO gold_labels (segment_id, labeler, is_health_claim, catalog_claim_id,
                                 stance, notes)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (segment_id, labeler) DO UPDATE SET
            is_health_claim = EXCLUDED.is_health_claim,
            catalog_claim_id = EXCLUDED.catalog_claim_id,
            stance = EXCLUDED.stance,
            notes = EXCLUDED.notes,
            labeled_at = now()
        """,
        (segment_id, labeler, is_health_claim, claim_id, stance, notes),
    )


def eval_comparison(conn, sample_id: int, labeler: str, model: str) -> list[dict]:
    """Each labeled sample sentence with the hand label and the model's raw answers
    side by side (answer columns are NULL where the model hasn't run yet)."""
    return conn.execute(
        """
        SELECT i.item, s.text AS sentence,
               st.population::float / COUNT(*) OVER (PARTITION BY i.stratum) AS weight,
               g.is_health_claim AS gold_claim,
               CASE WHEN g.is_health_claim THEN COALESCE(cc.slug, 'other') END AS gold_slug,
               g.stance AS gold_stance,
               h.probability AS p_claim,
               w.answer AS pred_slug, w.probability AS p_slug, w.raw -> 'options' AS options,
               k.answer AS pred_stance
        FROM eval_items i
        JOIN eval_samples es ON es.id = i.sample_id
        JOIN eval_strata st  ON st.sample_id = i.sample_id AND st.stratum = i.stratum
        JOIN segments s      ON s.id = i.segment_id
        JOIN gold_labels g   ON g.segment_id = i.segment_id AND g.labeler = %(labeler)s
        LEFT JOIN catalog_claims cc ON cc.id = g.catalog_claim_id
        LEFT JOIN classifications h ON h.run_id = es.run_id AND h.segment_id = i.segment_id
             AND h.model = %(model)s AND h.question = 'is_health_claim'
        LEFT JOIN classifications w ON w.run_id = es.run_id AND w.segment_id = i.segment_id
             AND w.model = %(model)s AND w.question = 'which_claim'
        LEFT JOIN classifications k ON k.run_id = es.run_id AND k.segment_id = i.segment_id
             AND k.model = %(model)s AND k.question = 'stance'
        WHERE i.sample_id = %(sample_id)s
        ORDER BY i.item
        """,
        {"sample_id": sample_id, "labeler": labeler, "model": model},
    ).fetchall()


def delete_classifications(conn, run_id: int, segment_ids: list[int], model: str) -> int:
    return conn.execute(
        "DELETE FROM classifications WHERE run_id = %s AND model = %s AND segment_id = ANY(%s)",
        (run_id, model, segment_ids),
    ).rowcount


# ---------------------------------------------------------------------
# Claim mentions (findings)
# ---------------------------------------------------------------------

def answers_by_sentence(conn, run_id: int, model: str) -> list[dict]:
    """One row per classified sentence: the three raw answers side by side."""
    return conn.execute(
        """
        SELECT h.segment_id,
               h.probability AS p_health_claim,
               w.answer AS claim, w.probability AS p_claim,
               k.answer AS stance
        FROM classifications h
        JOIN classifications w ON w.run_id = h.run_id AND w.segment_id = h.segment_id
                              AND w.model = h.model AND w.question = 'which_claim'
        JOIN classifications k ON k.run_id = h.run_id AND k.segment_id = h.segment_id
                              AND k.model = h.model AND k.question = 'stance'
        WHERE h.run_id = %s AND h.model = %s AND h.question = 'is_health_claim'
        ORDER BY h.segment_id
        """,
        (run_id, model),
    ).fetchall()


def most_used_model(conn, run_id: int) -> str | None:
    row = conn.execute(
        """
        SELECT model FROM classifications WHERE run_id = %s
        GROUP BY model ORDER BY COUNT(*) DESC, model LIMIT 1
        """,
        (run_id,),
    ).fetchone()
    return row["model"] if row else None


def replace_mentions(conn, run_id: int, model: str, mentions: list[dict]) -> None:
    """Swap in a fresh set of findings for the run, all at once."""
    claim_ids = claim_ids_by_slug(conn)
    with conn.transaction():
        conn.execute("DELETE FROM claim_mentions WHERE run_id = %s", (run_id,))
        for m in mentions:
            conn.execute(
                """
                INSERT INTO claim_mentions (run_id, segment_id, model, catalog_claim_id, stance,
                                            needs_review, review_reason)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (run_id, m["segment_id"], model, claim_ids.get(m["claim"]), m["stance"],
                 m["review_reason"] is not None, m["review_reason"]),
            )
