#!/bin/bash
# 2026-09-13 稳态维护事实核查 (只读): 谁在写/谁在删/autovacuum/其他增长表
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=120000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 现在 $(date '+%F %T')"

echo "########## ① 两张表的物理状态 ##########"
Q "SELECT relname||' | size='||pg_size_pretty(pg_total_relation_size(relid))
        ||' | live='||n_live_tup||' dead='||n_dead_tup
        ||' | ins='||n_tup_ins||' upd='||n_tup_upd||' del='||n_tup_del
        ||' | last_vac='||coalesce(to_char(greatest(last_vacuum,last_autovacuum),'MM-DD HH24:MI'),'-')
        ||' | last_anlz='||coalesce(to_char(greatest(last_analyze,last_autoanalyze),'MM-DD HH24:MI'),'-')
   FROM pg_stat_user_tables WHERE relname IN ('post_store','comment_store')"
echo "--- 表级 autovacuum 参数 (reloptions, 空=用全局)"
Q "SELECT relname||' reloptions='||coalesce(array_to_string(reloptions,','),'(默认)')
   FROM pg_class WHERE relname IN ('post_store','comment_store')"
echo "--- 全局 autovacuum 关键参数"
Q "SELECT name||'='||setting FROM pg_settings WHERE name IN
   ('autovacuum','autovacuum_vacuum_scale_factor','autovacuum_vacuum_threshold',
    'autovacuum_analyze_scale_factor','autovacuum_vacuum_cost_limit','autovacuum_naptime',
    'autovacuum_max_workers')"

echo
echo "########## ② 其他会长的表 (日常维护盲区排查) ##########"
Q "SELECT relname||' rows='||n_live_tup||' size='||pg_size_pretty(pg_total_relation_size(relid))
   FROM pg_stat_user_tables
   WHERE relname IN ('comment_fetch_log','sub_pull_request','run_log','lead_pool',
                     'delivered_log','sub_monitor','product_keywords','kw_change_log',
                     'optimize_events','sub_reserve','sub_catalog','word_queue')
   ORDER BY relname"
echo "--- comment_fetch_log 新鲜度 (帖评论富集腿已停 → 是否还在长)"
Q "SELECT 'rows='||count(*)||' 最后='||coalesce(max(fetched_at),'-') FROM comment_fetch_log"
echo "--- sub_pull_request 状态分布"
Q "SELECT status||'='||count(*) FROM sub_pull_request GROUP BY 1"
echo "--- run_log 规模/时间跨度"
Q "SELECT 'rows='||count(*)||' 最早='||min(ts)||' 最新='||max(ts) FROM run_log"

echo
echo "########## ③ 日常维护的触发点 (代码里的调度) ##########"
echo "--- v3_scheduler run_daily 里的步骤 (print 语句)"
grep -n 'daily:' /opt/vibedollar/vibedollar_v2/v3_scheduler.py | head -20
echo "--- 调度周期常量"
grep -nE 'PIPELINE_INTERVAL_BASE =|RESERVE_|_load_last_daily|interval 24|24 \* 3600' /opt/vibedollar/vibedollar_v2/v3_scheduler.py | head -12
echo "--- 谁在写 comment_store.matched_at (匹配水位)"
grep -rn "matched_at" /opt/vibedollar/vibedollar_v2 --include=*.py | grep -iE "update|set " | head -6
echo "--- 定时任务里碰这两张表的"
crontab -l | grep -vE '^#' | grep -iE 'sub_catalog|backfill|shallow_pool|ops_check|pg_backup|vps_collect' | head -8
systemctl list-timers --all --no-pager 2>/dev/null | grep -iE 'vibedollar|pool' | head -4

echo
echo "########## ④ 当前清理语义 (代码即事实) ##########"
grep -nE 'POST_WINDOW_DAYS =|SHALLOW_WINDOW_DAYS =|SHALLOW_KEEP_TOP =|CLEANUP_BATCH =|CLEANUP_BUDGET_S =|CLEANUP_MAX_BATCHES =' /opt/vibedollar/vibedollar_v2/pipeline/post_store.py
echo "--- 保留豁免 (delivered) 行数"
Q "SELECT 'delivered_with_post_id='||count(*) FROM delivered_log WHERE COALESCE(post_id,'')<>''"
echo "=== done $(date '+%F %T')"
