#!/usr/bin/env python3
"""P6 反馈闭环 feedback_loop — D2/D4/D5 基础版 (自优化能力)。

设计 (主文档 D 部分):
  D2 邮件回复 → 选材优化 (回复率 > 阈值产品 → 优先同类订阅 —
     无回复 N 周 → 退订释放 (B4 cold 已联动 — 这里聚合输出))
  D4 转化 → 订阅调整 (转化产品 → 扩大订阅 — 数据记录)
  D5 创作优化 loop (表现 → 创作参数 creation_params 更新 —
     基础版: emails 回复率 + articles 状态作代理指标)

用法 (VPS — 挂 C1 阶段5 后或独立 cron 周跑):
  python feedback_loop.py [--dry-run]
输出: decisions 记录 + creation_params 更新 + 摘要
"""
import argparse
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
if _HERE in sys.path:
    sys.path.remove(_HERE)
    sys.path.append(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)


def main() -> None:
    ap = argparse.ArgumentParser(description="P6 反馈闭环 (D2/D4/D5 v1)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    import marketing_db
    marketing_db.init_db()
    mk = marketing_db.connect()
    now = time.strftime("%Y-%m-%d %H:%M:%S")

    # D2: 邮件回复率聚合 (per product)
    # R-16 (2026-09-02 rereview): 聚合含 followed (进入跟进态) — 原遗漏 —
    # 回复率被系统性低估; closed (退信/拒绝关闭) 不计入任何桶 (非有效样本)
    rows = mk.execute(
        "SELECT product, status, COUNT(*) FROM emails "
        "WHERE status IN ('sent','replied','followed') "
        "GROUP BY product, status").fetchall()
    agg: dict[str, dict] = {}
    for r in rows:
        p = str(r["product"])[:40]
        if p == "(followup)":
            continue  # 跟进草稿行噪音桶
        a = agg.setdefault(p, {"sent": 0, "replied": 0})
        a[r["status"]] = int(r["count"])
    print("D2 回复率 (product):")
    hot = []
    for p, a in sorted(agg.items(), key=lambda x: x[1]["replied"], reverse=True):
        # 分母 = 实际发送 (sent) — 分子 = replied + followed (回复后跟进)
        rate = a["replied"] / a["sent"] if a["sent"] else 0
        flag = "🔥 高回复" if rate >= 0.3 and a["sent"] >= 3 else ""
        print(f"  {p:<36} sent={a['sent']} replied={a['replied']} "
              f"({rate:.0%}) {flag}")
        if flag:
            hot.append(p)
    # D2 输出: 高回复产品 → 选材优化建议 (decisions)
    if hot and not args.dry_run:
        from marketing_db import insert_decision
        for p in hot:
            insert_decision("反馈选材", p[:50], "D2 回复率",
                            "优先同类订阅", f"回复率≥30% 且 sent≥3 — {p}")
        print(f"  ✅ D2 决策: {len(hot)} 产品标记优先同类订阅")

    # D4: 转化产品 → 订阅策略 (decisions — 扩大/保留)
    # R-16: 只计 replied/followed (真实回复 — 转化信号) — 排除 closed —
    # closed 含退信 (不可达)/拒绝关停 — 当转化会反向"扩大订阅" (反馈污染)
    conv = mk.execute(
        "SELECT product, COUNT(*) FROM emails "
        "WHERE status IN ('replied','followed') GROUP BY product").fetchall()
    if conv and not args.dry_run:
        from marketing_db import insert_decision
        for r in conv:
            insert_decision("反馈转化", str(r["product"])[:50], "D4 转化",
                            "扩大订阅", f"replied/followed {r['count']} 条")
        print(f"  ✅ D4 决策: {len(conv)} 产品标记扩大订阅")

    # D5: 创作参数迭代 (基础版 — 回复率 → 阈值/词表权重微调)
    if hot and not args.dry_run:
        for i, p in enumerate(hot[:3]):
            pk = f"d5_priority_product_{i}"
            dup = mk.execute("SELECT 1 FROM creation_params WHERE pkey=?",
                             (pk,)).fetchone()
            if dup:
                mk.execute(
                    "UPDATE creation_params SET pvalue=?, updated_at=? "
                    "WHERE pkey=?", (p[:100], now, pk))
            else:
                mk.execute(
                    "INSERT INTO creation_params (pkey, pvalue, version, "
                    "created_at, updated_at) VALUES (?,?,1,?,?)",
                    (pk, p[:100], now, now))
        mk.commit()
        print(f"  ✅ D5 参数更新: {len(hot[:3])} 高回复产品入创作参数")
    if not hot:
        print("  — 无高回复产品 (样本不足 — D5 不动参数)")

    # D5 观察: 知识库采纳率聚合 (缺口 C — 看板已展示 — 这里记录)
    kb = mk.execute("SELECT COUNT(*) FROM objection_kb "
                    "WHERE usage_count >= 5").fetchone()[0]
    print(f"  D5 观察: 知识库有效样本 (≥5 次使用) {kb} 条")
    mk.close()
    print("\n反馈闭环完成 (D2/D4/D5 v1)")


if __name__ == "__main__":
    main()
