#!/usr/bin/env python3
"""a1_judge_audit — A1 判真质量评估（抽样真值法——2026-09-01）。

背景: A1 判真 13 订阅全跑 0 草稿——候选边缘性 + 判真误杀 + P1b 服务端
判定不一致——需量化误杀率定向修复。

流程（对齐 D5 人工裁判模式——真值 = 人工标注）:
  ① --extract: 拉候选（claim 后立即 submit_score 回传闭合——防 pending
     堆积——同 A1 机制）→ A1 判真（复用 sub_selector._llm_judge_real_demand）
     → 输出标注表（title/body 前 200 字/A1 判定/空标注栏）
  ② 人工标注: 在标注表每行补 TRUE=relevant|irrelevant（看 body 判意图——
     帖主在找工具/求推荐 = relevant——分享/故事 = irrelevant）
  ③ --score: 读人工标注 → 统计:
     误杀率 = 该相关被判 irrelevant / 真相关总数（该相关 = 标注 relevant）
     漏杀率 = 该不相关被判 relevant / 真不相关总数
     → 误杀率高 → 判真 prompt 再调 / 对齐 P1b 直接复用
     → 误杀率低（候选真弱）→ 词表聚焦再优化

用法（VPS——本地连不上公网 MCP）:
  python a1_judge_audit.py --extract --sub 308 --n 10 --out audit_308.md
  # 人工编辑 audit_308.md 每行补 TRUE=relevant|irrelevant
  python a1_judge_audit.py --score audit_308.md
"""
import argparse
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

MKT_KEYS = [f"vibedollar_mkt_{i:02d}_" + "m" * 24 for i in range(1, 11)]


def _key_for_sub(mc, sub_id: int) -> str:
    """找 sub 所属 key（遍历 list_subscriptions）。"""
    for k in MKT_KEYS:
        try:
            subs = mc.list_subscriptions(k)
            if any(s.get("id") == sub_id for s in subs):
                return k
        except Exception:  # noqa: BLE001
            continue
    return MKT_KEYS[0]


def extract(args) -> None:
    from case_sources.material.collector import MaterialCollector
    from sub_selector import _llm_judge_real_demand

    mc = MaterialCollector(api_keys=MKT_KEYS)
    key = _key_for_sub(mc, args.sub)
    # 2026-09-01 修: claim 服务端返回空 (候选 new 但不可领) — 评估场景
    # 改直接读 lead_pool (PG — sub_id+new — score 排序 — 不消耗候选 —
    # 评估判真质量无需走领取闭环)
    posts = []
    product = ""
    try:
        import os as _os, sys as _sys
        _os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
        _sys.path.insert(0, "/opt/vibedollar")
        from vibedollar_v2.pipeline.db import db_conn as _db
        _pg = _db()
        rows = _pg.execute(
            "SELECT id, title, body, subreddit, score, url, kw FROM lead_pool "
            "WHERE sub_id=%s AND status='new' ORDER BY score DESC LIMIT %s",
            (args.sub, args.n)).fetchall()
        _pg.close()
        posts = [{"id": r["id"], "title": r["title"], "body": r["body"] or "",
                  "subreddit": r["subreddit"], "score": r["score"],
                  "url": r["url"], "kw": r["kw"]} for r in rows]
        for s in mc.list_subscriptions(key):
            if s.get("id") == args.sub:
                product = s.get("product", "")
                break
    except Exception as _e:  # noqa: BLE001
        print(f"直接读池失败: {str(_e)[:60]} — 回退 claim")
        r = mc.claim_leads(args.sub, limit=args.n, key=key,
                           include_pending=False)
        posts = (r.get("posts") if isinstance(r, dict) else None) or []
    if not posts:
        print("候选 0 — 无样本可评估")
        return
    # A1 判真（复用——dry_run=False 调 LLM）
    judged = _llm_judge_real_demand(product, posts, dry_run=False)
    # 评分回传闭合（防 pending 堆积——同 A1 机制）
    scores = [{
        "id": p.get("id") or p.get("post_id"),
        "verdict": "relevant" if p.get("judge") == "relevant" else "irrelevant",
        "score": 0,
        "reason": (p.get("judge_reason") or "a1_judge_audit")[:200],
    } for p in judged if (p.get("id") or p.get("post_id"))]
    try:
        mc.submit_score(scores, key=key)
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ 评分回传失败: {str(e)[:50]}")
    # 输出标注表
    lines = [f"# A1 判真评估标注表（sub {args.sub}——{product[:30]}）",
             f"标注方法: 看 body 判帖主意图——在找工具/求推荐/抱怨痛点 = relevant；"
             f"分享/成功故事/广告 = irrelevant。每行补 TRUE=relevant|irrelevant", ""]
    for p in judged:
        body = (p.get("body") or p.get("selftext") or "")[:200].replace("\n", " ")
        lines.append(f"- [id={p.get('id')}] r/{p.get('subreddit')} — "
                     f"\"{p.get('title','')}\"")
        lines.append(f"  body: {body}")
        lines.append(f"  A1={p.get('judge')} (reason: {p.get('judge_reason','')[:60]})"
                     f" → TRUE=______")
        lines.append("")
    with open(args.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"已输出标注表 {len(judged)} 条 → {args.out}")
    print("人工编辑补 TRUE=relevant|irrelevant 后跑 --score")


def score(args) -> None:
    import re
    text = open(args.score, encoding="utf-8").read()
    rows = re.findall(r"A1=(\w+).*?→ TRUE=(\w+)", text)
    if not rows:
        print("未找到标注（格式: A1=... → TRUE=...）")
        return
    true_rel = [a1 for a1, t in rows if t == "relevant"]
    true_irr = [a1 for a1, t in rows if t == "irrelevant"]
    false_neg = sum(1 for a1 in true_rel if a1 != "relevant")   # 误杀（该相关判 0）
    false_pos = sum(1 for a1 in true_irr if a1 == "relevant")   # 漏杀（该 0 判相关）
    n = len(rows)
    print(f"样本 {n} 条 | 真相关 {len(true_rel)} | 真不相关 {len(true_irr)}")
    print(f"误杀率（该相关判 irrelevant）: {false_neg}/{len(true_rel) or 1} = "
          f"{false_neg / max(len(true_rel), 1):.0%}")
    print(f"漏杀率（该不相关判 relevant）: {false_pos}/{len(true_irr) or 1} = "
          f"{false_pos / max(len(true_irr), 1):.0%}")
    if len(true_rel) >= 5:
        if false_neg / len(true_rel) > 0.3:
            print("→ 误杀率高: 判真 prompt 再调 或 对齐 P1b 直接复用")
        else:
            print("→ 误杀率可接受: 候选本身弱 → 词表聚焦再优化")
    else:
        print("→ 真相关样本 <5 — 建议扩大抽样（--n 20+）")


def main() -> None:
    ap = argparse.ArgumentParser(description="A1 判真质量评估（抽样真值法）")
    ap.add_argument("--extract", action="store_true", help="抽样+判真+出标注表")
    ap.add_argument("--sub", type=int, default=0, help="订阅 id")
    ap.add_argument("--n", type=int, default=10, help="抽样条数")
    ap.add_argument("--out", default="audit.md", help="标注表输出")
    ap.add_argument("--score", default="", help="标注表路径 → 统计误杀率")
    args = ap.parse_args()
    if args.score:
        score(args)
    elif args.extract:
        if not args.sub:
            sys.exit("--extract 需要 --sub")
        extract(args)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
