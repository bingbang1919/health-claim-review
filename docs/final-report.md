# Final Report: Quantifying Health Misinformation on Social Media

CS 452 (Database Modeling) final project · Ethan Bang · December 2026

## Project summary

This pipeline finds public accounts on X that post under health hashtags (vaccines, cancer "cures", detox, fluoride), collects a sample of each account's own posts, and stores everything in PostgreSQL. An AI classifier then checks every sentence against a catalog of 29 common health misinformation claims. The result is a count of which claims are being spread, how often, and by how many accounts. Every count traces back to the exact quotes behind it.

## Results

The largest run (run 21) covers vaccine posts from December 8, 2025 to December 7, 2026: 100 accounts, 2,442 posts and 7,354 sentences.

| Measure | All matches | Confident matches only |
|---|---|---|
| Sentences endorsing a catalog claim | 1,717 | 636 |
| Accounts with at least one | 86 of 100 | 80 of 100 |

A match is confident when the classifier is at least 60% sure the sentence is a health claim and at least 80% sure which claim it is. The most common claims, counting all matches:

| Claim | Sentences | Accounts |
|---|---|---|
| COVID-19 mRNA vaccines are experimental and unsafe | 342 | 63 |
| Vaccines cause widespread deaths or serious injuries | 332 | 63 |
| Vaccines are bioweapons or a deliberate plan to harm | 232 | 49 |
| Vaccines don't work or cause the diseases they target | 140 | 45 |
| Authorities hide vaccine injuries and deaths | 132 | 48 |
| Vaccines do more harm than good | 115 | 42 |

These numbers describe the sample, not all of X. The accounts were found through vaccine hashtags, mostly ones used by vaccine-injury and conspiracy communities, and had at least 1,000 followers. The posts we hold from them are about 2% of the year's posts under the six hashtags searched.

## Diagrams

### Pipeline

```mermaid
flowchart LR
    A[Search terms<br/>configs/*.json] --> B[count-terms<br/>daily volume check]
    B --> C[Discovery<br/>hashtag search, sliced by time]
    C --> D[Account selection<br/>1,000+ followers,<br/>ranked by distinct posts]
    D --> E[Collection<br/>each account's own<br/>on-topic posts]
    E --> F[Segmentation<br/>posts → sentences]
    F --> G[Classification: Jev<br/>health claim? which claim?<br/>stance?]
    G --> H[Counting rules<br/>classify/rules.py]
    H --> I[Findings<br/>terminal + web page]

    X[(X API v2<br/>pay per use)] -.-> B & C & E
    K[Claim catalog<br/>29 claims] -.-> G
    P[(PostgreSQL)] --- C & D & E & F & G & H
```

Every paid step (`count-terms`, `run`, `resume`, `classify`) first shows the worst-case cost and waits for a "yes". Each run also has a budget cap that the code checks before every request.

### Database (main tables)

```mermaid
erDiagram
    runs ||--o{ discoveries : "finds posts"
    runs ||--o{ account_collections : "collects accounts"
    runs ||--o{ usage_log : "records spending"
    accounts ||--o{ posts : writes
    accounts ||--o{ account_collections : "sampled in"
    posts ||--o{ discoveries : "found by term"
    account_collections ||--o{ sampled_posts : contains
    posts ||--o{ sampled_posts : "sampled as"
    posts ||--o{ segments : "split into"
    segments ||--o{ classifications : "raw model answers"
    segments ||--o{ claim_mentions : "findings"
    catalog_claims ||--o{ claim_mentions : "matched to"
    runs ||--o{ eval_samples : "accuracy checks"
    eval_samples ||--o{ eval_items : contains
    segments ||--o{ gold_labels : "hand labels"
```

