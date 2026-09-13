-- Is the pollution still GROWING? Compare newest polluted row vs newest row overall.
\pset footer off
SELECT 'lead_pool.delivered_at' AS col,
       'polluted=' || count(*) FILTER (WHERE delivered_at = chr(39)||chr(39)) AS n,
       'newest_polluted_created=' || max(created_at) FILTER (WHERE delivered_at = chr(39)||chr(39)) AS newest_pol,
       'newest_any_created=' || max(created_at) AS newest_any
  FROM lead_pool;
SELECT 'lead_pool.sent_at' AS col,
       'polluted=' || count(*) FILTER (WHERE sent_at = chr(39)||chr(39)) AS n,
       'newest_polluted_created=' || max(created_at) FILTER (WHERE sent_at = chr(39)||chr(39)) AS newest_pol,
       'newest_any_created=' || max(created_at) AS newest_any
  FROM lead_pool;
SELECT 'sub_feedback.status' AS col,
       'polluted=' || count(*) FILTER (WHERE status = chr(39)||'active'||chr(39)) AS n,
       'newest_polluted=' || max(created_at) FILTER (WHERE status = chr(39)||'active'||chr(39)) AS newest_pol,
       'newest_any=' || max(created_at) AS newest_any
  FROM sub_feedback;
SELECT 'sub_monitor.last_observed' AS col,
       'polluted=' || count(*) FILTER (WHERE last_observed = chr(39)||chr(39)) AS n,
       'newest_polluted=' || max(created_at) FILTER (WHERE last_observed = chr(39)||chr(39)) AS newest_pol,
       'newest_any=' || max(created_at) AS newest_any
  FROM sub_monitor;
SELECT 'scoring_feedback.sys_verdict' AS col,
       'polluted=' || count(*) FILTER (WHERE sys_verdict = chr(39)||chr(39)) AS n,
       'newest_polluted=' || max(scored_at) FILTER (WHERE sys_verdict = chr(39)||chr(39)) AS newest_pol,
       'newest_any=' || max(scored_at) AS newest_any
  FROM scoring_feedback;
SELECT 'product_subs.track_type' AS col,
       'polluted=' || count(*) FILTER (WHERE track_type = chr(39)||'outreach'||chr(39)) AS n
  FROM product_subs;
SELECT 'product_keywords.removed_at' AS col,
       'polluted=' || count(*) FILTER (WHERE removed_at = chr(39)||chr(39)) AS n
  FROM product_keywords;
SELECT 'sub_pull_state.paused_at' AS col,
       'polluted=' || count(*) FILTER (WHERE paused_at = chr(39)||chr(39)) AS n
  FROM sub_pull_state;
