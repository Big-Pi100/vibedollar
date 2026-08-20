#!/usr/bin/env python3
"""V3 运行日志体系 v2 (2026-08-20 用户定稿: 粒度要细, 全面覆盖优化闭环)。

覆盖闭环三阶段 (触发 → 执行 → 结果):
  触发层: guard_account (日线/账号) / commit_account (月投影/账号)
  执行层: optimize_product (LLM 扩词) / blood_sub (sub 换血) / rollback_kw (回滚)
          word_kw (词搜/词) / pull_sub (拉取/sub)
  结果层: pipeline_sub (匹配/入池/订阅) / kw_perf (词表现更新)

run_log 表: event + product 维度, 明细粒度 (每 sub/每词/每账号一行)
summary:   按 event + product 聚合
recent_errors: 故障列表
保留: 明细事件 7 天, 汇总事件 30 天 (自动清理)
CLI: python -m vibedollar_v2.pipeline.run_log --hours 24 [--errors] [--event X] [--product Y]
"""
import os
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(ROOT / "data" / "mcp_store.db")))

# 明细事件 (高频率, 保留 7 天); 其他事件 (汇总) 保留 30 天
DETAIL_EVENTS = {"pull_sub", "word_kw", "pipeline_sub", "guard_account",
                 "blood_sub", "rollback_kw", "optimize_product", "commit_account",
                 "kw_perf"}
DETAIL_RETENTION_DAYS = 7
SUMMARY_RETENTION_DAYS = 30


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("""CREATE TABLE IF NOT EXISTS run_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        event TEXT NOT NULL,       -- 见 DETAIL_EVENTS + pull/pipeline/words/guard/daily
        product TEXT DEFAULT '',   -- 产品名/pid/api_key 前缀 (维度过滤)
        ok INTEGER DEFAULT 1,
        detail TEXT DEFAULT '',
        err TEXT DEFAULT '')""")
    # 迁移 (v1→v2): 旧表无 product 列 → 幂等 ALTER
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(run_log)")]
        if "product" not in cols:
            conn.execute("ALTER TABLE run_log ADD COLUMN product TEXT DEFAULT ''")
    except sqlite3.OperationalError:
        pass
    conn.commit()
    return conn


def log(event: str, ok: bool = True, detail: str = "", err: str = "",
        product: str = "") -> None:
    """写一条运行日志。detail 简短 (<300 字符)。"""
    c = _conn()
    try:
        c.execute(
            "INSERT INTO run_log (ts, event, product, ok, detail, err) "
            "VALUES (?,?,?,?,?,?)",
            (time.strftime("%Y-%m-%d %H:%M:%S"), event, str(product)[:60],
             int(ok), str(detail)[:300], str(err)[:300]))
        c.commit()
    finally:
        c.close()


def cleanup() -> dict:
    """保留策略: 明细 7 天 / 汇总 30 天。"""
    c = _conn()
    try:
        detail_before = time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(time.time() - DETAIL_RETENTION_DAYS * 86400))
        sum_before = time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(time.time() - SUMMARY_RETENTION_DAYS * 86400))
        n1 = c.execute(
            f"DELETE FROM run_log WHERE event IN ({','.join('?' * len(DETAIL_EVENTS))}) "
            "AND ts < ?", (*DETAIL_EVENTS, detail_before)).rowcount
        # H2 (2026-08-21): 统一 f-string 风格 (原 .format, 参数化语义相同)
        n2 = c.execute(
            f"DELETE FROM run_log WHERE event NOT IN ({','.join('?' * len(DETAIL_EVENTS))}) "
            "AND ts < ?",
            (*DETAIL_EVENTS, sum_before)).rowcount
        c.commit()
        return {"detail_deleted": n1, "summary_deleted": n2}
    finally:
        c.close()


def summary(hours: int = 24, product: str = "") -> dict:
    """最近 N 小时: 按 event (+可选 product) 聚合。"""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - hours * 3600))
    q = ("SELECT event, product, COUNT(*), SUM(ok), "
         "SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END), MAX(ts) "
         "FROM run_log WHERE ts >= ?")
    args: list = [since]
    if product:
        q += " AND product=?"
        args.append(product)
    q += " GROUP BY event, product"
    c = _conn()
    try:
        rows = c.execute(q, args).fetchall()
    finally:
        c.close()
    events = {}
    for ev, prod, n, ok_sum, fail, last in rows:
        ok_sum = ok_sum or 0
        key = f"{ev}" if not product else f"{ev} [{prod}]"
        if key not in events:
            events[key] = {"count": 0, "ok": 0, "fail": 0, "last": last}
        events[key]["count"] += n
        events[key]["ok"] += ok_sum
        events[key]["fail"] += fail or 0
        events[key]["last"] = max(events[key]["last"], last)
    for k in events:
        e = events[k]
        e["success_rate"] = round(e["ok"] / e["count"] * 100, 1) if e["count"] else 0
    return {"hours": hours, "events": events}


def recent_errors(hours: int = 24, limit: int = 10, event: str = "") -> list[dict]:
    """最近错误/失败事件。"""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - hours * 3600))
    q = "SELECT ts, event, product, detail, err FROM run_log WHERE ts >= ? AND ok=0"
    args: list = [since]
    if event:
        q += " AND event=?"
        args.append(event)
    q += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    c = _conn()
    try:
        rows = c.execute(q, args).fetchall()
    finally:
        c.close()
    return [{"ts": r[0], "event": r[1], "product": r[2], "detail": r[3], "err": r[4]}
            for r in rows]


def latest(hours: int = 24, event: str = "", product: str = "", limit: int = 20) -> list[dict]:
    """最近日志行 (可按 event/product 过滤)。"""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - hours * 3600))
    q = "SELECT ts, event, product, ok, detail, err FROM run_log WHERE ts >= ?"
    args: list = [since]
    if event:
        q += " AND event=?"
        args.append(event)
    if product:
        q += " AND product=?"
        args.append(product)
    q += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    c = _conn()
    try:
        rows = c.execute(q, args).fetchall()
    finally:
        c.close()
    return [{"ts": r[0], "event": r[1], "product": r[2], "ok": bool(r[3]),
             "detail": r[4], "err": r[5]} for r in rows]


if __name__ == "__main__":
    import argparse
    import json
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--errors", action="store_true")
    ap.add_argument("--event", default="")
    ap.add_argument("--product", default="")
    a = ap.parse_args()
    if a.errors:
        print(json.dumps(recent_errors(a.hours, event=a.event), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(summary(a.hours, product=a.product), ensure_ascii=False, indent=1))
