#!/bin/bash
# 验证: agent 交稿 → 落库 → 再取建议能读到 (app 卡片优先显示的那版)
PG="sudo -u postgres psql -d vibedollar -tA"
echo "=== [1] 新列 (由 ensure_schema 幂等补上) ==="
$PG -c "SELECT 'outreach_draft_col=' || count(*) FROM information_schema.columns WHERE table_name='delivered_log' AND column_name='outreach_draft'"

ROW=$($PG -c "SELECT k.api_key || '|' || d.id FROM delivered_log d JOIN api_keys k ON k.api_key=d.api_key WHERE k.account_kind IN ('test','internal') ORDER BY d.id DESC LIMIT 1")
KEY=$(echo "$ROW" | cut -d'|' -f1); LID=$(echo "$ROW" | cut -d'|' -f2)
echo "  测试线索 id=$LID"

HDR=$(mktemp); BODY=$(mktemp); BASE="http://127.0.0.1:8769/mcp"
curl -s -D "$HDR" -o "$BODY" -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"p2c","version":"1"}}}' --max-time 20
SID=$(grep -i '^mcp-session-id:' "$HDR" | tr -d '\r' | awk '{print $2}')
curl -s -o /dev/null -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" \
  -H "Authorization: Bearer $KEY" -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' --max-time 20

DRAFT="What does your current setup look like? Happy to share what worked for us."
echo
echo "=== [2] 交稿: 调 advise 带 draft 参数 ==="
curl -s -X POST "$BASE" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -H "Mcp-Session-Id: $SID" -H "Authorization: Bearer $KEY" \
  -d "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/call\",\"params\":{\"name\":\"vibe_outreach_advice\",\"arguments\":{\"lead_id\":$LID,\"draft\":\"$DRAFT\"}}}" --max-time 60 \
  | grep -o '"draft_saved":[a-z]*\|"draft_source":"[a-z]*"' | head -3

echo
echo "=== [3] 库里核对 (存下来的就是 agent 那版) ==="
$PG -c "SELECT '  stored=[' || coalesce(left(outreach_draft,70),'(null)') || ']' FROM delivered_log WHERE id=$LID"

echo
echo "=== [4] 再取建议 (不带 draft) → 应带 outreach_draft + draft_source=agent ==="
curl -s -X POST "$BASE" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -H "Mcp-Session-Id: $SID" -H "Authorization: Bearer $KEY" \
  -d "{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"vibe_outreach_advice\",\"arguments\":{\"lead_id\":$LID}}}" --max-time 60 \
  | grep -o '"outreach_draft":"[^"]*"\|"draft_source":"[a-z]*"' | head -3

echo
echo "=== [5] 任务书仍在 (agent 可据此重写) ==="
curl -s -X POST "$BASE" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -H "Mcp-Session-Id: $SID" -H "Authorization: Bearer $KEY" \
  -d "{\"jsonrpc\":\"2.0\",\"id\":4,\"method\":\"tools/call\",\"params\":{\"name\":\"vibe_outreach_advice\",\"arguments\":{\"lead_id\":$LID}}}" --max-time 60 \
  | grep -c 'What does your current setup look like' | sed 's/^/  任务书里含范例句数: /'
rm -f "$HDR" "$BODY"
