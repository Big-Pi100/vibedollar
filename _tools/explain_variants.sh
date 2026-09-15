#!/bin/bash
# 2026-09-13: 验证 NOT IN → NOT EXISTS / 反连接 能否让 PG 走 hash (只 EXPLAIN, 不执行)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=60000 -c lock_timeout=3000"
CUT=$(( $(date +%s) - 7*86400 ))   # 真实代码传的是 int 秒 (不是 extract(epoch) → 避免 numeric 转换)
DEEP="(SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')"
NDEEP="LOWER(sub) NOT IN $DEEP"

echo "=== 现在 $(date '+%F %T')  cutoff=$CUT"
echo
echo "########## 基线: 现有 NOT IN 写法 (int 截止时间) ##########"
psql "$DSN" -c "EXPLAIN (COSTS true) SELECT post_id FROM post_store p
WHERE p.created_utc < $CUT
  AND $NDEEP
  AND p.post_id NOT IN (SELECT post_id FROM (
        SELECT post_id, row_number() OVER (PARTITION BY LOWER(sub) ORDER BY created_utc DESC) rn
        FROM post_store WHERE $NDEEP) t WHERE t.rn <= 3000)
  AND p.post_id NOT IN (SELECT post_id FROM delivered_log WHERE COALESCE(post_id,'') <> '')" 2>&1 | head -8

echo
echo "########## 新写法 A: NOT EXISTS (反连接) ##########"
psql "$DSN" -c "EXPLAIN (COSTS true) SELECT p.post_id FROM post_store p
WHERE p.created_utc < $CUT
  AND $NDEEP
  AND NOT EXISTS (SELECT 1 FROM (
        SELECT post_id, row_number() OVER (PARTITION BY LOWER(sub) ORDER BY created_utc DESC) rn
        FROM post_store WHERE $NDEEP) t WHERE t.post_id = p.post_id AND t.rn <= 3000)
  AND NOT EXISTS (SELECT 1 FROM delivered_log d
        WHERE d.post_id = p.post_id AND COALESCE(d.post_id,'') <> '')" 2>&1 | head -14

echo
echo "########## 新写法 B: 阈值法 (逐 sub 取第 3000 新 created_utc, 走 idx_post_sub_utc) ##########"
psql "$DSN" -c "EXPLAIN (COSTS true)
WITH floors AS (
  SELECT s.sub AS sub,
         (SELECT p2.created_utc FROM post_store p2 WHERE p2.sub = s.sub
          ORDER BY p2.created_utc DESC OFFSET 2999 LIMIT 1) AS floor_ts
  FROM (SELECT DISTINCT sub FROM post_store WHERE $NDEEP) s)
SELECT p.post_id FROM post_store p
LEFT JOIN floors f ON f.sub = p.sub
WHERE p.created_utc < $CUT
  AND $NDEEP
  AND (f.floor_ts IS NULL OR p.created_utc < f.floor_ts)
  AND NOT EXISTS (SELECT 1 FROM delivered_log d
        WHERE d.post_id = p.post_id AND COALESCE(d.post_id,'') <> '')" 2>&1 | head -22

echo
echo "########## 现有物化还在跑吗 ##########"
psql "$DSN" -tA -c "SELECT 'elapsed='||(now()-query_start) FROM pg_stat_activity
   WHERE query ILIKE 'INSERT INTO _expired_ids%' AND pid <> pg_backend_pid()"
echo "=== done $(date '+%F %T')"
