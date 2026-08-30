"""遍历 mkt_01~10 找 Kommodo 订阅（只读 vibe_list_subs——公网 MCP）。"""
import json
import re
import urllib.request

MCP = "https://mcp.vibedollar.net/mcp"


def call(key, method, params):
    """initialize + tools/call, 返回解析后的 result content text。"""
    def _post(body, session=None):
        data = json.dumps(body).encode()
        req = urllib.request.Request(MCP, data=data, method="POST")
        req.add_header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json, text/event-stream")
        if key:
            req.add_header("Authorization", "Bearer " + key)
        if session:
            req.add_header("Mcp-Session-Id", session)
        with urllib.request.urlopen(req, timeout=30) as r:
            body_txt = r.read().decode()
            sid = r.headers.get("mcp-session-id") or ""
            return sid, body_txt

    sid, txt = _post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                      "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                 "clientInfo": {"name": "probe", "version": "1.0"}}})
    _, txt = _post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": method, "arguments": params}}, session=sid)
    # 解析 SSE data: 行
    m = re.search(r"data: (\{.*\})\s*$", txt, re.S)
    if not m:
        return None
    msg = json.loads(m.group(1))
    res = msg.get("result", {})
    if res.get("isError"):
        return {"error": str(res.get("content"))}
    for c in res.get("content", []):
        if c.get("type") == "text":
            return json.loads(c["text"])
    return None


KEYS = [f"vibedollar_mkt_{i:02d}_" + "m" * 24 for i in range(1, 11)]
for k in KEYS:
    try:
        data = call(k, "vibe_list_subs", {})
        if not data:
            print(f"[{k[:24]}...] no data")
            continue
        subs = (data.get("data") or {}).get("subscriptions") or []
        active = [s for s in subs if s.get("status") == "active"]
        for s in subs:
            prod = s.get("product", "")
            if re.search(r"kommodo|komododeck", prod, re.I):
                print(f"FOUND [{k[:24]}...] id={s.get('id')} status={s.get('status')}")
                print(f"  product: {prod[:220]}")
                print(f"  leads: total={s.get('total_leads')} new={s.get('new_leads')}")
        print(f"[{k[:24]}...] active={len(active)} total={len(subs)}")
    except Exception as e:
        print(f"[{k[:24]}...] ERROR: {e}")
