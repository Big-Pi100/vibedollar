#!/usr/bin/env python3
"""V3 sub_system sub 体系 (M5, 2026-08-19 V3 方案 §12/§4.4)。

- MAX_SUB_MONITOR = 100 (独立常量, 2026-08-19 用户定调)
- sub_feedback.top_kws: 词关联 (v5: sub 与 keyword 相关, 不绑 product)
  → product_match 入池时按 (sub, kw) 记录; 供稳态匹配限 sub 范围
- LLM 换血闭环 (与词同构): 表现差/容量不足 → expand_subreddits 生成新 sub → 替换低效
- sub_optimize_log: 换血日志
"""
import os
from vibedollar_v2.pipeline.db import db_conn
from vibedollar_v2.subname import norm_sub  # 2026-09-10: sub 名归一化 (修 lstrip("r/") BUG)
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent

MAX_SUB_MONITOR = 100        # sub 池容量 (v8 用户定调; 词池保持 20)
TOP_KWS_LIMIT = 20           # top_kws 每 sub 最多词数
SUB_REPLACE_PER_RUN = 5      # 每次换血最多替换数


def _conn():
    conn = db_conn()
    # 2026-08-19: WAL + busy_timeout — 多进程 (mcp-server/v3-backend) 写冲突防护
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    init_tables(conn)
    return conn


def init_tables(conn: sqlite3.Connection | None = None) -> None:
    """幂等: sub_feedback.top_kws 迁移。

    2026-09-12: 去掉 `sub_optimize_log` 建表 —— 该表的写入代码早已注释
    （换 sub 链走 `optimize_log`/`sub_feedback`），只剩 init 每次把空表建回来，
    导致"清理过的死表复活"。DB 侧已 DROP（见 docs/pg-schema-producers-consumers-
    20260912.md §4）。
    """
    own = conn is None
    c = conn or db_conn()
    c.execute("""CREATE TABLE IF NOT EXISTS sub_feedback (
        sub TEXT PRIMARY KEY,
        query_count INT DEFAULT 0, hit_count INT DEFAULT 0,
        avg_score REAL DEFAULT 0, last_observed TEXT DEFAULT '',
        status TEXT DEFAULT 'active')""")
    cols = {r[1] for r in c.execute("PRAGMA table_info(sub_feedback)").fetchall()}
    if "top_kws" not in cols:
        c.execute("ALTER TABLE sub_feedback ADD COLUMN top_kws TEXT DEFAULT ''")
    c.commit()
    if own:
        c.close()


# ── top_kws 词关联 (v5) ─────────────────────────────────

def record_top_kws(sub: str, kw: str) -> None:
    """命中帖入池时记录 (sub, kw) 关联: top_kws 追加去重 (限 20)。"""
    if not sub or not kw:
        return
    sub = norm_sub(sub)
    c = _conn()
    try:
        row = c.execute("SELECT top_kws FROM sub_feedback WHERE sub=?", (sub,)).fetchone()
        kws = []
        if row and row[0]:
            kws = [x for x in row[0].split(",") if x]
        if kw not in kws:
            kws.append(kw)
            kws = kws[-TOP_KWS_LIMIT:]
            c.execute("INSERT INTO sub_feedback (sub, top_kws, last_observed, status) "
                      "VALUES (?,?,?,'active') "
                      "ON CONFLICT(sub) DO UPDATE SET top_kws=?, last_observed=?",
                      (sub, ",".join(kws), time.strftime("%Y-%m-%d %H:%M:%S"),
                       ",".join(kws), time.strftime("%Y-%m-%d %H:%M:%S")))
            c.commit()
    finally:
        c.close()


# [废弃 2026-09-09] get_top_kws — 原 读 sub 关联 top 词 (稳态匹配限 sub 范围) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def get_top_kws(sub: str) -> list[str]:
#     """读 sub 关联词 (稳态匹配限 sub 范围用)。"""
#     c = _conn()
#     try:
#         row = c.execute("SELECT top_kws FROM sub_feedback WHERE sub=?", (sub,)).fetchone()
#         return [x for x in (row[0].split(",") if row and row[0] else []) if x]
#     finally:
#         c.close()


# ── 容量 (MAX_SUB_MONITOR=100) ───────────────────────────

def capacity_evict() -> list[str]:
    """超 100 挤出最不活跃 (v3 版, 独立常量; 对齐 v2 evict_sub_low_value)。

    V2 复兴阶段 2-A3: 承诺保护 — 关联欠产订阅的 sub (gap>0) 且 14 天内
    有新帖 → 不参与挤出; 无关联/健康订阅的 sub 优先挤出 (按活跃度)。
    """
    from vibedollar_v2.pipeline.sub_pull import _sub_commitment_map
    from vibedollar_v2.pipeline import post_store
    c = _conn()
    evicted = []
    try:
        active = [r[0] for r in c.execute(
            "SELECT sub FROM sub_monitor WHERE status='active'").fetchall()]
        over = len(active) - MAX_SUB_MONITOR
        if over <= 0:
            return evicted
        gap = _sub_commitment_map(c, active)
        today_ts = int(time.time())
        protected: set[str] = set()
        for sub in active:
            # 2026-09-16: post_store 查询改大小写安全 (原精确 sub=? 对小写名恒 0
            # → 有旧帖的 sub 被误判"14 天无新帖"→ 该保护的反被挤出)。
            if gap.get(sub, 0) > 0:
                max_utc = int(post_store.post_sub_utc_bound(c, sub, "max") or 0)
                if max_utc and today_ts - max_utc < 14 * 86400:
                    protected.add(sub)
        candidates = [s for s in active if s not in protected]
        # 活跃度 key: (last_observed, query_count) 升序 = 最不活跃在前 (优先挤出)
        def _activity_key(sub: str):
            fb = c.execute(
                "SELECT last_observed, query_count FROM sub_feedback WHERE sub=?",
                (sub,)).fetchone()
            return ((fb[0] or "") if fb else "", fb[1] if fb else 0)
        ordered = sorted(candidates, key=_activity_key)
        for sub in ordered[:over]:
            c.execute("UPDATE sub_monitor SET status='retired' WHERE sub=?", (sub,))
            evicted.append(sub)
        if evicted:
            c.commit()
        return evicted
    finally:
        c.close()