Design points:
- **Accounts and posts are stored once**, enforced by `UNIQUE (platform, platform_post_id)`, even when several runs or hashtags find them. Runs connect to them through `discoveries` and `account_collections`.
- **Raw classifier answers (`classifications`) are kept apart from findings (`claim_mentions`).** When the counting rules change, `misinfo mentions` rebuilds the findings from stored answers for free, without paying for the classifier again.
- **Views** (`post_authorship`, `run_spending`, `real_spending`) separate what an account wrote from what it reposted, and track spending per run.
- The `embeddings` table (pgvector) is designed in but not yet used. It is the planned stretch goal.

## Demo

> **TODO:** record a short GIF or video and link it here. Suggested flow (about 60 seconds):
>
> 1. `misinfo demo`: runs the whole pipeline on synthetic data, with no network calls and no cost.
> 2. `misinfo findings 21 --summary --supporting | head -40`: the most common claims in the vaccine run and which accounts made them.
> 3. `misinfo page 21` then `open reports/run-21-findings.html`: the interactive findings page (switch views, use the stance filter, search).
>
> Avoid showing real usernames in a public video. Demo mode (step 1) is safe to show in full.

## What I learned

1. **How you collect data decides what it can tell you.** My first main run (run 10) collected each account's 30 most recent posts. A quality check showed that half the samples covered two days or less, and only 33% of posts were about health. I switched to topic-targeted collection spread across the whole time window (run 15). Health relevance went up and the median sample span grew from about 50 hours to about 22 days. I also learned to rank accounts by *distinct* posts, because accounts posting the same text over and over were climbing the selection.
2. **A classifier is only as trustworthy as your test of it.** I hand-labeled a stratified sample of 80 sentences before looking at model answers. At a 0.6 cutoff the classifier found 88% of health claims (95% CI 72–95%), and 82% of what it flagged really was one. I later lowered the cutoff to 0.4 to miss less: it finds 94% (95% CI 80–98%), but only 70% of what it flags really is one. So everything between 0.4 and 0.6 is marked uncertain and stays out of the confident totals. Stance was weaker: hostile or sarcastic anti-vaccine replies were often labeled "rebuts" when they actually endorsed the claim. I chose not to keep tweaking the prompt against those same 80 sentences, because that would fit the test set instead of improving the model. Instead I turned the weaknesses into rules: low-confidence matches and "rebuts" are marked uncertain, so the totals can be given with and without them.
3. **Good database design makes changes cheap.** Storing raw API payloads and raw model answers, and deriving everything else with rules and views, meant I could change my counting rules several times and rebuild every finding in seconds without paying again. Unique constraints made every step safe to rerun or resume after a crash.
4. **Cost control belongs in the design, not just the budget.** With a pay-per-use API, every feature needs a cost estimate. Worst-case previews and per-run caps kept total spending at about $37 of a $100 budget. I also learned that my "likely" estimates can be wrong: I expected the vaccine run to cost $17–18, but it cost $23 because those accounts posted more on-topic content than earlier ones.
5. **Who said a claim matters.** A repost is not the reposting account's own words. The schema labels reposts "shared, not authored", and claims are attributed to an account only from posts it wrote.

## Does the project integrate with AI?

Yes. Classification uses **Jev**, an AI classification model from TypeSafe, called through its API. For every sentence, the pipeline asks Jev three questions, with the whole post as context:

1. Is this sentence a health claim? (probability score)
2. Which catalog claim does it match? (one of the 29 catalog claims, or "other")
3. What is its stance toward that claim? (endorses, rebuts, reports, or unclear; asked in a second request that names the chosen claim)

I deliberately chose a classifier with a fixed catalog over a generative LLM:
- **No invented text.** Every quote in the results comes straight from the post. Findings are filled in from database rows, so the AI can't make up a claim or a source.
- **Cheap.** Classifying 7,354 sentences in the vaccine run cost $0.84.
- **Auditable.** Every answer is stored with the model version and the exact catalog options offered.

The trade-off is that only claims in the catalog can be matched. Sentences labeled "other" are listed as possible gaps in the catalog. Finding claims missing from the catalog with embeddings is the planned next step.

