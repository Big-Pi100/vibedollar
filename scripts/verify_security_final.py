"""公网验证 Gmail 别名归一化 + 验证码锁定"""
import json, httpx

BASE = "https://mcp.vibedollar.net/mcp"
c = httpx.Client(timeout=60, headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})

def parse(t):
    if t.strip().startswith("event:"):
        for l in t.splitlines():
            if l.startswith("data:"):
                return json.loads(l[5:].strip())
    return json.loads(t)

def call(name, args):
    r = c.post(BASE, json={"jsonrpc":"2.0","id":99,"method":"tools/call","params":{"name":name,"arguments":args}})
    d = parse(r.text)
    return d.get("result",{}).get("content",[{}])[0].get("text","")

r = c.post(BASE, json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{
    "protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"sec-verify","version":"1"}}})
sid = r.headers.get("Mcp-Session-Id")
if sid: c.headers["Mcp-Session-Id"] = sid

# 1. Gmail 别名查重：user.name+tag@gmail.com 与 username@gmail.com 应视为同一
print("=== ① Gmail 别名归一化（用测试邮箱验证查重）===")
t1 = call("vibe_register", {"email":"secuser.name+test@gmail.com"})
print(f"注册 secuser.name+test@gmail.com → {t1[:120]}")
t2 = call("vibe_register", {"email":"secusername@gmail.com"})
print(f"再注册 secusername@gmail.com → {t2[:150]}")

# 2. 验证码锁定：连续错误码（用同一 pending email）
print("\n=== ② 验证码失败锁定（连续 6 次错误码）===")
email = "secuser.name+test@gmail.com"
for i in range(1, 7):
    t = call("vibe_verify", {"email": email, "code": "000000"})
    print(f"  第{i}次错误码 → {t[:100]}")
print("=== DONE ===")
