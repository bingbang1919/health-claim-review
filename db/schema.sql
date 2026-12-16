-- =====================================================================
-- Schema for quantifying health misinformation on social media.
--
-- Every statement uses IF NOT EXISTS, so running this file again is
-- harmless ("idempotent"). `misinfo init-db` runs it.
--
-- Reading guide: tables are grouped into
--   1. Runs and spending         (what we did, and what it cost)
--   2. Collected content         (accounts, posts, and how we found them)
--   3. Reference material        (the curated claim catalog + sources)
--   4. Analysis                  (sentences, Jev answers, claim mentions)
--   5. Output                    (reports)
--   6. Embeddings                (stretch goal; table exists, stays empty)
-- =====================================================================

-- pgvector adds the `vector` column type used in section 6.
CREATE EXTENSION IF NOT EXISTS vector;


-- =====================================================================
-- 1. RUNS AND SPENDING
-- =====================================================================

-- One row per pipeline run. `config` stores the exact settings used,
-- so any result can be traced back to how it was produced.
CREATE TABLE IF NOT EXISTS runs (
    id                       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    mode                     TEXT NOT NULL CHECK (mode IN ('demo', 'live')),
    platform                 TEXT NOT NULL,
    config                   JSONB NOT NULL,
    budget_cap_usd           NUMERIC(10, 4) NOT NULL CHECK (budget_cap_usd >= 0),
    status                   TEXT NOT NULL DEFAULT 'running'
                             CHECK (status IN ('running', 'completed', 'failed', 'stopped_budget')),
    discovery_completed_at   TIMESTAMPTZ,      -- set once discovery finishes; lets a resumed run skip it
    started_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at              TIMESTAMPTZ,
    error                    TEXT
);

-- Every paid (or would-be-paid) API call is logged here.
-- Note: runs has NO "spent_usd" column. Spending is computed from this
-- table (see the run_spending view below) so the two can never disagree.
-- run_id is NULL for paid calls made outside a pipeline run, such as
-- measuring hashtag volume (see term_volume_checks).
CREATE TABLE IF NOT EXISTS usage_log (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id      BIGINT REFERENCES runs(id),
    service     TEXT NOT NULL,                 -- e.g. 'x', 'jev', 'demo'
    operation   TEXT NOT NULL,                 -- e.g. 'search_posts'
    units       INTEGER NOT NULL CHECK (units >= 0),
    cost_usd    NUMERIC(10, 4) NOT NULL DEFAULT 0 CHECK (cost_usd >= 0),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS usage_log_run_idx ON usage_log (run_id);

-- MIGRATION (added in milestone 3). CREATE TABLE IF NOT EXISTS never
-- changes a table that already exists, so a database created before
-- this change still has NOT NULL on run_id. This statement updates it.
-- It is safe to run repeatedly: dropping a constraint that is already
-- gone does nothing.
ALTER TABLE usage_log ALTER COLUMN run_id DROP NOT NULL;

-- Migration 2 (milestone 3): a run can reuse another run's discovery
-- instead of paying for the same searches again. This records where its
-- discoveries came from. ADD COLUMN IF NOT EXISTS is safe to repeat.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS
    discovery_source_run_id BIGINT REFERENCES runs(id);

-- Post text reduced to what a reader sees as "the same post": links
-- removed (X gives every copy a new t.co link), case and spacing ignored.
-- Used to count DISTINCT posts, so an account that publishes one text
-- 15 times counts once. IMMUTABLE: same input, same output, always.
CREATE OR REPLACE FUNCTION normalized_text(t TEXT) RETURNS TEXT
LANGUAGE sql IMMUTABLE AS $$
    SELECT lower(btrim(regexp_replace(
               regexp_replace(t, 'https?://\S+', '', 'g'),
               '\s+', ' ', 'g')))
$$;

CREATE OR REPLACE VIEW run_spending AS
SELECT r.id AS run_id,
       r.budget_cap_usd,
       COALESCE(SUM(u.cost_usd), 0) AS spent_usd
FROM runs r
LEFT JOIN usage_log u ON u.run_id = r.id
GROUP BY r.id, r.budget_cap_usd;

-- Real money spent per service across the whole project, including
-- calls outside runs. The demo platform's simulated costs are excluded.
CREATE OR REPLACE VIEW real_spending AS
SELECT service,
       COUNT(*)      AS calls,
       SUM(cost_usd) AS spent_usd
FROM usage_log
WHERE service <> 'demo'
GROUP BY service;

-- One row per hashtag volume measurement: how many posts matched a
-- search term over a date range, day by day. Kept so the choice of
-- search terms can be justified later with the evidence behind it.
CREATE TABLE IF NOT EXISTS term_volume_checks (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    platform      TEXT NOT NULL,
    topic         TEXT,
    search_term   TEXT NOT NULL,
    query         TEXT NOT NULL,                -- the exact query sent, operators included
    start_date    DATE NOT NULL,
    end_date      DATE NOT NULL,
    total_posts   INTEGER NOT NULL CHECK (total_posts >= 0),
    daily_counts  JSONB NOT NULL,               -- {"2026-11-08": 41, ...}
    checked_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (end_date >= start_date)
);


-- =====================================================================
-- 2. COLLECTED CONTENT
-- =====================================================================

-- A social media account. Stored ONCE no matter how many hashtags or
-- runs find it, enforced by UNIQUE (platform, platform_account_id).
-- platform_account_id is the platform's stable ID; if a platform has no
-- stable ID, the adapter supplies the canonical profile URL instead.
CREATE TABLE IF NOT EXISTS accounts (
    id                    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    platform              TEXT NOT NULL,
    platform_account_id   TEXT NOT NULL,
    username              TEXT,
    display_name          TEXT,
    profile_url           TEXT NOT NULL,
    follower_count        INTEGER,
    raw                   JSONB,                -- untouched API data, for traceability
    first_seen_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (platform, platform_account_id)
);

-- A post. Also stored once, by UNIQUE (platform, platform_post_id).
-- `text` may be NULL (e.g. an image-only post): missing data is recorded,
-- not hidden. referenced_platform_post_id points at the reposted/quoted
-- post by its platform ID, NOT a foreign key, because we usually have
-- not collected that other post.
CREATE TABLE IF NOT EXISTS posts (
    id                           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    platform                     TEXT NOT NULL,
    platform_post_id             TEXT NOT NULL,
    account_id                   BIGINT NOT NULL REFERENCES accounts(id),
    text                         TEXT,
    url                          TEXT NOT NULL,
    posted_at                    TIMESTAMPTZ,
    post_type                    TEXT NOT NULL
                                 CHECK (post_type IN ('original', 'repost', 'quote', 'reply', 'unknown')),
    referenced_platform_post_id  TEXT,
    raw                          JSONB,
    first_seen_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (platform, platform_post_id)
);
CREATE INDEX IF NOT EXISTS posts_account_time_idx ON posts (account_id, posted_at DESC);

-- WHY an account was found: (run, search term, post).
-- This is the many-to-many link between search terms and posts.
-- There is no account_id column: the account is reachable through
-- posts.account_id, and storing it twice could let them disagree.
CREATE TABLE IF NOT EXISTS discoveries (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id         BIGINT NOT NULL REFERENCES runs(id),
    search_term    TEXT NOT NULL,
    post_id        BIGINT NOT NULL REFERENCES posts(id),
    discovered_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, search_term, post_id)
);
CREATE INDEX IF NOT EXISTS discoveries_post_idx ON discoveries (post_id);

