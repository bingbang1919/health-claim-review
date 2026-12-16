# Learning Guide

This guide explains what each file does, the database and engineering ideas behind
it, and how to talk about them in a class presentation or job interview. It grows
with each milestone.

---

## 1. How a run flows

```
configs/demo.json ──► RunConfig (validated)
                            │
                            ▼
                     runs row created ──────────────────────────────┐
                            │                                       │
   for each search term:    ▼                                       │
     budget check ──► platform.search_posts ──► usage_log row       │
                            │                                       │
                            ▼                                       │
               accounts (upsert) ◄── posts (upsert) ──► discoveries │
                            │                                       │
                            ▼                                       │
             rank accounts ──► account_collections rows             │
                            │                                       │
   for each selected account:                                       │
     budget check ──► platform.fetch_account_posts ──► usage_log    │
                            │                                       │
                            ▼                                       │
                 posts (upsert) ──► sampled_posts                   │
                            │                                       │
                            ▼                                       │
                 run marked completed / stopped_budget / failed ◄───┘
```

Every arrow that writes data is safe to repeat. That is what lets a run stop at any
point and resume without duplicates or double charges.

---

## 2. What each file does

### Project files

| File | Purpose |
|---|---|
| `pyproject.toml` | Declares the project, its dependencies (psycopg, python-dotenv), and the `misinfo` command. |
| `docker-compose.yml` | Runs PostgreSQL 17 with pgvector in a container on port 5433. Data lives in a Docker volume, so it survives restarts. |
| `.env.example` / `.env` | Settings and secrets. `.env` is git-ignored, so API keys never reach GitHub. |
| `configs/demo.json` | The demo run's settings: search terms, date range, limits, budget cap. |

### Database

| File | Purpose |
|---|---|
| `db/schema.sql` | The whole data model: tables and views, with comments explaining each choice. Read it top to bottom once. |
| `db/quality_checks.sql` | Read-only checks for one run (cost, coverage per term, repeat posting, time span and relevance of each sample). Run with `psql -v run_id=N`. |
| `docs/dataset.md` | "About the dataset": how run 10 was collected, its numbers, and its known problems and biases. |

### Synthetic fixtures (`fixtures/`)

| File | Purpose |
|---|---|
| `demo_posts.json` | 6 fake accounts and 17 fake posts, built to exercise every case: posts found by two hashtags, accounts found by multiple terms, an image-only post (no text), a repost, a quote, a reply, a post outside the date range, an account that fails, and accounts cut by the limits. |
| `claim_catalog.json` | 5 starter claims for Jev to match against (milestone 4). |
| `references.json` | Placeholder reference passages linked to catalog claims. Clearly marked synthetic. Used only by the demo: reference passages were dropped for live runs. |

### Python modules (`src/misinfo/`)

