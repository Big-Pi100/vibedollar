#!/usr/bin/env python3
"""v2 扩词优化反馈 (阶段 2, 方案 3.3/3.4 定稿)。

词 + sub 双维度反馈, 驱动扩词/sub 优化 loop:
  - 返回率: 该词/sub 进池候选数 / 命中数 (每次查询记录)
  - 防污染 (review #4): 排除前有帖 = 池耗尽 (不降分) vs 排除前无帖 = 真无结果 (低分)
  - 淘汰判定: 必须有观测 (last_observed 在 N 天内) 且 avg_relevant 低 — 无观测不淘汰
  - 沉淀: 高返回率词/sub → monitor 候选 (keyword monitor / sub 池)

表:
  kw_feedback  (kw, angle, query_count, hit_count, avg_score, last_observed, status)
  sub_feedback (sub, query_count, hit_count, avg_score, last_observed, status)
status: active | monitor (沉淀) | retire (淘汰)
"""
import os
from vibedollar_v2.pipeline.db import db_conn
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(Path(__file__).parent.parent.parent / "data" / "mcp_store.db")))

RETIRE_DAYS = 7       # 无观测 N 天不淘汰 (review #6)
RETIRE_SCORE = 1.0    # avg_hit ≤ 1 (平均每 query ≤1 候选) 且有过观测 → 淘汰
MONITOR_SCORE = 4.0   # avg_hit ≥ 4 (平均每 query ≥4 候选) → 沉淀 monitor
MIN_QUERIES = 3       # 至少观测 N 次才做决策 (防单次误判)
# 注: avg_score 语义 = 平均每次查询的进池候选数 (hit 数, 非 0-100 相关率)


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = db_conn()
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection):
    conn.execute("""CREATE TABLE IF NOT EXISTS kw_feedback (
        kw TEXT PRIMARY KEY, angle TEXT DEFAULT '',
        query_count INT DEFAULT 0, hit_count INT DEFAULT 0,
        avg_score REAL DEFAULT 0, last_observed TEXT DEFAULT '',
        status TEXT DEFAULT 'active')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS sub_feedback (
        sub TEXT PRIMARY KEY,
        query_count INT DEFAULT 0, hit_count INT DEFAULT 0,
        avg_score REAL DEFAULT 0, last_observed TEXT DEFAULT '',
        status TEXT DEFAULT 'active')""")
    # M1 (2026-08-18 方案 v4.1.1): 表现增强列 — n_candidates 累计候选, n_pooled 累计入池
    # avg_score 复用 (语义=hit数), 不新增 avg_hit (v3 定稿)
    _migrate_add_column(conn, "kw_feedback", "n_candidates", "INT DEFAULT 0")
    _migrate_add_column(conn, "kw_feedback", "n_pooled", "INT DEFAULT 0")
    _migrate_add_column(conn, "sub_feedback", "n_candidates", "INT DEFAULT 0")
    _migrate_add_column(conn, "sub_feedback", "n_pooled", "INT DEFAULT 0")
    conn.commit()


