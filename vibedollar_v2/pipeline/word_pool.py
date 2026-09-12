#!/usr/bin/env python3
"""V3 word_pool 词体系 (M3, 2026-08-19 V3 方案 §3.2/§4.3)。

产品专属词表 (稳态取词源):
- product_keywords: 每产品专属词库 (M3 生成/优化对象) —— **唯一真源**。

2026-09-12 (owner 定调「都清理」): 删除 `word_queue`(全局词池/搜索排期队列)。
它原本是"一个词可能被多个订阅共用 → 全局按词搜一次"的调度账本 (ref_count=被几个
订阅引用, >0 才排期; last_searched_date 当日去重; attempts/next_run_at 退避)。
词搜腿 2026-09-09 退役 (改帖驱动: 拉 sub → 帖与产品词匹配), 该表之后只被写、
**没有任何决策逻辑读它**, 且 ref_count 已与真源漂移 (表里 29 vs 聚合最大 6)。
问"这个词还有几个订阅在用" →
`SELECT count(1) FROM product_keywords WHERE kw=? AND status IN ('active','monitor')`。

生命周期:
  M3 生成 → add_kw(product_id, kw) → 专属词表(active)
  → 帖驱动匹配 (product_match)
  → 表现差 → remove_kw(product_id, kw) → 专属词表(removed)
"""
import os
from vibedollar_v2.pipeline.db import db_conn
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent


def _conn():
    conn = db_conn()
    # 2026-08-19: WAL + busy_timeout — 多进程 (mcp-server/v3-backend) 写冲突防护
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    init_tables(conn)
    return conn


def _migrate_col(c, table: str, col: str, ddl: str) -> None:
    """幂等加列 (A'' — 老库补表现列不报错)。"""
    cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def init_tables(conn: sqlite3.Connection | None = None) -> None:
    """幂等建表: product_keywords (专属词表)。

    2026-09-12: 不再建 `word_queue` (表已 DROP; 原建表语句见 git 历史)。
    """
    own = conn is None
    c = conn or db_conn()
    c.execute("""CREATE TABLE IF NOT EXISTS product_keywords (
        product_id INTEGER NOT NULL,
        kw TEXT NOT NULL,
        status TEXT DEFAULT 'active',   -- active/removed
        created_at TEXT,
        removed_at TEXT DEFAULT '',
        PRIMARY KEY (product_id, kw))""")
    # A'' (2026-08-29, 设计文档 §七): 表现列并入 — kw_feedback 冗余消灭
    # 决策 A: record_kw 只写 query_count/hit_count/n_pooled/last_observed;
    #         avg_score 专供降权 (consume_feedback 写 — 低=差=弱词)
    _migrate_col(c, "product_keywords", "query_count", "INTEGER DEFAULT 0")
    _migrate_col(c, "product_keywords", "hit_count", "INTEGER DEFAULT 0")
    _migrate_col(c, "product_keywords", "n_pooled", "INTEGER DEFAULT 0")
    _migrate_col(c, "product_keywords", "avg_score", "REAL DEFAULT 0")
    _migrate_col(c, "product_keywords", "last_observed", "TEXT DEFAULT ''")
    # 2026-09-12: word_queue 建表已删除 (owner 定调「都清理」; 见模块 docstring)
    c.commit()
    if own:
        c.close()


# ── 引用计数 (真源聚合) ────────────────────────────────────

def kw_ref_count(kw: str) -> int:
    """该词被几个产品/订阅在用 (active+monitor) —— 原 word_queue.ref_count 的口径。

    2026-09-12: word_queue 已删; 引用数直接从真源 product_keywords 聚合。
    """
    c = _conn()
    try:
        return int(c.execute(
            "SELECT COUNT(*) FROM product_keywords WHERE kw=? "
            "AND status IN ('active','monitor')", (kw,)).fetchone()[0])
    finally:
        c.close()


def add_kw(product_id: int, kw: str, kw_type: str = "entity") -> dict:
    """M3 生成词进专属词表 (active)。

    kw_type (2026-09-03 两步召回): 词类型 — entity(实体核心名词, 召回层)/
    tail(旧混合长尾兼容)/competitor/comment。默认 entity (新生成词都是实体词)。
    返回 ref_count = 该词当前被几个产品引用 (真源聚合; 2026-09-12 起不再写 word_queue)。
    """
    kw = (kw or "").strip()
    if not kw:
        return {"ok": False, "err": "empty kw"}
    kw_type = kw_type if kw_type in ("entity", "tail", "competitor", "comment") else "entity"
    c = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        cur = c.execute("INSERT OR IGNORE INTO product_keywords "
                        "(product_id, kw, status, kw_type, created_at) "
                        "VALUES (?,?,?,?,?)",
                        (product_id, kw, "active", kw_type, now))
        if cur.rowcount == 0:
            # 2026-08-20 修复: 词曾被 remove (status='removed') → INSERT OR IGNORE
            # 撞 UNIQUE 跳过 → 无法复活。回滚场景 (remove 后 add 同一词) 必踩。
            # 检测到已存在行 → 更新为 active (保留原 kw_type)
            c.execute("UPDATE product_keywords SET status='active' "
                      "WHERE product_id=? AND kw=?", (product_id, kw))
        # 引用数 (真源聚合; R-5: 纳入 monitor — 沉淀词继续算引用)
        rc = c.execute(
            "SELECT COUNT(*) FROM product_keywords WHERE kw=? "
            "AND status IN ('active','monitor')",
            (kw,)).fetchone()[0]
        c.commit()
        return {"ok": True, "kw": kw, "ref_count": rc}
    finally:
        c.close()


