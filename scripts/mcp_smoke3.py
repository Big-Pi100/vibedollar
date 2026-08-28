"""vibe_reddit 单独测试 - 查看原始响应"""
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
    c = httpx.Client(timeout=120, headers=HDRS)
    r = c.post(BASE, json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{
        "protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"smoke3","version":"1.0"}}})
    sid = r.headers.get("Mcp-Session-Id")
    if sid: c.headers["Mcp-Session-Id"] = sid
    email = f"smoke3_{uuid.uuid4().hex[:8]}@test.com"
    r = c.post(BASE, json={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"vibe_register","arguments":{"email":email}}})
    reg = json.loads(parse(r.text)["result"]["content"][0]["text"])
    c.headers["Authorization"] = f"Bearer {reg['api_key']}"
    print(f"[注册] key={reg['api_key'][:16]}...")
    print("=== vibe_reddit (keywords='team wiki') ===")
    r = c.post(BASE, json={"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"vibe_reddit","arguments":{"keywords":"team wiki","max_results":5}}})
    print(f"HTTP {r.status_code}, 耗时 {r.elapsed.total_seconds():.1f}s")
    print(f"原始响应前500字: {r.text[:500]}")
    try:
        d = parse(r.text)
        t = d.get("result",{}).get("content",[{}])[0].get("text","")
        print(f"\n内容: {t[:800]}")
    except Exception as e:
        print(f"解析失败: {e}")

if __name__ == "__main__":
    main()
