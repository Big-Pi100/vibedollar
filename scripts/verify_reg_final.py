"""最终验证：真实注册 → 验证码发到真实 QQ 邮箱"""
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
    "protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"final-verify","version":"1"}}})
sid = r.headers.get("Mcp-Session-Id")
if sid: c.headers["Mcp-Session-Id"] = sid

email = "mr.bigpi100@qq.com"  # 真实邮箱
r = c.post(BASE, json={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{
    "name":"vibe_register","arguments":{"email":email}}})
d = parse(r.text)
t = d.get("result",{}).get("content",[{}])[0].get("text","")
print(f"vibe_register → {t[:250]}")
print("\n→ 请查看 mr.bigpi100@qq.com 收件箱的 [vibedollar] 注册验证码邮件，把 6 位验证码发给我完成激活")
