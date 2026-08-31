#!/usr/bin/env python3
"""objection_kb_export — 内部看板 (消费层 2) + 内容供给 (消费层 4) 导出器。

设计 (objection-kb-design-20260831.md):
  消费层 2 (内部产品看板): 抱怨分类聚合 → 产品团队消费 (vibedollar 能否
     解决 — 改进信号)
  消费层 4 (内容供给出口): B5 FAQ / A3 选题 / A4 竞品弱点 / A2 措辞 —
     知识库 = D3/D5 输入素材层

用法 (VPS):
  python objection_kb_export.py --dashboard     # 分类聚合 + 采纳率 (CLI 表)
  python objection_kb_export.py --faq           # objection/solution → FAQ 素材
  python objection_kb_export.py --topics        # 高频障碍 → A3 选题素材
  python objection_kb_export.py --competitor    # 竞品条目 → A4 弱点清单
  python objection_kb_export.py --phrases       # 障碍语言高频词 → A2 措辞参考
输出: /opt/vibedollar/marketing/objection_export/ (内部 — 不入公开)
"""
import argparse
import json
import os
import re
import sys
import time
from collections import Counter

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
if _HERE in sys.path:
    sys.path.remove(_HERE)
    sys.path.append(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

OUT_DIR = os.path.join(
    "/opt/vibedollar/marketing" if os.path.isdir("/opt/vibedollar")
    else os.path.join(ROOT, "data", "marketing"), "objection_export")

CATEGORIES = ("封号", "联系障碍", "定价", "功能", "信任", "迁移", "数据")


def _rows(mk, where: str = "1=1") -> list[dict]:
    return mk.execute(
        f"SELECT * FROM objection_kb WHERE {where} ORDER BY id").fetchall()


def dashboard(mk) -> None:
    rows = _rows(mk)
    print("=" * 64)
    print("objection_kb 内部看板 (消费层 2 — 产品改进信号)")
    print("=" * 64)
    print(f"总条目: {len(rows)}")
    by_cat = Counter(r["category"] for r in rows)
    print("\n按分类聚合 (高频 = 产品改进优先级):")
    for cat in CATEGORIES:
        n = by_cat.get(cat, 0)
        bar = "█" * min(n, 30)
        print(f"  {cat:<6} {n:>3}  {bar}")
    print("\n采纳率 (缺口 C — ≥5 次使用才评):")
    usable = [r for r in rows if r["usage_count"] > 0]
    for r in usable:
        ratio = r["effective_count"] / r["usage_count"] if r["usage_count"] else 0
        mark = "✓" if r["usage_count"] >= 5 and ratio >= 0.5 else (
            "⚠️ 低采纳率" if r["usage_count"] >= 5 else "样本不足")
        print(f"  #{r['id']} [{r['category']}] 使用{r['usage_count']} "
              f"有效{r['effective_count']} ({ratio:.0%}) {mark} "
              f"| {str(r['objection'])[:45]}")
    print("\n未解决 (solution 空 — 产品团队可关注):")
    unsolved = [r for r in rows if not r["solution"]]
    for r in unsolved[:10]:
        print(f"  #{r['id']} [{r['category']}/{r['source']}] {str(r['objection'])[:60]}")


def _write(name: str, content: str) -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"  ✅ 已输出: {path}")


def faq(mk) -> None:
    """B5 FAQ 素材: objection (问题) + solution (答案) — 知识库真实对。"""
    rows = [r for r in _rows(mk) if r["solution"]]
    lines = ["# objection_kb FAQ 素材 (B5 官网优化 — 消费层 4)", ""]
    for r in rows[:20]:
        q = str(r["objection"]).strip()
        a = str(r["solution"]).strip()
        lines.append(f"## Q: {q}")
        lines.append("")
        lines.append(f"A: {a}")
        lines.append(f"_(来源: {r['source']}/{r['source_sub']} — "
                     f"证据 {len(json.loads(r['evidence_urls'] or '[]'))} 条)_")
        lines.append("")
    _write("faq_material.md", "\n".join(lines))
    print(f"  FAQ 素材 {len(rows)} 条 (solution 非空)")


