#!/usr/bin/env python3
"""LLM 交叉打分评估工具 v2 (离线, 不影响运行时)。

目的: 对比「公式打分」(6类信号正则) 与「LLM 判断」在两类问题上的差异:
  ① 相关性 (relevant): 文本是否与产品相关 → 优化搜索词/锚点/过滤
  ② 需求信号 (is_signal): 作者是否表达需求 → 优化 signal_lexicon 词库

设计要点:
  1. 采样: 固定典型产品词 (dog grooming / meal prep / crm / invoicing 等),
     从 posts.db 按产品词匹配采样相关帖+评论 (一致性判断需要产品词)
  2. 公式打分: 复用 mcp_server._score_post_intent / _evaluate_comment_relevance
  3. LLM 打分: 输入「产品词 + 文本」(评论带帖子上下文), 输出 relevant + is_signal
  4. 对比:
     - relevant 维度: LLM relevant vs 公式"产品词命中"(简单代理)
     - is_signal 维度: LLM is_signal vs 公式信号分 (≥20 阈值)
  5. 输出: 两维度一致性 + 漏判/误报样本 + 相关系数 → 公式优化输入

用法:
  python tools/llm_cross_eval.py --sample 6 --top 8
  (需 DEEPSEEK_API_KEY 环境变量; 在 VPS 生产数据上跑更有意义)
"""

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

# 项目根 (仓库根 = 本文件上两级)
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.posts import PostStore  # noqa: E402
from pipeline.config import Config  # noqa: E402
from pipeline.llm import call_llm  # noqa: E402

# 复用公式打分 (与运行时一致)
from mcp_server import _score_post_intent, _evaluate_comment_relevance  # noqa: E402

# ── 典型产品词 (覆盖不同品类, 一致性判断用) ──
PRODUCTS = [
    "dog grooming business",
    "meal prep app",
    "crm for solo consultants",
    "invoicing tool for freelancers",
    "bookkeeping software",
    "yoga studio scheduling",
]

# ── LLM prompt (干净版: 角色 + 输入 + 判断 + 输出格式, 无废话) ──
LLM_PROMPT = """你是客户调研分析师。

给定一个产品/需求描述, 和一段 Reddit 帖子或评论,
判断: ① 文本是否与产品相关 ② 作者是否表达需求信号
(正在找方案 / 抱怨现有工具 / 想替换 / 有购买意愿)

输出严格 JSON:
{"relevant": true/false, "is_signal": true/false, "score": 0-100, "reason": "简短中文理由"}"""


def search_real(product: str, config: Config, max_results: int = 5) -> list[dict]:
    """真实搜索链路 (与 vibe_reddit 一致): M3 LLM 扩展 → collect_reddit 联网搜索。

    不查库 (评估搜索本身, 避免 posts.db 累积数据干扰); 返回 RedditPost 列表。
    """
    from pipeline.modules.hypothesis_generator import generate_search_keywords
    from pipeline.modules.reddit_collector import collect_reddit

    h_kw = generate_search_keywords(product, config)
    # 与线上一致: product 原文最前 + LLM 扩展词 (v2.7)
    kw_list = list(dict.fromkeys([product] + list(h_kw)))
    posts = collect_reddit(
        keywords=kw_list,
        max_results=max_results,
        reddit_only=True,
        deadline=time.time() + 20.0,
    )
    return posts


def sample_posts_for_product(product: str, n: int, config: Config) -> list[dict]:
    """按真实搜索链路采样 (每产品词联网搜一次, 取前 n 帖) + 评论。"""
    posts = search_real(product, config, max_results=n)
    out = []
    for p in posts:
        comments = [{"text": c.get("text", ""), "author": c.get("author", "")}
                    for c in (p.comments or []) if (c.get("text") or "").strip()]
        out.append({
            "title": p.title, "body": p.body, "url": p.url, "subreddit": p.subreddit,
            "comments": comments,
        })
    return out