| File | Purpose | Key idea |
|---|---|---|
| `config.py` | Loads and validates a run's settings; reads `DATABASE_URL` from `.env`. | Fail fast: a bad config is rejected before any API call or database write. |
| `platforms/base.py` | The interface every platform must implement, plus the shared `PlatformAccount` and `PlatformPost` classes. | Adapter pattern: the pipeline never sees platform-specific formats. |
| `platforms/demo.py` | A fake platform that serves the fixtures with real platform behavior (limits, date filtering, newest first, failures). | Test the real pipeline with fake inputs, not a separate fake pipeline. |
| `platforms/x.py` | The real X adapter: builds queries, picks recent vs. full-archive search, paginates, handles rate limits and errors, and translates X's JSON into the shared classes. | All X-specific knowledge lives in this one file. |
| `platforms/__init__.py` | `get_platform("demo")` returns the right adapter. | One place to register platforms. |
| `db.py` | **Every SQL statement the pipeline uses to read and write data.** | Keeps data access reviewable in one place. (The read-only reporting modules, `stats.py` and `show.py`, keep their queries next to the output they format.) |
| `budget.py` | Checks worst-case cost before each paid call; logs actual cost after. | Spending is read from the database, so resumed runs count earlier spending. |
| `discovery.py` | Searches each term, stores posts/accounts/discoveries, then ranks and selects accounts. | Deterministic selection: same data, same accounts. |
| `collection.py` | Samples posts from each selected account; records failures per account. | One bad account doesn't stop the run. |
| `pipeline.py` | Runs the steps in order and records the run's final status; handles resume. | Each step skips work that's already done. |
| `references.py` | Loads the demo catalog and reference passages, and the real catalog (`load_catalog`) with validation. | Keyed by slug, so reloading updates rather than duplicates. |
| `catalog/claims.json` | The real claim catalog: 29 claims across vaccines, cancer, detox, fluoride, and general. | A curated vocabulary, like a coding system. |
| `docs/claim-catalog.md` | The 29 claims with their codes, grouped by topic, and the limits that affect the counts. | A codebook defines what gets counted. |
| `stats.py` | Prints run statistics, always as "3 of 5 (60.0%)". | Explicit denominators. |
| `show.py` | Prints a run's actual posts: what each search term found, then each collected account's posts with dates, types, and links. | Collected text is untrusted, so it's cleaned before printing. |
| `estimate.py` | Works out the worst-case cost of a run (or of what a resumed run has left) before any API call, and prints the preview. | Cost estimation; one source of truth with the budget. |
| `classify/base.py` | The classifier interface: the three questions, allowed answers, and result classes. | Adapter pattern again; one interface, swappable classifiers. |
| `classify/jev.py` | Jev adapter: two HTTP requests per sentence (health claim and which claim; then the stance on the chosen claim), with the post as context. Pinned model version, retries, cost from token usage. | HTTP APIs, prompt-free classification, versioning. |
| `findings.py` | Prints the findings per account and claim, with exact quotes, links, confidence, and why a match is uncertain. | Presenting results with their uncertainty. |
| `mentions.py` | Applies the rules to stored answers and replaces the run's `claim_mentions` in one transaction. | Derived data you can rebuild for free. |
| `classify/rules.py` | Cutoffs and rules for what counts and what is uncertain, chosen from the accuracy check, applied to the stored raw answers. | Choosing test cutoffs from data. |
| `classify/demo.py` | Offline keyword classifier for demo mode and tests. Free and predictable; refused on live runs. | Test doubles. |
| `classify/run.py` | Runs a classifier over a run's sentences and stores every answer. | Idempotent batch jobs; provenance of model outputs. |
| `evaluation.py` | Draws the stratified labeling sample, exports and imports the labeling sheet, prints the comparison report. | Reference standards; blinded labeling. |
| `metrics.py` | Sensitivity, specificity, PPV, NPV with Wilson intervals and stratum weights; claim and stance agreement. | Diagnostic test accuracy. |
| `docs/labeling-guide.md` | Instructions for hand labeling, with the same definitions Jev gets. | A codebook for raters. |
| `segment.py` | Splits authored posts into sentences, storing exact character positions so every quote can be verified. The splitter is pure; `segment_run` stores the results. | Offsets, provenance, deterministic rules. |
| `sampling.py` | Splits a date range into equal time slices and shares posts evenly across them. Pure functions: no database, no network. | Stratified sampling. |
| `volume.py` | Measures daily post volume for candidate search terms using the cheap counting endpoint, stores each result, and prints a comparison. | Measure before you spend; keep the evidence for your choices. |
| `cli.py` | Parses commands and calls the modules. No logic of its own. | Thin entry points are easy to replace (e.g. with Streamlit later). |

### Tests (`tests/`)

| File | Purpose |
|---|---|
| `test_config_and_demo.py` | Checks config validation and the demo platform's behavior. Runs in milliseconds with no database. |
| `test_x_platform.py` | Checks the X adapter against fake HTTP responses: parsing, pagination, billing, rate limits, and each kind of error. No network, no money. |
| `configs/x_small.json` | A tiny live run (2 hashtags, 3 accounts, at most ~$0.51) for testing against the real API. |

---

## 3. Concepts to learn

Each concept says where to see it in the code and why it matters beyond this class.

### 3.1 Surrogate keys plus natural keys
**Where:** `accounts`, `posts` in `schema.sql`.
Each table has an auto-generated `id` (a **surrogate key**) used for joins, *and* a
`UNIQUE (platform, platform_post_id)` constraint on the **natural key**, the ID that
means something in the real world.
**Why both:** platform IDs are long strings and differ by platform; integer IDs make
joins simple and fast. The unique constraint still prevents duplicates.
**Healthcare parallel:** hospitals use an internal patient key *and* a medical record
number, and duplicate patient records are a real safety problem.

### 3.2 Idempotency and upserts
**Where:** `db.upsert_account`, `db.upsert_post`, every `ON CONFLICT` clause.
An operation is **idempotent** when doing it twice has the same effect as doing it
once. `INSERT ... ON CONFLICT ... DO UPDATE` ("upsert") inserts a new row or updates
the existing one.
**Gotcha worth remembering:** `ON CONFLICT DO NOTHING ... RETURNING id` returns
*nothing* when the row already exists. That's why `upsert_post` uses
`DO UPDATE SET last_seen_at = now()` even though we don't really need to update anything.

### 3.3 Many-to-many relationships (junction tables)
**Where:** `discoveries` (search terms ↔ posts), `sampled_posts` (runs ↔ posts),
`claim_references` (catalog claims ↔ passages).
One hashtag finds many posts, and one post can be found by many hashtags. A junction
table stores each pairing as a row. Its unique key (or composite primary key) stops
the same pairing from being stored twice.

### 3.4 Normalization: store each fact once
**Where:** look for what is *missing*:
- `discoveries` has no `account_id`; the account is reached through `posts.account_id`.
- `runs` has no `spent_usd`; the `run_spending` view sums `usage_log`.
- `account_collections` has no `posts_collected`; it's counted from `sampled_posts`.

If a fact is stored in two places, the two copies can eventually disagree.
Computing it when needed means it is always right.
**Deliberate exceptions:** `posts.platform` repeats the account's platform because the
unique key needs it, and `segments.text` (milestone 4) repeats part of `posts.text`
for convenience. Being able to name your exceptions and say why is what shows you
understand normalization.

