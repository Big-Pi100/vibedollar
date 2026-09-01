#!/usr/bin/env python3
"""kw_effect.py — 应用侧词效过滤 (2026-09-01 用户定调)。

营销自动化 = 基于 vibedollar 领取数据 (vibe_leads + submit_score 回传)
驱动的应用层。A1/A3/B5 共用: 按【评分相关率】过滤词/候选帖 —
scoring_feedback (营销自己回传的 relevant/irrelevant 统计) — 评过
≥3 次且相关率 <30% 的词 → 剔除 (有效词表才喂 LLM — 数据驱动)。
⚠️ 边界: 只读营销回传数据 (marketing.db 侧 PG 只读) — 不动 vibedollar
服务端词表机制 (产品核心)。
"""
import os
import sys

os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

_MIN_N = 3      # 评过 ≥3 次才统计
_MIN_REL = 0.3  # 相关率 <30% 剔除


def low_rel_kws() -> set[str]:
    """scoring_feedback 相关率 <30% 的词集合 (评过 ≥3 次)。"""
    sys.path.insert(0, "/opt/vibedollar")
    try:
        from vibedollar_v2.pipeline.db import db_conn
        pg = db_conn()
        rows = pg.execute(
            "SELECT kw, COUNT(*) AS n, "
            "SUM(CASE WHEN user_verdict='relevant' THEN 1 ELSE 0 END) AS rel "
            "FROM scoring_feedback WHERE kw IS NOT NULL AND kw != '' "
            "GROUP BY kw HAVING COUNT(*) >= %s", (_MIN_N,)).fetchall()
        pg.close()
    except Exception:  # noqa: BLE001
        return set()
    return {r["kw"] for r in rows if (r["rel"] or 0) / r["n"] < _MIN_REL}


def filter_kws(kws: list[str]) -> tuple[list[str], int]:
    """按词效过滤词表 (剔除低相关率词)。"""
    bad = low_rel_kws()
    if not bad:
        return kws, 0
    kept = [k for k in kws if k not in bad]
    return kept, len(kws) - len(kept)


def filter_posts(posts: list[dict]) -> tuple[list[dict], int]:
    """按帖的 kw 过滤候选 (低相关率词产生的帖剔除)。"""
    bad = low_rel_kws()
    if not bad:
        return posts, 0
    kept = [p for p in posts
            if not ((p.get("kw") or "") in bad)]
    return kept, len(posts) - len(kept)
