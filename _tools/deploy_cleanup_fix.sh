#!/bin/bash
# 2026-09-13: 上线分批清理 + 大小写归一 (owner: post_store/comment_store 是根基)
#   Part1 取证: 旧口径(区分大小写) vs 新口径(LOWER) 的待删集差 = deep 帖被误删量
#   Part2 部署 + md5 双边校验 + 编译
#   Part3 终止"单条大 DELETE" + 重启 v3-backend 加载新代码
#   Part4 复核: 无长事务 / 分批进度 / 行数 / 锁等待
set -u
EXPECT=$(cat /tmp/post_store.md5)
SRC=/tmp/post_store.py
DST=/opt/vibedollar/vibedollar_v2/pipeline/post_store.py
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar
export PGOPTIONS="-c statement_timeout=900000"

echo "########## Part1 取证: deep 帖误删量 (大小写漂移) ##########"
echo "--- deep tier 的 sub 拼写 vs post_store 里的拼写"
Q "SELECT 'deep_subs='||count(*) FROM sub_reserve WHERE tier='deep'"
Q "SELECT 'deep_精确命中post_store='||count(*) FROM sub_reserve sr WHERE tier='deep'
   AND EXISTS (SELECT 1 FROM post_store p WHERE p.sub = sr.sub)"
Q "SELECT 'deep_忽略大小写命中='||count(*) FROM sub_reserve sr WHERE tier='deep'
   AND EXISTS (SELECT 1 FROM post_store p WHERE LOWER(p.sub) = LOWER(sr.sub))"
echo "--- 旧口径待删 (区分大小写) / 新口径待删 (LOWER)"
Q "SELECT 'old_target='||count(*) FROM post_store p
WHERE p.created_utc < extract(epoch from now()) - 7*86400
  AND p.sub NOT IN (SELECT sub FROM sub_reserve WHERE tier='deep')
  AND p.post_id NOT IN (SELECT post_id FROM (SELECT post_id, row_number() OVER (
      PARTITION BY sub ORDER BY created_utc DESC) rn FROM post_store
      WHERE sub NOT IN (SELECT sub FROM sub_reserve WHERE tier='deep')) t WHERE t.rn <= 3000)
  AND p.post_id NOT IN (SELECT post_id FROM delivered_log WHERE COALESCE(post_id,'') <> '')"
Q "SELECT 'new_target='||count(*) FROM post_store p
WHERE p.created_utc < extract(epoch from now()) - 7*86400
  AND LOWER(p.sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
  AND p.post_id NOT IN (SELECT post_id FROM (SELECT post_id, row_number() OVER (
      PARTITION BY LOWER(sub) ORDER BY created_utc DESC) rn FROM post_store
      WHERE LOWER(sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
      ) t WHERE t.rn <= 3000)
  AND p.post_id NOT IN (SELECT post_id FROM delivered_log WHERE COALESCE(post_id,'') <> '')"
echo "--- 错杀样本: 旧口径要删、LOWER 后属 deep 的 sub (前 10)"
Q "SELECT p.sub, count(*) FROM post_store p
WHERE p.created_utc < extract(epoch from now()) - 7*86400
  AND LOWER(p.sub) IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
  AND p.sub NOT IN (SELECT sub FROM sub_reserve WHERE tier='deep')
GROUP BY 1 ORDER BY 2 DESC LIMIT 10"
echo "--- 大小写被拆成多个拼写的 sub 数"
Q "SELECT 'case_split_subs='||count(*) FROM (SELECT LOWER(sub) FROM post_store
   GROUP BY 1 HAVING count(DISTINCT sub) > 1) t"

echo
echo "########## Part2 部署 ##########"
echo "live_before=$(md5 $DST)"
BAK=/opt/vibedollar/backup/post_store.py.pre_batchcleanup_$(date +%Y%m%d_%H%M%S)
CP -a "$DST" "$BAK" && echo "backup=$BAK md5=$(md5 $BAK)"
[ "$(md5 $SRC)" = "$EXPECT" ] || { echo "SRC_MD5_MISMATCH $(md5 $SRC)"; exit 1; }
CP "$SRC" "$DST" && echo "dst=$(md5 $DST)"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo "DST_MD5_MISMATCH"; exit 1; }
./venv/bin/python -m py_compile vibedollar_v2/pipeline/post_store.py && echo COMPILE_OK || exit 1
echo "--- 新代码自检: 分批参数 / LOWER 归一 / advisory lock 都在"
grep -c "CLEANUP_BATCH\|PARTITION BY LOWER(sub)\|pg_try_advisory_lock" vibedollar_v2/pipeline/post_store.py

echo
echo "########## Part3 终止单条大 DELETE + 重启 v3-backend ##########"
export PGOPTIONS="-c statement_timeout=20000 -c lock_timeout=3000"
Q "SELECT 'killing|'||pid||'|'||left(regexp_replace(query,'\s+',' ','g'),60)
   FROM pg_stat_activity WHERE query ILIKE 'DELETE FROM post_store%' AND pid <> pg_backend_pid()"
Q "SELECT pid, pg_terminate_backend(pid) FROM pg_stat_activity
   WHERE query ILIKE 'DELETE FROM post_store%' AND pid <> pg_backend_pid()"
sleep 3
echo "--- 残留长事务 (>60s)"
Q "SELECT pid, now()-xact_start AS dur, left(regexp_replace(query,'\s+',' ','g'),50)
   FROM pg_stat_activity WHERE xact_start IS NOT NULL
   AND now()-xact_start > interval '60 second' ORDER BY xact_start"
echo "--- 重启 v3-backend (加载分批版; run_daily 会重跑清理 — 这次是分批的)"
sudo -n systemctl restart v3-backend 2>/dev/null || systemctl restart v3-backend
sleep 12
systemctl is-active v3-backend
ps -eo pid,etime,cmd | grep v3_scheduler | grep -v grep

echo
echo "########## Part4 复核 (等 60s 看分批进度) ##########"
sleep 60
export PGOPTIONS="-c statement_timeout=30000 -c lock_timeout=3000"
echo "--- 当前 post_store 活动 (分批 DELETE 应短小; 物化是只读 SELECT)"
Q "SELECT pid, state, coalesce(wait_event_type,'-'), now()-query_start AS dur,
          left(regexp_replace(query,'\s+',' ','g'),64)
   FROM pg_stat_activity WHERE query ILIKE '%post_store%' AND pid <> pg_backend_pid()
   ORDER BY query_start"
echo "--- 锁等待 / 行数"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'post_store_rows='||count(*) FROM post_store"
Q "SELECT 'comment_rows='||count(*) FROM comment_store"
echo "--- 长事务 (>60s 应为空)"
Q "SELECT count(*) AS long_txn FROM pg_stat_activity
   WHERE xact_start IS NOT NULL AND now()-xact_start > interval '60 second'"
echo "--- v3-backend 日志 (清理进度)"
journalctl -u v3-backend -n 40 --no-pager | grep -E "cleanup|清理|daily" | tail -12
echo "=== done $(date '+%F %T')"