def _migrate_add_column(conn: sqlite3.Connection, table: str, col: str,
                        ddl: str) -> None:
    """幂等加列 (老库补新列不报错)。"""
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def record_kw(kw: str, angle: str, hit: int, pool_empty: bool,
              n_pooled: int = 0, product_id: int = 0) -> None:
    """记录词返回率 (每次查询后) — A'' 并入 product_keywords (2026-08-29)。

    决策 A (设计文档 §七): 只写 query_count/hit_count/n_pooled/last_observed;
    avg_score 专供降权 (consume_feedback 写) — record 不再写 avg_score。

    Args:
        kw: 搜索词
        angle: 来源角度 (保留 — 兼容旧签名)
        hit: 进池候选数 (该词搜出的帖子数)
        pool_empty: 排除前是否无帖 (True=池耗尽, 不累计命中 — 防污染)
        n_pooled: 该词本次入 lead_pool 数 (M1, 默认 0)
        product_id: 订阅/产品 id (product_keywords PK 维度 — A'')
    """
    conn = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        if product_id > 0:
            # A'': 写入 product_keywords (按 product_id 隔离)
            row = conn.execute(
                "SELECT query_count, hit_count, n_pooled FROM product_keywords "
                "WHERE product_id=? AND kw=?", (product_id, kw)).fetchone()
            if row:
                qc, hc, np = row
                new_qc = qc + 1
                new_hc = hc + (hit if not pool_empty else 0)
                conn.execute(
                    "UPDATE product_keywords SET query_count=?, hit_count=?, "
                    "n_pooled=?, last_observed=? WHERE product_id=? AND kw=?",
                    (new_qc, new_hc, np + n_pooled, now, product_id, kw))
            else:
                conn.execute(
                    "INSERT INTO product_keywords (product_id, kw, status, created_at, "
                    "query_count, hit_count, n_pooled, avg_score, last_observed) "
                    "VALUES (?,?,'active',?,?,?,?,0,?)",
                    (product_id, kw, now, 1, hit if not pool_empty else 0,
                     n_pooled, now))
            conn.commit()
            return
        # 旧路径 (product_id=0): 兼容 — 写 kw_feedback (v2 遗留, 只读巡检)
        row = conn.execute(
            "SELECT query_count, hit_count, avg_score, status, "
            "COALESCE(n_candidates,0) AS n_candidates, "
            "COALESCE(n_pooled,0) AS n_pooled FROM kw_feedback WHERE kw=?",
            (kw,)).fetchone()
        if row:
            qc, hc, avg, status, nc, np = row
            # 池耗尽 (排除前无帖) → 不累计命中, 但记录观测 (保留词)
            if not pool_empty:
                hc += hit
            new_qc = qc + 1
            new_avg = (avg * qc + (hit if not pool_empty else 0)) / new_qc
            conn.execute(
                "UPDATE kw_feedback SET query_count=?, hit_count=?, avg_score=?, "
                "last_observed=?, status=COALESCE(?, status), "
                "n_candidates=?, n_pooled=? WHERE kw=?",
                (new_qc, hc, new_avg, now, None,
                 nc + hit, np + n_pooled, kw))
        else:
            conn.execute(
                "INSERT INTO kw_feedback (kw, angle, query_count, hit_count, avg_score, "
                "last_observed, status, n_candidates, n_pooled) "
                "VALUES (?,?,?,?,?,?,'active',?,?)",
                (kw, angle, 1, hit if not pool_empty else 0,
                 hit if not pool_empty else 0, now,
                 hit, n_pooled))
        conn.commit()
    finally:
        conn.close()


def record_kw_pooled(kw: str, n_pooled: int, product_id: int = 0) -> None:
    """[4] 入池后回填: 该词本次入 lead_pool 数累计进 n_pooled (M1)。

    入池发生在打分后, 晚于 record_kw (搜索后) — 单独回填保持幂等。
    A'' (2026-08-29): product_id>0 写 product_keywords; 否则旧 kw_feedback。
    """
    if n_pooled <= 0:
        return
    conn = _conn()
    try:
        if product_id > 0:
            conn.execute(
                "UPDATE product_keywords SET n_pooled = COALESCE(n_pooled,0) + ? "
                "WHERE product_id=? AND kw=?",
                (n_pooled, product_id, kw))
        else:
            conn.execute(
                "UPDATE kw_feedback SET n_pooled = COALESCE(n_pooled,0) + ? WHERE kw=?",
                (n_pooled, kw))
        conn.commit()
    finally:
        conn.close()


def record_sub(sub: str, hit: int, pool_empty: bool) -> None:
    """记录 sub 返回率 (每次查询后)。M1: 累计 n_candidates。pool_empty 同上 (池耗尽不降分)。"""
    conn = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        row = conn.execute(
            "SELECT query_count, hit_count, avg_score, "
            "COALESCE(n_candidates,0) AS n_candidates, "
            "COALESCE(n_pooled,0) AS n_pooled FROM sub_feedback WHERE sub=?",
            (sub,)).fetchone()
        if row:
            qc, hc, avg, nc, np = row
            if not pool_empty:
                hc += hit
            new_qc = qc + 1
            new_avg = (avg * qc + (hit if not pool_empty else 0)) / new_qc
            conn.execute(
                "UPDATE sub_feedback SET query_count=?, hit_count=?, avg_score=?, last_observed=?, "
                "n_candidates=?, n_pooled=? WHERE sub=?",
                (new_qc, hc, new_avg, now, nc + hit, np, sub))
        else:
            conn.execute(
                "INSERT INTO sub_feedback (sub, query_count, hit_count, avg_score, "
                "last_observed, status, n_candidates, n_pooled) "
                "VALUES (?,?,?,?,?,'active',?,0)",
                (sub, 1, hit if not pool_empty else 0, hit if not pool_empty else 0, now, hit))
        conn.commit()
    finally:
        conn.close()