### 3.5 Constraints enforce rules in the database itself
**Where:** every `CHECK`, `NOT NULL`, `REFERENCES`, and `UNIQUE` in `schema.sql`.
Python code has bugs; constraints catch them anyway. `post_type` can only be one of
five values, money can't be negative, and an embedding must belong to exactly one owner.
**Try it:** in `psql`, run `UPDATE posts SET post_type = 'banana' WHERE id = 1;` and
read the error.

### 3.6 NULL means "unknown," not "empty"
**Where:** `posts.text` is nullable; the image-only fixture post has `text = NULL`.
`NULL` records that the text *is not available*, which is different from a post whose
text is the empty string. Statistics count these as "posts without text" so missing
data is reported instead of silently skipped.

### 3.7 Foreign keys versus plain references
**Where:** `posts.account_id` is a foreign key; `posts.referenced_platform_post_id` is not.
A foreign key requires the referenced row to exist. The post being quoted or reposted
usually *hasn't* been collected, so that column stores the platform's ID as plain text.

### 3.8 Avoiding "polymorphic" columns
**Where:** the `embeddings` table.
A common shortcut is `owner_type` + `owner_id` columns that point at different tables,
but then the database can't enforce that `owner_id` exists. Instead there are two
nullable foreign keys and `CHECK (num_nonnulls(segment_id, catalog_claim_id) = 1)`.

### 3.9 Transactions
**Where:** `with conn.transaction():` in `discovery.py`, `collection.py`, `references.py`.
A transaction makes several statements succeed or fail as one unit. If storing a
term's 3rd post fails, its first 2 are rolled back too, so there are no half-stored results.
**The subtle part:** the usage log entry is written *before* and *outside* that
transaction. The API charged us the moment it answered; that record must survive even
if storing the results fails.

### 3.10 Parameterized queries
**Where:** every query in `db.py` uses `%s` placeholders.
Values are sent separately from the SQL, so text like `'; DROP TABLE posts; --` in a
post is stored as harmless text. Never build SQL with f-strings. This matters even more
when your data is written by strangers on the internet.

### 3.11 Relational + JSONB hybrid
**Where:** the `raw` columns on `accounts` and `posts`.
The important fields get proper typed columns. The full original API response is kept
in `JSONB` for traceability and for fields we didn't anticipate. You can still query
it: `SELECT raw->>'media_note' FROM posts WHERE text IS NULL;`

### 3.12 Indexes
**Where:** `posts_account_time_idx`, `discoveries_post_idx`, and every `UNIQUE`
constraint (each one automatically creates an index).
An index is a sorted lookup structure that speeds up reads but slows writes slightly.
`posts (account_id, posted_at DESC)` matches the common question "this account's
newest posts." At 3,000 rows you won't notice it; at 3 million you would.

### 3.13 Money as exact decimals
**Where:** `NUMERIC(10, 4)` columns; `Decimal` in Python.
Floats can't represent 0.1 exactly, so tiny errors add up. Money always uses exact
decimal types. Note `Decimal(str(x))` in `config.py`.

### 3.14 Resumability and determinism
**Where:** `pipeline.py`, `db.searched_terms`, `db.has_selection`, `db.unfinished_collections`.
Each step checks the database for finished work before doing anything. Account ranking
ends with a tie-breaker (`platform_account_id`), so the same data always selects the
same accounts. Without it, ties could resolve differently each run, which makes results
hard to reproduce.

### 3.15 Adapter pattern
**Where:** `platforms/base.py`.
Discovery and collection depend on an *interface*, not on X. Adding a platform means
writing one class. The demo platform is just another adapter, so the demo tests the
real pipeline code.

### Milestone 2: working with an external API

### 3.16 Mapping someone else's schema onto yours
**Where:** `to_post`, `to_account`, `classify_references` in `platforms/x.py`.
X's JSON is not your data model. The adapter translates: X's `referenced_tweets`
with type `retweeted` becomes your `post_type = 'repost'`, long-form text replaces the
short preview, and a missing author becomes a minimal account instead of a crash.
Two docs pages disagree on some field names, so the code accepts both spellings.
**Healthcare parallel:** this is exactly what health data integration work is: mapping
each hospital system's format onto a shared model (OMOP, FHIR).

### 3.17 Pagination
**Where:** `XPlatform._paginate`.
APIs return results a page at a time with a token pointing to the next page. The loop
stops when it has enough posts, when there is no next token, or after a safety maximum
of pages. Note that the two endpoints name the token parameter differently
(`next_token` for search, `pagination_token` for timelines). Small differences like
this are common.

### 3.18 What you keep vs. what you pay for
**Where:** `FetchResult` in `platforms/base.py`.
X's smallest page is 10 posts. Asking for 3 returns 10, and you pay for 10. The adapter
keeps 3 but reports 10 billed, so the usage log is honest. The worst-case estimate
before each call includes this overshoot. Post reads and user reads are logged as
separate rows because they have different prices: adding them together would make
"units" meaningless.