def remove_kw(product_id: int, kw: str) -> dict:
    """表现差 → 专属词表 removed。

    返回 ref_count = 移除后该词还剩几个产品在用; retired=True 表示归 0
    (2026-09-12: 不再联动 word_queue — 该表已删)。
    """
    kw = (kw or "").strip()
    c = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        cur = c.execute(
            "UPDATE product_keywords SET status='removed', removed_at=? "
            "WHERE product_id=? AND kw=? AND status='active'",
            (now, product_id, kw))
        if not cur.rowcount:
            return {"ok": False, "err": "not active"}
        rc = c.execute(
            "SELECT COUNT(*) FROM product_keywords WHERE kw=? AND status='active'",
            (kw,)).fetchone()[0]
        c.commit()
        return {"ok": True, "kw": kw, "ref_count": rc,
                "retired": rc == 0}  # 归 0 → 已无订阅引用
    finally:
        c.close()


def sync_ref_counts() -> dict:
    """[2026-09-12 已废弃] 原为 word_queue.ref_count 一致性重算。

    word_queue 已删除 (owner 定调「都清理」) —— 引用数不再落表, 需要时用
    `kw_ref_count(kw)` 或直接聚合 product_keywords 现算。保留此函数只为兼容
    老调用方 (返回零值), 新代码不要再调用。
    """
    return {"synced": 0, "zero_retired": 0,
            "deprecated": "word_queue removed 2026-09-12; use kw_ref_count(kw)"}


# ── 稳态取词源 ──────────────────────────────────────────

def get_product_kws(product_id: int, limit: int = 30,
                    kw_type: str | None = None) -> list[str]:
    """稳态取词源 (v3.1): product_keywords 该产品词 (词池非取词源)。

    kw_type (2026-09-03 两步召回 / 2026-09-07 F3 通道分组):
      None=全部 (兼容旧调用); 'entity'=只实体词 (召回层主取词);
      'post'=帖子通道词 (entity+tail+competitor — F3 M1 分组: post_store FTS);
      'comment'=评论通道词 (comment_store FTS);
      传其它值按类型过滤。
    A'' (2026-08-29): ORDER BY avg_score — 降权后弱词后置 (词搜优先强词)。
    avg_score 专供降权 (consume_feedback 写) — 低=差 → 排序靠后。
    2026-09-09 (职责边界 — docs/backend-role-boundary-audit-fix-20260909.md):
    ORDER BY 移除 avg_score — 降权分是"返回 agent 的健康数据" (vibe_keywords
    语义: avg_score=降权信号, agent 读后决策), 不该服务端悄悄影响取词额度
    (词表 >LIMIT 时会把被反馈降权的词挤出匹配 = 隐性生效降权)。取词只按
    供给健康 (monitor/hit) + 创建序; 相关性/词命运归 agent。
    R-5 (2026-09-02 rereview): 纳入 status='monitor' — 原只认 active —
    decide_kw 把真实好词标 monitor 后次日被摘除 (沉淀=移除 — 效果同 retire
    — 候选量收缩)。monitor 语义 = 沉淀保留强化 — 应继续供词。
    F3 (2026-09-07 M4): 排序加 (hit_count>0) DESC — 有命中词优先占额度,
    零命中词 (过渡期未淘汰) 沉底, 不挤占好词。
    """
    c = _conn()
    try:
        sql = "SELECT kw FROM product_keywords WHERE product_id=? " \
              "AND status IN ('active','monitor')"
        params: list = [product_id]
        if kw_type == "post":
            sql += " AND kw_type IN ('entity','tail','competitor')"
        elif kw_type:
            sql += " AND kw_type=?"
            params.append(kw_type)
        sql += " ORDER BY (status='monitor') DESC, (COALESCE(hit_count,0) > 0) DESC, " \
               "created_at LIMIT ?"
        params.append(limit)
        return [r[0] for r in c.execute(sql, params).fetchall()]
    finally:
        c.close()


# ── 词池状态 (M4 排期用) —— 已整体退役 ───────────────────
# 历史: 2026-09-09 (C-2) 词搜腿退役 → 这三个函数 (mark_searched/mark_failed/
# queue_state) 的唯一消费者 run_word_searches 停用;
# 2026-09-12 (owner 定调「都清理」) word_queue 表本身也 DROP 了 →
# 函数体与 run_word_searches 一并从本文件删除 (需要回退时:
#   ① 从 git 历史恢复 run_word_searches/mark_searched/mark_failed/queue_state;
#   ② 重新加回 word_queue 建表与 add_kw/remove_kw 的 ref_count 联动;
#   ③ 建表语句见 docs/pg-schema-producers-consumers-20260912.md §4.7)。
# 当前"谁在用这个词" → kw_ref_count(kw) 或直接聚合 product_keywords。
