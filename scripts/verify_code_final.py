"""最终验证：用真实验证码完成 vibe_verify 激活"""
import json, httpx

BASE = "https://mcp.vibedollar.net/mcp"
c = httpx.Client(timeout=60, headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})

def parse(t):
    if t.strip().startswith("event:"):
        for l in t.splitlines():
            if l.startswith("data:"):
                return json.loads(l[5:].strip())
    return json.loads(t)

r = c.post(BASE, json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{
    "protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"verify-code","version":"1"}}})
sid = r.headers.get("Mcp-Session-Id")
if sid: c.headers["Mcp-Session-Id"] = sid

email = "mr.bigpi100@qq.com"
code = "967172"
r = c.post(BASE, json={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{
    "name":"vibe_verify","arguments":{"email":email,"code":code}}})
d = parse(r.text)
t = d.get("result",{}).get("content",[{}])[0].get("text","")
print(f"vibe_verify → {t[:300]}")

# 如果成功，用拿到的 key 调 vibe_balance 确认
try:
    reg = json.loads(t)
    if reg.get("ok"):
        api_key = reg.get("api_key","")
        print(f"\n=== 激活成功！验证 balance ===")
        c.headers["Authorization"] = f"Bearer {api_key}"
        r = c.post(BASE, json={"jsonrpc":"2.0","id":3,"method":"tools/call","params":{
            "name":"vibe_balance","arguments":{}}})
        d = parse(r.text)
        bt = d.get("result",{}).get("content",[{}])[0].get("text","")
        print(f"vibe_balance → {bt[:300]}")
        # 再验证重复 verify（防重放）
        r = c.post(BASE, json={"jsonrpc":"2.0","id":4,"method":"tools/call","params":{
            "name":"vibe_verify","arguments":{"email":email,"code":code}}})
        d = parse(r.text)
        rt = d.get("result",{}).get("content",[{}])[0].get("text","")
        print(f"\n重复 verify（防重放）→ {rt[:150]}")
except Exception as e:
    print(f"解析失败: {e}")
