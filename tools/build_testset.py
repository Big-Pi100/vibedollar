#!/usr/bin/env python3
"""构建固定测试集 (P1: LLM 蒸馏自迭代的前置)。

从真实搜索链路采样帖子+评论, 让 LLM 打 ground truth (relevant + is_signal),
保存**完整文本**到 data/test_set.json — 自迭代脚本用固定测试集对比公式一致率。

与 llm_cross_eval.py 的区别:
  - 保存完整文本 (非截断) — 公式重跑不失真
  - 每条含: type/product/text_full/formula_*/llm_*(ground truth)
  - 输出固定路径 data/test_set.json (可重复构建, 但迭代期间固定不重建)

用法:
  python tools/build_testset.py --sample 4 --out data/test_set.json
  (需 DEEPSEEK_API_KEY; 在 VPS 生产数据上跑)
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.config import Config  # noqa: E402
from pipeline.llm import call_llm  # noqa: E402
from mcp_server import _score_post_intent, _evaluate_comment_relevance  # noqa: E402

# 与 llm_cross_eval 一致: 典型产品词 + 干净 prompt
PRODUCTS = [
    "dog grooming business",
    "meal prep app",
    "crm for solo consultants",
    "invoicing tool for freelancers",
    "bookkeeping software",
    "yoga studio scheduling",
]

LLM_PROMPT = """你是客户调研分析师。

给定一个产品/需求描述, 和一段 Reddit 帖子或评论,
判断: ① 文本是否与产品相关 ② 作者是否表达需求信号
(正在找方案 / 抱怨现有工具 / 想替换 / 有购买意愿)

输出严格 JSON:
{"relevant": true/false, "is_signal": true/false, "score": 0-100, "reason": "简短中文理由"}"""


def search_real(product: str, config: Config, max_results: int = 5) -> list:
    """真实搜索链路 (与 vibe_reddit 一致): M3 扩展 → collect_reddit。"""
    from pipeline.modules.hypothesis_generator import generate_search_keywords
    from pipeline.modules.reddit_collector import collect_reddit

    h_kw = generate_search_keywords(product, config)
    kw_list = list(dict.fromkeys([product] + list(h_kw)))
    return collect_reddit(keywords=kw_list, max_results=max_results,
                          reddit_only=True, deadline=time.time() + 20.0)


def llm_eval(product: str, text: str, config: Config, timeout: int = 30) -> dict | None:
    ctx = f"product: {product}\ntext:\n{text[:1500]}"
    result = call_llm(LLM_PROMPT, ctx, config, timeout=timeout)
    if not isinstance(result, dict):
        return None
    try:
        return {
            "relevant": bool(result.get("relevant", False)),
            "is_signal": bool(result.get("is_signal", False)),
            "score": int(result.get("score", 0)),
            "reason": result.get("reason", ""),
        }
    except Exception:  # noqa: BLE001
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=4, help="每产品词采样帖数")
    ap.add_argument("--out", default="data/test_set.json", help="输出路径")
    ap.add_argument("--llm-timeout", type=int, default=30)
    args = ap.parse_args()

    key = os.getenv("DEEPSEEK_API_KEY", "")
    if not key:
        print("❌ 需要 DEEPSEEK_API_KEY 环境变量")
        sys.exit(1)
    cfg = Config(deepseek_key=key, prompt_dir=ROOT / "prompts")

    print(f"① 真实链路采样 ({len(PRODUCTS)} 产品词 × {args.sample} 帖)...")
    items = []
    t0 = time.time()
    for prod in PRODUCTS:
        posts = search_real(prod, cfg, max_results=args.sample)
        print(f"   {prod[:28]:28} → {len(posts)} 帖, "
              f"{sum(len(p.comments or []) for p in posts)} 评论")
        for p in posts:
            title, body = p.title, p.body
            url = p.url
            # 帖子: 完整文本 + ground truth
            f_sig = _score_post_intent(title, body)
            llm_p = llm_eval(prod, f"{title}\n{body}", cfg, args.llm_timeout)
            if llm_p:
                items.append({
                    "type": "post", "product": prod, "url": url,
                    "text_full": f"{title}\n{body}".strip(),
                    "formula_signal_score": f_sig["score"],
                    "formula_signal_level": f_sig["level"],
                    "formula_signal_tags": f_sig["tags"],
                    "llm_relevant": llm_p["relevant"],
                    "llm_is_signal": llm_p["is_signal"],
                    "llm_score": llm_p["score"],
                    "llm_reason": llm_p["reason"],
                })
            # 评论: 帖子+评论上下文, 完整文本
            for c in (p.comments or [])[:3]:
                ctext = (c.get("text") or "").strip()
                if not ctext:
                    continue
                f_c = _evaluate_comment_relevance(ctext)
                llm_c = llm_eval(prod, f"post: {title[:300]}\ncomment: {ctext[:1000]}",
                                 cfg, args.llm_timeout)
                if llm_c:
                    items.append({
                        "type": "comment", "product": prod, "url": url,
                        "post_title": title,
                        "text_full": ctext,
                        "formula_signal_score": f_c["score"],
                        "formula_signal_level": "weak" if f_c["score"] < 20 else "signal",
                        "formula_signal_tags": f_c["tags"],
                        "llm_relevant": llm_c["relevant"],
                        "llm_is_signal": llm_c["is_signal"],
                        "llm_score": llm_c["score"],
                        "llm_reason": llm_c["reason"],
                    })
            time.sleep(0.2)

    # 保存
    out_path = ROOT / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    test_set = {
        "version": 1,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "products": PRODUCTS,
        "notes": "固定测试集 (LLM ground truth 固化, 迭代期间不重建)。",
        "items": items,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(test_set, f, ensure_ascii=False, indent=2)
    print(f"\n② 完成: {len(items)} 条 → {out_path} | 耗时 {time.time()-t0:.0f}s")
    # 摘要
    n_sig = sum(1 for i in items if i["llm_is_signal"])
    n_rel = sum(1 for i in items if i["llm_relevant"])
    print(f"   LLM 判定: is_signal={n_sig} ({n_sig/len(items)*100:.0f}%) "
          f"| relevant={n_rel} ({n_rel/len(items)*100:.0f}%)")


if __name__ == "__main__":
    main()