### 3.19 Rate limits, retries, and backoff
**Where:** `XPlatform._get`, `_respect_rate_limit`.
- **Rate limit headers** say how many requests remain and when the window resets; the
  adapter waits instead of getting rejected.
- **HTTP 429** ("too many requests") means wait the `retry-after` seconds, then retry.
- **Network errors and 5xx** (server-side problems) are retried with **exponential
  backoff**: wait 2s, then 4s, so a struggling server isn't hammered.

### 3.20 Errors that stop one item vs. errors that stop everything
**Where:** `PlatformError` vs. `PlatformFatalError`.
A deleted or private account (404, or an error inside a 200 response) only affects
that account: record it and continue. A bad token (401), no credits or spend limit
reached, or a malformed request (400) will fail every request, so the run stops
immediately instead of burning through the list. `PlatformFatalError` deliberately is
*not* a subclass of `PlatformError`, so code that catches one never swallows the other.

### 3.21 Making code testable by injecting dependencies
**Where:** `XPlatform.__init__(session=..., sleep=..., now=...)`.
The adapter receives its HTTP session, its sleep function, and its clock instead of
creating them. Tests pass in fakes, so they run in under a second, never touch the
network, never wait, and can pretend it's any date. This is called **dependency
injection**.

### 3.22 Keeping secrets secret
**Where:** `config.x_bearer_token`, `XPlatform.__repr__`.
The token is read from `.env` (git-ignored), sent only in the request header, never
printed, logged, or stored in the database. `__repr__` hides it even if the object
shows up in an error message.

### 3.23 NULL in comparisons, and why stored decisions don't change
**Where:** `rank_discovered_accounts` in `db.py` (the `min_followers` filter).
SQL uses **three-valued logic**: a comparison with NULL is neither true nor false but
"unknown," and `WHERE` keeps only rows where the condition is *true*. So
`follower_count >= 1000` silently drops accounts whose count is NULL. Here that is the
behavior we want (we can't show an unknown account meets the minimum), but the comment
says so explicitly, because the same rule causes many real bugs: `WHERE x <> 'a'` also
drops every row where `x` is NULL.
Ranking also uses `ORDER BY follower_count DESC NULLS LAST`, which states where unknowns
go instead of relying on the database's default.

A second idea: when the ranking rules changed, run 2's selection did *not*. Each run's
selection is stored in `account_collections`, so results stay reproducible and past
runs are never silently rewritten by new code. The run's `config` (now including
`min_followers`) records which rules produced it.

### 3.24 Collected text is untrusted input, even when you only print it
**Where:** `clean_text` in `show.py`.
Terminals interpret special "escape codes": invisible characters that change colors,
move the cursor, or clear the screen. A post containing them could hide or rewrite
what you see when you print it. `clean_text` removes every Unicode control character
before printing. It's the same principle as parameterized SQL (3.10): data written by
strangers is never allowed to act as instructions, whether to a database, a terminal,
or (in milestone 4) a classifier.

### Milestone 3: collecting well

### 3.25 Schema migrations
**Where:** the `ALTER TABLE usage_log ...` statement in `schema.sql`.
`usage_log.run_id` had to become optional so that spending outside a run (measuring
hashtags) could still be logged. Changing the `CREATE TABLE` line only affects *new*
databases, because `CREATE TABLE IF NOT EXISTS` skips tables that already exist. Your
existing database, with paid live data in it, needed an explicit `ALTER TABLE`.
A change to an existing schema is a **migration**. Good migrations are:
- **safe to rerun** (dropping NOT NULL twice does nothing),
- **non-destructive** (no data lost; all runs survived),
- **recorded in code** next to the schema, never typed once by hand and forgotten.
Larger projects use migration tools (Alembic, Flyway) that number each change and
track which have been applied. The idea is the same.

### 3.26 Measure before you spend, and keep the evidence
**Where:** `volume.py`, the `term_volume_checks` table, `confirm_spend` in `cli.py`.
Counting posts costs a cent per hashtag; collecting them costs dollars. So candidate
terms are measured first, and every measurement is stored with its exact query and
date range. When someone asks "why these hashtags?", the answer is a table, not a
memory. Any command that spends real money shows its worst-case cost and asks first;
without a terminal to ask in, it refuses unless `--yes` is given.
**Research parallel:** checking how many patients meet the inclusion criteria before
committing to a study design.

### 3.27 Sampling bias and stratified sampling
**Where:** `sampling.py`, `discover` in `discovery.py`, `discovery_slices` in the config.
**The bias:** search returns the newest posts first. Asking for 60 posts from a 30-day
window can return 60 posts from the last afternoon. In the term check, #cancercure had
69 of its 284 monthly posts on a single day; an unstratified sample would have been
mostly that day.
**The fix:** split the window into equal **strata** (here, 4 slices of about a week)
and take an equal share from each. A burst can only fill its own slice.
**The trade-off:** a quiet slice can come up short, and its unused share is *not*
handed to busier slices, because that would reintroduce the bias. The demo shows this:
the October slice had no matching posts, so the sliced sample was smaller. Within each
slice, results are still newest-first; more slices means less of that leftover bias,
but more API calls.
**Research parallel:** stratified sampling is how studies make sure each age group,
site, or time period is represented, instead of whichever is easiest to recruit.

