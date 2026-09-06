#!/usr/bin/env python3
"""v2 指标采集 (北极星数据源, 方案 #7/#A1)。

- vibe_mark_leads: 用户标记线索 有效/无效/已触达 → 有效线索率数据源
- vibe_get_delivered: 单条已交付详情 → 回访率埋点 (仅详情级调用记回访, 防翻页虚高)

表扩展 (v2, 迁移):
  delivered_log 加列: outcome TEXT (valid/invalid/contacted), marked_at TEXT,
                       revisit_count INT DEFAULT 0, last_revisit TEXT
"""
import os
from vibedollar_v2.pipeline.db import db_conn
import sqlite3
import time
from pathlib import Path

# 生产: VIBEDOLLAR_DB env 覆盖 (v2 部署在 /opt/vibedollar/vibedollar_v2/,
# parent³ 恰好 = /opt/vibedollar → data/mcp_store.db 生产库; 本地隔离测试库由 env 显式指)
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(Path(__file__).parent.parent.parent / "data" / "mcp_store.db")))


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = db_conn()
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection):
    """迁移: delivered_log 加反馈/回访列 (幂等)。"""
    _cols = {r[1] for r in conn.execute("PRAGMA table_info(delivered_log)").fetchall()}
    if "outcome" not in _cols:
        conn.execute("ALTER TABLE delivered_log ADD COLUMN outcome TEXT DEFAULT ''")
        conn.execute("ALTER TABLE delivered_log ADD COLUMN marked_at TEXT DEFAULT ''")
    if "revisit_count" not in _cols:
        conn.execute("ALTER TABLE delivered_log ADD COLUMN revisit_count INT DEFAULT 0")
        conn.execute("ALTER TABLE delivered_log ADD COLUMN last_revisit TEXT DEFAULT ''")
    conn.commit()


# MAX_MARK_LEADS (2026-08-26): lead_ids 上限 — 超大列表生成超长
# IN (...) 语句 (单用户自伤/资源滥用 — PG 参数上限 65535 附近 500)
MAX_MARK_LEADS = 500


def mark_leads(api_key: str, lead_ids: list[int], outcome: str) -> dict:
    """标记线索结果 (vibe_mark_leads 实现)。

    outcome: valid | invalid | contacted
    """
    if outcome not in ("valid", "invalid", "contacted"):
        return {"ok": False, "error": f"outcome 必须是 valid/invalid/contacted, 收到: {outcome}"}
    # 2026-08-21 Review I1 修复: 空列表早返回 (原: IN () SQL 语法错误 → 500)
    if not lead_ids:
        return {"ok": True, "updated": 0}
    if len(lead_ids) > MAX_MARK_LEADS:
        return {"ok": False, "error": f"lead_ids 超过上限 {MAX_MARK_LEADS} 条, 请分批处理"}
    conn = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        cur = conn.execute(
            "UPDATE delivered_log SET outcome=?, marked_at=? "
            "WHERE api_key=? AND id IN (%s)" % ",".join("?" * len(lead_ids)),
            [outcome, now, api_key] + lead_ids,
        )
        conn.commit()
        return {"ok": True, "updated": cur.rowcount, "outcome": outcome}
    finally:
        conn.close()


def get_delivered_detail(api_key: str, lead_id: int) -> dict | None:
    """单条已交付详情 (vibe_get_delivered 实现)。

    详情级调用记回访 (revisit_count+1) — 防翻页虚高 (方案 v1.6)。
    """
    conn = _conn()
    try:
        # 2026-08-28: 详情加 body — JOIN lead_pool (url 关联, 同 api_key)
        # delivered_log 无 body 列 — 完整正文在 lead_pool (40000)
        row = conn.execute(
            "SELECT dl.id, dl.url, dl.title, dl.subreddit, dl.ts, dl.outcome, "
            "dl.marked_at, dl.revisit_count, COALESCE(lp.body, '') "
            "FROM delivered_log dl LEFT JOIN lead_pool lp "
            "ON lp.url = dl.url AND lp.api_key = dl.api_key "
            "WHERE dl.api_key=? AND dl.id=?", (api_key, lead_id)
        ).fetchone()
        if not row:
            return None
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "UPDATE delivered_log SET revisit_count=revisit_count+1, last_revisit=? "
            "WHERE id=?", (now, lead_id))
        conn.commit()
        return {
            "id": row[0], "url": row[1], "title": row[2],
            "subreddit": row[3], "delivered_at": row[4],
            "outcome": row[5] or None, "marked_at": row[6] or None,
            # 2026-08-21 Review G1 修复: 返回更新后值 (+1)
            # (原: 返回旧值 → 回访计数永远滞后 1, 北极星指标偏差)
            "revisit_count": row[7] + 1,
            # 2026-08-28: 详情返回完整 body (JOIN lead_pool — 40000)
            "body": row[8] or "",
        }
    finally:
        conn.close()


def list_delivered(api_key: str, limit: int = 50, offset: int = 0,
                   sub_id: int | None = None) -> dict:
    """列表 (vibe_delivered 保留) — 列表级不记回访 (防虚高)。

    2026-09-03 (用户: 工作台已交付区显示无关订阅记录): 加 sub_id 过滤 —
    前端按当前订阅展示; 兼容旧调用 (sub_id=None → 全量, 营销内部用)。
    """
    conn = _conn()
    try:
        cond = "WHERE api_key=?"
        params: list = [api_key]
        if sub_id is not None and sub_id > 0:
            cond += " AND sub_id=?"
            params.append(sub_id)
        rows = conn.execute(
            "SELECT id, url, title, subreddit, ts, outcome FROM delivered_log "
            + cond + " ORDER BY id DESC LIMIT ? OFFSET ?",
            params + [limit, offset]).fetchall()
        # 2026-09-06 (前端徽章 96→44 闪现根因): total 原不带 sub_id 过滤 —
        # sub 过滤时 total=全账号(96) 而 rows=本订阅(44) → 前端徽章校正用了
        # 全账号数, 开订阅后又被 list_subs 校准打回 44 (闪现)。total 复用 cond
        # (含 sub_id) — 口径与 rows 一致。
        total = conn.execute(
            "SELECT COUNT(*) FROM delivered_log " + cond, params).fetchone()[0]
        return {"delivered": [
            {"id": r[0], "url": r[1], "title": r[2], "subreddit": r[3],
             "delivered_at": r[4], "outcome": r[5] or None}
            for r in rows], "total": total}
    finally:
        conn.close()


def stats(api_key: str) -> dict:
    """北极星统计 (有效线索率/回访率 数据源)。"""
    conn = _conn()
    try:
        total = conn.execute("SELECT COUNT(*) FROM delivered_log WHERE api_key=?",
                             (api_key,)).fetchone()[0]
        valid = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND outcome='valid'",
            (api_key,)).fetchone()[0]
        contacted = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND outcome='contacted'",
            (api_key,)).fetchone()[0]
        revisited = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND revisit_count>0",
            (api_key,)).fetchone()[0]
        return {
            "total_delivered": total,
            "marked_valid": valid,
            "marked_contacted": contacted,
            "revisited": revisited,
            "valid_rate": round(valid / total, 3) if total else 0,
            "revisit_rate": round(revisited / total, 3) if total else 0,
        }
    finally:
        conn.close()
