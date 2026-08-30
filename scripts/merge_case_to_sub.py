"""客户线索库并入营销订阅 — 批量建订阅 (2026-08-27, 双轨账号池)。

#6 改造 (2026-08-29, 审计 §六 #5 D 档): 移除直连 DB (mcp_server._init_db
读 api_keys/product_subs — 架构红线违规) → 全部走公网 MCP
(MaterialCollector — vibe_list_subs 查负载 / vibe_subscribe 建订阅)。

用法:
  python scripts/merge_case_to_sub.py --track cold   # 冷门轨 (mkt_01~08, 80%)
  python scripts/merge_case_to_sub.py --track hot    # 热门轨 (mkt_09~10, 20%)
  PRODUCTS 通过 stdin/文件或改下方列表传入

账号池 (用户定稿 2026-08-27):
  冷门轨 80% = mkt_01~08 (完整管线: 订阅→候选→敲门砖)
  热门轨 20% = mkt_09~10 (只产 blog 供 SEO, 不敲门砖)
分配: 每产品选所属轨内订阅数最少的账号 (平均负载 — vibe_list_subs 实测)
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

from case_sources.material.collector import MaterialCollector  # noqa: E402

# 双轨账号池 (用户定稿: 冷门 80% / 热门 20%)
ACCOUNT_POOL = {
    "cold": [f"vibedollar_mkt_{i:02d}_mmmmmmmmmmmmmmmmmmmmmmmm" for i in range(1, 9)],
    "hot": ["vibedollar_mkt_09_mmmmmmmmmmmmmmmmmmmmmmmm",
            "vibedollar_mkt_10_mmmmmmmmmmmmmmmmmmmmmmmm"],
}
# 账号 tier (pool 已知全 pro — 不再直连 DB 查)
POOL_TIER = {k: "pro" for p in ACCOUNT_POOL.values() for k in p}


def _competitor_check(product: str) -> tuple[str, str]:
    """产品名 → 案例库竞品标签: ('blocked', type) / ('warn', '') / ('', '')。

    2026-08-30 (competitor-identification-plan v3 步骤 2): 营销订阅入口
    订阅前校验 — 案例库 is_competitor=true 拒绝; 不在案例库警示 (弱防护
    — 不硬拦 — 保留调试场景)。comp_01 竞品监控入口不走本脚本 (不受限)。
    """
    import re as _re
    from pathlib import Path
    slug = _re.sub(r"[^a-z0-9]+", "-", product.strip().lower()).strip("-")
    f = Path(__file__).resolve().parent.parent / "knowledge" / "cases" / f"{slug}.yaml"
    if not f.exists():
        return ("warn", "")
    try:
        import yaml
        doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return ("", "")
    if doc.get("is_competitor") is True:
        return ("blocked", str(doc.get("competitor_type") or "direct"))
    return ("", "")


def _sub_load(mc: MaterialCollector, key: str) -> int:
    """账号订阅负载 (vibe_list_subs 实测 — 公网 MCP)。"""
    try:
        subs = mc.list_subscriptions(key)
        return len(subs) if isinstance(subs, list) else 0
    except Exception as _e:  # noqa: BLE001 — 单账号失败跳过
        print(f"  ⚠️ 账号 {key[:18]}... 负载查询失败: {str(_e)[:60]}")
        return -1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--track", choices=["cold", "hot"], default="cold",
                    help="轨道: cold=冷门(mkt_01~08,敲门砖) / hot=热门(mkt_09~10,SEO blog)")
    ap.add_argument("--products", default="", help="产品列表 (逗号分隔); 空则读 stdin 每行一个")
    ap.add_argument("--desc", action="store_true",
                    help="产品名作完整描述直接订阅 (跳过 desc_fetch 预检 — 调试)")
    args = ap.parse_args()

    products = [p.strip() for p in args.products.split(",") if p.strip()]
    if not products:
        products = [ln.strip() for ln in sys.stdin if ln.strip()]
    if not products:
        print("无产品输入"); return

    pool = ACCOUNT_POOL[args.track]
    mc = MaterialCollector(api_keys=list(pool))
    # 负载查询 (公网 MCP — 无直连 DB)
    load = {}
    for key in pool:
        n = _sub_load(mc, key)
        if n >= 0:
            load[key] = (POOL_TIER.get(key, "pro"), n)
    if not load:
        print("无可用账号"); return
    print(f"[{args.track}轨] 可用账号 {len(load)} 个: "
          f"{sorted(load.items(), key=lambda x: x[1][1])}")

    for product in products:
        if not load:
            print("  ⚠️ 账号池耗尽"); break
        # 2026-08-30 固化: 描述强制完整 (服务端 ≥40 字符) — --desc 跳过
        # desc_fetch 时仍校验 — 短描述订阅 (6 个事故) 不允许再建
        if args.desc and len(product.strip()) < 40:
            print(f"  ⛔ {product}: --desc 模式但描述过短 (<40 字符 — "
                  f"需完整描述: 产品名+定位+目标用户) — 跳过")
            continue
        # 竞品校验 (2026-08-30 — competitor-identification-plan v3 步骤 2):
        # 营销订阅入口 — 案例库 is_competitor=true 拒绝; 不在库警示
        comp, ctype = _competitor_check(product)
        if comp == "blocked":
            print(f"  [BLOCKED] {product}: 竞品 (案例库标记 type={ctype}) "
                  f"— 不建订阅 (营销入口拦截)")
            continue
        if comp == "warn":
            print(f"  ⚠️ {product}: 不在案例库 — 无法核验竞品 — "
                  f"请确认非竞品后订阅")
        # 入库过滤 (2026-08-27 用户定稿): 域名抓不到官网的产品不入库 —
        # 无产品描述基础 (扩词/打分/邮件全依赖)
        # #6: desc_fetch 结果同时作 vibe_subscribe 的 product 完整描述 (§2.2b)
        sub_product = product
        if not args.desc:
            try:
                from vibedollar_v2.pipeline.desc_fetch import fetch_product_desc
                _desc = fetch_product_desc(product)
                if not _desc:
                    print(f"  ⛔ {product}: 官网抓取失败 (域名探测无结果) — 过滤不入库")
                    continue
                sub_product = f"{product}. {_desc}"[:4000]
            except Exception as _e:  # noqa: BLE001 - 过滤逻辑失败不阻塞 (保守放行)
                print(f"  ⚠️ {product}: 域名预检异常 {str(_e)[:40]} — 放行")
        # 2026-08-29 防御性修复: 选负载最少但可能已满 (10/10) — subscribe
        # 失败 → 换下一账号重试 (配额满的跳过 — 不再卡死)
        best = sorted(load.items(), key=lambda x: x[1][1])
        ok = False
        sub_id = 0
        key_used = ""
        for key, (tier, n) in best:
            try:
                # #14: 轨道绑定 — cold→outreach / hot→seo
                r = mc.subscribe(sub_product, key,
                                 track_type="outreach" if args.track == "cold"
                                 else "seo")
                if r:
                    ok, sub_id, key_used = True, r, key
                    load[key] = (tier, n + 1)
                    break
                print(f"  ⚠️ {product}: {key[:18]}... 上限满, 换下一账号")
            except Exception as e:  # noqa: BLE001
                print(f"  ⚠️ {product}: {key[:18]}... 异常 {str(e)[:50]}, 换下一账号")
        print(f"  {'✅' if ok else '❌'} {product}: sub_id={sub_id} "
              f"| 账号={key_used[:18]}...")


if __name__ == "__main__":
    main()
