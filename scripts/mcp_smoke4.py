"""vibe_reddit 多关键词测试 - 排查空结果原因"""
import json, uuid, httpx

BASE = "https://mcp.vibedollar.net/mcp"
HDRS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}

def parse(resp_text: str):
    if resp_text.strip().startswith("event:"):
        for line in resp_text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
    return json.loads(resp_text)

def call_tool(c, req_id, name, args):
    r = c.post(BASE, json={"jsonrpc":"2.0","id":req_id,"method":"tools/call","params":{"name":name,"arguments":args}})
    try:
        d = parse(r.text)
        return d.get("result",{}).get("content",[{}])[0].get("text","")
    except Exception:
        return f"PARSE_FAIL: {r.text[:200]}"

def main():
    c = httpx.Client(timeout=120, headers=HDRS)
    r = c.post(BASE, json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{
        "protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"smoke4","version":"1.0"}}})
    sid = r.headers.get("Mcp-Session-Id")
    if sid: c.headers["Mcp-Session-Id"] = sid
    email = f"smoke4_{uuid.uuid4().hex[:8]}@test.com"
    r = c.post(BASE, json={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"vibe_register","arguments":{"email":email}}})
    reg = json.loads(parse(r.text)["result"]["content"][0]["text"])
    c.headers["Authorization"] = f"Bearer {reg['api_key']}"
    print(f"[注册] key={reg['api_key'][:16]}...")
    tests = [
        ("keywords", "saas pricing"),
        ("keywords", "indie hacker"),
        ("product", "todo app for freelancers"),
        ("keywords", "customer feedback"),
    ]
    for i, (k, v) in enumerate(tests):
        print(f"\n=== vibe_reddit {k}='{v}' ===")
        t = call_tool(c, 10+i, "vibe_reddit", {k: v, "max_results": 3})
        try:
            d = json.loads(t)
            posts = d.get("data",{}).get("posts",[])
            verdict = d.get("data",{}).get("report",{}).get("verdict",{}).get("level","?")
            summary = d.get("data",{}).get("report",{}).get("summary","")
            print(f"  posts={len(posts)} verdict={verdict} | {summary[:100]}")
            if posts:
                p = posts[0]
                print(f"  示例: {p.get('title','')[:60]} (r/{p.get('subreddit','')})")
        except Exception as e:
            print(f"  解析失败: {e} | {t[:200]}")
    print("\n=== DONE ===")

if __name__ == "__main__":
    main()
