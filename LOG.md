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

| 2026-12-08 | | Step 3: repost attribution. New `post_authorship` view (repost = shared; original/reply/quote = authored; unknown). `show` labels reposts "SHARED, not authored" with the original author; `stats` reports authored vs. shared and accounts that mostly share. Demo search now excludes reposts like X's. In run 2, @JaniceJame6vjh had 7 of 10 posts shared, and its 3 quotes were link-only. |

| 2026-12-08 | | Step 4: cost preview and confirmation for `run` and `resume` (`estimate.py`, `--yes`; default No; refuses with no terminal; cancelling creates no run). Verified the main run config is refused without spending ($0.505 total before and after). Preview showed slicing raised the main run's worst case to $12.04 (vs. $9.61 unsliced); likely cost is still about $8.40. |

| 2026-12-08 | | Main run (run 10): 338 discovery posts, 205 accounts (126 under 1,000 followers), 20 collected, 600 posts (485 authored), $7.805 recorded; project total $8.31. Step 6: `db/quality_checks.sql` and `docs/dataset.md`. Found collection recency bias (half the samples cover about 2 days or less), low health relevance (33% of authored posts by keyword; 8 of 20 accounts have 2 or fewer), and selection rewarding repeated posts. |

| 2026-12-08 | | Fixes from the quality check: topic collection mode (`collection_mode: "topic"`, `topic_keywords`, `collection_slices`; own posts matching topic terms via `from:<id> (...) -is:retweet`, 4 slices, no user reads), ranking by distinct discovered posts (`normalized_text()` SQL function), and `--reuse-discovery` (migration 2: `runs.discovery_source_run_id`). On run 10's discovery the new ranking drops old ranks 3, 8 and 13 (repeated texts). `configs/topic_run.json`: worst case $4.00, cap $5. 84 tests. |

| 2026-12-09 | | Topic run (run 15, reusing run 10's discovery): 20 accounts, 322 posts, all authored, median sample span about 22 days (was about 50 hours), no wordless posts, $1.885 recorded. Spot check: about 20 of 25 random posts on-topic (misses: "digital detox", #CancerCure on stock posts). Run 14 was an accidental identical repeat of run 15, also recorded at $1.885; X probably billed the repeated posts once (same UTC day), so the recorded $12.08 project total is an upper bound. Compared in `docs/dataset.md`. |

| 2026-12-09 | | Milestone 4 planned (sentence splitting, classifier interface + demo classifier, Jev adapter, real claim catalog moved up from milestone 5, hand-labeled accuracy check, full classification, docs). Step 1: `segment.py` + `misinfo segment` (blank lines and end punctuation split; abbreviations, leading mentions, trailing links handled; pieces without 2 real words dropped). Run 15: 318 of 322 posts gave 961 sentences, 0 quote mismatches. Migration 3: `segments.segmenter` + text-length CHECK. 98 tests. |

| 2026-12-09 | | Chose direct TypeSafe access for Jev (API key in `.env` as `TYPESAFE_API_KEY`) over Cloudflare. Step 2: classifier interface (`classify/`), offline demo classifier, `misinfo classify` storing every raw answer with model version and the catalog options offered; per-model answer stats; `misinfo demo` now segments and classifies. Guardrails: synthetic catalog for demo runs only, demo classifier refused on live runs. 107 tests. |

| 2026-12-09 | | Step 3: Jev adapter (`classify/jev.py`): one request per sentence with all three questions and the post as context, pinned `jev-1.14.0`, retries on 429/529/5xx, fatal on 401–403/422, cost from `usage.input_tokens` at $0.042 per million. `classify` now previews the worst case and asks before paid calls. A 401 turned out to be the key and group ID swapped in `.env` (diagnosed by shape, fixed without printing). Smoke test on 20 real sentences (not stored): $0.00096, 1.8 s; stance errors on messy text and borderline claims noted for step 5. 119 tests. |

| 2026-12-09 | | Step 4: drafted the real claim catalog (`catalog/claims.json`, 29 claims: 12 vaccines, 7 cancer, 3 detox, 4 fluoride, 3 general) from the claims recurring in run 15. Descriptions say what is claimed, never whether it is true. New `misinfo load-catalog`: validates the file, refuses a slug already used by a demo claim, deletes removed claims only if nothing uses them. 29 options make each Jev request about 2,100 tokens, so classifying run 15 is about $0.09. Review sheet in `docs/claim-catalog.md`, pending medical review. 126 tests. |

| 2026-12-09 | | Step 5 (tools): shared the catalog as a review PDF; swapped the shedding claim for "vaccines do more harm than good". Built the accuracy check: `eval_samples`/`eval_strata`/`eval_items`/`gold_labels` tables, `eval-sample` (stratified: 50 of 430 health-word sentences, 30 of 407 others, seed 452, deduplicated), labeling sheet `eval/run15-v1.csv` (git-ignored, no model answers: blind), `eval-import` (all-or-nothing validation), `classify --sample [--redo]`, `eval-report` (sensitivity/specificity/PPV by cutoff with Wilson intervals and weighted run estimates; claim and stance agreement; disagreements). Report layout checked with fake answers, then deleted. 144 tests. Waiting on hand labels. |

| 2026-12-09 | | Hand labels for `run15-v1` imported as `rater-1`: 80 of 80, 32 health claims, 48 not. **Provenance:** items 1–27 labeled by the project author; 7 of those changed after Claude's review (#2, 3, 9, 11, 13, 23, 24; each row's note keeps the original). Items 28–80 were drafted by Claude and imported at the author's request without a row-by-row review (notes say "Claude draft"). So the reference standard is partly AI-drafted: state this when reporting accuracy. Import now accepts short stance forms ("endorse"). 146 tests. |

