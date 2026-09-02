# -*- coding: utf-8 -*-
"""竞品 pricing 核对工具 — 官网定价 vs 数据源 competitor-tools.json (2026-08-31 用户定调)。

背景: 对比页 9 工具价格在底座无数据源 — LLM 生成必编造 (首次人工核实 6 冷门
工具 2 错 — 偏差率 ~43%)。本工具把人工核实固化为可重复的自动核对:
  competitor-tools.json (基线) ←比对← 竞品官网 pricing 页抓取 + LLM 提取
差异 → decisions 表 (可追溯 — A0 契约复用) + 差异清单输出。

原则 (对齐定调):
  - 不降级: 抓取失败 / LLM 提取失败 → 收集后统一 sys.exit 报错 (不写假成功)
  - 幂等只读: 不修改 competitor-tools.json (差异人工/自动确认后由 gen 脚本重生成页)

用法 (VPS — 本地网络对部分站点不可达):
  python competitor_pricing_check.py [--data data/competitor-tools.json] [--limit N] [--out 报告路径]
"""
import argparse
import json
import os
import re
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
# 防遮蔽 (VPS 已知坑 — scripts/inspect.py 遮蔽标准库 inspect 致 dataclasses/
# typing 崩溃 — mkt_scoring d56cbe0 同款): scripts 目录后置 — 标准库优先
if _HERE in sys.path:
    sys.path.remove(_HERE)
    sys.path.append(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

EXTRACT_PROMPT = """你是竞品定价提取器。从给定网页文本中提取该产品的定价事实。

规则:
  - 只基于页面实际内容 — 没有就不编 (free_tier=false 且无价格 → price_tiers=[])
  - price_tiers: 去重后的付费档起步价列表 (字符串, 如 "$19/mo" "$39/mo" "$199/mo")
  - free_tier: 是否存在免费档/免费试用 (3 天试用也算 true)
  - status: "active" (正常运营) / "closed" (关闭/停止新注册)
只输出 JSON: {"tool": "工具名", "price_tiers": [...], "free_tier": true/false,
"status": "active|closed", "note": "一句话来源说明"}"""


def _get_deepseek_key() -> str:
    key = os.getenv("DEEPSEEK_API_KEY", "")
    if not key:
        env_path = os.path.join(ROOT, ".env")
        if os.path.exists(env_path):
            for line in open(env_path, encoding="utf-8"):
                line = line.strip()
                if line.startswith("DEEPSEEK_API_KEY="):
                    key = line.split("=", 1)[1]
    if not key:
        sys.exit("ERROR: 无 DEEPSEEK_API_KEY — 核对必须 LLM (不降级)")
    return key


def _fetch(url: str, timeout: int = 25) -> str:
    """抓取页面文本 (requests + UA — VPS 跑)。"""
    try:
        import requests
    except ImportError as e:
        sys.exit(f"ERROR: 缺 requests 依赖 ({e}) — pip install requests (不降级)")
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"),
        "Accept-Language": "en-US,en;q=0.9",
    }
    r = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code} @ {url}")
    text = re.sub(r"<script.*?</script>", " ", r.text, flags=re.S)
    text = re.sub(r"<style.*?</style>", " ", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text[:8000]


def _extract_llm(tool: str, page_text: str) -> dict:
    """LLM 提取定价 JSON (单工具一次调用 — 避开 call_llm 数组坑)。"""
    from email_drafter import _llm_generate_text
    key = _get_deepseek_key()
    ctx = f"工具: {tool}\n网页文本:\n{page_text}\n\n输出:"
    text = _llm_generate_text(EXTRACT_PROMPT, ctx, max_tokens=300)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError(f"LLM 未返回 JSON: {text[:120]}")
    try:
        d = json.loads(m.group())
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"LLM JSON 解析失败: {str(e)[:80]} — raw: {text[:120]}")
    return d


def _norm_price(p: str) -> int:
    """价格字符串 → 起始价数字 (第一个 $ 后的数字)。"""
    m = re.search(r"\$(\d+(?:\.\d+)?)", str(p))
    return int(float(m.group(1))) if m else -1


