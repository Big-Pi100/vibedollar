#!/bin/bash
# P1 在线终验: 走真实 MCP 协议 (initialize → tools/list → tools/call) 调 vibe_sub_safety。
# 只读; 不打印任何 api_key。ASCII only。
set -u
PG="sudo -u postgres psql -d vibedollar -tA"
BASE="http://127.0.0.1:8769/mcp"
KEY=$($PG -c "SELECT api_key FROM api_keys WHERE account_kind IN ('test','internal') AND status='active' ORDER BY last_active_at DESC NULLS LAST LIMIT 1")
if [ -z "$KEY" ]; then echo "no usable api_key found"; exit 1; fi
echo "key_loaded=yes (len=${#KEY})"

HDR=$(mktemp); BODY=$(mktemp)
init='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"p1diag","version":"1"}}}'
curl -s -D "$HDR" -o "$BODY" -X POST "$BASE" \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d "$init" --max-time 20
SID=$(grep -i '^mcp-session-id:' "$HDR" | tr -d '\r' | awk '{print $2}')
echo "session=$([ -n "$SID" ] && echo yes || echo NO)"
grep -iE '^HTTP' "$HDR" | tr -d '\r'

curl -s -o /dev/null -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" \
  -H "Authorization: Bearer $KEY" \
  -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' --max-time 20

curl -s -o "$BODY" -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" \
  -H "Authorization: Bearer $KEY" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' --max-time 30
echo "tools_total=$(grep -o '"name":"[a-z_]*"' "$BODY" | sort -u | wc -l)"
echo "has_vibe_sub_safety=$(grep -c 'vibe_sub_safety' "$BODY")"

echo
echo "=== tools/call vibe_sub_safety(sub=ClaudeAI) ==="
curl -s -o "$BODY" -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" \
  -H "Authorization: Bearer $KEY" \
  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"vibe_sub_safety","arguments":{"sub":"ClaudeAI"}}}' --max-time 40
head -c 1500 "$BODY"; echo

echo
echo "=== tools/call 一个未抽过的 sub (应 known=false) ==="
curl -s -o "$BODY" -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" \
  -H "Authorization: Bearer $KEY" \
  -d '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"vibe_sub_safety","arguments":{"sub":"some_tiny_sub_xyz"}}}' --max-time 40
head -c 600 "$BODY"; echo

echo
echo "=== sub_safety 现状 (调度是否在自动抽) ==="
$PG -c "SELECT 'rows=' || count(*) || ' newest=' || coalesce(max(fetched_at)::text,'-') FROM sub_safety"
$PG -c "SELECT '  ' || sub || ' c_rate=' || coalesce(c_removal_rate::text,'-') || ' n=' || coalesce(c_sample_n::text,'-') || ' at=' || coalesce(fetched_at::text,'-') FROM sub_safety ORDER BY fetched_at DESC LIMIT 6"
echo "--- v3-backend 最近日志 ---"
sudo journalctl -u v3-backend -n 6 --no-pager 2>/dev/null | tail -4
rm -f "$HDR" "$BODY"
