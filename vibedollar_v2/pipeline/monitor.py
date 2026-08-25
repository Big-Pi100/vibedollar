#!/usr/bin/env python3
"""v2 阶段 2: keyword monitor 池 (方案 3.3 + C5 定稿)。

核心创新点落地: 高分词沉淀 → 全局 monitor 池 → 动态分配。
  - 沉淀: decide_kw 判定的 monitor 词 → 入池 (带来源产品/返回率/观测数)
  - 淘汰: 池中词返回率跌破阈值 / 久未观测 → 移除
  - 池满挤出 (C5): 活跃客户优先 > 词返回率高 > 套餐级别 — 挤出低价值词
  - 够量停: 池满即停新增 (省配额, 方案 #8)

表:
  keyword_monitor (kw, source_products, avg_hit, query_count, last_observed, status, created_at)
  sub_monitor    (sub, avg_hit, query_count, last_observed, status, created_at)
"""
import os
from vibedollar_v2.pipeline.db import db_conn
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(Path(__file__).parent.parent.parent / "data" / "mcp_store.db")))

MAX_MONITOR = 20        # 池上限 (C5: 挤出不活跃/低价值)
RETIRE_DAYS = 7         # 久未观测 N 天 → 出池候选
LOW_HIT = 2.0           # 池中词返回率 < 此值 → 出池候选
MIN_OBS = 3             # 入池最低观测数


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = db_conn()
    conn.execute("""CREATE TABLE IF NOT EXISTS keyword_monitor (
        kw TEXT PRIMARY KEY,
        source_products TEXT DEFAULT '',
        avg_hit REAL DEFAULT 0,
        query_count INT DEFAULT 0,
        last_observed TEXT DEFAULT '',
        status TEXT DEFAULT 'active',
        created_at TEXT DEFAULT '')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS sub_monitor (
        sub TEXT PRIMARY KEY,
        avg_hit REAL DEFAULT 0,
        query_count INT DEFAULT 0,
        last_observed TEXT DEFAULT '',
        status TEXT DEFAULT 'active',
        created_at TEXT DEFAULT '')""")
    conn.commit()
    return conn


def sync_pool(monitor_kws: list[str], product: str) -> dict:
    """把决策出的 monitor 词同步入池 (来源 product 追加)。

    Args:
        monitor_kws: decide_kw() 返回的 monitor 词列表
        product: 本次查询的产品描述 (记为词来源)

    Returns:
        {"added": [...], "updated": [...], "skipped_insufficient": [...]}
    """
    if not monitor_kws:
        return {"added": [], "updated": [], "skipped_insufficient": []}
    conn = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        added, updated, skipped = [], [], []
        for kw in monitor_kws:
            row = conn.execute(
                "SELECT source_products, query_count FROM keyword_monitor WHERE kw=?", (kw,)).fetchone()
            if not row:
                # 从 kw_feedback 取观测数据
                fb = conn.execute(
                    "SELECT query_count, avg_score FROM kw_feedback WHERE kw=?", (kw,)).fetchone()
                if not fb or fb[0] < MIN_OBS:
                    skipped.append(kw)  # 观测不足不沉淀
                    continue
                conn.execute(
                    "INSERT INTO keyword_monitor (kw, source_products, avg_hit, query_count, "
                    "last_observed, status, created_at) VALUES (?,?,?,?,?,?,?)",
                    (kw, product, fb[1], fb[0], now, "active", now))
                added.append(kw)
            else:
                srcs, qc = row
                src_set = {s for s in (srcs or "").split(",") if s}
                if product not in src_set:
                    src_set.add(product)
                    conn.execute(
                        "UPDATE keyword_monitor SET source_products=? WHERE kw=?",
                        (",".join(sorted(src_set)), kw))
                    updated.append(kw)
        conn.commit()
        return {"added": added, "updated": updated, "skipped_insufficient": skipped}
    finally:
        conn.close()


def evict_low_value() -> list[str]:
    """C5 池管理: 移除久未观测/低返回率词; 池满挤出低价值词。

    挤出优先级 (保留): 最近观测 > 高返回率 > 观测次数多。
    Returns: 被移出的词列表
    """
    conn = _conn()
    try:
        now = time.time()
        evicted = []
        rows = conn.execute(
            "SELECT kw, avg_hit, query_count, last_observed, status FROM keyword_monitor WHERE status='active'"
        ).fetchall()

        # 1) 低价值淘汰: 久未观测 (>7天) 或返回率跌破阈值
        for kw, avg, qc, obs, status in rows:
            stale = obs and (now - time.mktime(time.strptime(obs, "%Y-%m-%d %H:%M:%S"))) > RETIRE_DAYS * 86400
            if stale or avg < LOW_HIT:
                conn.execute("UPDATE keyword_monitor SET status='retired' WHERE kw=?", (kw,))
                evicted.append(kw)

        # 2) 池满挤出 (只挤出 active)
        active = conn.execute(
            "SELECT kw FROM keyword_monitor WHERE status='active' ORDER BY "
            "last_observed DESC, avg_hit DESC, query_count DESC").fetchall()
        if len(active) > MAX_MONITOR:
            # 保留前 MAX_MONITOR, 挤出后面 (低价值优先: 最久未观测)
            excess = [r[0] for r in active[MAX_MONITOR:]]
            for kw in excess:
                conn.execute("UPDATE keyword_monitor SET status='retired' WHERE kw=?", (kw,))
            evicted.extend(excess)
        conn.commit()
        return evicted
    finally:
        conn.close()


