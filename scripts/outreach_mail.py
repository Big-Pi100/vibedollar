"""Outreach 敲门砖邮件发送 (Resend API, 2026-08-23)。

用法: python outreach_mail.py --test | <to> <subject> <body>
红线: 全个性化 + 周配额 (养号计划 warm-up); 方法论零泄露。
发送日志: outreach_log 表 (退信+回复间接监控的前提, 2026-08-23)。
"""
import json
import os

# W3 模式 (2026-08-25 M1): 显式 PG — 独立脚本手动跑时环境未设
# 默认 sqlite (与主系统 PG 分裂) — 同 industry 脚本 setdefault 模式
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
import sqlite3
import subprocess
import sys
import time


def _log_send(to, subject, ok, msg):
    """发送日志 (2026-08-23: 退信+回复间接监控的前提)。

    2026-08-25 M1 修复: 原 sqlite3.connect(VIBEDOLLAR_DB) — 生产
    环境未设 → 日志静默全丢 (发件无痕) → 改 db_conn() 双后端:
    PG 模式写 PG outreach_log (与主系统同库)。历史邮件无日志 (标注)。
    """
    try:
        _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if _root not in sys.path:
            sys.path.insert(0, _root)
        from vibedollar_v2.pipeline.db import db_conn
        c = db_conn()
        c.execute("CREATE TABLE IF NOT EXISTS outreach_log ("
                  "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                  "ts TEXT, to_addr TEXT, subject TEXT DEFAULT '',"
                  "ok INTEGER DEFAULT 1, resend_id TEXT DEFAULT '',"
                  "note TEXT DEFAULT '')")
        c.execute("INSERT INTO outreach_log (ts, to_addr, subject, ok, resend_id, note) "
                  "VALUES (?,?,?,?,?,?)",
                  (time.strftime("%Y-%m-%d %H:%M:%S"), to, subject[:80],
                   1 if ok else 0, msg if ok else "", msg if not ok else ""))
        c.commit()
        c.close()
    except Exception:
        pass


def send(to, subject, body, from_addr="hello@vibedollar.net"):
    key = os.environ.get("RESEND_API_KEY", "")
    if not key:
        _log_send(to, subject, False, "no key")
        return {"ok": False, "error": "RESEND_API_KEY 未设置"}
    payload = json.dumps({"from": from_addr, "to": [to], "subject": subject,
                          "text": body, "reply_to": "hello@vibedollar.net"})
    r = subprocess.run(["curl", "-s", "-m", "20", "-X", "POST",
                        "https://api.resend.com/emails",
                        "-H", "Authorization: Bearer " + key,
                        "-H", "Content-Type: application/json",
                        "-d", payload], capture_output=True, text=True)
    out = r.stdout
    try:
        d = json.loads(out)
        if d.get("id"):
            _log_send(to, subject, True, d["id"])
            return {"ok": True, "id": d["id"]}
        _log_send(to, subject, False, d.get("message", out[:200]))
        return {"ok": False, "error": d.get("message", out[:200])}
    except Exception:
        _log_send(to, subject, False, out[:200])
        return {"ok": False, "error": out[:200]}


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        r = send("690861018@qq.com", "vibedollar outreach test",
                 "测试: outreach 通道 + 发送日志就绪 (Resend)")
        print(r)
    elif len(sys.argv) >= 4:
        r = send(sys.argv[1], sys.argv[2], sys.argv[3])
        print(r)
    else:
        print("用法: outreach_mail.py --test | <to> <subject> <body>")
