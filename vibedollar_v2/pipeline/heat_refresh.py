"""帖子热度刷新腿 (2026-10-18, 方案 B)。

## 为什么存在

`post_store.score` / `comments_count` 是 **首次入库时的快照** —— `upsert_posts` 用
`INSERT OR IGNORE`（PG 侧归一为 `ON CONFLICT DO NOTHING`），全仓没有任何一处
`UPDATE post_store.score`。结果：一条帖抓到 2 赞、涨到 500 赞，库里永远是 2。
热帖榜（`vibe_sub_top_posts`）与线索热度（`vibe_leads.heat_score`）因此系统性偏低。

## 怎么刷（写放大预算）

| 约束 | 值 | 理由 |
|---|---|---|
| 时间窗 | 最近 14 天 | 老帖赞数已定型，刷了是浪费 |
| 每帖次数 | 最多 4 次 | 之后永久退出（`heat_refresh_n`） |
| 同帖间隔 | ≥ 30 分钟 | 防抖（`heat_refreshed_at`） |
| 单轮批量 | 100 条 = 2 次请求 | 1200 请求/天上限；取货腿优先 |
| 刷新范围 | 活跃订阅的 sub 清单 | 只刷用户真会看到的语料 |
| 让路 | 近 10 分钟撞过 429 → 跳过 | 这是可选增益，不许挤占取货 |

选择顺序是 `heat_refresh_n ASC, heat_refreshed_at ASC, created_utc DESC` ——
**谁被刷得最少谁先**，天然轮转（只按时间排会让新帖永远霸占预算）。

## 口径（读面必须能解释）

- `heat_age_h = null` → 这条帖**从未刷新**，值仍是首次快照
- `heat_age_h = 0.5` → 半小时前刚回写过
"""
from __future__ import annotations

import time

BATCH = 100
WINDOW_DAYS = 14
MAX_REFRESH = 4
MIN_GAP = 1800
CHUNK = 50
LET_RATE_LIMIT_WINDOW = 600


def active_subs() -> list[str]:
    """活跃订阅清单里的 sub（热度刷新的作用域）。失败返回空 = 本轮跳过。

    为什么**不**回退到全库: 库里 200 万+ 帖, 全库扫一遍只为刷几条无人看的帖,
    既费 IO 又会跟取货腿抢 ArcticShift 配额。没有活跃订阅 = 没有任何人在看这些数。
    """
    try:
        from vibedollar_v2.pipeline.db import db_conn
        c = db_conn()
        try:
            rows = c.execute(
                "SELECT DISTINCT LOWER(psl.sub) FROM product_sub_list psl "
                "JOIN product_subs ps ON ps.id = psl.sub_id "
                "WHERE ps.status = 'active'").fetchall()
        finally:
            c.close()
        return [str(r[0]) for r in rows if r and r[0]]
    except Exception as e:  # noqa: BLE001 — 作用域拿不到不该挡住整腿
        print(f"[heat-refresh] ⚠️ 读订阅清单失败 (回退全库): {type(e).__name__}: {str(e)[:80]}")
        return []


def tick_once(limit: int = BATCH, window_days: int = WINDOW_DAYS,
              max_refresh: int = MAX_REFRESH, min_gap: int = MIN_GAP,
              provider=None) -> dict:
    """跑一轮热度刷新。返回统计（调度器写 run_log 用）。"""
    t0 = time.time()
    # 让路: 限流期不抢请求
    try:
        from vibedollar_v2.pipeline.providers import arctic_shift_provider as _as
        if _as.rate_limited_recently(LET_RATE_LIMIT_WINDOW):
            return {"skipped": "rate_limited", "candidates": 0, "updated": 0}
    except Exception:  # noqa: BLE001 — 探针失败不影响主流程
        pass

    from vibedollar_v2.pipeline import post_store as ps
    subs = active_subs()
    if not subs:
        return {"skipped": "no_active_subs", "candidates": 0, "updated": 0}
    ids = ps.heat_candidates(limit=limit, window_days=window_days,
                             max_refresh=max_refresh, min_gap=min_gap,
                             subs=subs)
    if not ids:
        return {"candidates": 0, "fetched": 0, "missing": 0, "updated": 0,
                "removed": 0, "scope_subs": len(subs), "t": round(time.time() - t0, 1)}

    if provider is None:
        try:
            from vibedollar_v2.pipeline.providers.arctic_shift_provider import \
                ArcticShiftProvider
            provider = ArcticShiftProvider()
        except Exception as e:  # noqa: BLE001
            return {"error": f"provider: {type(e).__name__}: {str(e)[:80]}",
                    "candidates": len(ids), "updated": 0}

    try:
        got = provider.fetch_posts_by_ids(ids, chunk=CHUNK)
    except Exception as e:  # noqa: BLE001
        return {"error": f"fetch: {type(e).__name__}: {str(e)[:80]}",
                "candidates": len(ids), "updated": 0}

    fetched = sum(1 for pid in ids if pid in got)
    rows = []
    for pid in ids:
        v = got.get(pid)
        rows.append((pid, v.get("score"), v.get("comments_count")) if v
                    else (pid, None, None))   # 缺失也计一次刷新 (否则每轮重复选中)
    n = ps.apply_heat_refresh(rows)
    return {"candidates": len(ids), "fetched": fetched, "missing": len(ids) - fetched,
            "updated": n,
            "removed": sum(1 for v in got.values() if v.get("removed")),
            "scope_subs": len(subs), "t": round(time.time() - t0, 1)}
