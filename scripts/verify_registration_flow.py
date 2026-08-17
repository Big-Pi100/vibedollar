"""端到端验证两步注册（pending → 发码 → verify）"""
import json, uuid, httpx

BASE = "https://mcp.vibedollar.net/mcp"
c = httpx.Client(timeout=60, headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})

def parse(t):
    if t.strip().startswith("event:"):
        for l in t.splitlines():
            if l.startswith("data:"):
                return json.loads(l[5:].strip())
    return json.loads(t)

def main():
    r = c.post(BASE, json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{
        "protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"verify-test","version":"1"}}})
    sid = r.headers.get("Mcp-Session-Id")
    if sid: c.headers["Mcp-Session-Id"] = sid

    email = f"vdtest_{uuid.uuid4().hex[:8]}@qq.com"  # 测试邮箱（收不到验证码也验证流程）
    # 1. 注册（应返回 pending）
    r = c.post(BASE, json={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{
        "name":"vibe_register","arguments":{"email":email}}})
    d = parse(r.text)
    t = d.get("result",{}).get("content",[{}])[0].get("text","")
    print(f"[1] vibe_register → {t[:200]}")
    # 2. 重复注册同 email（应返回 pending 或 already registered，不发新 key）
    r = c.post(BASE, json={"jsonrpc":"2.0","id":3,"method":"tools/call","params":{
        "name":"vibe_register","arguments":{"email":email}}})
    d = parse(r.text)
    t = d.get("result",{}).get("content",[{}])[0].get("text","")
    print(f"[2] 重复注册 → {t[:200]}")
    # 3. 错误验证码（应拒绝）
    r = c.post(BASE, json={"jsonrpc":"2.0","id":4,"method":"tools/call","params":{
        "name":"vibe_verify","arguments":{"email":email,"code":"000000"}}})
    d = parse(r.text)
    t = d.get("result",{}).get("content",[{}])[0].get("text","")
    print(f"[3] 错误码 verify → {t[:150]}")
    print(f"\n测试邮箱: {email}")
    print("→ 请在 qq 邮箱（mr.bigpi100@qq.com 收件箱）查收 [vibedollar] 注册验证码邮件，把验证码告诉我完成激活验证")
    print("=== DONE ===")

if __name__ == "__main__":
    main()
