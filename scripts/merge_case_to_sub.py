"""客户线索库并入营销订阅 — 首批 4 个冷门案例建订阅 (2026-08-27)。

邮件筛选通过: TypingMind/Banner Bear/Scalestack/CloudForecast
分配: 每产品选现有订阅数最少的营销账号 (平均负载)
调用: vibe_subscribe (完整初始化: products 实体 + 词表 + 行业映射)
"""
import os
import sys
import time

# 兼容本地/生产机运行: 本地→仓库根; 生产机→/opt/vibedollar
_here = os.path.dirname(os.path.abspath(__file__))
for _base in (os.path.dirname(_here), "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

from vibedollar_v2 import mcp_server

PRODUCTS = ["TypingMind", "Banner Bear", "Scalestack", "CloudForecast"]

# 1. 查营销账号负载
conn = mcp_server._init_db()
try:
    accts = conn.execute(
        "SELECT api_key, tier FROM api_keys WHERE is_marketing=1 AND status='active'"
    ).fetchall()
    load = {}
    for key, tier in accts:
        n = conn.execute(
            "SELECT COUNT(*) FROM product_subs WHERE api_key=? AND status='active'",
            (key,)).fetchone()[0]
        load[key] = (tier, n)
finally:
    conn.close()
print(f"营销账号 {len(load)} 个, 现有订阅: {[(k, v) for k, v in sorted(load.items(), key=lambda x: x[1][1])]}")

# 2. 每个产品 → 负载最少的账号 → vibe_subscribe
for product in PRODUCTS:
    # 选订阅数最少的账号
    best = min(load.items(), key=lambda x: x[1][1])
    key, (tier, n) = best
    try:
        r = mcp_server.vibe_subscribe(
            product, enable_competitor_kw=True,
            headers={"Authorization": f"Bearer {key}"})
        ok = r.get("ok", False)
        sub_id = r.get("subscription_id") or r.get("sub_id")
        print(f"  {'✅' if ok else '❌'} {product}: {r.get('error', 'ok')} | sub_id={sub_id} | 账号={key[:18]}...")
        # 成功则更新该账号负载计数
        if ok:
            load[key] = (tier, n + 1)
    except Exception as e:  # noqa: BLE001
        print(f"  ❌ {product}: 异常 {str(e)[:80]}")
