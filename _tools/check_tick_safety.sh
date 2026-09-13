#!/bin/bash
# 调度是否已自动开抽 (只读)
date '+now=%H:%M:%S'
echo "--- v3-backend 自 00:33 起的 tick 相关日志 ---"
sudo journalctl -u v3-backend --since '00:33' --no-pager 2>/dev/null | grep -iE 'tick|sub-pull|safety|sampled' | tail -12
echo "--- sub_safety ---"
sudo -u postgres psql -d vibedollar -tA -c "SELECT 'rows=' || count(*) || '  newest=' || coalesce(max(fetched_at)::text, '-') FROM sub_safety"
sudo -u postgres psql -d vibedollar -tA -c "SELECT '  ' || sub || '  at=' || coalesce(fetched_at::text, '-') FROM sub_safety ORDER BY fetched_at DESC LIMIT 8"
