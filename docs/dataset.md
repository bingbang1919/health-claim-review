# About the dataset (run 10)

What the main collection run gathered, how, and what it can and can't support.
Numbers come from `misinfo stats 10` and `db/quality_checks.sql`; rerun them with:

```bash
docker compose exec -T db psql -U misinfo -d misinfo -v run_id=10 < db/quality_checks.sql
```

The data itself stays in the local database and is **not** in this repository.
This document reports totals and selection ranks only, never usernames.

> **Follow-up:** problems 1–3 below led to topic-targeted collection, ranking by
> distinct posts, and discovery reuse. The result is run 15; see
> [Run 15: topic-targeted collection](#run-15-topic-targeted-collection) at the end.
> Run 10 stays as the timeline baseline.

## Summary

| | |
|---|---|
| Source | X (formerly Twitter), official API v2, pay-per-use |
| Collected | 2026-12-08 |
| Window searched | 2026-11-08 to 2026-12-07 (30 days, UTC) |
| Search terms | #vaccines, #vaccineinjury, #cancercure, #detox, #cleanse, #fluoride |
| Discovery posts | 338 (English, reposts excluded), 205 distinct accounts |
| Accounts collected | 20 (of 79 with at least 1,000 followers) |
| Posts collected | 600 (30 most recent per account): 485 authored, 115 shared (reposts) |
| Cost recorded | $7.805 (worst case was $12.04); project total so far $8.31 |

## How it was collected

1. **Term selection.** Eleven candidate hashtags across four topics were measured
   with X's counts endpoint ($0.11). Six with at least about 2 posts per day were
   kept; see the decision in `LOG.md`.
2. **Stratified discovery.** Each term's 60 posts were split across four weekly slices
   (15 each), so a burst on one day couldn't fill the whole sample. Search excluded
   reposts and kept English posts only.
3. **Selection.** Accounts with fewer than 1,000 followers (or an unknown count) were
   skipped. Eligible accounts were ranked by number of terms that found them, then
   number of discovery posts, then follower count. The top 20 were taken.
4. **Collection.** The 30 most recent posts in the window from each account's timeline,
   reposts included.
5. **Attribution.** Every post is labeled authored or shared (`post_authorship` view).
   Only authored posts may be used as evidence of what an account claims.

## Coverage

| Term | Discovery posts | Accounts found | Eligible (1,000+) | Selected |
|---|---|---|---|---|
| #vaccines | 60 | 37 | 23 | 7 |
| #vaccineinjury | 47 | 24 | 10 | 3 |
| #cancercure | 60 | 17 | 7 | 3 |
| #detox | 60 | 54 | 15 | 2 |
| #cleanse | 55 | 43 | 13 | 3 |
| #fluoride | 56 | 33 | 13 | 4 |

Three selected accounts were found by two terms, so selected counts add up to more than 20.

- **Communities barely overlap.** Only 3 of 205 accounts were found by more than one
  term, which suggests these hashtags reach largely separate groups of accounts.
- **Most posters are small accounts.** 126 of 205 (61.5%) had fewer than 1,000 followers.
- **Quiet weeks were not topped up.** #vaccineinjury found only 6 posts in Nov 24–30,
  and the shortfall wasn't filled from other weeks, by design.

## Known problems and biases

### 1. Collection is recency-biased (most important)
Discovery was spread across 30 days, but collection took each account's **30 most
recent** posts. For active accounts that covers only a few hours:

- Half of the 20 samples cover about 2 days or less (median about 50 hours).
- Eight cover under 24 hours; the shortest covers 2.1 hours.
- Only 4 samples cover more than a week.

So the sample shows what an account posted *most recently*, often about the day's
news, not its posting about the health topic that brought it into the study.

### 2. Many samples have little health content
A rough keyword check (vaccine, cancer, detox, fluoride, health, cure, and similar)
matched **158 of 485 authored posts (33%)**. **Eight of the 20 accounts had two or
fewer** matching posts, which leaves almost nothing to measure. This is
partly a consequence of problem 1. (A keyword match is not a classification: it
misses paraphrases and matches unrelated uses of "cure" or "heal.")

### 3. Selection rewards repetition
Ranking by number of discovery posts favors accounts that post the same thing
repeatedly. The account ranked 3rd had 15 discovery posts that were **one text
repeated**; 24 of its 30 collected posts are duplicates. The account ranked 8th had 4
discovery posts with one distinct text. Spam-like posting can push an account up the
ranking ahead of accounts that post varied content.

### 4. One account can fill a slice
Stratification limits a burst to its own slice, but not further. #cancercure's
Dec 1–7 slice was 15 of 15 posts from one 44-follower account, and a 71-follower
account posted 26 of the term's 60 discovery posts (only 3 distinct texts). Neither
was selected (below 1,000 followers), but both shape the discovery statistics.

### 5. Some posts have no words
61 of 600 collected posts (about 10%) are media-only, mentions-only or hashtag-only
(X language codes `zxx`, `qme`, `qam`, `qht`). Only 11 posts are in another
language; the `language` setting applies to search, not timelines.

### 6. Reposts are truncated
Reposts arrive as "RT @author: ..." cut to about 140 characters. They are labeled
shared and never used as the account's own claims. 2 of 20 accounts had under half
their sample authored (the lowest: 9 of 30).

### 7. Costs are upper bounds
X bills each post and user at most once per UTC day; the pipeline records every
read. Recorded: 391 search post reads for 338 kept posts (search pages overshoot
limits), 283 author reads, and 604 timeline reads for 600 kept posts. The X developer
console's usage page is the authoritative bill.

## What this dataset can support

- Comparisons of which hashtags lead to which kinds of accounts, and how much the
  communities overlap.
- Building and testing the classification pipeline (milestone 4) on real, messy data.
- Concrete examples of each limitation above, for the writeup.

It does **not** support claims about how common misinformation is on X, or
conclusions about any individual account from its sample alone: 20 accounts, chosen
by hashtag and reach, observed for hours to weeks.

## Ethics and privacy

- Only public posts were collected, through X's official API under its terms.
- Accounts under 1,000 followers were never collected, which keeps the focus on
  accounts with public reach rather than private individuals.
- The database is local and not published. This document uses totals and ranks only.
- Results are meant as totals by claim, hashtag, and group of accounts. Classification is
  automated and can be wrong, so a finding is not a verdict on any one person.

## Run 15: topic-targeted collection

Run 15 reused run 10's discovery (no new searches), ranked accounts by distinct
discovered posts, and collected with `collection_mode: "topic"`: each account's own
posts (no reposts) mentioning any of 27 topic terms, across four weekly slices
(`configs/topic_run.json`). Run 14 is an accidental identical repeat of run 15
(same config, same 322 posts) and is not used.

| | Run 10 (timeline) | Run 15 (topic) |
|---|---|---|
| Accounts collected | 20 | 20 (17 shared with run 10) |
| Posts collected | 600 | 322 |
| Authored (account's own words) | 485 (81%) | 322 (100%) |
| Median time covered per account | about 50 hours | about 22 days |
| Samples covering under 24 hours | 8 of 20 | 0 of 20 (shortest: 89 hours) |
| Posts with no words (media, mentions only) | 61 | 0 |
| Collection cost recorded | $3.02 | $1.885 |

- **Recency bias is fixed.** Every sample now spans days to weeks.
- **Relevance is much higher, but measure it honestly.** The keyword check now
  matches 100% of posts, but only because posts were *selected* by keywords, so
  that number is circular. In a random spot check of 25 posts, about 20 were
  about the study's health topics. The misses were keyword collisions: "detox"
  in "digital detox", and #CancerCure tacked onto stock-market posts.
- **Some samples are thin.** 13 accounts have 10 or more posts; 5 have fewer than 5.
  Those accounts mention the topics rarely, which is itself informative: they
  were found by a hashtag but don't post about it much.
- **Repetition remains within accounts.** One account has 15 duplicates among its
  18 posts, and another has 7 of 30. `misinfo findings` merges them and shows how many copies there were.
- **What topic mode can't tell you:** what share of an account's posting is about
  health, since off-topic posts were never fetched. Run 10's timeline sample is the
  better (if noisy) source for that.
