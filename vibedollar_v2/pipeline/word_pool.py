#!/usr/bin/env python3
"""V3 word_pool 词体系 (M3, 2026-08-19 V3 方案 §3.2/§4.3)。

专属词表 + 词池引用计数两层 (产品语义/调度语义解耦):
- product_keywords: 每产品专属词库 (M3 生成/优化对象, 稳态取词源)
- word_queue: 全局搜索调度队列 (ref_count>0 才排期; 只管引用/当日去重/退避)

生命周期:
  M3 生成 → add_kw(product_id, kw) → 专属词表(active) + 词池 ref_count+1
  → 排期搜索 (M4) → 验证
  → 表现差 → remove_kw(product_id, kw) → 专属词表(removed) + ref_count-1
  → ref_count 归 0 → 词池退队 (不再排期)
"""
import os
from vibedollar_v2.pipeline.db import db_conn
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent

MAX_ATTEMPTS = 4      # 词池退避最大尝试 (对齐 job_queue)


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
    """幂等建表: product_keywords (专属词表) + word_queue (词池)。"""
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
    c.execute("""CREATE TABLE IF NOT EXISTS word_queue (
        kw TEXT PRIMARY KEY,
        ref_count INTEGER DEFAULT 0,
        status TEXT DEFAULT 'pending',  -- pending/running/success/failed
        attempts INTEGER DEFAULT 0,
        max_attempts INTEGER DEFAULT 4,
        next_run_at TEXT DEFAULT '',
        last_error TEXT DEFAULT '',
        last_searched_date TEXT DEFAULT '',
        created_at TEXT)""")
    c.commit()
    if own:
        c.close()


# ── 引用计数核心 ──────────────────────────────────────────

def add_kw(product_id: int, kw: str, kw_type: str = "entity") -> dict:
    """M3 生成词进专属词表 (active) + 词池 ref_count+1 (不存在则建行)。

    kw_type (2026-09-03 两步召回): 词类型 — entity(实体核心名词, 召回层)/
    tail(旧混合长尾兼容)/competitor/comment。默认 entity (新生成词都是实体词)。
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
        # ref_count 重算 (INSERT OR IGNORE 不重复计数, 直接聚合最稳)
        # R-5: 纳入 monitor (沉淀词继续占引用 — 防退队)
        rc = c.execute(
            "SELECT COUNT(*) FROM product_keywords WHERE kw=? "
            "AND status IN ('active','monitor')",
            (kw,)).fetchone()[0]
        c.execute(
            "INSERT INTO word_queue (kw, ref_count, status, created_at) VALUES (?,?,?,?) "
            "ON CONFLICT(kw) DO UPDATE SET ref_count=?, "
            # R22 (2026-08-26): DO UPDATE 内裸 status PG 报 ambiguous —
            # CASE 里 status 无前缀 (目标表 vs excluded 解析歧义) → 显式
            # word_queue.status (guard 三轮失败根因: add_kw 炸 → 整轮 guard 丢)
            "status=CASE WHEN word_queue.status='failed' THEN 'pending' "
            "ELSE word_queue.status END",
            (kw, rc, "pending", now, rc))
        c.commit()
        return {"ok": True, "kw": kw, "ref_count": rc}
    finally:
        c.close()


def remove_kw(product_id: int, kw: str) -> dict:
    """表现差 → 专属词表 removed + ref_count-1 (归 0 → 词池退队)。"""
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
        c.execute("UPDATE word_queue SET ref_count=?, "
                  "status=CASE WHEN ?=0 THEN 'failed' ELSE status END WHERE kw=?",
                  (rc, rc, kw))
        c.commit()
        return {"ok": True, "kw": kw, "ref_count": rc,
                "retired": rc == 0}  # 归 0 → 退队
    finally:
        c.close()


def sync_ref_counts() -> dict:
    """一致性: 从 product_keywords 全量重算 ref_count (幂等, 防漂移)。"""
    c = _conn()
    try:
        rows = c.execute(
            # R-5: 纳入 monitor (沉淀词继续占引用 — 防 ref 归零退队)
            "SELECT kw, COUNT(*) FROM product_keywords "
            "WHERE status IN ('active','monitor') GROUP BY kw").fetchall()
        updated = 0
        for kw, rc in rows:
            # 2026-08-21 Review R6: failed → pending 重置 (新引用 → 重新排期)
            c.execute(
                "INSERT INTO word_queue (kw, ref_count, status, created_at) "
                "VALUES (?,?,?,?) ON CONFLICT(kw) DO UPDATE SET ref_count=?, "
                # R22b (2026-08-26): 与 add_kw 同款 — DO UPDATE 内裸 status
                # PG ambiguous (run_daily 每日调用 → R6 failed→pending 复活
                # 生产从未生效 — failed=1503 证据) → word_queue.status 前缀
                "status=CASE WHEN word_queue.status='failed' THEN 'pending' "
                "ELSE word_queue.status END",
                (kw, rc, "pending", time.strftime("%Y-%m-%d %H:%M:%S"), rc))
            updated += 1
        # 归零词退队
        zero = c.execute("SELECT kw FROM word_queue WHERE ref_count=0 "
                         "AND status != 'failed'").fetchall()
        for (kw,) in zero:
            c.execute("UPDATE word_queue SET status='failed' WHERE kw=?", (kw,))
        c.commit()
        return {"synced": updated, "zero_retired": len(zero)}
    finally:
        c.close()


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


# ── 词池状态 (M4 排期用, M3 提供基础) ───────────────────
# 2026-09-09 (C-2): 词搜腿退役 — mark_searched/mark_failed/queue_state 唯一
# 消费者 = run_word_searches (已注释停用)。word_queue 表保留 (agent 加词/
# 删词仍联动 ref_count — 见 add_kw/remove_kw/sync_ref_counts), 但不再排期
# 搜索。函数注释保留供回退 (需时从 git 历史恢复原文)。

# def mark_searched(kw: str) -> None:
#     """当日检索标记 (共享词当天只搜一次)。
#
#     (2026-08-19 review 修复): 不再设 status='success' — status 管失败退避
#     (pending/failed), 当日去重由 last_searched_date 控制。
#     原实现设 success 后查询(status='pending')永不命中 → 词搜层一轮后永久失效。"""
#     c = _conn()
#     try:
#         c.execute("UPDATE word_queue SET last_searched_date=?, attempts=0 WHERE kw=?",
#                   (time.strftime("%Y-%m-%d"), kw))
#         c.commit()
#     finally:
#         c.close()


