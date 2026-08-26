"""样板文素材拉取: MCP 选品 (vibe_list_subs) + 领取热度素材 (vibe_leads)。

流程: 营销账号 → list_subs 看候选量 top → 选产品 → leads 领取
(heat 字段 R31b 验证) → 输出素材质量供定文章角度。
"""
import httpx
import json
import sys
import uuid

URL = "https://mcp.vibedollar.net/mcp"
KEY = "vibedollar_mkt_01_" + "m" * 24
HDRS = {
    "Authorization": f"Bearer {KEY}",
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}


def parse_sse(resp):
    for line in resp.text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    return {}


def call(sid, tool, args):
    p = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "tools/call",
         "params": {"name": tool, "arguments": args}}
    return parse_sse(httpx.post(URL, json=p, timeout=30,
                                headers={**HDRS, "Mcp-Session-Id": sid}))


def main():
    r = httpx.post(URL, json={"jsonrpc": "2.0", "id": "1", "method": "initialize",
                              "params": {"protocolVersion": "2025-03-26",
                                         "capabilities": {},
                                         "clientInfo": {"name": "material", "version": "1.0"}}},
                   timeout=30, headers=HDRS)
    sid = r.headers.get("mcp-session-id")
    if not sid:
        print("会话失败"); sys.exit(1)
    print("✅ session:", sid[:10])

    # 1) list_subs — 候选量 top
    d = call(sid, "vibe_list_subs", {})
    txt = d.get("result", {}).get("content", [{}])[0].get("text", "{}")
    data = json.loads(txt)
    d2 = data.get("data", {})
    subs = d2.get("subscriptions") or data.get("subscriptions") or []
    print(f"\n=== 营销订阅候选量 top 12 (共 {len(subs)}) ===")
    def get(s, *keys):
        for k in keys:
            if k in s:
                return s[k]
        return None
    # 找候选字段名
    if subs:
        print("  字段:", [k for k in subs[0].keys()])
    ranked = []
    for s in subs:
        cand = get(s, "new_leads", "candidates", "candidate_count", "total", "n_candidates")
        if cand is None:
            cand = 0
        ranked.append((int(cand), s.get("id"), s.get("product", "")[:35]))
    for cand, sid_, prod in sorted(ranked, reverse=True)[:12]:
        print(f"  sub{sid_} 候选 {cand:6} | {prod}")

    # 2) 选 top 2-3 个 (候选 > 300) 领取看 heat
    picks = [x for x in sorted(ranked, reverse=True) if x[0] > 300][:3]
    if not picks:
        picks = sorted(ranked, reverse=True)[:3]
    print(f"\n=== 领取 {len(picks)} 个产品素材 (heat 验证) ===")
    for cand, sid_, prod in picks:
        d2 = call(sid, "vibe_leads", {"subscription_id": sid_, "limit": 6})
        txt2 = d2.get("result", {}).get("content", [{}])[0].get("text", "{}")
        try:
            obj = json.loads(txt2)
            objd = obj.get("data", {})
            posts = objd.get("posts") or obj.get("posts") or []
        except Exception:
            print(f"  sub{sid_} 解析失败: {str(d2)[:100]}")
            continue
        print(f"\n  【sub{sid_} {prod[:30]}】候选 {cand} → 领 {len(posts)} 条:")
        for l in posts:
            heat = f"❤{l.get('heat_score', 0)} 💬{l.get('heat_comments', 0)}"
            print(f"    [{l.get('score')}分 {heat}] {l.get('kw_type','')} | {(l.get('title') or '')[:58]}")


if __name__ == "__main__":
    main()
