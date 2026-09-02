#!/usr/bin/env python3
"""a1_judge_audit — 判真质量复核（抽样真值法——pipeline_leads 数据源）。

2026-09-02 阶段 2/3 改造（judge-sync-service-design-20260902.md）:
  判真已单点化（2026-09-01——服务端 vibe_submit_score 判真）→ 独立服务
  lead_judge_sync 落库 pipeline_leads（营销管线正式表——verdict=relevant
  ——服务端已判）→ 本工具复核 = 人工标注验证【服务端判 relevant 是否属实】
  = 池内假阳性率审计。数据源 = 本地 pipeline_leads（不再现场 claim——不
  干扰生产领取状态——P3 2026-09-02: docstring 同步——原仍写 materials）。

流程:
  ① --extract: 读 pipeline_leads（sub_id 过滤 + verdict=relevant + score 排序）
     → 输出标注表（title/body 前 200 字/server 判定/空标注栏）— 存 audits/
  ② 人工标注: 每行补 TRUE=relevant|irrelevant（看 body 判意图——帖主在找
     工具/求推荐 = relevant——分享/故事/广告 = irrelevant）
  ③ --score: 读人工标注 → 统计:
     假阳性率 = 服务端判 relevant 但人工标 irrelevant / 总数（池内假信号）
     → 高 → 服务端判真过宽/词表太泛（池里垃圾多 → A1 草稿质量差）
     → 低 → 池质量 OK（判真单点化有效）

用法（VPS——本地 marketing.db 有 pipeline_leads 即可）:
  python a1_judge_audit.py --extract --sub 284 --n 10 --out audit_284.md
  # 人工编辑 audit_284.md 每行补 TRUE=relevant|irrelevant
  python a1_judge_audit.py --score audit_284.md
"""
import argparse
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)


def _markdown_rows(text: str) -> list[tuple[str, str, str]]:
    """解析标注表 → [(server_verdict, human_verdict, title)]。
    只收已标注行 (TRUE=relevant|irrelevant — 排除未填 ______ — 2026-09-02
    阶段2: \\w 含下划线会把未标注行误计入 — score 只统计已标注)。"""
    # 行格式: "  server=relevant (score N) → TRUE=______"
    rows = []
    cur_title = ""
    for line in text.splitlines():
        m = re.search(r'— "([^"]+)"', line)
        if m:
            cur_title = m.group(1)
        m2 = re.search(r"server=(\w+).*?→ TRUE=(relevant|irrelevant)", line)
        if m2:
            rows.append((m2.group(1), m2.group(2), cur_title))
    return rows


def extract(args) -> None:
    """读 pipeline_leads (营销管线正式表) → 标注表（服务端已判 relevant——
    复核池内假阳性）。2026-09-02 阶段3: 数据源从 materials 切 pipeline_leads。"""
    import marketing_db
    if not os.path.isdir("/opt/vibedollar"):
        marketing_db.init_db()  # 本地开发库可能无新列 — 幂等建表
    mk = marketing_db.connect()
    try:
        rows = mk.execute(
            "SELECT post_id, subreddit, title, body, score, verdict, reason "
            "FROM pipeline_leads WHERE sub_id=? AND verdict='relevant' "
            "ORDER BY score DESC, id DESC LIMIT ?",
            (args.sub, args.n)).fetchall()
    finally:
        mk.close()
    if not rows:
        print(f"pipeline_leads 无 sub {args.sub} 已评相关帖 — "
              f"先跑 lead_judge_sync 落库 (或 migrate_materials_to_pipeline)")
        return
    product = ""
    # 尝试补产品名 (pipeline_leads 自带 product — 优先)
    try:
        mk = marketing_db.connect()
        p = mk.execute(
            "SELECT product FROM pipeline_leads WHERE sub_id=? AND product!='' "
            "LIMIT 1", (args.sub,)).fetchone()
        if not p:
            p = mk.execute(
                "SELECT case_name FROM subscriptions WHERE sub_id=? LIMIT 1",
                (args.sub,)).fetchone()
        if p:
            product = str(p[0])[:30]
        mk.close()
    except Exception:  # noqa: BLE001
        pass
    lines = [f"# 判真复核标注表 (sub {args.sub} — {product})",
             f"标注: 看 body 判帖主意图 — 找工具/求推荐/抱怨痛点 = relevant；"
             f"分享/成功故事/广告 = irrelevant。每行补 TRUE=relevant|irrelevant", ""]
    for r in rows:
        body = (r["body"] or "")[:200].replace("\n", " ")
        lines.append(f"- [post={r['post_id']}] r/{r['subreddit']} — "
                     f"\"{r['title']}\"")
        lines.append(f"  body: {body}")
        lines.append(f"  server=relevant (score {r['score']}) "
                     f"[{r['reason'][:40] if r['reason'] else ''}] → TRUE=______")
        lines.append("")
    out = args.out or os.path.join(
        "/opt/vibedollar/marketing/audits" if os.path.isdir("/opt/vibedollar")
        else os.path.join(ROOT, "data", "marketing", "audits"),
        f"judge_{time_str()}_{args.sub}.md")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"已输出标注表 {len(rows)} 条 → {out}")
    print("人工编辑补 TRUE=relevant|irrelevant 后跑 --score")


def time_str() -> str:
    import time
    return time.strftime("%Y%m%d")


def score(args) -> None:
    text = open(args.score, encoding="utf-8").read()
    rows = _markdown_rows(text)
    if not rows:
        print("未找到标注（格式: server=... → TRUE=...）")
        return
    # 全部 server=relevant (materials 只存服务端判 relevant) — 人工标
    # irrelevant = 服务端误判 (池内假信号)
    human_rel = sum(1 for _, t, _ in rows if t == "relevant")
    human_irr = sum(1 for _, t, _ in rows if t == "irrelevant")
    n = len(rows)
    print(f"样本 {n} 条 | 人工标相关 {human_rel} | 人工标不相关 {human_irr}")
    rate = human_irr / max(n, 1)
    print(f"假阳性率（服务端判 relevant 但人工标 irrelevant）: "
          f"{human_irr}/{n} = {rate:.0%}")
    if n >= 5:
        if rate > 0.3:
            print("→ 池内假信号多: 服务端判真过宽/词表太泛 — 需词表聚焦或调词效过滤")
        else:
            print("→ 池质量可接受（判真单点化有效 — 服务端相关判定属实率高）")
    else:
        print("→ 样本 <5 — 建议扩大抽样（--n 20+）")
    # 记录复核结果 (decisions — 供 mkt_check/趋势)
    try:
        import marketing_db
        from marketing_db import insert_decision
        insert_decision("判真复核", os.path.basename(args.score), "a1_judge_audit",
                        "ok" if rate <= 0.3 else "warn",
                        f"sample={n} relevant={human_rel} irrelevant={human_irr} "
                        f"fp_rate={rate:.0%}")
        print("✅ 复核结果已记录 decisions")
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ 记录失败: {str(e)[:50]}")


def main() -> None:
    ap = argparse.ArgumentParser(description="判真质量复核（本地 materials 抽样真值法）")
    ap.add_argument("--extract", action="store_true", help="抽样+出标注表")
    ap.add_argument("--sub", type=int, default=0, help="订阅 id")
    ap.add_argument("--n", type=int, default=10, help="抽样条数")
    ap.add_argument("--out", default="", help="标注表输出")
    ap.add_argument("--score", default="", help="标注表路径 → 统计假阳性率")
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
