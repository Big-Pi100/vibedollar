#!/usr/bin/env python3
"""V3 运行日志体系 (2026-08-20 用户定调: 系统运行黑盒, 缺乏感知)。

run_log 表: 调度各事件结构化打点 (pull/pipeline/words/guard/daily/error)
summary:   最近 N 小时事件统计 (计数/成功率/错误)
recent_errors: 最近错误列表 (可看故障)
CLI: python -m vibedollar_v2.pipeline.run_log --hours 24
"""
import os
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(ROOT / "data" / "mcp_store.db")))


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("""CREATE TABLE IF NOT EXISTS run_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        event TEXT NOT NULL,       -- pull / pipeline / words / guard / daily / error
        ok INTEGER DEFAULT 1,
        detail TEXT DEFAULT '',
        err TEXT DEFAULT '')""")
    conn.commit()
    return conn


def log(event: str, ok: bool = True, detail: str = "", err: str = "") -> None:
    """写一条运行日志。detail 简短 (<200 字符)。"""
    c = _conn()
    try:
        c.execute(
            "INSERT INTO run_log (ts, event, ok, detail, err) VALUES (?,?,?,?,?)",
            (time.strftime("%Y-%m-%d %H:%M:%S"), event, int(ok),
             str(detail)[:200], str(err)[:200]))
        c.commit()
    finally:
        c.close()


def summary(hours: int = 24) -> dict:
    """最近 N 小时各事件统计: 次数 / 成功 / 失败 / 最近一次时间。"""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - hours * 3600))
    c = _conn()
    try:
        rows = c.execute(
            "SELECT event, COUNT(*), SUM(ok), "
            "SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END), MAX(ts) "
            "FROM run_log WHERE ts >= ? GROUP BY event", (since,)).fetchall()
    finally:
        c.close()
    events = {}
    for ev, n, ok_sum, fail, last in rows:
        ok_sum = ok_sum or 0
        events[ev] = {"count": n, "ok": ok_sum, "fail": fail or 0,
                      "success_rate": round(ok_sum / n * 100, 1) if n else 0,
                      "last": last}
    return {"hours": hours, "events": events}


def recent_errors(hours: int = 24, limit: int = 10) -> list[dict]:
    """最近错误/失败事件。"""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - hours * 3600))
    c = _conn()
    try:
        rows = c.execute(
            "SELECT ts, event, detail, err FROM run_log "
            "WHERE ts >= ? AND ok=0 ORDER BY id DESC LIMIT ?",
            (since, limit)).fetchall()
    finally:
        c.close()
    return [{"ts": r[0], "event": r[1], "detail": r[2], "err": r[3]} for r in rows]


def latest(hours: int = 24, event: str = "", limit: int = 20) -> list[dict]:
    """最近日志行 (可按 event 过滤)。"""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - hours * 3600))
    q = "SELECT ts, event, ok, detail, err FROM run_log WHERE ts >= ?"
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
    return [{"ts": r[0], "event": r[1], "ok": bool(r[2]), "detail": r[3], "err": r[4]}
            for r in rows]


if __name__ == "__main__":
    import argparse
    import json
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--errors", action="store_true")
    ap.add_argument("--event", default="")
    a = ap.parse_args()
    if a.errors:
        print(json.dumps(recent_errors(a.hours), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(summary(a.hours), ensure_ascii=False, indent=1))