# [废弃 2026-09-09] pool_state — 原 查询 sub 池容量状态 (active 数/上限) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def pool_state() -> dict:
#     c = _conn()
#     try:
#         n_active = c.execute(
#             "SELECT COUNT(*) FROM sub_monitor WHERE status='active'").fetchone()[0]
#         return {"active": n_active, "limit": MAX_SUB_MONITOR}
#     finally:
#         c.close()


# ── LLM 换血闭环 (与词同构, §12.2) ─────────────────────

# [废弃 2026-09-09] optimize_sub_pool — 原 LLM 换血闭环 (低效 sub 替换 + 新 sub 入池 + 日志) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def optimize_sub_pool(product: str, cfg=None, api_key: str = "") -> dict:
#     """换血: 表现差/容量不足 → LLM 生成新 sub → 替换低效 → sub_optimize_log。

#     触发 (调用方判定): 池容量不足 或 sub_feedback 整体表现差。
#     新 sub 候选: expand_subreddits(product) (复用 M-sub 生成能力)。
#     """
#     from vibedollar_v2.pipeline.modules.sub_expander import expand_subreddits
#     from vibedollar_v2.pipeline.sub_pull import ensure_sub
#     c = _conn()
#     try:
        # 1. 找低效 sub (观察≥3 且 avg_score ≤ 1/3; 或最不活跃)
#         low = c.execute(
#             "SELECT sub, query_count, avg_score FROM sub_feedback "
#             "WHERE status='active' AND query_count >= 3 AND avg_score <= 0.33 "
#             "ORDER BY avg_score ASC").fetchall()
#         replace_targets = [r[0] for r in low[:SUB_REPLACE_PER_RUN]]
#         if not replace_targets and pool_state()["active"] >= MAX_SUB_MONITOR * 0.9:
            # 容量近满 → 挤最不活跃
#             tgt = c.execute(
#                 "SELECT s.sub FROM sub_monitor s LEFT JOIN sub_feedback f ON f.sub=s.sub "
#                 "WHERE s.status='active' ORDER BY COALESCE(f.avg_score, 999) ASC LIMIT 3").fetchall()
#             replace_targets = [r[0] for r in tgt]
#         if not replace_targets:
#             return {"ok": True, "n_new": 0, "n_replaced": 0, "reason": "no weak sub"}
#     finally:
#         c.close()

    # 2. LLM 生成新 sub 候选
#     if cfg is None:
#         from pipeline.config import Config
#         cfg = Config(deepseek_key="", prompt_dir=ROOT / "prompts")
#     try:
#         candidates = expand_subreddits(product, None, cfg)
#     except Exception as e:  # noqa: BLE001
#         return {"ok": False, "err": str(e)[:80], "n_new": 0, "n_replaced": 0}
#     new_subs = [s["sub"].lstrip("r/") for s in (candidates or []) if s.get("sub")]
    # 2026-08-21 Review H1 修复: 排除交集 — 被替换的低效 sub 不应是 LLM 刚推荐的
    # (否则 retired 后立即被 ensure_sub 复活 → 换血空转)
#     replace_targets = [s for s in replace_targets if s not in new_subs]

    # 3. 替换: 新 sub 入池 (1h 起步, §10.5 校准) + 低效 sub retired
#     n_replaced = 0
#     for sub in replace_targets[:len(new_subs)]:
#         c = _conn()
#         try:
#             c.execute("UPDATE sub_monitor SET status='retired' WHERE sub=?", (sub,))
#             c.commit()
#         finally:
#             c.close()
#         n_replaced += 1
#     for sub in new_subs[:SUB_REPLACE_PER_RUN]:
#         ensure_sub(sub)
#     n_new = min(len(new_subs), SUB_REPLACE_PER_RUN)

    # 4. 日志
#     c = _conn()
#     try:
#         c.execute("INSERT INTO sub_optimize_log (date, api_key, product, n_new_sub, "
#                   "n_replaced_sub, ts) VALUES (?,?,?,?,?,?)",
#                   (time.strftime("%Y-%m-%d"), api_key, product, n_new, n_replaced,
#                    time.strftime("%Y-%m-%d %H:%M:%S")))
#         c.commit()
#     finally:
#         c.close()
#     return {"ok": True, "n_new": n_new, "n_replaced": n_replaced,
#             "candidates": new_subs[:SUB_REPLACE_PER_RUN]}