def _get_cfg():
    key = os.getenv("DEEPSEEK_API_KEY", "")
    if not key:
        print("❌ 需要 DEEPSEEK_API_KEY 环境变量")
        sys.exit(1)
    return Config(deepseek_key=key, prompt_dir=ROOT / "prompts")


def formula_signal_post(post: dict) -> dict:
    """公式: 帖子 intent (复用运行时逻辑)。"""
    return _score_post_intent(post.get("title", ""), post.get("body", ""))


def formula_signal_comment(comment: dict) -> dict:
    """公式: 评论 relevance (复用运行时逻辑 — 公式只看评论文本, 不看帖子上下文)。"""
    return _evaluate_comment_relevance(comment.get("text", ""))


def formula_relevance(product: str, text: str) -> bool:
    """公式侧"相关性"代理: 产品词(≥3字符, 去停用词)是否在文本中出现 (词边界)。
    注: 这是简单代理 — 对比 LLM relevant 判断, 差异即搜索优化的方向。"""
    _STOP = {"for", "and", "the", "with", "your", "you", "how", "what", "why", "are", "not", "get", "use", "new", "app", "tool"}
    words = [w for w in product.lower().split() if len(w) >= 3 and w not in _STOP]
    t = (text or "").lower()
    hits = [w for w in words if re.search(rf"\b{re.escape(w)}", t)]
    return len(hits) >= 1


