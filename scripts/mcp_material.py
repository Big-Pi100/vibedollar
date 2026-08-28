"""素材拉取走公网 MCP — SSE 解析 (狗粮发现: 响应 text/event-stream)。"""
import httpx, json, uuid, re

URL = "https://mcp.vibedollar.net/mcp"
KEY = "vibedollar_mkt_01_" + "m" * 24
HDRS = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream"}


def parse_sse(resp) -> dict:
    """从 SSE body 取 JSON (data: 行)。"""
    for line in resp.text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    return {}


def call(sid, tool, args):
    p = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "tools/call",
         "params": {"name": tool, "arguments": args}}
    r = httpx.post(URL, json=p, timeout=30, headers={**HDRS, "Mcp-Session-Id": sid})
    return parse_sse(r)


r = httpx.post(URL, json={"jsonrpc": "2.0", "id": "1", "method": "initialize",
    "params": {"protocolVersion": "2025-03-26", "capabilities": {},
               "clientInfo": {"name": "material", "version": "1.0"}}},
    timeout=30, headers=HDRS)
sid = r.headers.get("mcp-session-id")
print("session:", sid[:10])

# 1) 订阅列表 — 找候选量大的 (素材选择)
d = call(sid, "vibe_list_subs", {})
subs = d.get("result", {}).get("content", [{}])[0].get("text", "{}")
data = json.loads(subs)
sub_list = data.get("data", {}).get("subscriptions", [])
print(f"\n订阅 {len(sub_list)} 个 (候选量 top 5):")
for s in sorted(sub_list, key=lambda x: -(x.get("new_leads") or 0))[:5]:
    print(f"  sub{s['id']} {s.get('product','')[:30]:32} 候选 {s.get('new_leads', 0)}")

# 2) 挑候选量最大的领取 (热度素材 — score 排序)
target = max(sub_list, key=lambda x: x.get("new_leads") or 0)
print(f"\n选素材: sub{target['id']} {target['product']} (候选 {target.get('new_leads')})")
d2 = call(sid, "vibe_leads", {"subscription_id": target["id"], "limit": 8})
leads = []
try:
    txt = d2.get("result", {}).get("content", [{}])[0].get("text", "{}")
    obj = json.loads(txt)
    leads = obj.get("leads") or obj.get("data", {}).get("leads") or []
    print(f"\nvibe_leads 领取 {len(leads)} 条 (score 排序):")
    for l in leads[:8]:
        print(f"  [{l.get('score')}分] {l.get('kw_type','')} | {(l.get('title') or '')[:60]}")
        print(f"     {l.get('url','')[:55]}")
except Exception as e:
    print("leads:", str(e)[:60], str(d2)[:200])
