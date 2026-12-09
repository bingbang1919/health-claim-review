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
