#!/usr/bin/env python3
"""v2 阶段 3: 质量与规模化 (方案阶段 3)。

1. 搜索源健康监控 (recall_trace → 告警):
   - 每次查询记录各源 {ok, n, t} → source_health 表
   - 连续 N 次失败/超时 → 标记 degraded (供告警/自动降级)
2. eval_pool 蒸馏 (P3):
   - 线上查询的帖子+LLM 判定入库 → 训练集 (规则追赶)
   - 不关联 api_key (只存公开 Reddit 文本 + product 词)
"""
import os
from vibedollar_v2.pipeline.db import db_conn
import sqlite3
import time
import json
from pathlib import Path


DEGRADE_THRESHOLD = 3   # 连续失败 N 次 → degraded


def _conn():
    conn = db_conn()
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection):
    conn.execute("""CREATE TABLE IF NOT EXISTS source_health (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT, ok INTEGER, n INTEGER, t REAL,
        product TEXT, ts TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS eval_pool (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product TEXT, type TEXT, url TEXT, post_title TEXT,
        text_full TEXT, ts TEXT,
        llm_relevant INTEGER, llm_is_signal INTEGER,
        llm_score INTEGER, llm_reason TEXT,
        judged_ts TEXT, trained INTEGER DEFAULT 0)""")
    # v3.1 熔断器 (阶段3): degraded 源定时探测恢复 — 跳过非永久
    conn.execute("""CREATE TABLE IF NOT EXISTS source_circuit (
        source TEXT PRIMARY KEY, state TEXT DEFAULT 'closed',
        fail_streak INT DEFAULT 0, next_probe_at TEXT DEFAULT '')""")
    conn.commit()


PROBE_INTERVAL_SEC = 300  # 熔断后每 5 分钟探测一次恢复 (最小请求: 1 词 limit=1)


def update_circuit(source: str, ok: bool) -> str:
    """更新熔断状态 (每次调用后)。返回当前状态: closed/open。

    连续失败 >= DEGRADE_THRESHOLD → open (熔断, 跳过)
    熔断后首次成功 → 直接恢复 closed
    """
    conn = _conn()
    try:
        now = time.time()
        row = conn.execute("SELECT state, fail_streak, next_probe_at FROM source_circuit WHERE source=?",
                           (source,)).fetchone()
        if not row:
            conn.execute("INSERT INTO source_circuit (source, state, fail_streak) VALUES (?, 'closed', 0)",
                         (source,))
            state, streak = "closed", 0
        else:
            state, streak, _ = row
        if ok:
            if state != "closed":
                conn.execute("UPDATE source_circuit SET state='closed', fail_streak=0, next_probe_at='' WHERE source=?",
                             (source,))
                state = "closed"
            else:
                conn.execute("UPDATE source_circuit SET fail_streak=0 WHERE source=?", (source,))
                streak = 0
        else:
            streak += 1
            if streak >= DEGRADE_THRESHOLD:
                next_probe = time.strftime("%Y-%m-%d %H:%M:%S",
                                           time.localtime(now + PROBE_INTERVAL_SEC))
                conn.execute(
                    "UPDATE source_circuit SET state='open', fail_streak=?, next_probe_at=? WHERE source=?",
                    (streak, next_probe, source))
                state = "open"
            else:
                conn.execute("UPDATE source_circuit SET fail_streak=? WHERE source=?", (streak, source))
        conn.commit()
        return state
    finally:
        conn.close()


def circuit_state(source: str) -> dict:
    """查询源熔断状态: 决定 collect 是否跳过。

    Returns:
        {"state": "closed"|"open", "skip": bool, "probe": bool}
        skip=True: 熔断且未到探测时间 → 跳过
        probe=True: 熔断但到探测时间 → 允许探测调用 (最小请求)
    """
    conn = _conn()
    try:
        row = conn.execute("SELECT state, next_probe_at FROM source_circuit WHERE source=?",
                           (source,)).fetchone()
        if not row or row[0] == "closed":
            return {"state": "closed", "skip": False, "probe": False}
        next_probe = row[1]
        probe = (not next_probe) or next_probe <= time.strftime("%Y-%m-%d %H:%M:%S")
        return {"state": "open", "skip": not probe, "probe": probe}
    finally:
        conn.close()


def record_source_stats(product: str, source_stats: dict) -> None:
    """记录各源本次查询健康数据。"""
    conn = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        for src, s in (source_stats or {}).items():
            conn.execute(
                "INSERT INTO source_health (source, ok, n, t, product, ts) VALUES (?,?,?,?,?,?)",
                (src, 1 if s.get("ok") else 0, s.get("n", 0), s.get("t", 0), product, now))
        conn.commit()
    finally:
        conn.close()