def decide_kw() -> dict:
    """扩词优化决策 — A'' 改查 product_keywords (2026-08-29)。

    avg_score 语义 = 降权分 (低=差) — 无降权=0 (中性); 负值被钳位 0。
    retire: avg_score <= 0 且 有观测且 query_count >= MIN_QUERIES (弱词淘汰候选)
    monitor: 保留 (高 hit_count 沉淀 — 表现好)

    2.6 (2026-09-02 audit 修复): monitor 沉淀要求【真实入池供给】— n_pooled>0 —
    原实现只看 hit_count: 命中多但全部判真不过/死帖 (n_pooled=0) 的"假信号词"
    仍被沉淀 — 判真单点化后入池数 = 真实需求信号供给 — 零入池不沉淀。
    """
    conn = _conn()
    try:
        now = time.time()
        rows = conn.execute(
            "SELECT product_id, kw, query_count, avg_score, last_observed, status, "
            "hit_count, COALESCE(n_pooled,0) FROM product_keywords "
            "WHERE status='active'").fetchall()
        monitor, retire, keep = [], [], []
        for pid, kw, qc, avg, obs, status, hc, n_pooled in rows:
            if status == "monitor":
                monitor.append(kw)
                continue
            if status == "retire":
                retire.append(kw)
                continue
            if qc < MIN_QUERIES:
                keep.append(kw)  # 观测不足, 不决策
                continue
            # 无观测 N 天 → 不淘汰 (保留待观测, review #6)
            if obs and (now - time.mktime(time.strptime(obs, "%Y-%m-%d %H:%M:%S"))) > RETIRE_DAYS * 86400:
                keep.append(kw)
                continue
            if avg <= RETIRE_SCORE and hc <= 1:
                conn.execute(
                    "UPDATE product_keywords SET status='retire' "
                    "WHERE product_id=? AND kw=?", (pid, kw))
                retire.append(kw)
            elif hc >= MONITOR_SCORE and n_pooled > 0:  # 2.6: 真实入池才沉淀
                conn.execute(
                    "UPDATE product_keywords SET status='monitor' "
                    "WHERE product_id=? AND kw=?", (pid, kw))
                monitor.append(kw)
            else:
                keep.append(kw)
        conn.commit()
        return {"monitor": monitor, "retire": retire, "keep": keep}
    finally:
        conn.close()


def decide_sub() -> dict:
    """sub 优化决策 (与词同构)。"""
    conn = _conn()
    try:
        now = time.time()
        # R-21 (2026-09-02 rereview): 过滤 status='active' — 原查全表 —
        # 历史 monitor/retire 行每轮回显 (M/R 计数虚高 — 与 decide_kw 对齐)
        rows = conn.execute(
            "SELECT sub, query_count, avg_score, last_observed, status "
            "FROM sub_feedback WHERE status='active'").fetchall()
        monitor, retire, keep = [], [], []
        for sub, qc, avg, obs, status in rows:
            if status == "monitor":
                monitor.append(sub)
                continue
            if status == "retire":
                retire.append(sub)
                continue
            if qc < MIN_QUERIES:
                keep.append(sub)
                continue
            if obs and (now - time.mktime(time.strptime(obs, "%Y-%m-%d %H:%M:%S"))) > RETIRE_DAYS * 86400:
                keep.append(sub)
                continue
            if avg >= MONITOR_SCORE:
                conn.execute("UPDATE sub_feedback SET status='monitor' WHERE sub=?", (sub,))
                monitor.append(sub)
            elif avg <= RETIRE_SCORE:
                conn.execute("UPDATE sub_feedback SET status='retire' WHERE sub=?", (sub,))
                retire.append(sub)
            else:
                keep.append(sub)
        conn.commit()
        return {"monitor": monitor, "retire": retire, "keep": keep}
    finally:
        conn.close()


def summary() -> dict:
    """反馈汇总 — A'' 改查 product_keywords (2026-08-29; kw_feedback 兼容兜底)。"""
    conn = _conn()
    try:
        try:
            kw_total = conn.execute(
                "SELECT COUNT(*) FROM product_keywords WHERE status='active'").fetchone()[0]
            kw_avg = conn.execute(
                "SELECT AVG(avg_score) FROM product_keywords "
                "WHERE status='active'").fetchone()[0]
        except Exception:  # noqa: BLE001 — 旧表结构兜底
            kw_total = conn.execute("SELECT COUNT(*) FROM kw_feedback").fetchone()[0]
            kw_avg = conn.execute("SELECT AVG(avg_score) FROM kw_feedback").fetchone()[0]
        sub_total = conn.execute("SELECT COUNT(*) FROM sub_feedback").fetchone()[0]
        sub_avg = conn.execute("SELECT AVG(avg_score) FROM sub_feedback").fetchone()[0]
        return {"kw_count": kw_total, "kw_avg_relevant": round(kw_avg or 0, 1),
                "sub_count": sub_total, "sub_avg_relevant": round(sub_avg or 0, 1)}
    finally:
        conn.close()