def llm_eval(product: str, text: str, config: Config, timeout: int = 30) -> dict | None:
    """LLM 判断 (产品词 + 文本 → relevant/is_signal/score)。"""
    ctx = f"product: {product}\ntext:\n{text[:1200]}"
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
    ap.add_argument("--sample", type=int, default=6, help="每产品词采样帖数")
    ap.add_argument("--top", type=int, default=8, help="报告展示差异样本数")
    ap.add_argument("--llm-timeout", type=int, default=30)
    args = ap.parse_args()

    key = os.getenv("DEEPSEEK_API_KEY", "")
    if not key:
        print("❌ 需要 DEEPSEEK_API_KEY 环境变量")
        sys.exit(1)
    cfg = Config(deepseek_key=key, prompt_dir=ROOT / "prompts")

    # ── ① 采样 ──
    print(f"① 按 {len(PRODUCTS)} 个产品词采样 (每词 {args.sample} 帖)...")
    all_results = []  # 统一结果: {type, product, text, formula_*, llm_*}
    for prod in PRODUCTS:
        posts = sample_posts_for_product(prod, args.sample, cfg)
        print(f"   {prod[:28]:28} → {len(posts)} 帖, "
              f"{sum(len(p.get('comments', [])) for p in posts)} 评论")
        for post in posts:
            title, body = post.get("title", ""), post.get("body", "")
            # 帖子: 公式信号 vs LLM (相关性+信号)
            f_sig = formula_signal_post(post)
            llm_p = llm_eval(prod, f"{title}\n{body}", cfg, args.llm_timeout)
            if llm_p:
                all_results.append({
                    "type": "post", "product": prod,
                    "text": title[:100], "url": post.get("url", ""),
                    "formula_signal_score": f_sig["score"],
                    "formula_signal_level": f_sig["level"],
                    "formula_signal_tags": f_sig["tags"],
                    "formula_relevant": formula_relevance(prod, f"{title} {body}"),
                    "llm_relevant": llm_p["relevant"],
                    "llm_is_signal": llm_p["is_signal"],
                    "llm_score": llm_p["score"],
                    "llm_reason": llm_p["reason"],
                })
            # 评论: 公式信号(只看文本) vs LLM (帖子+评论上下文)
            for c in (post.get("comments") or [])[:3]:
                ctext = (c.get("text") or "").strip()
                if not ctext:
                    continue
                f_c = formula_signal_comment(c)
                llm_c = llm_eval(prod, f"post: {title[:200]}\ncomment: {ctext[:800]}",
                                 cfg, args.llm_timeout)
                if llm_c:
                    all_results.append({
                        "type": "comment", "product": prod,
                        "text": ctext[:120], "url": post.get("url", ""),
                        "formula_signal_score": f_c["score"],
                        "formula_signal_level": "weak" if f_c["score"] < 20 else "signal",
                        "formula_signal_tags": f_c["tags"],
                        "formula_relevant": formula_relevance(prod, ctext),
                        "llm_relevant": llm_c["relevant"],
                        "llm_is_signal": llm_c["is_signal"],
                        "llm_score": llm_c["score"],
                        "llm_reason": llm_c["reason"],
                    })
            time.sleep(0.2)  # 限速

    print(f"\n② 评估完成, 共 {len(all_results)} 条 (帖子+评论)")

    # ── ② 两个维度的对比统计 ──
    for dim, f_getter, llm_key in (
        ("相关性 relevant", lambda r: r["formula_relevant"], "llm_relevant"),
        ("需求信号 is_signal", lambda r: r["formula_signal_score"] >= 20, "llm_is_signal"),
    ):
        results = [r for r in all_results]
        if not results:
            continue
        n = len(results)
        agree = miss = fp = 0
        for r in results:
            f_val = f_getter(r)
            l_val = r[llm_key]
            if f_val == l_val:
                agree += 1
            elif not f_val and l_val:
                miss += 1
            else:
                fp += 1
        print(f"\n═══ {dim} 对比 (公式 vs LLM, n={n}) ═══")
        print(f"  一致: {agree} ({agree/n*100:.0f}%)")
        print(f"  🔴 漏判 (公式无, LLM 有): {miss} ({miss/n*100:.0f}%)")
        print(f"  🟡 误报 (公式有, LLM 无): {fp} ({fp/n*100:.0f}%)")
        # 相关系数
        fs = [r["formula_signal_score"] for r in results]
        ls = [r["llm_score"] for r in results]
        f_mean, l_mean = sum(fs)/n, sum(ls)/n
        num = sum((a-f_mean)*(b-l_mean) for a, b in zip(fs, ls))
        den = (sum((a-f_mean)**2 for a in fs) * sum((b-l_mean)**2 for b in ls)) ** 0.5
        corr = num/den if den else 0
        print(f"  公式信号分 vs LLM score 相关系数: {corr:.2f}")

        # 漏判样本
        print(f"\n  🔴 漏判样本 Top{min(args.top, max(0, miss))}:")
        shown = 0
        for r in sorted([x for x in results if f_getter(x) != x[llm_key]
                         and not f_getter(x) and x[llm_key]],
                        key=lambda x: -x["llm_score"])[:args.top]:
            print(f"    [{r['type']}|{r['product'][:15]}] 公式分{r['formula_signal_score']} | LLM{r['llm_score']}")
            print(f"      LLM理由: {r['llm_reason'][:60]}")
            print(f"      文本: {r['text'][:70]}")
            shown += 1
        if shown == 0:
            print("    (无)")

        # 误报样本
        print(f"\n  🟡 误报样本 Top{min(args.top, max(0, fp))}:")
        shown = 0
        for r in sorted([x for x in results if f_getter(x) != x[llm_key]
                         and f_getter(x) and not x[llm_key]],
                        key=lambda x: -x["formula_signal_score"])[:args.top]:
            print(f"    [{r['type']}|{r['product'][:15]}] 公式分{r['formula_signal_score']} "
                  f"(tags={r['formula_signal_tags']}) | LLM{r['llm_score']}")
            print(f"      LLM理由: {r['llm_reason'][:60]}")
            print(f"      文本: {r['text'][:70]}")
            shown += 1
        if shown == 0:
            print("    (无)")

    # ── ③ 保存完整 JSON ──
    out = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "products": PRODUCTS,
        "results": all_results,
    }
    out_path = ROOT / "tools" / f"llm_cross_eval_{time.strftime('%Y%m%d_%H%M')}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"\n✅ 完整结果已保存: {out_path}")


if __name__ == "__main__":
    main()