-- One row per account selected for collection in a run.
-- Records success and failure, which is what makes resuming possible:
-- a resumed run only retries rows that are not 'completed'.
-- How many posts were collected is NOT stored here; it is counted from
-- sampled_posts, for the same reason runs has no spent_usd column.
CREATE TABLE IF NOT EXISTS account_collections (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id           BIGINT NOT NULL REFERENCES runs(id),
    account_id       BIGINT NOT NULL REFERENCES accounts(id),
    selection_rank   INTEGER NOT NULL,          -- 1 = highest priority account
    status           TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'completed', 'failed')),
    posts_requested  INTEGER NOT NULL CHECK (posts_requested > 0),
    error            TEXT,
    started_at       TIMESTAMPTZ,
    finished_at      TIMESTAMPTZ,
    UNIQUE (run_id, account_id)
);

-- WHICH posts were sampled for an account in a run. A post can be
-- sampled in many runs, and a run samples many posts: many-to-many.
-- Whose words is a post? The one place that decides it, so the pipeline,
-- stats, and (later) classification and reports can never disagree.
--   authored: original posts, replies, and quotes (a quote's text is the
--             account's own comment; the quoted post is not in it)
--   shared:   reposts; the text is someone else's, passed along unchanged
--   unknown:  the platform didn't say
-- Derived from post_type rather than stored, so it can't go out of date.
-- Claims are attributed to an account only from its authored posts;
-- shared posts show what it amplifies, a different (weaker) signal.
CREATE OR REPLACE VIEW post_authorship AS
SELECT p.id AS post_id,
       CASE p.post_type
           WHEN 'repost'  THEN 'shared'
           WHEN 'unknown' THEN 'unknown'
           ELSE 'authored'
       END AS authorship
FROM posts p;

CREATE TABLE IF NOT EXISTS sampled_posts (
    account_collection_id  BIGINT NOT NULL REFERENCES account_collections(id),
    post_id                BIGINT NOT NULL REFERENCES posts(id),
    PRIMARY KEY (account_collection_id, post_id)
);


-- =====================================================================
-- 3. REFERENCE MATERIAL
-- =====================================================================

-- The curated list of known health claims Jev matches sentences to.
-- `slug` is a stable human-readable key (e.g. 'vaccines-cause-autism')
-- so reloading the catalog updates rows instead of duplicating them.
CREATE TABLE IF NOT EXISTS catalog_claims (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug         TEXT NOT NULL UNIQUE,
    label        TEXT NOT NULL,
    description  TEXT,
    topic        TEXT NOT NULL,
    is_synthetic BOOLEAN NOT NULL DEFAULT false
);

-- A source document (guideline, review, fact sheet).
CREATE TABLE IF NOT EXISTS reference_documents (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug            TEXT NOT NULL UNIQUE,
    title           TEXT NOT NULL,
    publisher       TEXT NOT NULL,
    url             TEXT NOT NULL,
    published_date  DATE,
    accessed_date   DATE,
    is_synthetic    BOOLEAN NOT NULL DEFAULT false
);

-- A passage within a document: the unit a report cites.
CREATE TABLE IF NOT EXISTS reference_passages (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id     BIGINT NOT NULL REFERENCES reference_documents(id),
    passage_number  INTEGER NOT NULL,
    text            TEXT NOT NULL,
    UNIQUE (document_id, passage_number)
);

-- Which passages are relevant to which catalog claims (many-to-many),
-- and what the curator judged the passage to say about the claim.
CREATE TABLE IF NOT EXISTS claim_references (
    catalog_claim_id  BIGINT NOT NULL REFERENCES catalog_claims(id),
    passage_id        BIGINT NOT NULL REFERENCES reference_passages(id),
    relation          TEXT NOT NULL CHECK (relation IN ('supports', 'contradicts', 'context')),
    PRIMARY KEY (catalog_claim_id, passage_id)
);


-- =====================================================================
-- 4. ANALYSIS  (filled in milestone 4)
-- =====================================================================

-- A sentence of a post. start_char/end_char locate it exactly inside
-- posts.text, which is what makes every quotation verifiable.
CREATE TABLE IF NOT EXISTS segments (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    post_id     BIGINT NOT NULL REFERENCES posts(id),
    position    INTEGER NOT NULL CHECK (position >= 0),
    start_char  INTEGER NOT NULL CHECK (start_char >= 0),
    end_char    INTEGER NOT NULL,
    text        TEXT NOT NULL,
    segmenter   TEXT NOT NULL,     -- which splitting rules made it, e.g. 'sentences-v1'
    CHECK (end_char > start_char),
    CONSTRAINT segments_text_length_check CHECK (char_length(text) = end_char - start_char),
    UNIQUE (post_id, position)
);
-- Migration 3: segments made before the segmenter column existed.
-- (The table was still empty when this was added, so NOT NULL is safe.)
ALTER TABLE segments ADD COLUMN IF NOT EXISTS segmenter TEXT NOT NULL;
-- PostgreSQL has no "ADD CONSTRAINT IF NOT EXISTS", so check the catalog first.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'segments_text_length_check') THEN
        ALTER TABLE segments ADD CONSTRAINT segments_text_length_check
            CHECK (char_length(text) = end_char - start_char);
    END IF;
