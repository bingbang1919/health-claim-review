# Project Log

Target: 30–40 hours. Record time and decisions as you go.

| Date | Hours | Work |
|---|---|---|
| 2026-12-08 | | Planning: chose PostgreSQL + pgvector, X as the main platform, Jev for classification with a curated claim catalog (no LLM), $100 budget, embeddings as first stretch goal. |
| 2026-12-08 | | Milestone 1: schema (16 tables + 1 view), config validation, synthetic fixtures, demo platform, discovery, account selection, collection, budget cap, resume, stats, tests. |

## Decisions and why

- **PostgreSQL over MongoDB/Firebase:** the data is highly relational (runs, many-to-many discoveries, claims linked to references), and SQL is the standard in healthcare and research data.
- **X over Facebook:** official pay-per-use API (~$0.005 per post read), stable IDs, explicit repost/quote/reply labels. Facebook hashtag search is weak and its scrapers are fragile.
- **Jev + claim catalog instead of an LLM:** fits 30–40 hours, quotes are exact by construction, and reports are filled from database rows so nothing is invented. Limitation: only claims in the catalog are matched.

## Milestones

1. [x] Configuration, database model, synthetic fixtures, demo ingestion
2. [ ] X adapter: hashtag discovery
3. [ ] X adapter: per-account collection, first small live run
4. [ ] Sentence splitting + Jev classification
5. [ ] Real claim catalog and reference passages
6. [ ] Reports and full statistics
7. [ ] Stretch: embeddings to find claims missing from the catalog
