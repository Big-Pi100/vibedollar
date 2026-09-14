#!/bin/bash
# P2 后端部署 + 重启 mcp-server + 单测/在线测试 + 真实 MCP 协议调用
set -uo pipefail
TS=$(date +%Y%m%d_%H%M%S)
BK=/opt/vibedollar/backup/pre_p2_$TS
PY=/opt/vibedollar/venv/bin/python
PG="sudo -u postgres psql -d vibedollar -tA"
FILES="vibedollar_v2/pipeline/outreach_advice.py vibedollar_v2/mcp_server.py _tools/test_outreach_advice.py"

echo "=== [0] 重启前状态 ==="
$PG -c "SELECT 'lock_waiters=' || count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"

echo
echo "=== [1] 备份 + 部署 + 双端 md5 + compile ==="
sudo mkdir -p "$BK" || exit 1
cd /opt/vibedollar
for f in $FILES; do
  b=$(basename "$f")
  [ -f "/opt/vibedollar/$f" ] && sudo cp "/opt/vibedollar/$f" "$BK/$b"
  [ -f "/tmp/$b" ] || { echo "  ✗ /tmp/$b 缺失"; exit 1; }
  sudo cp "/tmp/$b" "/opt/vibedollar/$f" || exit 1
  m1=$(md5sum "/tmp/$b" | cut -d' ' -f1); m2=$(md5sum "/opt/vibedollar/$f" | cut -d' ' -f1)
  if [ "$m1" = "$m2" ]; then echo "  OK   $b  $m1"; else echo "  MISMATCH $b"; exit 1; fi
done
sudo chmod 644 /opt/vibedollar/_tools/test_outreach_advice.py
$PY -m py_compile $FILES && echo "  remote compile OK" || { echo "  COMPILE FAILED"; exit 1; }

echo
echo "=== [2] 单测 (纯函数, 无需 DB) ==="
$PY _tools/test_outreach_advice.py 2>&1 | tail -30

echo
echo "=== [3] 重启 mcp-server (只它 import 了新模块) ==="
sudo systemctl restart mcp-server && echo "  ok"
sleep 4
printf "  mcp-server=%s  port=%s\n" "$(systemctl is-active mcp-server)" "$(ss -ltn 2>/dev/null | grep -c 8769)"

echo
echo "=== [4] 在线测试 (真实线索 + 归属校验) ==="
PYTHONPATH=/opt/vibedollar $PY _tools/test_outreach_advice.py --live 2>&1 | tail -28

echo
echo "=== [5] 真实 MCP 协议: tools/call vibe_outreach_advice ==="
KEY=$($PG -c "SELECT api_key FROM api_keys WHERE account_kind IN ('test','internal') AND status='active' ORDER BY last_active_at DESC NULLS LAST LIMIT 1")
LID=$($PG -c "SELECT d.id FROM delivered_log d WHERE d.api_key='$KEY' ORDER BY d.id DESC LIMIT 1")
echo "  key_loaded=yes  delivered_id=$LID"
HDR=$(mktemp); BODY=$(mktemp)
BASE="http://127.0.0.1:8769/mcp"
curl -s -D "$HDR" -o "$BODY" -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"p2diag","version":"1"}}}' --max-time 20
SID=$(grep -i '^mcp-session-id:' "$HDR" | tr -d '\r' | awk '{print $2}')
curl -s -o /dev/null -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" \
  -H "Authorization: Bearer $KEY" -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' --max-time 20
curl -s -o "$BODY" -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" \
  -H "Authorization: Bearer $KEY" -d '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' --max-time 30
echo "  tools_total=$(grep -o '"name":"[a-z_]*"' "$BODY" | sort -u | wc -l)  has_advice=$(grep -c vibe_outreach_advice "$BODY")"
curl -s -o "$BODY" -X POST "$BASE" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' -H "Mcp-Session-Id: $SID" \
  -H "Authorization: Bearer $KEY" \
  -d "{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"vibe_outreach_advice\",\"arguments\":{\"lead_id\":$LID}}}" --max-time 40
head -c 1400 "$BODY"; echo
rm -f "$HDR" "$BODY"
echo
echo "  备份: $BK"
