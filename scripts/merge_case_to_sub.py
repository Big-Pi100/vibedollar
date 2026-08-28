"""客户线索库并入营销订阅 — 批量建订阅 (2026-08-27, 双轨账号池)。

用法:
  python scripts/merge_case_to_sub.py --track cold   # 冷门轨 (mkt_01~08, 80%)
  python scripts/merge_case_to_sub.py --track hot    # 热门轨 (mkt_09~10, 20%)
  PRODUCTS 通过 stdin/文件或改下方列表传入

账号池 (用户定稿 2026-08-27):
  冷门轨 80% = mkt_01~08 (完整管线: 订阅→候选→敲门砖)
  热门轨 20% = mkt_09~10 (只产 blog 供 SEO, 不敲门砖)
分配: 每产品选所属轨内订阅数最少的账号 (平均负载)
调用: vibe_subscribe (完整初始化: products 实体 + 词表 + 行业映射)
"""
import os
import sys
import argparse

# 兼容本地/生产机运行: 本地→仓库根; 生产机→/opt/vibedollar
_here = os.path.dirname(os.path.abspath(__file__))
for _base in (os.path.dirname(_here), "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

from vibedollar_v2 import mcp_server

# 双轨账号池 (用户定稿: 冷门 80% / 热门 20%)
ACCOUNT_POOL = {
    "cold": [f"vibedollar_mkt_{i:02d}_mmmmmmmmmmmmmmmmmmmmmmmm" for i in range(1, 9)],
    "hot": ["vibedollar_mkt_09_mmmmmmmmmmmmmmmmmmmmmmmm",
            "vibedollar_mkt_10_mmmmmmmmmmmmmmmmmmmmmmmm"],
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--track", choices=["cold", "hot"], default="cold",
                    help="轨道: cold=冷门(mkt_01~08,敲门砖) / hot=热门(mkt_09~10,SEO blog)")
    ap.add_argument("--products", default="", help="产品列表 (逗号分隔); 空则读 stdin 每行一个")
    args = ap.parse_args()

    products = [p.strip() for p in args.products.split(",") if p.strip()]
    if not products:
        products = [ln.strip() for ln in sys.stdin if ln.strip()]
    if not products:
        print("无产品输入"); return

    pool = ACCOUNT_POOL[args.track]
    conn = mcp_server._init_db()
    try:
        load = {}
        for key in pool:
            row = conn.execute(
                "SELECT tier FROM api_keys WHERE api_key=? AND status='active'",
                (key,)).fetchone()
            if not row:
                print(f"  ⚠️ 账号不存在/非 active: {key[:20]}... 跳过")
                continue
            n = conn.execute(
                "SELECT COUNT(*) FROM product_subs WHERE api_key=? AND status='active'",
                (key,)).fetchone()[0]
            load[key] = (row[0], n)
    finally:
        conn.close()
    if not load:
        print("无可用账号"); return
    print(f"[{args.track}轨] 可用账号 {len(load)} 个: "
          f"{sorted(load.items(), key=lambda x: x[1][1])}")

    for product in products:
        if not load:
            print("  ⚠️ 账号池耗尽"); break
        # 入库过滤 (2026-08-27 用户定稿): 域名抓不到官网的产品不入库 —
        # 无产品描述基础 (扩词/打分/邮件全依赖)
        try:
            from vibedollar_v2.pipeline.desc_fetch import fetch_product_desc
            _desc = fetch_product_desc(product)
            if not _desc:
                print(f"  ⛔ {product}: 官网抓取失败 (域名探测无结果) — 过滤不入库")
                continue
        except Exception as _e:  # noqa: BLE001 - 过滤逻辑失败不阻塞 (保守放行)
            print(f"  ⚠️ {product}: 域名预检异常 {str(_e)[:40]} — 放行")
        best = min(load.items(), key=lambda x: x[1][1])
        key, (tier, n) = best
        try:
            r = mcp_server.vibe_subscribe(
                product, enable_competitor_kw=True,
                headers={"Authorization": f"Bearer {key}"})
            ok = r.get("ok", False)
            sub_id = r.get("subscription_id") or r.get("sub_id")
            print(f"  {'✅' if ok else '❌'} {product}: {r.get('error', 'ok')} "
                  f"| sub_id={sub_id} | 账号={key[:18]}...")
            if ok:
                load[key] = (tier, n + 1)
        except Exception as e:  # noqa: BLE001
            print(f"  ❌ {product}: 异常 {str(e)[:80]}")


if __name__ == "__main__":
    main()
