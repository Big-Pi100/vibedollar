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
ROOT = os.path.dirname(_here)
for _base in (ROOT, "/opt/vibedollar"):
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
    # 2026-08-31: 只取产品名 (":" 前) — 完整描述 slug 化超文件名限制
    # (OSError 36 — 手动触发订阅链暴露)
    _name = product.strip().split(":")[0].strip() or product.strip()
    # 2026-08-31 加固: 无冒号时截前 3 词 — 防完整描述 slug 超长 (OSError 36)
    _name = " ".join(_name.split()[:3])
    slug = _re.sub(r"[^a-z0-9]+", "-", _name.lower()).strip("-")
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


def _load_case(slug: str) -> dict:
    """案例库 yaml → dict (空 dict = 无/读取失败)。

    兼容两种文件名: 连字符 slug (3ak-track-and-field) + 下划线变体
    (3ak_track_and_field.yaml — 案例库历史命名)。
    """
    from pathlib import Path
    base = Path(__file__).resolve().parent.parent / "knowledge" / "cases"
    for fn in (f"{slug}.yaml", f"{slug.replace('-', '_')}.yaml"):
        f = base / fn
        # 2026-09-02: 超长 slug (产品名全文) 超 OS 255 限制 — pathlib exists
        # 抛 OSError (36) — 容错跳过 (案例不存在)
        try:
            _ok = f.exists()
        except OSError:
            continue
        if _ok:
            try:
                import yaml
                return yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                return {}
    return {}


def _desc_compare(site_desc: str, case_desc: str) -> str:
    """LLM 两源一致性判定 (官网抓取 vs 案例库描述): consistent/conflict/uncertain。

    2026-08-30 P0 官网确认强制闸 — 规则② 两源语义一致才确定。
    无 DEEPSEEK_API_KEY / LLM 失败 → 明确报错 (不降级 — 对齐定调)。
    VPS 防遮蔽: /opt/vibedollar/scripts/inspect.py (巡检副本) 与标准库
    inspect 同名 — dataclasses 依赖标准 inspect — 脚本目录在 sys.path
    前会遮蔽 → import pipeline 前临时移除脚本目录 (import 后恢复)。
    """
    import os
    import sys as _sys_mod
    _here_dir = os.path.dirname(os.path.abspath(__file__))
    _moved = False
    if _here_dir in _sys_mod.path:
        _sys_mod.path.remove(_here_dir)
        _moved = True
    try:
        from pipeline.config import Config
        from pipeline.llm import call_llm
    finally:
        if _moved:
            _sys_mod.path.append(_here_dir)

    key = os.getenv("DEEPSEEK_API_KEY", "")
    if not key:
        env_path = os.path.join(ROOT, ".env")
        if os.path.exists(env_path):
            for line in open(env_path, encoding="utf-8"):
                line = line.strip()
                if line.startswith("DEEPSEEK_API_KEY="):
                    key = line.split("=", 1)[1]
    if not key:
        _sys.exit("ERROR: 无 DEEPSEEK_API_KEY — 官网确认强制闸必须 LLM 对比 (不降级)")
    cfg = Config(deepseek_key=key, prompt_dir=os.path.join(ROOT, "prompts"))
    prompt = (
        "你是产品官网一致性校验器。判断两个描述是否描述【同一个产品的同一件事/定位】。\n"
        "规则:\n"
        '  - 指同一产品且定位一致 → {"verdict": "consistent"}\n'
        '  - 同一产品但定位明显不同 (如 录屏工具 vs 演示文稿工具) → {"verdict": "conflict"}\n'
        '  - 信息不足/边界 → {"verdict": "uncertain"} (宁缺毋错)\n'
        '只输出 JSON: {"verdict": "consistent|conflict|uncertain", "reason": "一句话理由"}\n'
        "注意: 同义近义 (screen recorder vs recording app) 属于 consistent。"
    )
    context = f"官网描述 A: {site_desc}\n\n案例库描述 B (信息源实证): {case_desc}\n\n输出:"
    try:
        resp = call_llm(prompt, context, cfg)
        if isinstance(resp, dict) and resp.get("verdict") in ("consistent", "conflict", "uncertain"):
            return resp["verdict"]
        _sys.exit(f"ERROR: 官网确认 LLM 返回异常 — 不降级: {str(resp)[:120]}")
    except Exception as e:
        _sys.exit(f"ERROR: 官网确认 LLM 调用失败 — 不降级: {str(e)[:120]}")


def _website_gate(product: str) -> tuple[str, str]:
    """官网确认强制闸 (P0 — 官网确认规则 §三 事前强制 — 订阅入口)。

    返回: ("ok", detail) 通过 / ("block", reason) 过滤不订阅。
    规则: ① case.url 存在 = 官网确认 (信息源 Visit 链接 — 100% 可信)
          ② 官网描述 (desc_fetch) vs 案例库 description — LLM 对比 —
             两源语义一致才确定 (规则②)
          ③ 无官网 / 无法确定 → 过滤 (宁缺勿猜 — 规则③)
    意义: 把"事后巡检" (check_sub_desc_alignment) 变"事前强制" —
          Kommodo 类 (订阅描述绕案例库推断) 在入口被拦。
    """
    import re as _re
    # 2026-08-31: 只取产品名 (":" 前) — 与 _competitor_check 同修 — 完整
    # 描述 slug 化超文件名限制 (OSError 36 — casebase_launcher 触发)
    _name = product.strip().split(":")[0].strip() or product.strip()
    # 2026-08-31 加固: 无冒号时截前 3 词 — 防完整描述 slug 超长 (OSError 36)
    _name = " ".join(_name.split()[:3])
    slug = _re.sub(r"[^a-z0-9]+", "-", _name.lower()).strip("-")
    doc = _load_case(slug)
    if not doc:
        return ("block", f"案例库无 {slug}.yaml — 官网未确认 — 过滤")
    case_url = (doc.get("url") or "").strip()
    case_desc = (doc.get("description") or "").strip()
    if not case_url:
        return ("block", "案例库 url 空 — 官网未确认 — 过滤 (宁缺勿猜)")
    # 两源对比 (规则②): 官网抓取描述 vs 案例库描述 — 一致才订阅
    try:
        from vibedollar_v2.pipeline.desc_fetch import fetch_product_desc
        site_desc = fetch_product_desc(product) or ""
    except Exception as e:  # noqa: BLE001
        return ("block", f"官网抓取失败 {str(e)[:40]} — 无法两源对比 — 过滤")
    if not site_desc:
        return ("block", "官网抓取无描述 — 无法两源对比 — 过滤")
    verdict = _desc_compare(site_desc, case_desc)
    if verdict != "consistent":
        return ("block", f"官网 vs 案例库描述 {verdict} — 两源不一致 — 拦截")
    return ("ok", f"官网确认 {case_url} + 两源一致")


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
        # P0 官网确认强制闸 (2026-08-30 — 官网确认规则 §三 — 事前强制):
        # 案例库 url = 官网确认 → 官网描述 vs 案例库描述两源对比 → 一致才订阅
        # (无官网/无法确定 → 过滤 — Kommodo 类推断在入口被拦)
        gate, detail = _website_gate(product)
        if gate != "ok":
            print(f"  ⛔ {product}: [官网确认] {detail} — 不订阅")
            continue
        print(f"  ✅ {product}: [官网确认] {detail}")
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