### 3.28 Derive, don't store (again)
**Where:** the per-slice counts in `stats.py`.
Which slice found a post isn't stored anywhere. It's computed from the post's date
and the run's saved config. Storing it would add a column that could disagree with
the dates. The same rule applies as in 3.4.

### 3.29 Finer-grained resume
**Where:** `db.has_discoveries_between`.
Resuming is now per slice, not per term: a run stopped halfway through a term skips
the slices it already paid for. A slice that found nothing is searched again, which is
free because X bills per result returned. Tested by stopping a run with a tiny budget,
resuming it, and confirming the total cost matched an uninterrupted run.

### 3.30 Attribution: authored vs. shared
**Where:** the `post_authorship` view in `schema.sql`; `describe_type` in `show.py`; stats.
A repost puts someone else's words on an account's timeline. If the results said "this
account claims X" based on a repost, it would attribute words to the wrong person, a
provenance error, just as a chart note copied from another clinician isn't the
current provider's own assessment. So every post is labeled:
- **authored:** originals, replies, quotes (a quote's text is the account's own comment)
- **shared:** reposts
- **unknown:** the platform didn't say

Shared posts still matter, since they show what an account amplifies, but they are a
weaker signal and are reported separately. In run 2, one account's sample was 7
reposts out of 10, so only 3 posts were its own words; `stats` now reports how many
accounts are mostly sharing.
**Also notice:** "authored" isn't the same as "has content." That account's 3 quotes
were just a link with no comment. Labels describe *whose* words a post contains, not
whether there's anything to analyze.

### 3.31 A view as the single definition
**Where:** `post_authorship`.
The rule "reposts are shared" lives in one SQL view. `show`, `stats`, and (in
milestone 4) classification all join to it instead of repeating
`post_type = 'repost'`. If the rule changes, one place changes. Like `run_spending`,
it is derived from stored facts (`post_type`) rather than stored itself.

### 3.32 Preview, then confirm (informed consent for spending)
**Where:** `estimate.py`; `preview_new_run`, `preview_resume`, `confirm_spend` in `cli.py`.
Before a live run makes any API call, it prints the worst case and asks. The design choices:
- **Same numbers as the budget.** The preview adds up `Platform.worst_case_cost`, the
  same function the budget checks before every call, so the preview can't promise
  something the budget won't enforce.
- **Two limits, the smaller wins.** The most a run can spend is the smaller of the work's
  worst case and what's left of the cap.
- **Safe defaults.** The default answer is No. With no terminal to ask in (a script or
  a pipe), it refuses unless `--yes` is given. Cancelling creates no run.
- **Resume-aware.** For `resume`, finished slices and collected accounts are left out,
  so the preview shows only what remains.

