#!/usr/bin/env python3
"""v2 阶段 3: eval_pool 规则蒸馏工具 (P3 人工审阅入口)。

用法:
  python tools/distill.py                  → 跑一轮蒸馏 + 显示待审候选
  python tools/distill.py --review         → 只显示待审候选 (不蒸馏)
  python tools/distill.py --accept 1,2,3   → 接受候选 (审阅通过, 供更新 lexicon)
  python tools/distill.py --reject 4,5     → 拒绝候选
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    from vibedollar_v2.pipeline.distill import distill, pending_rules, review, summary

    if "--review" in sys.argv:
        pass  # 只显示, 不蒸馏
    else:
        print("=== 蒸馏 (eval_pool → 候选规则) ===")
        r = distill()
        print(f"  新候选 {r['candidates']} | 训练样本 {r['trained']}")
        for t in r["top"]:
            print(f"    [{t['freq']}x] {t['phrase']}")

    # 接受/拒绝
    acc = rej = None
    if "--accept" in sys.argv:
        i = sys.argv.index("--accept")
        acc = [int(x) for x in sys.argv[i + 1].split(",") if x.strip()]
    if "--reject" in sys.argv:
        i = sys.argv.index("--reject")
        rej = [int(x) for x in sys.argv[i + 1].split(",") if x.strip()]
    if acc or rej:
        rv = review(acc, rej)
        print(f"\n[审阅] 接受 {rv['accepted']} | 拒绝 {rv['rejected']}")

    print("\n=== 待审候选 ===")
    pending = pending_rules()
    print(f"  pending {len(pending)} 条")
    for p in pending[:20]:
        print(f"    id={p['id']:4} [{p['freq']}x] {p['phrase']}")

    s = summary()
    print(f"\n=== 汇总 ===\n  pending {s['pending']} | accepted {s['accepted']}")


if __name__ == "__main__":
    main()
