"""修正 Kommodo 订阅描述 — 退订错误 Deck 订阅(290) + 重订官网实证(录屏) — 公网 MCP。
   2026-08-30 官网确认规则: 订阅描述 = 官网/案例库实证 (kommodo.ai = AI Screen Recorder)。"""
import json
import re
import urllib.request

MCP = "https://mcp.vibedollar.net/mcp"
KEY = "vibedollar_mkt_08_" + "m" * 24
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def call(method, params):
    def _post(body, session=None):
        data = json.dumps(body).encode()
        req = urllib.request.Request(MCP, data=data, method="POST")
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
                               "clientInfo": {"name": "fix-sub", "version": "1.0"}}})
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


# ① 退订错误 Deck 订阅 (290)
print("=== ① 退订 id=290 (Deck 错误描述) ===")
r1 = call("vibe_unsubscribe", {"subscription_id": 290})
print(json.dumps(r1, ensure_ascii=False)[:300])

# ② 重订官网实证描述 (录屏 — kommodo.ai)
NEW_DESC = ("Kommodo (kommodo.ai) is an AI screen recorder: unlimited recording, "
            "AI transcription, and auto-generated step-by-step guides and SOPs. "
            "Target users: teams that document workflows, create tutorials, and build SOPs.")
print("=== ② 重新订阅 (录屏描述) ===")
r2 = call("vibe_subscribe", {"product": NEW_DESC})
print(json.dumps(r2, ensure_ascii=False)[:400])

# ③ 确认
print("=== ③ vibe_list_subs 确认 ===")
r3 = call("vibe_list_subs", {})
for s in (r3.get("data") or {}).get("subscriptions") or []:
    if "ommodo" in s.get("product", ""):
        print(f"  id={s.get('id')} status={s.get('status')}")
        print(f"  product: {s.get('product')[:200]}")
