"""复测 vibe_reddit 上游状态"""
import json, uuid, httpx

BASE = "https://mcp.vibedollar.net/mcp"
c = httpx.Client(timeout=120, headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})

def parse(t):
    if t.strip().startswith("event:"):
        for l in t.splitlines():
            if l.startswith("data:"):
                return json.loads(l[5:].strip())
    return json.loads(t)

def main():
    r = c.post(BASE, json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{
        "protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"re-test","version":"1"}}})
    sid = r.headers.get("Mcp-Session-Id")
    if sid: c.headers["Mcp-Session-Id"] = sid
    r = c.post(BASE, json={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{
        "name":"vibe_register","arguments":{"email":f"re_{uuid.uuid4().hex[:8]}@t.com"}}})
    d = parse(r.text)
    if "result" not in d:
        print("注册失败:", r.text[:300]); return
    reg = json.loads(d["result"]["content"][0]["text"])
    c.headers["Authorization"] = f"Bearer {reg['api_key']}"
    r = c.post(BASE, json={"jsonrpc":"2.0","id":3,"method":"tools/call","params":{
        "name":"vibe_reddit","arguments":{"keywords":"saas pricing","max_results":3}}})
    d = parse(r.text)
    t = d.get("result",{}).get("content",[{}])[0].get("text","")
    data = json.loads(t)
    posts = data.get("data",{}).get("posts",[])
    rep = data.get("data",{}).get("report",{})
    print("posts:", len(posts), "| verdict:", rep.get("verdict",{}).get("level"))
    print("summary:", rep.get("summary","")[:120])
    if posts:
        print("示例:", posts[0].get("title","")[:60])

if __name__ == "__main__":
    main()
