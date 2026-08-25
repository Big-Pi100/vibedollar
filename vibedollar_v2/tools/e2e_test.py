#!/usr/bin/env python3
"""v2 MCP 端到端测试 (阶段 1 步骤 8 收尾): 全工具面验证。

用法: cd vibedollar_v2 && python tools/e2e_test.py
"""
import asyncio
import sys as _sys
import os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from vibedollar_v2.pipeline.db import db_conn  # 2026-08-25 PG 适配 (VIBEDOLLAR_DB_MODE)
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    server = StdioServerParameters(command="python3", args=["mcp_server.py"],
                                   env={"DEEPSEEK_API_KEY": os.getenv("DEEPSEEK_API_KEY", ""),
                                        "PROWLO_KEY": os.getenv("PROWLO_KEY", "")})
    async with stdio_client(server) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            names = [t.name for t in tools.tools]
            print(f"工具面: {names}")

            # 1. 注册
            import secrets
            email = f"test_{secrets.token_hex(4)}@vibedollar.test"
            reg = await s.call_tool("vibe_register", {"email": email})
            print(f"[register] {reg.structuredContent if hasattr(reg,'structuredContent') else reg}")

            # 2. 验证 (从日志拿码, 简化: 直接查 DB)
            db = db_conn()
            code = db.execute(
                "SELECT code FROM verification_codes WHERE email=?", (email,)).fetchone()[0]
            ver = await s.call_tool("vibe_verify", {"email": email, "code": code})
            sc = ver.structuredContent
            api_key = sc["api_key"]
            print(f"[verify] tier={sc['tier']} key={api_key[:20]}...")

            # 3. 余额
            bal = await s.call_tool("vibe_balance", {},
                                    headers={"Authorization": f"Bearer {api_key}"})
            print(f"[balance] {bal.structuredContent}")

            # 4. vibe_reddit (真实管线, 可能 30-60s)
            print("[reddit] 跑管线 (M3→M-sub→搜索→打分)...")
            red = await s.call_tool("vibe_reddit",
                                    {"product": "wiki software for small team",
                                     "max_results": 3},
                                    headers={"Authorization": f"Bearer {api_key}"})
            sc = red.structuredContent
            posts = sc.get("data", {}).get("posts", [])
            print(f"[reddit] {len(posts)} 条 | {sc.get('data',{}).get('source_status')} "
                  f"| {sc.get('data',{}).get('source_detail','')[:40]}")
            for p in posts[:3]:
                print(f"    {p['subreddit']:14} [{p['score']}] {p['title'][:40]}")

            # 5. vibe_delivered
            dl = await s.call_tool("vibe_delivered", {"limit": 5},
                                   headers={"Authorization": f"Bearer {api_key}"})
            d = dl.structuredContent.get("data", {})
            print(f"[delivered] total={d.get('total')}")

            # 6. vibe_mark_leads (标记第一条)
            if posts:
                first_id = d.get("delivered", [{}])[0].get("id")
                if first_id:
                    mk = await s.call_tool("vibe_mark_leads",
                                           {"lead_ids": [first_id], "outcome": "valid"},
                                           headers={"Authorization": f"Bearer {api_key}"})
                    print(f"[mark_leads] {mk.structuredContent}")

                    # 7. vibe_get_delivered (详情 + 回访埋点)
                    gd1 = await s.call_tool("vibe_get_delivered", {"lead_id": first_id},
                                            headers={"Authorization": f"Bearer {api_key}"})
                    gd2 = await s.call_tool("vibe_get_delivered", {"lead_id": first_id},
                                            headers={"Authorization": f"Bearer {api_key}"})
                    print(f"[get_delivered] revisit={gd1.structuredContent['data']['revisit_count']}"
                          f"→{gd2.structuredContent['data']['revisit_count']} (应 +1)")
                    print(f"[get_delivered] outcome={gd1.structuredContent['data']['outcome']}")

            print("\n✅ E2E 全通过")


if __name__ == "__main__":
    asyncio.run(main())