# [废弃 2026-09-09] health_report — 原 各搜索源健康报告 (成功率/均耗时/degraded) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def health_report() -> dict:
#     """各源健康报告: 成功率/均耗时/最近状态 (连续失败标记 degraded)。"""
#     conn = _conn()
#     try:
#         rows = conn.execute(
#             "SELECT source, ok, n, t FROM source_health ORDER BY id DESC LIMIT 200").fetchall()
#         stats: dict = {}
#         for src, ok, n, t in rows:
#             s = stats.setdefault(src, {"queries": 0, "ok": 0, "fail_streak": 0,
#                                        "max_streak": 0, "total_n": 0, "total_t": 0})
#             s["queries"] += 1
#             s["ok"] += ok
#             s["total_n"] += n
#             s["total_t"] += t
#             if ok:
#                 s["fail_streak"] = 0
#             else:
#                 s["fail_streak"] += 1
#                 s["max_streak"] = max(s["max_streak"], s["fail_streak"])
#         out = {}
#         for src, s in stats.items():
#             rate = s["ok"] / s["queries"] if s["queries"] else 0
#             out[src] = {
#                 "success_rate": round(rate, 2),
#                 "avg_time": round(s["total_t"] / s["queries"], 1) if s["queries"] else 0,
#                 "avg_n": round(s["total_n"] / s["queries"], 1) if s["queries"] else 0,
#                 "queries": s["queries"],
#                 "degraded": s["max_streak"] >= DEGRADE_THRESHOLD,
#                 "max_fail_streak": s["max_streak"],
#             }
#         return out
#     finally:
#         conn.close()


# [废弃 2026-09-09] eval_add — 原 线上查询结果入 eval_pool (蒸馏训练集) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def eval_add(product: str, posts: list[dict], scores: dict | None) -> None:
#     """线上查询结果入 eval_pool (供规则追赶训练)。scores: {idx: {score, reason, relevant...}}"""
#     if not posts:
#         return
#     conn = _conn()
#     try:
#         now = time.strftime("%Y-%m-%d %H:%M:%S")
#         for i, p in enumerate(posts):
#             s = (scores or {}).get(i, {})
#             conn.execute(
#                 "INSERT INTO eval_pool (product, type, url, post_title, text_full, ts, "
#                 "llm_relevant, llm_is_signal, llm_score, llm_reason, judged_ts) "
#                 "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
#                 (product, "post", p.get("url", ""), p.get("title", ""),
#                  f"{p.get('title','')}\n{p.get('body','')}"[:4000], now,
#                  1 if s.get("relevant") else 0,
#                  1 if s.get("is_signal") else 0,
#                  s.get("score", 0), str(s.get("reason", ""))[:200], now))
#         conn.commit()
#     finally:
#         conn.close()


# [废弃 2026-09-09] eval_summary — 原 eval_pool 规模统计 (总量/相关/trained) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def eval_summary() -> dict:
#     """eval_pool 规模 (训练集增长)。"""
#     conn = _conn()
#     try:
#         total = conn.execute("SELECT COUNT(*) FROM eval_pool").fetchone()[0]
#         positive = conn.execute(
#             "SELECT COUNT(*) FROM eval_pool WHERE llm_relevant=1").fetchone()[0]
#         trained = conn.execute(
#             "SELECT COUNT(*) FROM eval_pool WHERE trained=1").fetchone()[0]
#         return {"total": total, "relevant": positive, "trained": trained}
#     finally:
#         conn.close()


# ── 阶段 3.2: 源健康告警 ──────────────────────────────
ALERT_EMAIL = os.getenv("VIBEDOLLAR_ALERT_EMAIL", "")  # 告警收件人 (空=仅日志)


# [废弃 2026-09-09] check_alerts — 原 源健康告警检查 (degraded/熔断, 可选邮件通知) — 零活调用, P3 服务端零 LLM 后死链; 需时从 git 历史恢复
# def check_alerts(notify: bool = False) -> list[dict]:
#     """源健康告警检查: 找出 degraded/连续失败的源。

#     Returns:
#         [{"source", "reason", "detail"}] — degraded 源列表
#         notify=True 时邮件通知 (VIBEDOLLAR_ALERT_EMAIL 已配)
#     """
#     report = health_report()
#     alerts = []
#     for src, s in report.items():
#         if s.get("degraded"):
#             alerts.append({
#                 "source": src,
#                 "reason": f"连续失败 {s['max_fail_streak']} 次 (阈值 {DEGRADE_THRESHOLD})",
#                 "detail": f"成功率 {s['success_rate']:.0%} / 均耗时 {s['avg_time']}s",
#             })
    # 熔断中 (circuit open) 的源也是告警信号 (熔断状态比 health 表更实时)
#     for src in ("arctic_shift", "anysearch", "prowlo"):
#         try:
#             st = circuit_state(src)
#             if st["state"] == "open" and not any(a["source"] == src for a in alerts):
#                 alerts.append({"source": src, "reason": "熔断中 (circuit open)",
#                                "detail": "源已熔断, 等待探测恢复"})
#         except Exception:
#             pass

#     if alerts and notify and ALERT_EMAIL:
#         try:
#             from mailer import send_mail
#             body = "\n".join(
#                 f"- {a['source']}: {a['reason']} | {a['detail']}" for a in alerts)
#             send_mail(ALERT_EMAIL, f"[vibedollar] {len(alerts)} 个搜索源异常", body)
#             print(f"[monitoring] 告警邮件已发送到 {ALERT_EMAIL}")
#         except Exception as e:
#             print(f"[monitoring] 告警邮件失败: {e}")

#     if alerts:
#         print(f"[monitoring] ⚠️ 源健康告警: {len(alerts)} 个源异常")
#         for a in alerts:
#             print(f"  {a['source']}: {a['reason']} | {a['detail']}")
#     return alerts
