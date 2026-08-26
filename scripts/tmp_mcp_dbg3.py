"""调试 vibe_leads 原始返回。"""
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
               "clientInfo": {"name": "dbg3", "version": "1.0"}}},
    timeout=30, headers=HDRS)
sid = r.headers.get("mcp-session-id")
p = {"jsonrpc": "2.0", "id": "2", "method": "tools/call",
     "params": {"name": "vibe_leads", "arguments": {"subscription_id": 180, "limit": 8}}}
resp = httpx.post(URL, json=p, timeout=30, headers={**HDRS, "Mcp-Session-Id": sid})
d = parse_sse(resp)
print(json.dumps(d, ensure_ascii=False, indent=1)[:1500])
