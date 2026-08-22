#!/usr/bin/env python3
"""vibedollar 业务机检查 (部署在业务机 214.151, 运维机 SSH 调用)。

输出 JSON 单行: 全部检查结果 — 服务/调度/数据/邮件/付款/资源/成本。
用法: python3 /opt/vibedollar/ops/ops_check.py
"""
import json, sqlite3, subprocess, time, sys

DB = "/opt/vibedollar/data/mcp_store.db"
OUT = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "svc": {}, "hb": {},
       "data": {}, "mail": {}, "pay": {}, "res": {}, "cost": {}}


def sh(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True,
                           text=True, timeout=timeout)
        return r.stdout.strip()
    except Exception:
        return ""


# 1. 服务
for s in ["mcp-server", "v3-backend", "cloudflared", "vibedollar-creem"]:
    OUT["svc"][s] = sh(f"systemctl is-active {s}") or "unknown"

# 2. 调度心跳
try:
    c = sqlite3.connect(DB)
    for e in ("pull_sub", "pipeline", "words", "guard", "daily"):
        r = c.execute(
            "SELECT ts, ok FROM run_log WHERE event=? ORDER BY id DESC LIMIT 1",
            (e,)).fetchone()
        OUT["hb"][e] = {"ts": r[0], "ok": r[1]} if r else None
    # 3. 数据
    for k, sql in [
        ("lead_new", "SELECT COUNT(*) FROM lead_pool WHERE status='new'"),
        ("lead_sent", "SELECT COUNT(*) FROM lead_pool WHERE status='sent'"),
        ("lead_delivered", "SELECT COUNT(*) FROM lead_pool WHERE status='delivered'"),
        ("post_store", "SELECT COUNT(*) FROM post_store"),
        ("word_pending", "SELECT COUNT(*) FROM word_queue WHERE status='pending'"),
        ("word_failed_ref", "SELECT COUNT(*) FROM word_queue WHERE status='failed' AND ref_count>0"),
        ("word_active", "SELECT COUNT(*) FROM word_queue WHERE ref_count>0"),
    ]:
        OUT["data"][k] = c.execute(sql).fetchone()[0]
    # 7. LLM 成本 (llm_usage.ts 时间戳列, 2026-08-22 修正)
    r = c.execute("""SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0),
        COALESCE(SUM(completion_tokens),0) FROM llm_usage
        WHERE ts >= datetime('now','localtime','-24 hours')""").fetchone()
    if r:
        n, pt, ct = r
        OUT["cost"] = {"n": n, "pt": pt, "ct": ct,
                       "yuan": round(pt * 1.94e-6 + ct * 5.81e-6, 2)}
    c.close()
except Exception as e:
    OUT["data"]["db_err"] = str(e)[:60]

# 4. 邮件链路
env_ok = 0
for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS"):
    if sh(f"grep -c '^{k}' /opt/vibedollar/.env") != "0":
        env_ok += 1
OUT["mail"]["env_ok"] = env_ok
OUT["mail"]["proxy_ok"] = sh("grep -c '^MAIL_PROXY_URL' /opt/vibedollar/.env") != "0"
fail_n = sh("journalctl -u mcp-server --since '24 hours ago' --no-pager 2>/dev/null | grep -c '邮件发送失败\\|sent=False' || echo 0")
try:
    OUT["mail"]["send_fail_24h"] = int(fail_n.strip().splitlines()[-1])
except Exception:
    OUT["mail"]["send_fail_24h"] = -1
try:
    c = sqlite3.connect(DB)
    r = c.execute("SELECT created_at FROM verification_codes ORDER BY id DESC LIMIT 1").fetchone()
    OUT["mail"]["last_verify"] = r[0] if r else ""
    c.close()
except Exception:
    OUT["mail"]["last_verify"] = ""

# 5. 付款链路
for name, url in [
    ("creem", "https://mcp.vibedollar.net/creem/checkout"),
    ("wechat", "https://pay.keyievolution.fun/api/pay/native"),
]:
    code = sh(f"curl -s -m 12 -o /dev/null -w '%{{http_code}}' -X POST '{url}'")
    OUT["pay"][name] = code or "fail"

# 6. 资源
disk = sh("df -h / | tail -1")
try:
    OUT["res"]["disk_pct"] = [x for x in disk.split() if x.endswith("%")][0]
except Exception:
    OUT["res"]["disk_pct"] = "?"
mem = sh("free -m | head -2 | tail -1")
parts = mem.split()
if len(parts) >= 3:
    OUT["res"]["mem"] = f"{parts[2]}/{parts[1]}MB"
else:
    OUT["res"]["mem"] = "?"

print(json.dumps(OUT, ensure_ascii=False))
