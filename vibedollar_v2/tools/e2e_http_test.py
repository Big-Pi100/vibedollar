#!/usr/bin/env python3
"""v2 MCP 端到端测试 (HTTP 传输, 同生产路径) — 全工具面验证。

用法: 先起服务 (python mcp_server.py http), 再 python tools/e2e_http_test.py
"""
import json
import sys as _sys
import os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from vibedollar_v2.pipeline.db import db_conn  # 2026-08-25 PG 适配 (VIBEDOLLAR_DB_MODE)
import os
import secrets
import sqlite3
import time
import httpx

BASE = "http://127.0.0.1:8770/mcp"
KEY = os.getenv("E2E_KEY", "")


def mcp_call(session_id: str, tool: str, args: dict, api_key: str = ""):
    headers = {"Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
    if session_id:
        headers["mcp-session-id"] = session_id
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    body = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": tool, "arguments": args}}
    with httpx.Client(timeout=320) as c:  # v3.1: 320s (产品管线 M3+M-sub 60s + 搜索 40s + 打分)
        r = c.post(BASE, headers=headers, json=body)
        # 解析 SSE (跳过 ping 事件 — 只取有 result 的 message)
        for line in r.text.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                try:
                    msg = json.loads(line[5:])
                except Exception:
                    continue
                result = msg.get("result", {})
                content = result.get("content", [{}])
                if content and content[0].get("type") == "text":
                    try:
                        return json.loads(content[0]["text"])
                    except Exception:
                        return content[0]["text"]
                return msg
    return None


def main():
    # 1. initialize
    with httpx.Client(timeout=60) as c:
        r = c.post(BASE, json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                              "clientInfo": {"name": "e2e", "version": "1"}}},
                   headers={"Content-Type": "application/json",
                            "Accept": "application/json, text/event-stream"})
        sid = r.headers.get("mcp-session-id")
    print(f"session: {sid[:12]}...")

    # 2. 注册
    email = f"e2e_{secrets.token_hex(4)}@vibedollar.test"
    print("[register]", mcp_call(sid, "vibe_register", {"email": email}))

    # 3. 验证 (从 DB 拿码)
    db = db_conn()
    code = db.execute("SELECT code FROM verification_codes WHERE email=?",
                      (email,)).fetchone()[0]
    ver = mcp_call(sid, "vibe_verify", {"email": email, "code": code})
    api_key = ver["api_key"] if isinstance(ver, dict) else ver.get("api_key")
    print(f"[verify] tier={ver.get('tier')} key={str(api_key)[:16]}...")

    # 4. 余额
    print("[balance]", mcp_call(sid, "vibe_balance", {}, api_key))

    # 5. vibe_reddit 管线
    print("[reddit] 跑管线 (M3→M-sub→搜索→打分, 可能 60s)...")
    t0 = time.time()
    red = mcp_call(sid, "vibe_reddit",
                   {"product": "wiki software for small team", "max_results": 3}, api_key)
    print(f"[reddit] {time.time()-t0:.0f}s")
    if isinstance(red, dict) and red.get("data"):
        posts = red["data"].get("posts", [])
        print(f"  {len(posts)} 条 | {red['data'].get('source_status')}")
        for p in posts[:3]:
            print(f"    {p['subreddit']:14} [{p['score']}] {p['title'][:40]}")

        # 6. vibe_delivered
        dl = mcp_call(sid, "vibe_delivered", {"limit": 5}, api_key)
        delivered = dl["data"]["delivered"] if isinstance(dl, dict) else []
        print(f"[delivered] total={dl['data']['total'] if isinstance(dl, dict) else '?'}")

        # 7. mark_leads + get_delivered
        if delivered:
            lid = delivered[0]["id"]
            print("[mark_leads]", mcp_call(sid, "vibe_mark_leads",
                                           {"lead_ids": [lid], "outcome": "valid"}, api_key))
            g1 = mcp_call(sid, "vibe_get_delivered", {"lead_id": lid}, api_key)
            g2 = mcp_call(sid, "vibe_get_delivered", {"lead_id": lid}, api_key)
            if isinstance(g1, dict) and isinstance(g2, dict):
                print(f"[get_delivered] revisit {g1['data']['revisit_count']}"
                      f"→{g2['data']['revisit_count']} (应+1)")
                print(f"[get_delivered] outcome={g1['data']['outcome']}")

    print("\n✅ E2E 完成")


if __name__ == "__main__":
    main()
