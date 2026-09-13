-- Classify the polluted values: show distinct values + byte length for each suspect column.
\pset footer off
SELECT 'lead_pool.delivered_at' AS col, quote_literal(delivered_at) AS val, length(delivered_at) AS len, count(*) AS n
  FROM lead_pool WHERE delivered_at <> '' AND left(delivered_at,1)=chr(39) AND right(delivered_at,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'lead_pool.sent_at' AS col, quote_literal(sent_at) AS val, length(sent_at) AS len, count(*) AS n
  FROM lead_pool WHERE sent_at <> '' AND left(sent_at,1)=chr(39) AND right(sent_at,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'lead_pool.kw' AS col, quote_literal(kw) AS val, length(kw) AS len, count(*) AS n
  FROM lead_pool WHERE kw <> '' AND left(kw,1)=chr(39) AND right(kw,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'scoring_feedback.sys_verdict' AS col, quote_literal(sys_verdict) AS val, length(sys_verdict) AS len, count(*) AS n
  FROM scoring_feedback WHERE sys_verdict <> '' AND left(sys_verdict,1)=chr(39) AND right(sys_verdict,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'scoring_feedback.kw' AS col, quote_literal(kw) AS val, length(kw) AS len, count(*) AS n
  FROM scoring_feedback WHERE kw <> '' AND left(kw,1)=chr(39) AND right(kw,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'sub_monitor.last_observed' AS col, quote_literal(last_observed) AS val, length(last_observed) AS len, count(*) AS n
  FROM sub_monitor WHERE last_observed <> '' AND left(last_observed,1)=chr(39) AND right(last_observed,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'sub_feedback.status' AS col, quote_literal(status) AS val, length(status) AS len, count(*) AS n
  FROM sub_feedback WHERE status <> '' AND left(status,1)=chr(39) AND right(status,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'sub_feedback.top_kws' AS col, quote_literal(top_kws) AS val, length(top_kws) AS len, count(*) AS n
  FROM sub_feedback WHERE top_kws <> '' AND left(top_kws,1)=chr(39) AND right(top_kws,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'sub_pull_state.paused_at' AS col, quote_literal(paused_at) AS val, length(paused_at) AS len, count(*) AS n
  FROM sub_pull_state WHERE paused_at <> '' AND left(paused_at,1)=chr(39) AND right(paused_at,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'product_keywords.removed_at' AS col, quote_literal(removed_at) AS val, length(removed_at) AS len, count(*) AS n
  FROM product_keywords WHERE removed_at <> '' AND left(removed_at,1)=chr(39) AND right(removed_at,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'product_subs.track_type' AS col, quote_literal(track_type) AS val, length(track_type) AS len, count(*) AS n
  FROM product_subs WHERE track_type <> '' AND left(track_type,1)=chr(39) AND right(track_type,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'post_store.title' AS col, quote_literal(title) AS val, length(title) AS len, count(*) AS n
  FROM post_store WHERE title <> '' AND left(title,1)=chr(39) AND right(title,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'post_store.body' AS col, quote_literal(body) AS val, length(body) AS len, count(*) AS n
  FROM post_store WHERE body <> '' AND left(body,1)=chr(39) AND right(body,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'api_keys.last_active_at' AS col, quote_literal(last_active_at) AS val, length(last_active_at) AS len, count(*) AS n
  FROM api_keys WHERE last_active_at <> '' AND left(last_active_at,1)=chr(39) AND right(last_active_at,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
SELECT 'comment_store.body' AS col, quote_literal(body) AS val, length(body) AS len, count(*) AS n
  FROM comment_store WHERE body <> '' AND left(body,1)=chr(39) AND right(body,1)=chr(39) GROUP BY 2,3 ORDER BY 4 DESC LIMIT 4;