def _compare(baseline: dict, found: dict) -> list[str]:
    """数据源 vs 官网提取 → 差异清单。"""
    diffs = []
    name = baseline.get("name", "")
    # 起始价比对 (基线 price_tiers 首个 vs 提取 price_tiers 首个)
    bl = [_norm_price(p) for p in (baseline.get("price_tiers") or []) if _norm_price(p) > 0]
    fl = [_norm_price(p) for p in (found.get("price_tiers") or []) if _norm_price(p) > 0]
    if bl and fl and bl[0] != fl[0]:
        diffs.append(f"{name}: 起始价 {baseline.get('price_tiers', [])} → 官网 {found.get('price_tiers')}")
    elif not fl and found.get("status") != "closed":
        diffs.append(f"{name}: 官网未提取到价格 (页面无价格或结构变化)")
    # 免费档比对
    bf = bool(baseline.get("free_tier"))
    ff = bool(found.get("free_tier"))
    if bf != ff:
        diffs.append(f"{name}: 免费档 基线={bf} → 官网={ff}")
    # 状态
    st = str(found.get("status") or "active")
    if st == "closed":
        diffs.append(f"{name}: ⚠️ 状态 closed — 工具关闭/停新注册!")
    return diffs


def main() -> None:
    ap = argparse.ArgumentParser(description="竞品 pricing 核对 (官网 vs 数据源)")
    ap.add_argument("--data", default=os.path.join(ROOT, "data", "competitor-tools.json"))
    ap.add_argument("--limit", type=int, default=0, help="只核对前 N 个 (调试)")
    ap.add_argument("--out", default="", help="报告落盘 (markdown)")
    args = ap.parse_args()

    with open(args.data, encoding="utf-8") as f:
        doc = json.load(f)
    tools = doc.get("tools", [])
    if args.limit:
        tools = tools[: args.limit]
    if not tools:
        sys.exit("ERROR: 无 tools — 不核对 (不降级)")

    from marketing_db import insert_decision

    failures = []
    all_diffs = []
    checked = 0
    for t in tools:
        name = t.get("name", "?")
        url = t.get("source_url", "")
        print(f"⏳ {name} ← {url}")
        try:
            page_text = _fetch(url)
            found = _extract_llm(name, page_text)
            diffs = _compare(t, found)
            verdict = "diff" if diffs else "ok"
            # 3.3 (2026-09-02 audit 修复): 原参数错位 — verdict 传进 source 位
            # (insert_decision(action, entity_id, source, verdict, reason)) —
            # decisions.verdict 永空 — 消费端查 verdict 查不到。修正对齐。
            insert_decision("competitor_pricing_check", name, "官网核对",
                            verdict,
                            json.dumps({"source_url": url, "found": found,
                                        "diffs": diffs},
                                       ensure_ascii=False)[:400])
            all_diffs.extend(diffs)
            checked += 1
            if diffs:
                for d in diffs:
                    print(f"  🔴 {d}")
            else:
                print(f"  ✅ 一致 ({found.get('price_tiers')})")
        except Exception as e:  # noqa: BLE001 — 收集后统一报错
            failures.append(f"{name} ({url}): {type(e).__name__}: {str(e)[:120]}")
            # 3.3: 失败也留痕 (verdict=fail) — 消费端据此告警 (原静默丢)
            try:
                insert_decision("competitor_pricing_check", name, "官网核对",
                                "fail", str(e)[:300])
            except Exception:  # noqa: BLE001 — 留痕失败不阻断
                pass

    # 总结
    print(f"\n=== 核对完成: {checked}/{len(tools)} 成功, 差异 {len(all_diffs)} 条, 失败 {len(failures)} ===")
    if all_diffs:
        print("\n差异清单:")
        for d in all_diffs:
            print(f"  - {d}")
    if failures:
        # 不降级: 有失败 → 明确报错退出 (不写假成功)
        sys.exit(f"\nERROR: {len(failures)} 个工具核对失败:\n  " + "\n  ".join(failures))
    if args.out:
        lines = [f"# 竞品 pricing 核对报告 ({time.strftime('%Y-%m-%d %H:%M')})",
                 f"\n核对 {checked}/{len(tools)} 工具 — 差异 {len(all_diffs)} 条 — 失败 0",
                 ""]
        if all_diffs:
            lines.append("## 差异清单")
            for d in all_diffs:
                lines.append(f"- {d}")
        else:
            lines.append("## 全部一致 ✅")
        with open(args.out, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print(f"报告: {args.out}")


if __name__ == "__main__":
    main()
