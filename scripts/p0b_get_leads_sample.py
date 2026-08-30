"""P0b PoC: 从 mkt 订阅拿真实候选帖样本 (vibe_leads — 公网 MCP 只读)。"""
import json
import re
import urllib.request

MCP = "https://mcp.vibedollar.net/mcp"
KEY = "vibedollar_mkt_01_" + "m" * 24
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def call(method, params):
    def _post(body, session=None):
        req = urllib.request.Request(MCP, data=json.dumps(body).encode(), method="POST")
        req.add_header("User-Agent", UA)
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json, text/event-stream")
        req.add_header("Authorization", "Bearer " + KEY)
        if session:
            req.add_header("Mcp-Session-Id", session)
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.headers.get("mcp-session-id") or "", r.read().decode()

    sid, _ = _post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                               "clientInfo": {"name": "p0b-probe", "version": "1.0"}}})
    _, txt = _post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": method, "arguments": params}}, session=sid)
    m = re.search(r"data: (\{.*\})\s*$", txt, re.S)
    if not m:
        return {"raw": txt[:300]}
    msg = json.loads(m.group(1))
    res = msg.get("result", {})
    if res.get("isError"):
        return {"error": str(res.get("content"))}
    for c in res.get("content", []):
        if c.get("type") == "text":
            return json.loads(c["text"])
    return res


# 订阅 293 (Kommodo) + 282 (Netcore) 领候选
for sub_id in (282, 291):
    print(f"=== vibe_leads sub={sub_id} ===")
    r = call("vibe_leads", {"subscription_id": sub_id, "limit": 5})
    if "error" in r:
        print("  ERROR:", str(r["error"])[:200])
        continue
    data = r.get("data") or r
    # 尝试多种返回结构
    leads = data.get("leads") or data.get("candidates") or (data if isinstance(data, list) else [])
    if isinstance(leads, dict):
        leads = leads.get("leads") or []
    print(f"  leads count: {len(leads) if isinstance(leads, list) else '?'}")
    for l in (leads or [])[:5]:
        if isinstance(l, dict):
            pid = l.get("post_id") or l.get("id") or ""
            print(f"  - post_id={pid} title={str(l.get('title'))[:50]} "
                  f"author={l.get('author')} sub={l.get('subreddit')} "
                  f"url={str(l.get('url'))[:80]}")
        else:
            print("  -", str(l)[:100])
