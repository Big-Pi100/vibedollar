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
def call(sid, tool, args):
    p = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "tools/call",
         "params": {"name": tool, "arguments": args}}
    return parse_sse(httpx.post(URL, json=p, timeout=30, headers={**HDRS, "Mcp-Session-Id": sid}))
r = httpx.post(URL, json={"jsonrpc": "2.0", "id": "1", "method": "initialize",
    "params": {"protocolVersion": "2025-03-26", "capabilities": {},
               "clientInfo": {"name": "v5", "version": "1.0"}}}, timeout=30, headers=HDRS)
sid = r.headers.get("mcp-session-id")
d = call(sid, "vibe_leads", {"subscription_id": 177, "limit": 5})
txt = d.get("result", {}).get("content", [{}])[0].get("text", "{}")
obj = json.loads(txt)
posts = obj.get("data", {}).get("posts", [])
print(f"sub177 领取 {len(posts)} 条 (R31b heat):")
for l in posts[:5]:
    print(f"  heat_score={l.get('heat_score')} heat_comments={l.get('heat_comments')} | [{l.get('score')}分] {(l.get('title') or '')[:45]}")
