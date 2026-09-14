#!/bin/bash
# P2b 部署 + 端到端验收 (发现/登记/复查工具真的能用)
set -uo pipefail
PY=/opt/vibedollar/venv/bin/python
PG="sudo -u postgres psql -d vibedollar -tA"
TS=$(date +%Y%m%d_%H%M%S)
BK=/opt/vibedollar/backup/pre_p2b_$TS
FILES="vibedollar_v2/pipeline/outreach_monitor.py vibedollar_v2/mcp_server.py vibedollar_v2/v3_scheduler.py _tools/test_outreach_monitor.py"

echo "=== [1] 备份 + 部署 + 双端 md5 + compile ==="
sudo mkdir -p "$BK"; cd /opt/vibedollar
for f in $FILES; do
  b=$(basename "$f")
  [ -f "/opt/vibedollar/$f" ] && sudo cp "/opt/vibedollar/$f" "$BK/$b"
  sudo cp "/tmp/$b" "/opt/vibedollar/$f" || { echo "  ✗ cp $b"; exit 1; }
  m1=$(md5sum "/tmp/$b" | cut -d' ' -f1); m2=$(md5sum "/opt/vibedollar/$f" | cut -d' ' -f1)
  [ "$m1" = "$m2" ] && echo "  OK   $b  $m1" || { echo "  MISMATCH $b"; exit 1; }
done
sudo chmod 644 /opt/vibedollar/_tools/test_outreach_monitor.py
$PY -m py_compile $FILES && echo "  compile OK" || exit 1

echo
echo "=== [2] 重启 mcp-server + v3-backend ==="
sudo systemctl restart mcp-server && sleep 3 && sudo systemctl restart v3-backend && sleep 5
for s in mcp-server v3-backend internal_api ops-server pool-phase; do
  printf "  %-14s %s\n" "$s" "$(systemctl is-active $s 2>/dev/null)"
done

echo
echo "=== [3] 单元测试 (线上跑) ==="
PYTHONPATH=/opt/vibedollar $PY _tools/test_outreach_monitor.py 2>&1 | tail -3

echo
echo "=== [4] MCP 工具面 (应 37) + 两个新工具 ==="
KEY=$($PG -c "SELECT api_key FROM api_keys WHERE account_kind IN ('test','internal') AND status='active' ORDER BY last_active_at DESC NULLS LAST LIMIT 1")
LID=$($PG -c "SELECT d.id FROM delivered_log d WHERE d.api_key='$KEY' ORDER BY d.id DESC LIMIT 1")
HDR=$(mktemp); BODY=$(mktemp); BASE="http://127.0.0.1:8769/mcp"
curl -s -D "$HDR" -o "$BODY" -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"p2b","version":"1"}}}' --max-time 20
SID=$(grep -i '^mcp-session-id:' "$HDR" | tr -d '\r' | awk '{print $2}')
curl -s -o /dev/null -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" -H "Authorization: Bearer $KEY" \
  -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' --max-time 20
curl -s -o "$BODY" -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" -H "Authorization: Bearer $KEY" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' --max-time 30
echo "  tools_total=$(grep -o '"name":"[a-z_]*"' "$BODY" | sort -u | wc -l)  sent=$(grep -c vibe_outreach_sent "$BODY")  profile=$(grep -c vibe_outreach_profile "$BODY")"

echo
echo "=== [5] 端到端: 填用户名 → 「我已发送」→ 看库里的 outreach_* ==="
call_tool() {  # call_tool <json-args> <tool>
  curl -s -X POST "$BASE" -H 'Content-Type: application/json' \
    -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" \
    -H "Authorization: Bearer $KEY" \
    -d "{\"jsonrpc\":\"2.0\",\"id\":9,\"method\":\"tools/call\",\"params\":{\"name\":\"$2\",\"arguments\":$1}}" --max-time 60
}
echo "  --- vibe_outreach_profile (填一个**不存在的**测试用户名, 只验证落库) ---"
call_tool '{"reddit_username":"vibedollar_probe_user","reddit_karma":7,"reddit_account_age_days":30}' vibe_outreach_profile | head -c 400; echo
echo "  --- vibe_outreach_sent (应该 found=false + unknown, 因为那个用户不存在) ---"
call_tool "{\"lead_id\":$LID}" vibe_outreach_sent | head -c 500; echo
echo "  --- 库里核对 (lead=$LID) ---"
$PG -c "SELECT '  author=' || coalesce(outreach_author,'-') || ' state=' || coalesce(outreach_state,'-') || ' checked=' || coalesce(outreach_checked_at::text,'-') || ' outcome=' || coalesce(outcome,'-') FROM delivered_log WHERE id=$LID"
echo "  --- 已登记触达总行数 / 到期复查候选 ---"
$PG -c "SELECT '  registered=' || count(*) FILTER (WHERE outreach_comment_id IS NOT NULL AND outreach_comment_id <> '') FROM delivered_log"
PYTHONPATH=/opt/vibedollar $PY -m vibedollar_v2.pipeline.outreach_monitor --recheck --limit 5 | head -12
rm -f "$HDR" "$BODY"
echo
echo "  备份: $BK"