def topics(mk) -> None:
    """A3 选题素材: 高频障碍 → '用户卡在 X' 文章主题候选。"""
    rows = _rows(mk)
    by_cat = Counter(r["category"] for r in rows)
    lines = ["# 高频障碍 → A3 选题素材 (消费层 4)", ""]
    lines.append("按分类频次排序的选题候选 (D3 表现驱动 + 知识库内容驱动):")
    lines.append("")
    for cat, n in by_cat.most_common():
        lines.append(f"## {cat} ({n} 条)")
        for r in [x for x in rows if x["category"] == cat][:3]:
            lines.append(f"- {str(r['objection'])[:80]}")
        lines.append("")
    _write("topics_material.md", "\n".join(lines))
    print(f"  选题素材 {len(by_cat)} 类")


def competitor(mk) -> None:
    """A4 竞品弱点清单: 竞品相关条目 → '为什么选我们' 对比页素材。"""
    rows = [r for r in _rows(mk) if r["source_sub"] or r["source"] == "community"]
    # 竞品识别 (review 前瞻标注 — 2026-08-31): builder ④ comp 入料时统一
    # source='comp' 标记 — 此过滤按标记兼容 (source_sub 是来源 subreddit
    # 非竞品标识 — 旧逻辑 comp 入料后失效 — 前瞻修)
    comp = [r for r in rows if r["source"] == "comp" or
            "comp" in str(r["source_sub"]).lower() or
            str(r["source_sub"]).lower().startswith("f5bot")]
    lines = ["# 竞品弱点清单 (A4 — 消费层 4)", ""]
    if comp:
        for r in comp[:10]:
            lines.append(f"- [{r['category']}] {str(r['objection'])[:80]}")
            if r["solution"]:
                lines.append(f"  → 社区方案: {str(r['solution'])[:80]}")
            lines.append("")
    else:
        lines.append("(当前知识库无 comp 来源条目 — 竞品订阅入料后自动补充)")
    _write("competitor_weakness.md", "\n".join(lines))
    print(f"  竞品弱点 {len(comp)} 条")


def phrases(mk) -> None:
    """A2 措辞参考: 障碍语言高频词 — v4.4 模板价值句/相关性句措辞。"""
    text = " ".join(str(r["objection"]) for r in _rows(mk)).lower()
    words = [w for w in re.findall(r"[a-z]{4,}", text)
             if w not in ("with", "that", "this", "they", "have", "from",
                          "about", "their", "would", "there", "what", "when",
                          "your", "them", "been", "were", "into")]
    cnt = Counter(words).most_common(30)
    lines = ["# 障碍语言高频词 → A2 措辞参考 (消费层 4)", "",
             "高频 (客户实际用词 — 写入 v4.4 价值句/相关性句):", ""]
    for w, n in cnt:
        lines.append(f"- {w} ({n})")
    _write("phrases_material.md", "\n".join(lines))
    print(f"  措辞词频 {len(cnt)} 词")


def main() -> None:
    ap = argparse.ArgumentParser(description="objection_kb 看板+内容供给")
    ap.add_argument("--dashboard", action="store_true")
    ap.add_argument("--faq", action="store_true")
    ap.add_argument("--topics", action="store_true")
    ap.add_argument("--competitor", action="store_true")
    ap.add_argument("--phrases", action="store_true")
    args = ap.parse_args()
    if not any((args.dashboard, args.faq, args.topics,
                args.competitor, args.phrases)):
        args.dashboard = True

    import marketing_db
    marketing_db.init_db()
    mk = marketing_db.connect()
    if args.dashboard:
        dashboard(mk)
    if args.faq:
        faq(mk)
    if args.topics:
        topics(mk)
    if args.competitor:
        competitor(mk)
    if args.phrases:
        phrases(mk)
    mk.close()


if __name__ == "__main__":
    main()
