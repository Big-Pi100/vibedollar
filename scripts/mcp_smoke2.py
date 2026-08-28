核心工具测试：vibe_knowledge (product_type + min_revenue) + vibe_reddit
import json, uuid, httpx

BASE = "https://mcp.vibedollar.net/mcp"
HDRS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}

def parse(resp_text: str):
    if resp_text.strip().startswith("event:"):
        for line in resp_text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
    return json.loads(resp_text)

def main():
    c = httpx.Client(timeout=60, headers=HDRS)
    r = c.post(BASE, json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{
        "protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"smoke2","version":"1.0"}}})
    sid = r.headers.get("Mcp-Session-Id")
    if sid: c.headers["Mcp-Session-Id"] = sid
    # 注册
    email = f"smoke2_{uuid.uuid4().hex[:8]}@test.com"
    r = c.post(BASE, json={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"vibe_register","arguments":{"email":email}}})
    reg = json.loads(parse(r.text)["result"]["content"][0]["text"])
    c.headers["Authorization"] = f"Bearer {reg['api_key']}"
    print(f"[注册] key={reg['api_key'][:16]}... tier={reg['tier']}")
    # vibe_knowledge
    print("\n=== vibe_knowledge (product_type=saas) ===")
    r = c.post(BASE, json={"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"vibe_knowledge","arguments":{"product_type":"saas","limit":5}}})
    d = parse(r.text)
    t = d.get("result",{}).get("content",[{}])[0].get("text","")
    print(t[:600] if t else json.dumps(d)[:400])
    # vibe_knowledge (min_revenue 维度, 合并自 vibe_cases)
    print("\n=== vibe_knowledge (min_revenue=10000) ===")
    r = c.post(BASE, json={"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"vibe_knowledge","arguments":{"min_revenue":10000,"limit":3}}})
    d = parse(r.text)
    t = d.get("result",{}).get("content",[{}])[0].get("text","")
    print(t[:400] if t else json.dumps(d)[:400])
    # vibe_reddit（核心：product 描述 → 需求论证报告）
    print("\n=== vibe_reddit (product='team wiki tool for small teams') ===")
    r = c.post(BASE, json={"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"vibe_reddit","arguments":{"product":"team wiki tool for small teams","max_results":5}}})
    d = parse(r.text)
    t = d.get("result",{}).get("content",[{}])[0].get("text","")
    print(t[:1000] if t else json.dumps(d)[:400])
    print("\n=== DONE ===")

if __name__ == "__main__":
    main()
