"""查 vibe_leads 工具参数 schema (MCP tools/list)。"""
import httpx, json, uuid
URL = "https://mcp.vibedollar.net/mcp"
KEY = "vibedollar_mkt_01_" + "m" * 24
HDRS = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream"}

def parse_sse(resp):
    for line in resp.text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    return {}

r = httpx.post(URL, json={"jsonrpc": "2.0", "id": "1", "method": "initialize",
    "params": {"protocolVersion": "2025-03-26", "capabilities": {},
               "clientInfo": {"name": "schema", "version": "1.0"}}},
    timeout=30, headers=HDRS)
sid = r.headers.get("mcp-session-id")
p = {"jsonrpc": "2.0", "id": "2", "method": "tools/list", "params": {}}
resp = httpx.post(URL, json=p, timeout=30, headers={**HDRS, "Mcp-Session-Id": sid})
d = parse_sse(resp)
tools = d.get("result", {}).get("tools", [])
print(f"工具 {len(tools)} 个:")
for t in tools:
    print(f"  {t['name']}: {json.dumps(t.get('inputSchema', {}).get('properties', {}))[:120]}")
