import httpx, json, uuid
URL = "https://mcp.vibedollar.net/mcp"
KEY = "vibedollar_mkt_01_" + "m" * 24
def call(sid, tool, args):
    p = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "tools/call",
         "params": {"name": tool, "arguments": args}}
    return httpx.post(URL, json=p, timeout=30, headers={"Authorization": f"Bearer {KEY}",
        "Mcp-Session-Id": sid, "Content-Type": "application/json"})
r = httpx.post(URL, json={"jsonrpc": "2.0", "id": "1", "method": "initialize",
    "params": {"protocolVersion": "2025-03-26", "capabilities": {},
               "clientInfo": {"name": "dbg", "version": "1.0"}}}, timeout=30,
    headers={"Content-Type": "application/json"})
sid = r.headers.get("mcp-session-id")
print("session:", sid[:10])
r1 = call(sid, "vibe_list_subs", {})
print("list_subs status:", r1.status_code)
print("list_subs body:", r1.text[:400])
r2 = call(sid, "vibe_leads", {"sub_id": 151, "fetch_n": 5})
print("\nleads status:", r2.status_code)
print("leads body:", r2.text[:500])
