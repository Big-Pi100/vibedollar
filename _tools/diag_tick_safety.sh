#!/bin/bash
# 诊断: 调度 tick 是否在跑? 我的 safety 步为何未触发?
PG="sudo -u postgres psql -d vibedollar -tA"
date '+now=%H:%M:%S  (scheduler restarted 00:33:56)'

echo
echo "=== [1] tick 是否在干活 (sub_pull_state / post_store 最近写入) ==="
$PG -c "SELECT 'sub_pull_state max(last_pull_at)=' || coalesce(max(last_pull_at),'-') || '  rows_pulled_last_5min=' || count(*) FILTER (WHERE last_pull_at > to_char(now() - interval '5 min', 'YYYY-MM-DD HH24:MI:SS')) FROM sub_pull_state"
$PG -c "SELECT 'post_store max(fetched_at)=' || coalesce(max(fetched_at),'-') FROM post_store"
$PG -c "SELECT '  posts fetched last 10min=' || count(*) FROM post_store WHERE fetched_at > to_char(now() - interval '10 min', 'YYYY-MM-DD HH24:MI:SS')"

echo
echo "=== [2] 是否有 429 退避 (退避期内 tick_once 直接 return, 不会走到 safety 步) ==="
sudo journalctl -u v3-backend --since '00:33' --no-pager 2>/dev/null | grep -cE '429|退避' || true
sudo journalctl -u v3-backend --since '00:33' --no-pager 2>/dev/null | grep -E '429|退避|rate' | tail -5

echo
echo "=== [3] v3-backend 最近 25 行日志 (看 tick 节奏) ==="
sudo journalctl -u v3-backend --since '00:33' --no-pager 2>/dev/null | tail -25

echo
echo "=== [4] run_log 最近 3 行 (看是否记录 tick) ==="
$PG -c "SELECT string_agg(column_name, ',' ORDER BY ordinal_position) FROM information_schema.columns WHERE table_name='run_log'"
$PG -c "SELECT * FROM run_log ORDER BY id DESC LIMIT 3"

echo
echo "=== [5] 我的 safety 步是否可能被前置 return 跳过 ==="
echo '  tick_once 开头: if now_ts < _RL_UNTIL: return {skipped: rate_backoff}  ← 早返回分支'
grep -n 'rate_backoff\|_RL_UNTIL\|sub_safety' /opt/vibedollar/vibedollar_v2/pipeline/sub_pull.py | head -12
