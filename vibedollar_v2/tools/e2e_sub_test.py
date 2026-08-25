#!/usr/bin/env python3
"""v2.2 订阅模式 E2E 测试 (HTTP 传输) — 订阅全流程验证。

用法: 先起服务 (python mcp_server.py http), 再 python tools/e2e_sub_test.py
流程: subscribe → 等后台产出 → vibe_leads 秒回 → list_subs → unsubscribe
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

BASE = "http://127.0.0.1:8769/mcp"  # v4 (2026-08-18): 服务已从 8770 改 8769
DB = "data/mcp_store.db"


def mcp_call(session_id, tool, args, api_key=""):
    headers = {"Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
    if session_id:
        headers["mcp-session-id"] = session_id
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    body = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": tool, "arguments": args}}
    with httpx.Client(timeout=320) as c:
        r = c.post(BASE, headers=headers, json=body)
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
                              "clientInfo": {"name": "e2e-sub", "version": "1"}}},
                   headers={"Content-Type": "application/json",
                            "Accept": "application/json, text/event-stream"})
        sid = r.headers.get("mcp-session-id")
    print(f"session: {sid[:12]}...")

    # 2. 注册 + 验证
    email = f"sub_{secrets.token_hex(4)}@vibedollar.test"
    mcp_call(sid, "vibe_register", {"email": email})
    db = db_conn()
    code = db.execute("SELECT code FROM verification_codes WHERE email=?", (email,)).fetchone()[0]
    ver = mcp_call(sid, "vibe_verify", {"email": email, "code": code})
    api_key = ver["api_key"]
    print(f"[verify] tier={ver.get('tier')} key={str(api_key)[:16]}...")

    # 3. vibe_subscribe
    product = "wiki software for small team"
    print(f"\n[subscribe] product={product}")
    sub = mcp_call(sid, "vibe_subscribe", {"product": product}, api_key)
    print(f"  → {sub}")
    sub_id = sub.get("subscription_id")
    if not sub_id:
        print("❌ 订阅创建失败, 退出")
        return

    # 4. 等后台管线产出 (轮询 lead_pool, 最多 180s)
    print(f"\n[等待] 后台管线运行中 (最多 180s)...")
    t0 = time.time()
    while time.time() - t0 < 180:
        db.row_factory = sqlite3.Row
        pool = db.execute(
            "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='new'", (sub_id,)).fetchone()[0]
        sub_row = db.execute(
            "SELECT last_run_at, last_run_n FROM product_subs WHERE id=?", (sub_id,)).fetchone()
        elapsed = time.time() - t0
        if pool > 0:
            print(f"  ✅ {elapsed:.0f}s: 池中 {pool} 条 new 线索!")
            break
        if sub_row and sub_row[0]:  # last_run_at 已设
            print(f"  {elapsed:.0f}s: 后台已完成 (last_run_n={sub_row[1]}), 池中 {pool} new")
            if pool == 0 and sub_row[1] == 0:
                print("  ⚠️ 后台跑完但 0 入池 (源波动/打分全低)")
                break
            if pool == 0:
                # 后台跑完了但 0 new — 可能全被排除
                break
        time.sleep(5)
    else:
        print(f"  ⏰ 180s 超时, 池中 {pool} 条")

    # 5. vibe_list_subs
    print(f"\n[list_subs]")
    ls = mcp_call(sid, "vibe_list_subs", {}, api_key)
    if isinstance(ls, dict) and ls.get("data"):
        for s in ls["data"]["subscriptions"]:
            print(f"  sub {s['id']}: {s['product'][:30]} | status={s['status']} "
                  f"| new={s['new_leads']} total={s['total_leads']} last_run={s['last_run_at']}")

    # 6. vibe_leads
    print(f"\n[leads] 领取订阅 {sub_id} 的线索...")
    leads = mcp_call(sid, "vibe_leads", {"subscription_id": sub_id, "limit": 10}, api_key)
    if isinstance(leads, dict) and leads.get("data"):
        posts = leads["data"].get("posts", [])
        print(f"  领取 {len(posts)} 条 | {leads['data'].get('source_status')} | {leads['data'].get('source_detail', '')}")
        for p in posts[:5]:
            print(f"    {p['subreddit']:14} [{p['score']}] {p['title'][:40]}")

        # 7. 再领一次 (应该 0 new)
        print(f"\n[leads-2] 再领一次 (应 0 new)...")
        leads2 = mcp_call(sid, "vibe_leads", {"subscription_id": sub_id, "limit": 10}, api_key)
        if isinstance(leads2, dict) and leads2.get("data"):
            print(f"  领取 {len(leads2['data'].get('posts', []))} 条 | {leads2['data'].get('source_status')}")
    else:
        print(f"  → {leads}")

    # 8. vibe_balance (验证配额扣减)
    print(f"\n[balance] 验证配额扣减...")
    bal = mcp_call(sid, "vibe_balance", {}, api_key)
    print(f"  → tier={bal.get('tier')} delivered={bal.get('delivered_count')} quota={bal.get('quota')}")

    # 9. vibe_unsubscribe
    print(f"\n[unsubscribe] 取消订阅 {sub_id}")
    uns = mcp_call(sid, "vibe_unsubscribe", {"subscription_id": sub_id}, api_key)
    print(f"  → {uns}")

    # 10. 验证取消后状态
    ls2 = mcp_call(sid, "vibe_list_subs", {}, api_key)
    if isinstance(ls2, dict) and ls2.get("data"):
        for s in ls2["data"]["subscriptions"]:
            print(f"  sub {s['id']}: status={s['status']} (应 cancelled)")

    db.close()
    print("\n✅ 订阅 E2E 完成")


if __name__ == "__main__":
    main()