| 2026-12-09 | | Accuracy check, first pass (`jev-1.14.0`, one request, $0.008 for 80 sentences): health claim at cutoff 0.6: sensitivity 91% (95% CI 76–97%), specificity 88%, PPV 83% (weighted for the run: 90/90/84%); 0.5 had 4 more false alarms and no extra catches. Claim agreement 75%; 16 of 16 right when p ≥ 0.8. Stance agreement 75%, but 6 of 25 endorsing sentences (hostile or sarcastic anti-vaccine text) came back *rebuts*; Jev's *rebuts* was right 2 of 8 times. Hypothesis: stance wasn't tied to a claim. Tried `jev-1.14.0+claim-stance` (second request naming the chosen claim; $0.0087): **stance unchanged** (still 6 endorses→rebuts, some now more confident, e.g. p=0.81), claim agreement 84% (could be run-to-run noise; not claimed as a gain). Didn't keep rewording the prompt against these 80 sentences, to avoid fitting the test set. Both answer sets kept under their model names. 150 tests. |

| 2026-12-09 | | Kept `jev-1.14.0+claim-stance` as the classifier. Recorded the chosen cutoffs and review rules in `classify/rules.py`. Classifying all of run 15 should cost about $0.11. 154 tests. |

## Decisions and why

- **Topic-targeted collection for reports (2026-12-08):** run 10's timeline samples covered hours, and only 33% of authored posts were about health. Topic mode samples each account's own posts about the study's topics across the whole window. Trade-off: it can't measure what share of an account's posting is about health. Run 10 is kept as the timeline baseline.
- **Rank by distinct posts:** stops repeated identical posts from pushing an account up the selection.
- **Main run budget cap $12.50 (raised from $10):** the cost preview showed a worst case of $12.04 once discovery was split into 4 time slices. A cap above the worst case means the run can't be stopped by its own budget; the likely cost is still about $8.40. The X account's own spend limit must be at least $12.50 before the run.
- **Reposts are kept but labeled "shared, not authored":** claims are attributed to an account only from its own words; reposts are reported separately as what it amplifies. Collection still includes reposts (rather than excluding them) because sharing behavior is part of an account's profile, and the authored-share statistic shows when an account's sample is thin.
- **PostgreSQL over MongoDB/Firebase:** the data is highly relational (runs, many-to-many discoveries, claims linked to references), and SQL is the standard in healthcare and research data.
- **X over Facebook:** official pay-per-use API (~$0.005 per post read), stable IDs, explicit repost/quote/reply labels. Facebook hashtag search is weak and its scrapers are fragile.
- **Search terms (chosen 2026-12-08 from `count-terms`, Nov 8 – Dec 7, English, reposts excluded):** #vaccines (1,361 posts), #vaccineinjury (66), #cancercure (284), #detox (221), #cleanse (65), #fluoride (66). Dropped for low volume: #naturalcancercure (0), #cancerhealing (2), #fluoridefree (9), #parasitecleanse (22). Left out: #antivax (157), likely used mostly by critics of anti-vaccine views. Two vaccine terms on purpose: a broad one and a community-specific one, to compare what each finds. Saved in `configs/main_run.json`; measurements in `term_volume_checks`. Check cost $0.11.
- **Minimum follower count for selection:** focuses collection on public-facing accounts with real reach (where misinformation spreads), and avoids profiling private individuals who used a hashtag once. Small accounts are still recorded as discovered, so statistics show what was excluded.
- **Classifier rules (2026-12-09, from the run15-v1 accuracy check):** a health claim when p ≥ 0.6; review when the claim choice is below 0.8 confidence or `other`; always review *rebuts* and *unclear* stances (Jev's *rebuts* was right 2 of 8 times). Kept the two-step stance design (stance asked about the chosen claim) even though it didn't improve stance accuracy: it ties each stance to the exact claim a report shows. Rules live in `classify/rules.py`, applied to stored raw answers.
- **Jev + claim catalog instead of an LLM:** fits 30–40 hours, quotes are exact by construction, and reports are filled from database rows so nothing is invented. Limitation: only claims in the catalog are matched.

## Milestones

1. [x] Configuration, database model, synthetic fixtures, demo ingestion
2. [x] X adapter: hashtag discovery and timelines
3. [x] Collecting well: term selection (done: 6 terms chosen), stratified discovery (done), repost attribution (done), cost preview for runs (done), main collection run (done: run 10), dataset notes (done: `docs/dataset.md`)
4. [ ] Sentence splitting (done), classifier interface (done), Jev adapter (done), real catalog (drafted, in review), accuracy check (done: cutoff 0.6, review rules), Jev classification
5. [ ] Real claim catalog and reference passages
6. [ ] Reports and full statistics
7. [ ] Stretch: embeddings to find claims missing from the catalog
