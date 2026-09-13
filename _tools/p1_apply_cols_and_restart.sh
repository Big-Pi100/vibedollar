#!/bin/bash
# P1: 补 post_store.flair / comment_store.parent_id + 重启 mcp-server & v3-backend + 复核
PG="sudo -u postgres psql -d vibedollar"

echo "=== [1] 定向补两列 (先查 catalog 再 ALTER + lock_timeout=3s) ==="
add_col() {  # add_col <table> <col> <type>
  t="$1"; c="$2"; ty="$3"
  have=$($PG -tA -c "SELECT count(*) FROM information_schema.columns WHERE table_schema='public' AND table_name='$t' AND column_name='$c'")
  if [ "$have" = "1" ]; then echo "  = $t.$c 已存在"; return 0; fi
  if $PG -tA -c "SET lock_timeout='3s'; ALTER TABLE $t ADD COLUMN $c $ty;"; then
    echo "  + $t.$c 已加"
  else
    echo "  ✗ $t.$c 失败 (锁等待超 3s, 可重跑本脚本)"
    return 1
  fi
}
add_col comment_store parent_id TEXT
add_col post_store flair TEXT

echo
echo "=== [2] 重启服务 ==="
sudo systemctl restart mcp-server && echo "  mcp-server restarted"
sleep 3
sudo systemctl restart v3-backend && echo "  v3-backend restarted"
sleep 5

echo
echo "=== [3] 服务状态 ==="
for s in mcp-server v3-backend internal_api ops-server pool-phase; do
  printf "  %-14s %s\n" "$s" "$(systemctl is-active $s 2>/dev/null)"
done
printf "  port_8769_listeners %s\n" "$(ss -ltn 2>/dev/null | grep -c 8769)"

echo
echo "=== [4] 复核 (表/列) ==="
$PG -tA -c "SELECT '  cols: ' || coalesce(string_agg(table_name || '.' || column_name, ', '), '(none)') FROM information_schema.columns WHERE (table_name='comment_store' AND column_name='parent_id') OR (table_name='post_store' AND column_name='flair')"
$PG -tA -c "SELECT '  sub_safety_cols=' || count(*) FROM information_schema.columns WHERE table_name='sub_safety'"
$PG -tA -c "SELECT '  lead_pool_thread_cols=' || count(*) FROM information_schema.columns WHERE table_name='lead_pool' AND column_name LIKE 'thread%'"
$PG -tA -c "SELECT '  sub_safety_rows=' || count(*) FROM sub_safety"

echo
echo "=== [5] 最近日志 (找报错/新步骤) ==="
sudo journalctl -u mcp-server -n 12 --no-pager 2>/dev/null | tail -8
echo "  --- v3-backend ---"
sudo journalctl -u v3-backend -n 12 --no-pager 2>/dev/null | tail -8