END $$;

-- Every answer Jev (or the demo classifier) gives, stored as-is.
CREATE TABLE IF NOT EXISTS classifications (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id         BIGINT NOT NULL REFERENCES runs(id),
    segment_id     BIGINT NOT NULL REFERENCES segments(id),
    question       TEXT NOT NULL CHECK (question IN ('is_health_claim', 'which_claim', 'stance')),
    answer         TEXT NOT NULL,
    probability    REAL CHECK (probability BETWEEN 0 AND 1),
    confidence     REAL CHECK (confidence BETWEEN 0 AND 1),
    model          TEXT NOT NULL,
    model_version  TEXT,
    raw            JSONB,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, segment_id, question, model)
);

-- A sentence that contains a health claim: the classifier's raw answers
-- after the counting rules (classify/rules.py). catalog_claim_id is NULL
-- when the classifier answered "other": the claim is real but not in the
-- catalog, so it is listed as a possible gap. needs_review marks an
-- uncertain match, so totals can be given with and without it;
-- review_reason says why. Probabilities are not
-- copied here; they stay in classifications (run, segment, model) and are
-- joined when needed, so there is one source of truth.
CREATE TABLE IF NOT EXISTS claim_mentions (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id            BIGINT NOT NULL REFERENCES runs(id),
    segment_id        BIGINT NOT NULL REFERENCES segments(id),
    model             TEXT NOT NULL,     -- whose answers these are
    catalog_claim_id  BIGINT REFERENCES catalog_claims(id),
    stance            TEXT NOT NULL CHECK (stance IN ('endorses', 'questions', 'rebuts', 'reports', 'unclear')),
    needs_review      BOOLEAN NOT NULL DEFAULT false,
    review_reason     TEXT,
    UNIQUE (run_id, segment_id),
    -- named, so the migration below can tell it already exists
    CONSTRAINT claim_mentions_review_reason_check CHECK (needs_review = (review_reason IS NOT NULL))
);
-- Migration 4: the table was still empty when model was added and stance
-- became required, so NOT NULL is safe.
ALTER TABLE claim_mentions ADD COLUMN IF NOT EXISTS model TEXT NOT NULL;
ALTER TABLE claim_mentions ALTER COLUMN stance SET NOT NULL;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'claim_mentions_review_reason_check') THEN
        ALTER TABLE claim_mentions ADD CONSTRAINT claim_mentions_review_reason_check
            CHECK (needs_review = (review_reason IS NOT NULL));
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS claim_mentions_claim_idx ON claim_mentions (catalog_claim_id);