# def mark_failed(kw: str) -> dict:
#     """失败 → attempts+1, 退避 next_run_at; 超限 failed (对齐 job_queue)。"""
#     c = _conn()
#     try:
#         now = time.strftime("%Y-%m-%d %H:%M:%S")
#         row = c.execute("SELECT attempts, max_attempts FROM word_queue WHERE kw=?", (kw,)).fetchone()
#         if not row:
#             return {"ok": False, "err": "no kw"}
#         attempts = row[0] + 1
#         if attempts >= row[1]:
#             c.execute("UPDATE word_queue SET attempts=?, status='failed', last_error=? WHERE kw=?",
#                       (attempts, "max attempts", kw))
#             c.commit()  # 2026-08-19: 漏 commit 导致 DB 未提交 (返回 failed 但状态没落库)
#             return {"ok": True, "failed": True, "attempts": attempts}
#         # 退避: 10/20/40min (对齐 job_queue 模式)
#         backoff = 10 * 60 * (2 ** (attempts - 1))
#         next_at = time.strftime("%Y-%m-%d %H:%M:%S",
#                                 time.localtime(time.time() + backoff))
#         c.execute("UPDATE word_queue SET attempts=?, status='pending', next_run_at=?, "
#                   "last_error=? WHERE kw=?",
#                   (attempts, next_at, f"retry {attempts}", kw))
#         c.commit()
#         return {"ok": True, "failed": False, "attempts": attempts, "next_run_at": next_at}
#     finally:
#         c.close()


# def queue_state() -> dict:
#     """词池状态。"""
#     c = _conn()
#     try:
#         total = c.execute("SELECT COUNT(*) FROM word_queue").fetchone()[0]
#         by_status = c.execute("SELECT status, COUNT(*) FROM word_queue GROUP BY status").fetchall()
#         return {"total": total, "by_status": dict(by_status)}
#     finally:
#         c.close()
