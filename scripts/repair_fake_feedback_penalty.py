#!/usr/bin/env python3
"""修复假反馈造成的词降权污染 (2026-09-22 P0 事故的**已发生伤害**)。

事故: 素材采集器 (case_sources/material/run.py) 的适配器把"整批没判出来"
写成 irrelevant + score 0 + 空理由 —— 实测 18,143 条进 scoring_feedback,
回灌链每条扣 -3 (钳 -30), 把 8 个产品的 35~56 个源词 avg_score 打到 <= -6
(F2 退役线)。生产者已修 (llm.py 的 JSON 提取 + run.py 不伪造 + consume_feedback
证据门槛)。本脚本修复**已经写进 product_keywords 的伤害**:

  ① 事故签名的反馈行 → 标 consumed=1 (永不降权, **不删** — 保留为审计证据);
  ② 受影响的 (product_id, kw) → 按**有证据的**反馈重放一遍算出应得 avg_score。

口径与 consume_feedback 完全一致 (FEEDBACK_PENALTY / trust 减半 / -30 钳位 /
lead 已被翻转的不计)。默认 dry-run, 加 --apply 才写。

用法:
  python scripts/repair_fake_feedback_penalty.py            # 只报告
  python scripts/repair_fake_feedback_penalty.py --apply    # 落库 + 落证据
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
if _here in sys.path:
    sys.path.remove(_here)
    sys.path.append(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

# 事故签名: 判"无关"但既无分数也无理由 —— 本项目没有任何合法生产者会这样写
# (人端 app: 1/60; agent 端: 必带 reason; 服务端 invalid 回灌: reason='delivered-invalid')
FAKE_WHERE = ("f.user_verdict='irrelevant' AND COALESCE(f.user_score,0)=0 "
              "AND COALESCE(f.user_reason,'')=''")
ARTIFACT = os.path.join(ROOT, "scripts", "fake_feedback_repair_%s.json"
                       % time.strftime("%Y%m%d"))


def _replay_penalty(rows, penalty, clamp, threshold):
    """重放一批反馈 → (应得 avg_score, 生效数, 已翻转数, 被重放的行 id)。

    "被重放的行 id" 必须在 --apply 时标 consumed=1: 这些行的效果已经**烘进**重算出来的
    avg_score 里了, 若留下 consumed=0, 下一次每日回灌会把它们**再扣一遍** (双扣)。
    """
    ids: list = []
    avg, applied, reverted = 0.0, 0, 0
    for fid, trust, lp_status, is_fake in rows:
        if is_fake:
            continue               # 事故行: 不参与 (另有 FAKE_WHERE 统一标记)
        ids.append(fid)
        if lp_status and lp_status != "rejected":
            reverted += 1          # C-4(a): 已被翻转 → 当时就没扣
            continue
        p = penalty * (0.5 if trust < threshold else 1.0)
        avg = clamp if avg + p < clamp else avg + p
        applied += 1
    return avg, applied, reverted, ids


def main() -> int:
    ap = argparse.ArgumentParser(description="修复假反馈造成的词降权污染")
    ap.add_argument("--apply", action="store_true", help="真的落库 (默认只报告)")
    args = ap.parse_args()

    from vibedollar_v2.pipeline.metrics import _conn
    from vibedollar_v2.pipeline import word_optimizer as wo
    c = _conn()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    out = {"ts": now, "apply": bool(args.apply), "fake_rows": 0,
           "pairs": [], "subs": {}}
    try:
        fake_n = c.execute("SELECT COUNT(*) FROM scoring_feedback f WHERE "
                           + FAKE_WHERE).fetchone()[0]
        out["fake_rows"] = int(fake_n)
        print("事故签名反馈行: %d" % fake_n)
        by_sub = c.execute(
            "SELECT f.sub_id, COUNT(*) FROM scoring_feedback f WHERE " + FAKE_WHERE
            + " GROUP BY 1 ORDER BY 2 DESC").fetchall()
        out["subs"] = {str(r[0]): int(r[1]) for r in by_sub}
        print("  分布: %s" % ", ".join("sub%s:%d" % (r[0], r[1]) for r in by_sub))

        pairs = c.execute(
            "SELECT DISTINCT ps.product_id, f.kw FROM scoring_feedback f "
            "LEFT JOIN product_subs ps ON ps.id=f.sub_id "
            "WHERE " + FAKE_WHERE + " AND COALESCE(ps.product_id,0) != 0 "
            "ORDER BY 1, 2").fetchall()
        print("受影响 (product, kw) 组合: %d" % len(pairs))
        consumed_ids: list = []   # 被重放 (效果已烘进 avg_score) 的有证据行 id

        for product_id, kw in pairs:
            cur = c.execute("SELECT avg_score, COALESCE(status,'') FROM product_keywords "
                            "WHERE product_id=? AND kw=?", (product_id, kw)).fetchone()
            if not cur:
                continue
            rows = c.execute(
                "SELECT f.id, COALESCE(t.trust_rate, 1.0), COALESCE(lp.status, ''), "
                "CASE WHEN COALESCE(f.user_score,0)=0 AND COALESCE(f.user_reason,'')='' "
                "THEN 1 ELSE 0 END "
                "FROM scoring_feedback f "
                "JOIN product_subs ps ON ps.id = f.sub_id "
                "LEFT JOIN feedback_trust t ON t.api_key = f.api_key "
                "LEFT JOIN lead_pool lp ON lp.id = f.lead_id "
                "WHERE f.user_verdict='irrelevant' AND f.kw=? AND ps.product_id=?",
                (kw, product_id)).fetchall()
            new_avg, applied, reverted, replayed_ids = _replay_penalty(
                rows, wo.FEEDBACK_PENALTY, -30.0, wo.TRUST_THRESHOLD)
            n_fake = sum(1 for r in rows if r[3])
            consumed_ids.extend(replayed_ids)
            rec = {"product_id": product_id, "kw": kw, "before": cur[0],
                   "after": new_avg, "status": cur[1], "fake_in_pair": n_fake,
                   "honest_applied": applied, "reverted": reverted}
            out["pairs"].append(rec)
            if cur[0] != new_avg:
                print("  p%-5s %-44s avg %-8s -> %-8s (事故行 %-4d 有证据 %-3d 已翻转 %d) [%s]"
                      % (product_id, str(kw)[:44], cur[0], new_avg, n_fake,
                         applied, reverted, cur[1]))
            if args.apply:
                c.execute("UPDATE product_keywords SET avg_score=?, last_observed=? "
                          "WHERE product_id=? AND kw=?",
                          (new_avg, now, product_id, kw))

        if args.apply:
            n = c.execute("UPDATE scoring_feedback SET consumed=1 WHERE "
                          + FAKE_WHERE.replace("f.", "")).rowcount
            out["marked_consumed"] = int(n)
            print("已标 consumed=1 的事故行: %d" % n)
            # 被重放的有证据行也要标 —— 否则每日回灌会把它们再扣一遍 (双扣)
            n2 = 0
            for i in range(0, len(consumed_ids), 500):
                chunk = consumed_ids[i:i + 500]
                ph = ",".join("?" * len(chunk))
                n2 += c.execute("UPDATE scoring_feedback SET consumed=1 "
                                "WHERE id IN (%s) AND consumed=0" % ph, chunk).rowcount
            out["marked_replayed"] = int(n2)
            print("已标 consumed=1 的被重放有证据行: %d (防双扣)" % n2)
            c.commit()
            with open(ARTIFACT, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=1)
            print("证据落盘: %s" % ARTIFACT)
        else:
            print("\n[dry-run] 改动条数: %d 个 (product, kw); 未写库 (加 --apply 落库)"
                  % sum(1 for r in out["pairs"] if r["before"] != r["after"]))
    finally:
        c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
