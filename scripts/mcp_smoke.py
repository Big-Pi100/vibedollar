"""MCP 服务端到端 smoke test — 走公网隧道"""
import json, sys, uuid
import httpx

BASE = "https://mcp.vibedollar.net/mcp"
HDRS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}

def parse(resp_text: str):
    """解析 SSE 或 JSON 响应"""
    if resp_text.strip().startswith("event:"):
        for line in resp_text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
    return json.loads(resp_text)

def main():
    c = httpx.Client(timeout=30, headers=HDRS)
    # 1. initialize
    r = c.post(BASE, json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{
        "protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"smoke","version":"1.0"}}})
    sid = r.headers.get("Mcp-Session-Id") or r.headers.get("mcp-session-id")
    print(f"[1] initialize: HTTP {r.status_code}, session={sid}")
    if sid:
        c.headers["Mcp-Session-Id"] = sid
    # 2. tools/list
    r = c.post(BASE, json={"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}})
    data = parse(r.text)
    tools = [t["name"] for t in data.get("result",{}).get("tools",[])]
    print(f"[2] tools/list: {tools}")
    # 3. vibe_register 注册新 key
    email = f"smoketest_{uuid.uuid4().hex[:8]}@test.com"
    r = c.post(BASE, json={"jsonrpc":"2.0","id":3,"method":"tools/call","params":{
        "name":"vibe_register","arguments":{"email":email}}})
    data = parse(r.text)
    content = data.get("result",{}).get("content",[{}])
    reg_text = content[0].get("text","") if content else ""
    print(f"[3] vibe_register: {reg_text[:200]}")
    try:
        reg = json.loads(reg_text)
        api_key = reg.get("api_key","")
        print(f"    api_key={api_key[:20]}... tier={reg.get('tier')} credit={reg.get('credit_usd')}")
    except Exception:
        api_key = ""
    # 4. 带 key 调 vibe_balance
    if api_key:
        c.headers["Authorization"] = f"Bearer {api_key}"
        r = c.post(BASE, json={"jsonrpc":"2.0","id":4,"method":"tools/call","params":{
            "name":"vibe_balance","arguments":{}}})
        data = parse(r.text)
        content = data.get("result",{}).get("content",[{}])
        print(f"[4] vibe_balance: {content[0].get('text','')[:200] if content else ''}")
    print("\n=== DONE ===")

if __name__ == "__main__":
    main()
