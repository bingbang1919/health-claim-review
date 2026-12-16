# Quantifying Health Misinformation on Social Media

CS 452 final project. Measures which medical misinformation claims spread on X, how
often, and from how many accounts. The pipeline finds public accounts through
health-related hashtags, samples their posts, splits the posts into sentences, and
matches each sentence to a catalog of 29 common misinformation claims. Every number
traces back to the exact sentences and posts behind it.

**Status:** the full pipeline works, from discovery to results. The largest run
covers 12 months of vaccine posts from 100 accounts.

**Final report:** [docs/final-report.md](docs/final-report.md) (summary, diagrams,
learnings, AI use, and design notes).

## What it measures

| Question | Command |
|---|---|
| Which claims are most common, and how many accounts make them? | `misinfo findings RUN_ID --supporting --summary` |
| How much of an account's sampled posting repeats these claims? | `misinfo findings RUN_ID --supporting --by-account` |
| How much of a hashtag's volume do the sampled accounts make up? | `misinfo coverage RUN_ID` |
| How many posts use each hashtag? | `misinfo count-terms --terms FILE` |
| How accurate is the classifier? | `misinfo eval-report NAME` |

**What counts as misinformation.** A sentence is counted when the classifier (Jev)
says all three of these:
1. It is a health claim (probability 0.4 or higher).
2. It matches a claim in the [catalog](docs/claim-catalog.md).
3. Its stance is *endorses*. Sentences that rebut, question, or only report a claim
   are stored but not counted.

**Uncertain matches.** The 0.4 cutoff is low on purpose, so fewer real claims are
missed. The cost is more false alarms, so a finding is marked uncertain when:
- its health-claim probability is below 0.6,
- Jev is less than 80% sure which claim it matches, or
- its stance is *rebuts* or *unclear*, which Jev often gets wrong.

The commands and the web page label these "needs review".
Nobody has to check them to use the results: give both totals, with and without them.
In the vaccine run that is 636 confident sentences out of 1,717.

**Limits.** Counts describe the sampled accounts, not all of X: accounts are chosen by
hashtag and follower count. They are also automated estimates, so one sentence or one
account can be wrong. See [docs/dataset.md](docs/dataset.md).

## Requirements

- Python 3.10 or newer
- Docker Desktop (runs the PostgreSQL database)

## Setup

Run these once, in order, from the project folder:

1. Create your settings file (demo mode needs no API keys):
   ```bash
   cp .env.example .env
   ```
2. Start PostgreSQL + pgvector on port 5433:
   ```bash
   docker compose up -d
   ```
3. Create an isolated Python environment:
   ```bash
   python3 -m venv .venv.nosync
   ```
4. Use it in this terminal (repeat in every new terminal):
   ```bash
   source .venv.nosync/bin/activate
   ```
5. Install this project and its dependencies:
   ```bash
   pip install -e ".[dev]"
   ```

The environment folder ends in `.nosync` so iCloud Drive won't sync it. If your
project folder is synced (e.g. Desktop & Documents in iCloud), iCloud marks files
in a normal `.venv` folder hidden, and Python then ignores them, which shows up as
`ModuleNotFoundError: No module named 'misinfo'`.

## Run the demo

```bash
misinfo demo
```

This creates the tables, loads the synthetic claim catalog and references, runs
discovery and collection against `fixtures/demo_posts.json`, splits the posts into
sentences, classifies them with an offline keyword classifier, and prints statistics.
**Everything in demo mode is synthetic. No real accounts, no network calls, no money.**
Dollar amounts shown in demo mode are simulated using X's real prices, so the budget
logic is exercised exactly as it will be in live mode.

## Live mode (X)

Live runs use the official X API with pay-per-use credits.

1. Add your bearer token to `.env` as `X_BEARER_TOKEN=...`.
2. Copy `configs/x_small.json`, then edit the dates, terms, and limits.
   - Dates within the last 7 days use X's recent search; older dates use
     full-archive search automatically.
   - `budget_cap_usd` is enforced before every request. A run that hits it stops
     cleanly and can be resumed with a higher cap.
   - `discovery_slices` (optional, default 1) splits the date range into equal time
     slices and takes an equal share of each term's posts from every slice. Without
     it, search returns the newest posts first, so a 30-day sample can come entirely
     from the last day. A slice with fewer posts than its share is not topped up
     from other slices, so busy periods can't dominate.
   - `min_followers` (optional, default 0) keeps small accounts out of collection.
     They're still recorded as discovered and counted in statistics, just never
     selected. Accounts with an unknown follower count are skipped when a minimum
     is set. This focuses runs on public-facing accounts with real reach, rather
     than private individuals who used a hashtag once.
   - `collection_mode` (optional, default `"timeline"`) sets how posts are sampled
     from each selected account. `"timeline"` takes its most recent posts, reposts
     included. `"topic"` searches for the account's own posts that mention any
     search term or `topic_keywords` entry, spread over `collection_slices` equal
     time slices. Topic mode samples the topics being measured, across the whole
     window; see `configs/topic_run.json` and `docs/dataset.md` for why.
   - Accounts are ranked by number of terms that found them, then *distinct*
     discovered posts (copies of one text count once), then followers.
3. Run it: `misinfo run --config configs/x_small.json`. Before any API call, it
   prints a worst-case cost preview (discovery and collection separately, the
   budget cap, and the most the run can spend) and asks `Continue? [y/N]`.
   Anything but `y` cancels without spending or creating a run. `misinfo resume`
   does the same for the work a run still has left. In scripts, `--yes` skips the
   question.

Discovery searches exclude reposts (`-is:retweet`) so accounts are found by what
they wrote. In timeline mode reposts are still collected from each selected
account's timeline and labeled `repost`; topic mode leaves them out.

