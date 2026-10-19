"""帖子热度刷新腿 (2026-10-18, 方案 B; 晚间改为**按可见度**挑 = 方案 A)。

## 为什么存在

`post_store.score` / `comments_count` 是 **首次入库时的快照** —— `upsert_posts` 用
`INSERT OR IGNORE`（PG 侧归一为 `ON CONFLICT DO NOTHING`），全仓没有任何一处
`UPDATE post_store.score`。结果：一条帖抓到 2 赞、涨到 500 赞，库里永远是 2。
热帖榜（`vibe_sub_top_posts`）与线索热度（`vibe_leads.heat_score`）因此系统性偏低。

## 挑哪些帖刷（2026-10-18 晚改：按"会被谁看到"挑）

旧口径按 `created_utc DESC` 排，冷启动时全体并列 → 每轮实际选中**全局最新的 100 条**。
生产实测：400 条刷新全落在帖龄 0–2 小时、只覆盖 77/215 个活跃 sub，而用户看的是
`sort=score` 的**榜头** —— 两者几乎不重叠，榜头 `heat_age_h` 恒为 null。

现在改成**按榜上名次挑**：活跃 sub × 90 天内，每个 sub 按赞数排出 `rn`，只取
`rn <= TOP_K`，再按 `rn` 横扫。效果：**所有 sub 的 #1 在第一小时内刷完**，然后 #2、#3 ……

## 写放大预算

| 约束 | 值 | 理由 |
|---|---|---|
| 池 | 活跃 sub × 90 天（榜的默认窗口） | 刷用户真会看到的语料 |
| 名次上限 | 每个 sub 前 100 名 | 榜尾没人看，刷了是浪费 |
| 单轮批量 | 100 条 = 2 次请求 | 48 轮/天 = 4,800 条/天 |
| 每帖次数 | 帖龄 ≤14 天：4 次；更老：**1 次** | 老帖赞数已定型，一次读数就能永久修正 |
| 同帖间隔 | ≥ 30 分钟 | 防抖（`heat_refreshed_at`） |
| 刷新范围 | 活跃订阅的 sub 清单 | 没有活跃订阅 = 没人在看这些数 |
| 让路 | 近 10 分钟撞过 429 → 跳过 | 这是可选增益，不许挤占取货 |

为什么老帖只刷 1 次：它们的首次快照往往是"幼年值"（帖刚发几小时就被抓），错得最离谱
—— 生产实测 r/indiehackers 90 天最高赞只有 51、r/NoStupidQuestions 全库最高 2。
**读一次就能把这个错永久修掉**，是整条腿上性价比最高的一笔。

## 口径（读面必须能解释）

- `heat_age_h = null` + `heat_attempts = 0` → 从没试过，值仍是首次快照
- `heat_age_h = null` + `heat_attempts > 0` → 试过，但档案里查不到这条帖
- `heat_age_h = 0.5` → 半小时前**真的读到过**

`heat_age_h` 只认 `heat_ok_at`（成功读数），不认 `heat_refreshed_at`（尝试）——
否则"查不到"会被读成"刚刷过"，客户 §5.2 的误判就是这么来的。
"""
from __future__ import annotations

import time

# 2026-10-19 提批: chunk 已到 300 (单请求 2.08s 全返), 而 BATCH=100 让单次请求只装 100 条
# —— 捞取能力吃不满、产能被卡在 100x2=200 条/小时, 覆盖不了 48h 全量回刷的需求(~710/h)。
# 400 = 2 个请求(300+100) + DB 写 400 行, 实测约 14s/轮; 30min 一轮 -> 800 条/小时。
BATCH = 500
WINDOW_DAYS = 90          # 池 = 榜的默认窗口（不是 14 天：榜首往往是老帖）
TOP_K = 100               # 每个 sub 只看前 K 名
RECENT_DAYS = 14          # 帖龄 <= 这些天算"还在动"
RECENT_CAP = 4            # 还在动的帖最多刷几次
OLD_CAP = 1               # 已定型的老帖只刷一次（修正幼年快照）
MIN_GAP = 1800
# 2026-10-19 实测: chunk=300 一轮 2.08s (168 ids/s), chunk=50 要 7 个串行请求 14.66s
# (23.9 ids/s) —— **422 是按请求频率算的, 批次越小越容易撞**。
CHUNK = 300
LET_RATE_LIMIT_WINDOW = 600


def active_subs() -> list[str]:
    """活跃订阅清单里的 sub（热度刷新的作用域）。失败返回空 = 本轮跳过。

    为什么**不**回退到全库: 库里 118 万+ 帖, 全库扫一遍只为刷几条无人看的帖,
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
        print(f"[heat-refresh] ⚠️ 读订阅清单失败 (跳过本轮): {type(e).__name__}: {str(e)[:80]}")
        return []


def tick_once(limit: int = BATCH, window_days: int = WINDOW_DAYS,
              max_refresh: int = RECENT_CAP, min_gap: int = MIN_GAP,
              provider=None, top_k: int = TOP_K,
              recent_days: int = RECENT_DAYS, old_cap: int = OLD_CAP) -> dict:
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

    # ── ① aging 队列优先（2026-10-19 owner 口径: 所有 sub + 48h 窗口）──────
    # 全库、**不看 score** —— score 是首次快照，拿它筛候选是循环论证
    # （快照 1 赞、真实 500 赞的爆款会被永久排除，而那最该修）。
    aging = ps.heat_candidates_aging(limit=limit)
    ids = list(aging)

    # ── ② 剩余预算给榜上队列（active sub 的榜头，保"会被看到"的准确度）────
    rest = int(limit) - len(ids)
    if rest > 0 and subs:
        ids += ps.heat_candidates(limit=rest, window_days=window_days,
                                  max_refresh=max_refresh, min_gap=min_gap,
                                  subs=subs, top_k=top_k,
                                  recent_days=recent_days, old_cap=old_cap)
    # 两个队列时间窗基本不重叠，但去重一次（aging 的帖也可能在榜上）
    seen = set()
    ids = [x for x in ids if not (x in seen or seen.add(x))]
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
        # 缺失也送进去（推尝试计数，避免每轮重复选中），但 apply_heat_refresh
        # 不会给它写 heat_ok_at —— 读面因此不会声称"读到过"。
        rows.append((pid, v.get("score"), v.get("comments_count")) if v
                    else (pid, None, None))
    st = ps.apply_heat_refresh(rows)
    return {"candidates": len(ids), "aging": len(aging),
            "fetched": fetched, "missing": len(ids) - fetched,
            "ok": st.get("ok", 0), "updated": st.get("updated", 0),
            "removed": sum(1 for v in got.values() if v.get("removed")),
            "scope_subs": len(subs), "t": round(time.time() - t0, 1)}