def pool_state() -> dict:
    """monitor 池状态 (北极星: 沉淀词数/质量)。"""
    conn = _conn()
    try:
        total = conn.execute("SELECT COUNT(*) FROM keyword_monitor WHERE status='active'").fetchone()[0]
        avg_hit = conn.execute(
            "SELECT AVG(avg_hit) FROM keyword_monitor WHERE status='active'").fetchone()[0]
        top = conn.execute(
            "SELECT kw, avg_hit, source_products FROM keyword_monitor WHERE status='active' "
            "ORDER BY avg_hit DESC LIMIT 10").fetchall()
        return {"active": total, "avg_hit": round(avg_hit or 0, 1),
                "top": [{"kw": k, "avg_hit": round(h, 1), "sources": s} for k, h, s in top]}
    finally:
        conn.close()


def run_optimize(product: str) -> dict:
    """阶段 2 完整优化一步: 决策 → 同步池 → 挤出低价值 → 返回状态。

    Args:
        product: 本次运行的产品描述 (monitor 词来源)
    """
    from vibedollar_v2.pipeline.feedback import decide_kw, decide_sub

    decision = decide_kw()
    sync = sync_pool(decision["monitor"], product)
    evicted = evict_low_value()
    state = pool_state()

    # sub 池同步 (方案 3.4: 高返回率 sub 沉淀)
    d_sub = decide_sub()
    sub_sync = sync_sub_pool(d_sub["monitor"])
    sub_evicted = evict_sub_low_value()
    sub_state = sub_pool_state()

    return {"decision": decision, "sync": sync, "evicted": evicted, "pool": state,
            "sub_decision": d_sub, "sub_sync": sub_sync, "sub_evicted": sub_evicted,
            "sub_pool": sub_state}


def sync_sub_pool(monitor_subs: list[str]) -> dict:
    """把决策出的 monitor sub 同步入池。"""
    if not monitor_subs:
        return {"added": [], "updated": []}
    conn = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        added, updated = [], []
        for sub in monitor_subs:
            row = conn.execute("SELECT 1 FROM sub_monitor WHERE sub=?", (sub,)).fetchone()
            if not row:
                fb = conn.execute(
                    "SELECT query_count, avg_score FROM sub_feedback WHERE sub=?", (sub,)).fetchone()
                if not fb or fb[0] < MIN_OBS:
                    continue
                conn.execute(
                    "INSERT INTO sub_monitor (sub, avg_hit, query_count, last_observed, status, created_at) "
                    "VALUES (?,?,?,?,?,?)", (sub, fb[1], fb[0], now, "active", now))
                added.append(sub)
        conn.commit()
        return {"added": added, "updated": updated}
    finally:
        conn.close()


def evict_sub_low_value() -> list[str]:
    """sub 池管理: 久未观测/低返回率出池 + 池满挤出。"""
    conn = _conn()
    try:
        now = time.time()
        evicted = []
        rows = conn.execute(
            "SELECT sub, avg_hit, query_count, last_observed, status FROM sub_monitor WHERE status='active'"
        ).fetchall()
        for sub, avg, qc, obs, status in rows:
            stale = obs and (now - time.mktime(time.strptime(obs, "%Y-%m-%d %H:%M:%S"))) > RETIRE_DAYS * 86400
            if stale or avg < LOW_HIT:
                conn.execute("UPDATE sub_monitor SET status='retired' WHERE sub=?", (sub,))
                evicted.append(sub)
        active = conn.execute(
            "SELECT sub FROM sub_monitor WHERE status='active' ORDER BY "
            "last_observed DESC, avg_hit DESC, query_count DESC").fetchall()
        if len(active) > MAX_MONITOR:
            for sub in [r[0] for r in active[MAX_MONITOR:]]:
                conn.execute("UPDATE sub_monitor SET status='retired' WHERE sub=?", (sub,))
                evicted.append(sub)
        conn.commit()
        return evicted
    finally:
        conn.close()


def sub_pool_state() -> dict:
    """sub 池状态。"""
    conn = _conn()
    try:
        total = conn.execute("SELECT COUNT(*) FROM sub_monitor WHERE status='active'").fetchone()[0]
        top = conn.execute(
            "SELECT sub, avg_hit FROM sub_monitor WHERE status='active' ORDER BY avg_hit DESC LIMIT 10").fetchall()
        return {"active": total,
                "top": [{"sub": s, "avg_hit": round(h, 1)} for s, h in top]}
    finally:
        conn.close()
