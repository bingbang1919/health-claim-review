# Project Log

Target: 30–40 hours. Record time and decisions as you go.

| Date | Hours | Work |
|---|---|---|
| 2026-12-08 | | Planning: chose PostgreSQL + pgvector, X as the main platform, Jev for classification with a curated claim catalog (no LLM), $100 budget, embeddings as first stretch goal. |
| 2026-12-08 | | Milestone 1: schema (16 tables + 1 view), config validation, synthetic fixtures, demo platform, discovery, account selection, collection, budget cap, resume, stats, tests. |

| 2026-12-08 | | Milestone 2: X adapter (recent/full-archive search, timelines, pagination, rate limits, retries, fatal vs. per-account errors), billed-vs-kept cost tracking, 21 new tests. Moved virtual env to `.venv.nosync` because iCloud Desktop sync hid its files from Python. |
| 2026-12-08 | | First live X run (`configs/x_small.json`): 20 discovery posts, 18 accounts, 3 collected (23 posts), $0.395 recorded vs. $0.51 worst case. Confirmed live field names are `referenced_tweets` / `note_tweet`; all three reference types appear. Reposts arrive as truncated "RT @..." text (max 140 chars), which matters for claim attribution in milestone 4. |

| 2026-12-08 | | Added `misinfo show` (readable run output; strips terminal control characters from collected text). Added `min_followers`: in run 2, 11 of 18 discovered accounts had under 1,000 followers and a 4-follower account had been selected. |

| 2026-12-08 | | Milestone 3 planned (term selection, stratified discovery, repost attribution, cost preview, main run, data notes). Topics chosen: vaccines, cancer "cures", detox/cleanses, fluoride (dropped weight loss and seed oils). Step 1 built: `count-terms` with cost preview and confirmation, `term_volume_checks` table, first schema migration (`usage_log.run_id` now optional), `real_spending` view. |

| 2026-12-08 | | Step 2: stratified discovery (`discovery_slices`; main run uses 4 weekly slices of 15 posts per term), slice-aware resume, per-slice discovery stats. Verified on demo data: a run stopped mid-discovery and resumed cost the same as an uninterrupted run. |

## Decisions and why

- **PostgreSQL over MongoDB/Firebase:** the data is highly relational (runs, many-to-many discoveries, claims linked to references), and SQL is the standard in healthcare and research data.
- **X over Facebook:** official pay-per-use API (~$0.005 per post read), stable IDs, explicit repost/quote/reply labels. Facebook hashtag search is weak and its scrapers are fragile.
- **Search terms (chosen 2026-12-08 from `count-terms`, Nov 8 – Dec 7, English, reposts excluded):** #vaccines (1,361 posts), #vaccineinjury (66), #cancercure (284), #detox (221), #cleanse (65), #fluoride (66). Dropped for low volume: #naturalcancercure (0), #cancerhealing (2), #fluoridefree (9), #parasitecleanse (22). Left out: #antivax (157), likely used mostly by critics of anti-vaccine views. Two vaccine terms on purpose: a broad one and a community-specific one, to compare what each finds. Saved in `configs/main_run.json`; measurements in `term_volume_checks`. Check cost $0.11.
- **Minimum follower count for selection:** focuses collection on public-facing accounts with real reach (where misinformation spreads), and avoids profiling private individuals who used a hashtag once. Small accounts are still recorded as discovered, so statistics show what was excluded.
- **Jev + claim catalog instead of an LLM:** fits 30–40 hours, quotes are exact by construction, and reports are filled from database rows so nothing is invented. Limitation: only claims in the catalog are matched.

## Milestones

1. [x] Configuration, database model, synthetic fixtures, demo ingestion
2. [x] X adapter: hashtag discovery and timelines
3. [ ] Collecting well: term selection (done: 6 terms chosen), stratified discovery (done), repost attribution, cost preview for runs, main collection run, dataset notes
4. [ ] Sentence splitting + Jev classification
5. [ ] Real claim catalog and reference passages
6. [ ] Reports and full statistics
7. [ ] Stretch: embeddings to find claims missing from the catalog