-- =====================================================================
-- 5. OUTPUT  (filled in milestone 6)
-- =====================================================================

CREATE TABLE IF NOT EXISTS reports (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id        BIGINT NOT NULL REFERENCES runs(id),
    account_id    BIGINT NOT NULL REFERENCES accounts(id),
    findings      JSONB NOT NULL,
    markdown      TEXT NOT NULL,
    generated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, account_id)
);


-- =====================================================================
-- 6. EMBEDDINGS  (stretch goal: exists now, stays empty until used)
-- =====================================================================

-- An embedding belongs to EITHER a segment OR a catalog claim.
-- Two nullable foreign keys plus a CHECK that exactly one is set keeps
-- real referential integrity (a single generic "owner_id" column could
-- not have a foreign key).
CREATE TABLE IF NOT EXISTS embeddings (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    segment_id        BIGINT REFERENCES segments(id),
    catalog_claim_id  BIGINT REFERENCES catalog_claims(id),
    model_name        TEXT NOT NULL,
    dimensions        INTEGER NOT NULL CHECK (dimensions > 0),
    embedding         vector NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (num_nonnulls(segment_id, catalog_claim_id) = 1),
    UNIQUE (segment_id, model_name),
    UNIQUE (catalog_claim_id, model_name)
);


-- =====================================================================
-- 7. EVALUATION  (milestone 4): hand labels that measure the classifier
-- =====================================================================

-- A named set of sentences drawn for hand labeling.
CREATE TABLE IF NOT EXISTS eval_samples (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    run_id      BIGINT NOT NULL REFERENCES runs(id),
    seed        INTEGER NOT NULL,              -- same seed, same draw
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The sample is stratified: health-word sentences are oversampled so there
-- are enough real claims to measure sensitivity. population is how many
-- distinct sentences the stratum held, so results can be weighted back to
-- the whole run (weight = population / items drawn). It lives here, not on
-- each item, because it depends on (sample, stratum), not on the item.
CREATE TABLE IF NOT EXISTS eval_strata (
    sample_id   BIGINT NOT NULL REFERENCES eval_samples(id) ON DELETE CASCADE,
    stratum     TEXT NOT NULL,
    rule        TEXT NOT NULL,                 -- how membership was decided
    population  INTEGER NOT NULL CHECK (population > 0),
    PRIMARY KEY (sample_id, stratum)
);

-- One sentence in a sample. item is the number the labeler sees.
CREATE TABLE IF NOT EXISTS eval_items (
    sample_id   BIGINT NOT NULL,
    item        INTEGER NOT NULL CHECK (item > 0),
    segment_id  BIGINT NOT NULL REFERENCES segments(id),
    stratum     TEXT NOT NULL,
    PRIMARY KEY (sample_id, item),
    UNIQUE (sample_id, segment_id),
    FOREIGN KEY (sample_id, stratum) REFERENCES eval_strata(sample_id, stratum) ON DELETE CASCADE
);

-- A person's answer to the same three questions the classifier gets.
-- Keyed by sentence, not sample: a label is a fact about the sentence,
-- reusable by any later sample. catalog_claim_id NULL on a health claim
-- means "other" (a real claim the catalog doesn't have).
CREATE TABLE IF NOT EXISTS gold_labels (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    segment_id        BIGINT NOT NULL REFERENCES segments(id),
    labeler           TEXT NOT NULL,
    is_health_claim   BOOLEAN NOT NULL,
    catalog_claim_id  BIGINT REFERENCES catalog_claims(id),
    stance            TEXT CHECK (stance IN ('endorses', 'questions', 'rebuts', 'reports', 'unclear')),
    notes             TEXT,
    labeled_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (segment_id, labeler),
    -- a non-claim has no claim or stance; a claim always has a stance
    CHECK (is_health_claim OR (catalog_claim_id IS NULL AND stance IS NULL)),
    CHECK (NOT is_health_claim OR stance IS NOT NULL)
);
