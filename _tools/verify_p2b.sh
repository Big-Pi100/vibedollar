#!/bin/bash
# P2b 最终验收: 用"真有交付线索"的 key 走完 填用户名 → 我已发送 → 库核对
set -uo pipefail
PY=/opt/vibedollar/venv/bin/python
PG="sudo -u postgres psql -d vibedollar -tA"
ROW=$(sudo -u postgres psql -d vibedollar -tA -c "SELECT k.api_key || '|' || d.id FROM delivered_log d JOIN api_keys k ON k.api_key=d.api_key JOIN product_subs s ON s.api_key=d.api_key AND s.id=d.sub_id WHERE k.account_kind IN ('test','internal') ORDER BY d.id DESC LIMIT 1")
KEY=$(echo "$ROW" | cut -d'|' -f1)
LID=$(echo "$ROW" | cut -d'|' -f2)
echo "key_len=${#KEY}  delivered_id=$LID"
[ -z "$LID" ] && { echo "找不到测试线索"; exit 1; }

HDR=$(mktemp); BODY=$(mktemp); BASE="http://127.0.0.1:8769/mcp"
curl -s -D "$HDR" -o "$BODY" -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"p2bv","version":"1"}}}' --max-time 20
SID=$(grep -i '^mcp-session-id:' "$HDR" | tr -d '\r' | awk '{print $2}')
curl -s -o /dev/null -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" \
  -H "Authorization: Bearer $KEY" -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' --max-time 20

echo
echo "=== [A] 先看这条线索的现状 ==="
$PG -c "SELECT '  before: outcome=[' || coalesce(outcome,'') || '] outreach_author=[' || coalesce(outreach_author,'') || '] state=[' || coalesce(outreach_state,'') || ']' FROM delivered_log WHERE id=$LID"

echo
echo "=== [B] 填一个不存在的测试用户名 (只为验证落库, 不会误判命中) ==="
curl -s -X POST "$BASE" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -H "Mcp-Session-Id: $SID" -H "Authorization: Bearer $KEY" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"vibe_outreach_profile","arguments":{"reddit_username":"vibedollar_probe_user","reddit_karma":7,"reddit_account_age_days":30}}}' --max-time 40 | head -c 300; echo

echo
echo "=== [C] 调 vibe_outreach_sent(lead_id) —— 应 found=false + unknown ==="
curl -s -X POST "$BASE" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -H "Mcp-Session-Id: $SID" -H "Authorization: Bearer $KEY" \
  -d "{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"vibe_outreach_sent\",\"arguments\":{\"lead_id\":$LID}}}" --max-time 60 | head -c 600; echo

echo
echo "=== [D] 库核对 (关键: outcome 应被自动写成 contacted, state=unknown) ==="
$PG -c "SELECT '  after: outcome=[' || coalesce(outcome,'') || '] author=[' || coalesce(outreach_author,'') || '] state=[' || coalesce(outreach_state,'') || '] checked=[' || coalesce(outreach_checked_at::text,'-') || ']' FROM delivered_log WHERE id=$LID"

echo
echo "=== [E] --discover (该 key 现在有用户名 → 走增量发现; 预期 matched=0) ==="
PYTHONPATH=/opt/vibedollar $PY -m vibedollar_v2.pipeline.outreach_monitor --discover --api-key "$KEY" 2>&1 | head -14

echo
echo "=== [F] 清理: 把探针用户名清掉 (测试账号, 别让它每天白跑一个请求) ==="
$PG -c "UPDATE api_keys SET reddit_username=NULL, reddit_karma=NULL, reddit_account_age_days=NULL WHERE api_key='$KEY'" >/dev/null
$PG -c "SELECT '  cleaned: username=[' || coalesce(reddit_username,'') || ']' FROM api_keys WHERE api_key='$KEY'"
$PG -c "SELECT '  仍在库的 outreach 行=' || count(*) FILTER (WHERE outreach_comment_id IS NOT NULL AND outreach_comment_id <> '') || ' / 有 state 的=' || count(*) FILTER (WHERE outreach_state IS NOT NULL) FROM delivered_log"
rm -f "$HDR" "$BODY"