The AI doesn't decide what is true. The claim catalog, which was reviewed by an epidemiologist, defines what counts as misinformation, and the classifier only measures how often accounts say it.

## How I used AI to build the project

I built the project with **Claude Code** (Anthropic's coding assistant) as a pair programmer:

- **Design first, then code.** For each milestone I talked through the design with Claude before any code was written, including the schema, the platform choice, budget guardrails and classifier rules. I made the final decisions, recorded with their reasons in [LOG.md](../LOG.md).
- **Implementation and tests.** Claude wrote most of the code and its automated tests (over 170) step by step. I reviewed and ran each step, and it was committed with clear messages.
- **Debugging.** For example, a `401 Unauthorized` from the classifier turned out to be the API key and group ID swapped in `.env`. It was diagnosed by the values' shapes, without printing the secrets.
- **Labeling, disclosed.** For the accuracy check I labeled items 1–27 myself. Items 28–80 were drafted by Claude and imported without a row-by-row review. So the reference standard is partly AI-drafted, which is noted wherever accuracy is reported.
- **Writing.** Claude helped draft documentation, including this report. I checked it against the log and the data.

## Why this project interests me

I plan to go into medicine. Health misinformation on social media affects real decisions patients make about vaccines, cancer treatment and "detox" products, and doctors often hear these claims for the first time in the exam room. I wanted to measure the problem: which claims are spreading, how often, and from how many accounts, backed by exact quotes and honest confidence scores instead of guesses. I also chose PostgreSQL and SQL deliberately, because they are the standard tools for healthcare and research data.

## Failover, scaling, performance, authentication, concurrency

This is a single-user command-line pipeline that runs batch jobs. It is not a web service, so some of these apply only in a limited way.

- **Failover and recovery.**
  - Every run records its progress in the database. `misinfo resume RUN_ID` continues a stopped run, including partway through discovery, and retries failed accounts. On demo data, a run stopped and resumed cost exactly the same as an uninterrupted one.
  - The X and Jev adapters retry temporary errors (HTTP 429 and 5xx) with waits. They stop immediately on errors that retrying can't fix (401–403 and 422).
  - An error on one account doesn't stop the run. It is recorded, and the run continues with the next account.
- **Scaling.**
  - The largest run so far (run 21) discovered 711 posts from 317 accounts, collected 2,442 posts from 100 accounts and classified 7,354 sentences.
  - The real limit is API cost, not compute. So scaling is managed with time-sliced discovery (no single day can fill a sample), per-run budget caps and cost previews.
  - Accounts and posts are stored once and shared across runs, so overlapping runs don't duplicate data.
- **Performance.**
  - Requests are made one at a time and respect X's rate-limit headers, so the pipeline never waits longer than one rate-limit window.
  - The classifier answers in about 0.1 seconds per sentence.
  - Rebuilding findings after a rule change is a pure database operation: no API calls, done in seconds.
  - The findings web page is one self-contained file that loads quotes 25 at a time.
- **Authentication and security.**
  - API keys for X and TypeSafe are kept in a git-ignored `.env` file and never printed or committed.
  - The database runs locally in Docker.
  - The findings page escapes all post text, only links to x.com or twitter.com post URLs, and uses a content security policy that blocks network access.
  - Collected data and pages that quote real posts are git-ignored. Repository docs report totals, never usernames.
- **Concurrency.**
  - Steps run one after another in a single process.
  - Uniqueness constraints with `INSERT … ON CONFLICT` make every write idempotent. Rerunning or resuming a step never creates duplicates, and a second process collecting the same posts would reuse the existing rows.
  - The budget check runs before each paid request, so a run can't overspend its cap.

## Links

- [README](../README.md): setup, demo, and all commands
- [LOG.md](../LOG.md): hours, decisions and results for each step
- [docs/dataset.md](dataset.md): what each run collected and its limits
- [docs/claim-catalog.md](claim-catalog.md): the claim catalog
- [docs/collaboration-report.pdf](collaboration-report.pdf): collaboration report
