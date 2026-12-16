-- Data-quality checks for one run. Read-only.
--
--   docker compose exec -T db psql -U misinfo -d misinfo -v run_id=10 < db/quality_checks.sql
--
-- Accounts are shown by selection rank, not username, so the output can be
-- pasted into notes without naming people.

\echo '== 1. Recorded cost per operation (billed units vs. kept posts) =='
SELECT operation, SUM(units) AS units, SUM(cost_usd) AS cost_usd
FROM usage_log WHERE run_id = :run_id
GROUP BY operation ORDER BY operation;

\echo '== 2. Per search term: accounts discovered, eligible (min_followers), selected =='
WITH found AS (
    SELECT DISTINCT d.search_term, a.id, a.follower_count
    FROM discoveries d
    JOIN posts p    ON p.id = d.post_id
    JOIN accounts a ON a.id = p.account_id
    WHERE d.run_id = :run_id
)
SELECT f.search_term,
       COUNT(*) AS discovered,
       COUNT(*) FILTER (WHERE f.follower_count >= (r.config->>'min_followers')::int) AS eligible,
       COUNT(*) FILTER (WHERE f.id IN (SELECT account_id FROM account_collections
                                       WHERE run_id = :run_id)) AS selected
FROM found f CROSS JOIN (SELECT config FROM runs WHERE id = :run_id) r
GROUP BY f.search_term ORDER BY f.search_term;

\echo '== 3. Accounts with 4+ discovery posts for one term (repeat posting) =='
-- distinct_texts near 1 means the same post was published again and again.
SELECT d.search_term, a.follower_count,
       ac.selection_rank AS selected_rank,          -- NULL = not selected
       COUNT(*) AS discovery_posts,
       COUNT(DISTINCT left(regexp_replace(p.text, 'https://t\.co/\S+', '', 'g'), 80)) AS distinct_texts
FROM discoveries d
JOIN posts p    ON p.id = d.post_id
JOIN accounts a ON a.id = p.account_id
LEFT JOIN account_collections ac ON ac.account_id = a.id AND ac.run_id = d.run_id
WHERE d.run_id = :run_id
GROUP BY d.search_term, a.id, a.follower_count, ac.selection_rank
HAVING COUNT(*) >= 4
ORDER BY discovery_posts DESC;

\echo '== 4. Each collected account: time span, topic relevance, duplicates, empty posts =='
-- health_related is a rough keyword check on authored posts, not a classification.
WITH s AS (
    SELECT ac.selection_rank AS rank, p.posted_at, p.text, p.raw, pa.authorship,
           regexp_replace(p.text, 'https://t\.co/\S+', '', 'g') AS text_no_links
    FROM account_collections ac
    JOIN sampled_posts sp   ON sp.account_collection_id = ac.id
    JOIN posts p            ON p.id = sp.post_id
    JOIN post_authorship pa ON pa.post_id = p.id
    WHERE ac.run_id = :run_id
)
SELECT rank,
       COUNT(*) AS posts,
       round(extract(epoch FROM max(posted_at) - min(posted_at)) / 3600, 1) AS hours_spanned,
       COUNT(*) FILTER (WHERE authorship = 'authored') AS authored,
       COUNT(*) FILTER (WHERE authorship = 'authored' AND text ~* (
           'vaccin|vax|jab|mrna|cancer|tumou?r|chemo|detox|cleanse|parasit|fluorid|toxin|'
           'immun|cure|heal|health|disease|autism|covid|pharma|ivermectin|supplement'
       )) AS health_related,
       COUNT(*) - COUNT(DISTINCT left(text_no_links, 80)) AS duplicate_texts,
       COUNT(*) FILTER (WHERE raw->>'lang' IN ('zxx', 'qme', 'qam', 'qht')) AS no_words
FROM s GROUP BY rank ORDER BY rank;

\echo '== 5. Language codes X assigned to collected posts =='
-- zxx/qme = media or links only, qam = mentions only, qht = hashtags only, und = undetermined.
SELECT p.raw->>'lang' AS lang, COUNT(*) AS posts
FROM account_collections ac
JOIN sampled_posts sp ON sp.account_collection_id = ac.id
JOIN posts p          ON p.id = sp.post_id
WHERE ac.run_id = :run_id
GROUP BY 1 ORDER BY 2 DESC;

\echo '== 6. Every stored sentence is an exact slice of its post (mismatches must be 0) =='
-- SQL substring counts from 1; start_char counts from 0, like Python.
SELECT COUNT(*) AS sentences,
       COUNT(*) FILTER (WHERE substring(p.text FROM s.start_char + 1
                                       FOR s.end_char - s.start_char) <> s.text) AS mismatches
FROM account_collections ac
JOIN sampled_posts sp ON sp.account_collection_id = ac.id
JOIN segments s       ON s.post_id = sp.post_id
JOIN posts p          ON p.id = s.post_id
WHERE ac.run_id = :run_id;

\echo '== 7. Every sentence has all three answers from each model (incomplete must be 0) =='
SELECT model, COUNT(DISTINCT segment_id) AS sentences,
       COUNT(*) FILTER (WHERE n <> 3) AS incomplete
FROM (SELECT model, segment_id, COUNT(*) AS n FROM classifications
      WHERE run_id = :run_id GROUP BY model, segment_id) t
GROUP BY model ORDER BY model;

\echo '== 8. Findings agree with the stored answers and the rules (all problem counts must be 0) =='
-- Rules from classify/rules.py: claim when p >= 0.4; marked for review
-- when that p is below 0.6, or when a catalog match is below 0.8 confidence
-- or has a rebuts/unclear stance.
SELECT COUNT(*) AS findings,
       COUNT(*) FILTER (WHERE h.probability < 0.4) AS below_cutoff,
       COUNT(*) FILTER (WHERE COALESCE(c.slug, 'other') <> w.answer) AS claim_differs,
       COUNT(*) FILTER (WHERE m.stance <> k.answer) AS stance_differs,
       COUNT(*) FILTER (WHERE m.needs_review <> (h.probability < 0.6
                                OR (w.answer <> 'other' AND (w.probability < 0.8
                                    OR k.answer IN ('rebuts', 'unclear'))))) AS review_wrong,
       COUNT(*) FILTER (WHERE s.post_id NOT IN (
           SELECT sp.post_id FROM account_collections ac
           JOIN sampled_posts sp ON sp.account_collection_id = ac.id
           WHERE ac.run_id = :run_id)) AS outside_run
FROM claim_mentions m
JOIN segments s ON s.id = m.segment_id
LEFT JOIN catalog_claims c ON c.id = m.catalog_claim_id
JOIN classifications h ON h.run_id = m.run_id AND h.segment_id = m.segment_id
                      AND h.model = m.model AND h.question = 'is_health_claim'
JOIN classifications w ON w.run_id = m.run_id AND w.segment_id = m.segment_id
                      AND w.model = m.model AND w.question = 'which_claim'
JOIN classifications k ON k.run_id = m.run_id AND k.segment_id = m.segment_id
                      AND k.model = m.model AND k.question = 'stance'
WHERE m.run_id = :run_id;

\echo '== 9. Sentences at or above the cutoff with no finding (must be 0) =='
SELECT COUNT(*) AS missing_findings
FROM classifications h
WHERE h.run_id = :run_id AND h.question = 'is_health_claim' AND h.probability >= 0.4
  AND h.model = (SELECT MIN(model) FROM claim_mentions WHERE run_id = :run_id)
  AND NOT EXISTS (SELECT 1 FROM claim_mentions m
                  WHERE m.run_id = h.run_id AND m.segment_id = h.segment_id);