To try different selection or collection settings without paying for discovery
again, reuse an earlier run's discovery. The settings that decide what discovery
finds (terms, dates, language, limits, slices) must match:

```bash
misinfo run --config configs/topic_run.json --reuse-discovery 10
```

Costs: $0.005 per post read and $0.010 per user read. X bills each item at most
once per UTC day, so recorded costs are upper bounds. `configs/x_small.json` costs
at most about $0.51.

## Choosing search terms

Before collecting, measure how many posts each candidate hashtag gets:

```bash
misinfo count-terms --terms configs/candidate_terms.json
```

This uses X's counting endpoint, which returns numbers, not posts: about $0.01 per
term for date ranges older than 7 days ($0.005 within the last 7). It shows the
worst-case cost and asks before spending anything. Each result is saved in the
`term_volume_checks` table, so the choice of terms can be justified later. A free
demo version: `misinfo count-terms --terms configs/candidate_terms_demo.json`.

## Commands

| Command | What it does |
|---|---|
| `misinfo demo` | Set up and run the synthetic demo end to end |
| `misinfo init-db` | Create any missing tables (safe to repeat) |
| `misinfo reset-db --yes` | **Delete all data** and recreate empty tables |
| `misinfo load-references` | Load the synthetic demo catalog and reference passages |
| `misinfo load-catalog [--file PATH]` | Load the real claim catalog (`catalog/claims.json`) used for live runs; safe to rerun after edits |
| `misinfo run --config FILE [--reuse-discovery RUN_ID] [--yes]` | Preview the cost, confirm, and start a new run (optionally reusing an earlier run's discovery at no cost) |
| `misinfo resume RUN_ID [--budget-cap N] [--yes]` | Preview the remaining cost, confirm, and continue a stopped run or retry failed accounts |
| `misinfo segment RUN_ID` | Split a run's authored posts into sentences with exact positions (free; safe to repeat) |
| `misinfo classify RUN_ID [--classifier demo\|jev] [--yes]` | Ask the three questions (health claim? which catalog claim? stance?) for every sentence; shows the worst-case cost and asks first when it's paid (Jev); skips sentences already done |
| `misinfo classify RUN_ID --sample NAME [--redo]` | Classify only an evaluation sample's sentences; `--redo` replaces earlier answers (after a catalog change) |
| `misinfo mentions RUN_ID [--model M]` | Rebuild the run's claim findings from stored answers with the current counting rules (free; `classify` does this automatically) |
| `misinfo findings RUN_ID [--account NAME] [--claim V2] [--supporting \| --stance S] [--min-stance P] [--review] [--gaps] [--summary \| --by-account]` | Show what the classifier found, account by account: each claim with exact quotes, stance, confidence, a link to the post, and why a match is uncertain; repeated posts are merged. `--review` shows only uncertain matches; `--gaps` shows health claims outside the catalog; `--supporting` keeps only sentences that endorse the claim; `--min-stance 0.7` hides findings where Jev was unsure of the stance; `--summary` gives one block per claim with which accounts said it; `--by-account` gives one block per account with the share of its sampled posts that had a finding and a table of its claims with average stance and match scores (free) |
| `misinfo page RUN_ID [--out FILE]` | Write the findings as one self-contained web page, `reports/run-N-findings.html` (git-ignored: it quotes real posts). Open it with `open reports/run-21-findings.html`. Views: by claim, by account, outside the catalog; filters for stance, minimum stance score, uncertain matches ("needs review"), topic, and text or @account search (free) |
| `misinfo eval-sample RUN_ID --name NAME` | Draw a stratified sample of distinct sentences to hand-label; writes `eval/NAME.csv` (git-ignored) |
| `misinfo eval-import NAME [--labeler WHO]` | Check and import a filled-in labeling sheet; lists every problem and imports nothing if any |
| `misinfo eval-report NAME` | Compare the classifier with the hand labels: sensitivity, specificity, and precision by cutoff; claim and stance agreement; disagreements |
| `misinfo stats RUN_ID` | Print statistics for a run |
| `misinfo show RUN_ID [--account NAME]` | Print the posts a run discovered and collected, with links |
| `misinfo coverage RUN_ID` | For each search term: the platform's post count over the run's window (from `count-terms`), how many of those posts we hold from the run's collected accounts, and the share. The share is a floor, since only a sample of each account's posts is read. Also shows how concentrated each term's discovery sample is (free) |
| `misinfo count-terms --terms FILE [--yes]` | Measure daily post volume for candidate search terms |
| `pytest` | Run the tests (no database needed) |

## Read what a run collected

```bash
misinfo show 1
```

This prints, for a run, the posts each search term found and every post collected
from each selected account, with dates, post types, and links. Long output can be
paged with `misinfo show 1 | less` (press `q` to quit), or narrowed to one account
with `--account USERNAME`.

Reposts are marked **SHARED, not authored**, with the original author when X shows
it. A repost's text is someone else's words (and X cuts it off at about 140
characters), so it is never used as evidence of what the account itself claims.

## Look at the data directly

```bash
docker compose exec db psql -U misinfo -d misinfo
```

Then try `\dt` (list tables), `\d posts` (describe a table), or any SQL query.
See [docs/learning-guide.md](docs/learning-guide.md) for queries worth running.

## Documentation

- [docs/learning-guide.md](docs/learning-guide.md): what each file does and the concepts behind it
- [docs/claim-catalog.md](docs/claim-catalog.md): the 29 claims being counted
- [docs/dataset.md](docs/dataset.md): what was collected, and its limits
- [db/schema.sql](db/schema.sql): the data model, with comments
- [LOG.md](LOG.md): progress and time log
