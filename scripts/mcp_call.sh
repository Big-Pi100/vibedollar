#!/bin/bash
# MCP 工具调用封装 — usage: mcp_call.sh <tool_name> '<json_args>'
# 自动 initialize 拿 session 再调用（串行，避免 400）
KEY="${VIBE_KEY:-}"
ENDPOINT="https://mcp.vibedollar.net/mcp"
TOOL="$1"
ARGS="${2:-{}}"

if [ -z "$KEY" ]; then
  echo "ERROR: 设置 VIBE_KEY 环境变量" >&2
  exit 2
fi

# 1. initialize
INIT=$(curl -s -i -m 20 -X POST "$ENDPOINT" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"probe","version":"1.0"}}}')
SESSION=$(echo "$INIT" | grep -i '^mcp-session-id:' | tr -d '\r' | awk '{print $2}')

# 2. tools/call
RESP=$(curl -s -m 30 -X POST "$ENDPOINT" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "Authorization: Bearer $KEY" \
  -H "Mcp-Session-Id: $SESSION" \
  -d "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/call\",\"params\":{\"name\":\"$TOOL\",\"arguments\":$ARGS}}")

# 3. 提取 result content text
echo "$RESP" | python -c "
import sys, json, re
raw = sys.stdin.read()
# 提取 data: 行的 JSON
m = re.search(r'data: (\{.*\})', raw, re.S)
if not m:
    print('RAW:', raw[:500])
    sys.exit(1)
msg = json.loads(m.group(1))
res = msg.get('result', {})
if res.get('isError'):
    print('TOOL_ERROR:', res.get('content'))
    sys.exit(1)
content = res.get('content', [])
for c in content:
    if c.get('type') == 'text':
        print(c['text'])
        break
else:
    print('NO_TEXT_CONTENT:', json.dumps(res)[:500])
"
