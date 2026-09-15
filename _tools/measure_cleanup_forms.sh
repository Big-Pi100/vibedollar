#!/bin/bash
# 2026-09-13: 只读量测 — 新形态 (NOT EXISTS) 物化耗时 vs 旧形态 (NOT IN)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=600000 -c lock_timeout=3000"
CUT=$(( $(date +%s) - 7*86400 ))
Q() { psql "$DSN" -tA -F'|' -c "$1"; }

echo "=== 现在 $(date '+%F %T')   cutoff=$CUT"
echo
echo "########## 新形态 (NOT EXISTS) — 只读计数, 带 \timing ##########"
psql "$DSN" -c "\timing on" -c "
SELECT count(*) AS new_form_to_delete FROM post_store p
WHERE p.created_utc < $CUT
  AND LOWER(p.sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
  AND NOT EXISTS (SELECT 1 FROM (
        SELECT post_id, row_number() OVER (PARTITION BY LOWER(sub) ORDER BY created_utc DESC) rn
        FROM post_store WHERE LOWER(sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
      ) t WHERE t.post_id = p.post_id AND t.rn <= 3000)
  AND NOT EXISTS (SELECT 1 FROM delivered_log d
        WHERE d.post_id = p.post_id AND COALESCE(d.post_id,'') <> '')" 2>&1 | tail -6

echo
echo "########## deep 分支 (NOT EXISTS, 只读) ##########"
psql "$DSN" -c "\timing on" -c "
SELECT count(*) AS deep_to_delete FROM post_store p
WHERE p.created_utc < $(( $(date +%s) - 90*86400 ))
  AND LOWER(p.sub) IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
  AND NOT EXISTS (SELECT 1 FROM delivered_log d
        WHERE d.post_id = p.post_id AND COALESCE(d.post_id,'') <> '')" 2>&1 | tail -6

echo
echo "########## 旧形态 (NOT IN) — 只读计数 (对照, 可能很慢; 10 分钟上限) ##########"
timeout 600 psql "$DSN" -c "\timing on" -c "
SELECT count(*) AS old_form_to_delete FROM post_store p
WHERE p.created_utc < $CUT
  AND p.sub NOT IN (SELECT sub FROM sub_reserve WHERE tier='deep')
  AND p.post_id NOT IN (SELECT post_id FROM (
        SELECT post_id, row_number() OVER (PARTITION BY sub ORDER BY created_utc DESC) rn
        FROM post_store WHERE sub NOT IN (SELECT sub FROM sub_reserve WHERE tier='deep')
      ) t WHERE t.rn <= 3000)
  AND p.post_id NOT IN (SELECT post_id FROM delivered_log WHERE COALESCE(post_id,'') <> '')" 2>&1 | tail -6
echo "(旧形态若超时 = 10 分钟未完成)"

echo
echo "########## 调度门控: run_daily 何时跑 ##########"
grep -n "daily\|last_daily\|24 \* 3600\|_daily_done" /opt/vibedollar/vibedollar_v2/v3_scheduler.py | head -20
echo "--- 结构: 最近清理日志"
journalctl -u v3-backend --since "10 hours ago" --no-pager | grep -E "daily" | tail -8
echo "=== done $(date '+%F %T')"