**A finding the preview surfaced:** stratified discovery raised the main run's worst
case from $9.61 to $12.04. A search can overshoot its limit by up to one page minus one
(X's smallest page is 10). With 4 slices per term there are 4 chances to overshoot
instead of 1. The likely cost barely changed, but the guaranteed bound did. Every
design choice has a cost somewhere; good tools make it visible before you pay it.

### 3.33 Look at the data before trusting it
**Where:** `db/quality_checks.sql`, `docs/dataset.md`.
Run 10 "succeeded": 20 of 20 collections, no errors, under budget. The quality
checks still found that the data doesn't fully answer the question it was collected for:
- **Recency bias moved, it didn't disappear.** Discovery was stratified, but
  collection took each account's 30 newest posts, which for half the accounts covers
  about 2 days or less. Fixing a bias in one step doesn't fix it in the next.
- **Ranking rules get gamed by behavior.** Ranking by number of discovery posts let an
  account that posted one text 15 times reach 3rd place.
- **Relevance:** a keyword check matched only 33% of authored posts, and 8 of 20
  accounts had 2 or fewer health-related posts.

Every one of these was invisible in the "success" summary. Clinical parallel: a lab
result can be accurate and still come from the wrong sample. Checking the specimen is
part of the test. Writing down limitations (a "datasheet" for the dataset) is
standard practice in research and ML, and examiners and employers look for it.

**Also notice:** the checks report selection ranks instead of usernames, so results
can go in a public repo without naming people.

### 3.34 Sample what you're studying (topic-targeted collection)
**Where:** `collection.py` (`_collect_topic`), `search_account_posts` in the platforms,
`build_account_query` in `x.py`.
Run 10's timeline sample answered "what did this account post most recently?", but
the measurements need "what does this account say about these health topics?" Topic mode
searches each account's own posts for the topic terms
(`from:<id> (#vaccines OR vaccine OR ...) -is:retweet`) across 4 time slices.
- **The trade-off:** a topic sample can't tell you what share of an account's posting
  is about health, because off-topic posts are never fetched. Say so in the writeup.
- **Details that matter:** `from:` uses the numeric account ID, since usernames can
  change. The parentheses make the AND/OR grouping explicit. Leaving out the author
  expansion means X bills no user reads.
**Research parallel:** a targeted chart review (pulling only the notes that mention
a condition) vs. reading the last 30 notes in the chart.

### 3.35 Count what's distinct (ranking fix)
**Where:** `normalized_text()` in `schema.sql`, `rank_discovered_accounts` in `db.py`.
Ranking by discovered posts let one account publish one text 15 times and reach
3rd place. `normalized_text` strips links, case, and spacing so copies count once.
Rerun on run 10's discovery, the new ranking drops the three accounts whose
discoveries were repeats and promotes three others.
**SQL concept:** a user-defined function marked `IMMUTABLE` (same input, same output),
so it can be used anywhere an expression can, and even indexed.

### 3.36 Reuse paid work, keep provenance
**Where:** `copy_discoveries` in `db.py`, `check_discovery_reusable` in `pipeline.py`,
the `discovery_source_run_id` column (migration 2 in `schema.sql`).
A new run can copy an earlier run's discoveries instead of searching again. Two
safeguards:
1. **Only when it's honest:** every setting that decides what discovery finds must
   match, or the copied rows wouldn't match the new run's config.
2. **Provenance:** copied rows keep their original `discovered_at`, and the run
   records its source, so nothing looks newly searched when it wasn't.

### 3.37 Quotes you can verify (character offsets)
**Where:** `segment.py`, the `segments` table.
Each sentence stores `start_char` and `end_char`, and the rule is strict:
`post_text[start_char:end_char] == sentence`. Nothing inside a sentence is reworded
or cleaned. Trimming only moves the edges. Any count can then be traced to its quotes, and anyone
can check a quote character for character, the same standard as citing a chart.
The database enforces part of it: a CHECK requires the text length to equal
`end_char - start_char`, and `db/quality_checks.sql` check 6 compares every sentence
with its post. On run 15 that was 961 sentences and 0 mismatches.
**Gotcha:** Python and PostgreSQL count Unicode code points (an emoji is 1), but
JavaScript counts UTF-16 units (an emoji is often 2). Offsets from one system can
point at the wrong place in another.

### 3.38 Look at real data before fixing rules
The first version split at every line break. On run 15 that turned a VAERS list into
fragments like "589 Deaths", which mean nothing alone, and broke sentences that wrap
mid-line. Splitting only at blank lines and end punctuation cut the count from 1,238
pieces to 961 meaningful ones. The rules are versioned (`segmenter = 'sentences-v1'`
on every row), so if they change again, old and new segments can be told apart.

### 3.39 Migrations that PostgreSQL can't express directly
**Where:** migration 3 in `schema.sql`.
`ADD COLUMN IF NOT EXISTS` exists, but `ADD CONSTRAINT IF NOT EXISTS` doesn't. The
schema uses a `DO $$ ... $$` block that checks the system catalog (`pg_constraint`)
first, so applying the schema stays safe to repeat.

### 3.40 Store raw answers, decide later
**Where:** `classify/run.py`, the `classifications` table.
Each sentence gets three questions, and every answer is stored as given: the answer,
its probability, the model and its version, and the raw response. The list of catalog
claims offered is stored too, so an old answer stays interpretable if the catalog
changes. Thresholds and the rules that mark a match uncertain come later, in code (step 6). Changing a
threshold then means rerunning a query, not paying to classify again. Clinical
parallel: the lab stores the measured value; the reference range that flags it as
abnormal is applied separately and can be revised.

### 3.41 Guardrails between demo and real data
- Demo runs match only synthetic catalog claims, and live runs only real ones, so a
  made-up claim can never be counted against a real person.
- The demo classifier refuses to run on live runs.
- Reposts are never classified, because they aren't the account's words.

### 3.42 Why context matters (a failure worth keeping)
The demo classifier judges each sentence alone. In a post that says "People keep
repeating that vaccines cause autism. Large studies... have not found one," it labels
the first sentence *endorses*, but the author is rebutting the claim. That's why Jev
gets the whole post as context, and why step 5 measures accuracy instead of assuming it.

### 3.43 Debug credentials without seeing them
When Jev returned 401, the key was checked by its *shape* (length, prefix, quotes,
whitespace), never its value. That showed the two values in `.env` were swapped: the
"group ID" was 108 characters and worked against the free model-list endpoint. Lessons:
- Test credentials with a free, read-only call first (`GET /v1/models`).
- Secrets can be diagnosed safely by their shape. Printing them in logs or chat leaks them.

### 3.44 Pin the model version
`jev-latest` moves when TypeSafe ships a new model; on 2026-12-09 it meant
`jev-1.14.0`. The adapter requests `jev-1.14.0` explicitly, and that string is
stored as `classifications.model`. Answers stay reproducible, and a future version's
answers can sit next to old ones without overwriting them. Clinical parallel: a lab
reports which assay and version produced a result, because a new assay can shift
the reference range.

### 3.45 A smoke test before the real run
Twenty random real sentences cost $0.00096 and took 1.8 seconds. That confirmed the
request format, the response parsing, and the cost per sentence (about $0.00005),
and showed failure modes to measure in step 5:
- **Stance on messy text:** an anti-vaccine post written in a cryptic hashtag style
  was labeled *rebuts* when it clearly endorses.
- **Borderline claims:** "The WHO already uses AI to flag threats earlier." scored
  0.56 for "health claim", right at the line.
- **Stance is only meaningful for claims:** for non-claims Jev still picks a stance,
  so stance must be ignored when the sentence isn't a health claim.

### 3.46 The claim catalog is a codebook
Jev only matches sentences to claims it is given, so the catalog decides what the
pipeline can see. It was drafted bottom-up from claims that actually recur in run 15,
not from a textbook list of myths. Design rules:
- **Describe, don't judge.** Each description starts "Claims that..." and says what is
  asserted. The classifier measures who says what; choosing which claims belong in the catalog is
  what defines misinformation here. A test enforces this wording.
- **One best match.** Jev picks a single option, so overlapping claims split votes.
  `docs/claim-catalog.md` lists pairs that may overlap.
- **"Other" is a signal.** Sentences that match nothing come back as `other` and are
  listed separately, which shows where the catalog has gaps.

Clinical parallel: ICD codes. A diagnosis that has no code goes unreported, and two
codes that overlap give inconsistent statistics.

### 3.47 Guarding a reload
`misinfo load-catalog` can be rerun after every edit. Two safeguards:
- **A slug can't switch kind.** `ON CONFLICT (slug) DO UPDATE ... WHERE
  catalog_claims.is_synthetic = EXCLUDED.is_synthetic` updates nothing when a real
  claim reuses a demo slug, so no row comes back and the loader raises. Without
  the WHERE, a real claim would silently overwrite a demo one.
- **Retire, don't break.** A claim removed from the file is deleted only if nothing
  uses it yet. If answers, mentions, or references point at it, it is kept and
  reported, because deleting it would orphan those records.

Validation runs first and the writes run in one transaction, so a bad file changes nothing.

### 3.48 Treat the classifier like a diagnostic test
The hand labels are the reference standard; Jev is the index test. The report gives
the familiar 2×2 numbers for "is it a health claim?" at several probability cutoffs:
- **Sensitivity**: of real claims, how many Jev catches. Misses make the
  counts too low.
- **Specificity**: of non-claims, how many Jev correctly clears.
- **Precision (PPV)**: of what Jev flags, how much is really a claim. Low PPV means
  the counts are inflated with sentences that aren't claims.

Raising the cutoff trades sensitivity for specificity, like moving the cutoff on a
lab test. The cutoff is chosen from these numbers, not assumed to be 0.5.

### 3.49 Stratified sampling and weights
Only some sentences are health claims, so 80 random sentences would contain few of
them and sensitivity would rest on a handful of cases. Instead, the sample draws 50 of
the 430 sentences that contain health words and 30 of the 407 that don't. Each
sentence then carries a weight, population ÷ drawn (8.6 and 13.6), and the report's
"run" columns re-weight to estimate the whole run.

Clinical parallel: a case-control study oversamples cases. Sensitivity and
specificity still hold within each group, but PPV depends on prevalence, so it must
be re-weighted to the real population before it means anything.

Schema note: `population` belongs to (sample, stratum), not to each item, so it
lives in `eval_strata`. Repeating it on every `eval_items` row would be a transitive
dependency (third normal form).

### 3.50 Blind labels, confidence intervals, and gold labels by sentence
- **Blind:** the labeling sheet has no classifier answers, and Jev isn't run on the
  sample until the labels are in. Seeing a model's answer biases a rater toward it.
- **Wilson intervals:** with 20–30 positives, "85% sensitivity" could plausibly be
  anywhere from about 65% to 95%. The Wilson interval stays within 0–100% and behaves
  well at small n, unlike the textbook ± 1.96·SE.
- **Labels belong to sentences:** `gold_labels` is keyed by (segment, labeler), not
  by sample, so a label is reused by any later sample, and a second rater can be
  added later to measure agreement between people.
- **The import is all or nothing:** it checks every row (codes, stance words, the
  sentence text still matching) and lists every problem in one pass.

### 3.51 What the accuracy check decided, and a fix that failed
Results on the 80 labeled sentences (details in LOG.md):
- **Cutoff for "is it a health claim":** first 0.6 (sensitivity 88%, specificity 88%),
  then lowered to 0.4 on 2026-12-16 to miss less (sensitivity 94%, specificity 73%).
  On the 80 sentences that is 2 more real claims caught for 7 more false alarms, so
  claims between 0.4 and 0.6 are counted but marked uncertain. It works like a screening
  test: a low cutoff to catch more, with borderline results kept apart.
- **Claim match:** right 16 of 16 times when Jev's confidence was at least 0.8, so
  a match below that is marked uncertain (stored as `needs_review`).
- **Claims not in the catalog** (`other`) were first marked the same way. On the
  full run they turned out to be mostly accurate public-health statements, because
  "is it a health claim?" counts true claims as well. They would have swamped the
  uncertain matches, so they're now listed as possible catalog gaps instead. The rule
  change cost nothing: findings were rebuilt from the stored answers.
- **Stance:** Jev often said *rebuts* on angry or sarcastic anti-vaccine replies.
  The guess was that the stance question didn't say which claim, so a second
  request was added that names the claim. **It didn't help:** the same sentences
  still came back *rebuts*. The two-step design was kept anyway, because each stance
  is now tied to the exact claim being counted. What works is a rule:
  *rebuts* (and *unclear*) are always marked uncertain.

Two habits worth keeping:
- **Report failed fixes.** A negative result is still a result, and hiding it would
  overstate the system.
- **Don't tune to the test set.** Rewording prompts until these 80 sentences score
  well would make the score meaningless, like choosing a lab cutoff on the same
  patients you then report accuracy on. A fresh sample is needed for that.

The cutoffs live in `classify/rules.py`, separate from the classifier. Answers
are stored raw, so the rules can change without paying to classify again.

### 3.52 Findings are rebuilt, not edited
`claim_mentions` is derived from `classifications` plus the rules. `misinfo mentions`
deletes the run's findings and inserts fresh ones inside one transaction, so a reader
never sees half old and half new. Three choices keep it honest:
- **No copied numbers.** Probabilities stay in `classifications`; a finding only
  records which model's answers it came from (`model`) and joins back to them.
  One source of truth means the two can't disagree.
- **Constraints carry the rules' shape:** `stance` is required, and
  `CHECK (needs_review = (review_reason IS NOT NULL))` means a flagged finding always
  says why, and an unflagged one never has a stray reason.
- **Quality checks 7–9** re-derive the findings in SQL and count disagreements with
  the stored rows, which must be zero.

---

## 4. Queries to try

Open the database with `docker compose exec db psql -U misinfo -d misinfo`.

```sql
-- Why was each account found? (the "discovery story")
SELECT a.username, d.search_term, p.platform_post_id, left(p.text, 50) AS text
FROM discoveries d
JOIN posts p    ON p.id = d.post_id
JOIN accounts a ON a.id = p.account_id
WHERE d.run_id = 1
ORDER BY a.username, d.search_term;

-- Posts found by more than one hashtag (stored once, discovered twice)
SELECT p.platform_post_id, array_agg(d.search_term) AS terms
FROM discoveries d JOIN posts p ON p.id = d.post_id
WHERE d.run_id = 1
GROUP BY p.platform_post_id
HAVING COUNT(*) > 1;

-- Each catalog claim with its evidence
SELECT c.label, cr.relation, rd.title, left(rp.text, 60) AS passage
FROM catalog_claims c
JOIN claim_references cr  ON cr.catalog_claim_id = c.id
JOIN reference_passages rp ON rp.id = cr.passage_id
JOIN reference_documents rd ON rd.id = rp.document_id
ORDER BY c.label;

-- Spending per run (computed, never stored)
SELECT * FROM run_spending;

-- Authored vs. shared posts per collected account
SELECT a.username, pa.authorship, COUNT(*) AS posts
FROM account_collections ac
JOIN accounts a          ON a.id = ac.account_id
JOIN sampled_posts sp    ON sp.account_collection_id = ac.id
JOIN post_authorship pa  ON pa.post_id = sp.post_id
WHERE ac.run_id = 2
GROUP BY a.username, pa.authorship
ORDER BY a.username;
```

**Exercises:**
1. Write a query listing accounts that were discovered but *not* selected for collection. (Hint: `LEFT JOIN` / `NOT EXISTS`.)
2. Find the post whose text is NULL and show its `raw` JSON.
3. `posts.platform` could in theory disagree with its account's platform. Design a constraint that makes that impossible. (Hint: a composite foreign key on `(account_id, platform)` referencing a unique `(id, platform)` on `accounts`.)
4. Run `misinfo demo` again, then check that `accounts` and `posts` row counts didn't change but `runs` and `discoveries` did. Explain why each behaves the way it does.

---

## 5. Talking about this project

Ways to describe milestone 1 in an interview or presentation:

- "I modeled the many-to-many relationship between search terms, posts, and accounts so every account carries a record of *why* it was found, without duplicating the account."
- "Ingestion is idempotent: unique constraints on platform IDs plus upserts mean reruns never create duplicates. I verified it by running twice and comparing row counts."
- "I avoided storing derived values. Spending and post counts are computed from source tables, so they can't drift."
- "Costs are capped per run with a worst-case check before each API call, and a stopped run resumes without repeating paid calls."
- "Missing data is recorded, not hidden: image-only posts have NULL text, failed accounts keep their error, and every percentage shows its denominator."

---

## 6. Coming next

- **Milestone 4:** `segment.py` and `classify/`. New concepts: character offsets for traceable quotes, storing model outputs with their version and confidence.
