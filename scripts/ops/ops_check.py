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
            "SELECT ts, ok, substr(detail,1,80) FROM run_log WHERE event=? ORDER BY id DESC LIMIT 1",
            (e,)).fetchone()
        OUT["hb"][e] = {"ts": r[0], "ok": r[1], "detail": r[2] or ""} if r else None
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

# 7. 业务运营指标 (2026-08-22 用户定稿: 获客漏斗/收入/扣费/钱包)
try:
    c = sqlite3.connect(DB)
    biz = OUT.setdefault("biz", {})
    # 获客漏斗
    biz["users_total"] = c.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0]
    biz["users_today"] = c.execute(
        "SELECT COUNT(*) FROM api_keys WHERE created_at LIKE '2026-08-22%'").fetchone()[0]
    biz["tiers"] = dict(c.execute(
        "SELECT tier, COUNT(*) FROM api_keys GROUP BY tier").fetchall())
    biz["verify_today"] = c.execute(
        "SELECT COUNT(*) FROM verification_codes WHERE created_at LIKE '2026-08-22%'").fetchone()[0]
    biz["verify_ok_today"] = c.execute(
        "SELECT COUNT(*) FROM verification_codes WHERE verified=1 AND created_at LIKE '2026-08-22%'").fetchone()[0]
    # 收入: 充值入账 (今日)
    biz["credit_today_usd"] = round(c.execute(
        "SELECT COALESCE(SUM(amount_usd),0) FROM credit_logs WHERE ts LIKE '2026-08-22%'").fetchone()[0], 2)
    biz["credit_today_n"] = c.execute(
        "SELECT COUNT(*) FROM credit_logs WHERE ts LIKE '2026-08-22%'").fetchone()[0]
    biz["credit_total_usd"] = round(c.execute(
        "SELECT COALESCE(SUM(amount_usd),0) FROM credit_logs").fetchone()[0], 2)
    # 订阅
    biz["subs_active"] = c.execute(
        "SELECT COUNT(*) FROM subscriptions WHERE status='active'").fetchone()[0]
    # 扣费: delivered_log 今日 (需确认列, 用 count 兜底)
    dcols = [r[1] for r in c.execute("PRAGMA table_info(delivered_log)")]
    if "delivered_at" in dcols:
        biz["delivered_today"] = c.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE delivered_at LIKE '2026-08-22%'").fetchone()[0]
    elif "ts" in dcols:
        biz["delivered_today"] = c.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE ts LIKE '2026-08-22%'").fetchone()[0]
    else:
        biz["delivered_today"] = -1  # 列不确定, 标记待人工
    c.close()
    # 付费事件异常信号 (creem_events.db): 事件存在但未处理
    try:
        c2 = sqlite3.connect("/opt/vibedollar/creem_payment/creem_events.db")
        ev = c2.execute("SELECT COUNT(*) FROM creem_webhook_events").fetchone()[0]
        unh = c2.execute(
            "SELECT COUNT(*) FROM creem_webhook_events WHERE status != 'handled'").fetchone()[0]
        biz["creem_events"] = ev
        biz["creem_unhandled"] = unh
        c2.close()
    except Exception:
        biz["creem_events"] = -1
        biz["creem_unhandled"] = -1
except Exception as e:
    OUT["biz"] = {"err": str(e)[:60]}

# 8. SEO/GEO 每日基础检查 (2026-08-22: 爬虫视角站点可访问性)
try:
    seo = OUT.setdefault("seo", {})
    for name, url, check in [
        ("home", "https://vibedollar.net/", "200"),
        ("robots", "https://vibedollar.net/robots.txt", "robots"),
        ("sitemap", "https://vibedollar.net/sitemap.xml", "sitemap"),
        ("llms", "https://vibedollar.net/llms.txt", "llms"),
    ]:
        code = sh(f"curl -s -m 12 -o /dev/null -w '%{{http_code}}' '{url}'")
        seo[name] = {"code": code}
        if check == "robots" and code == "200":
            body = sh(f"curl -s -m 12 '{url}'")
            seo[name]["has_sitemap_ref"] = "Sitemap" in body
        if check == "sitemap" and code == "200":
            body = sh(f"curl -s -m 12 '{url}'")
            seo[name]["urls"] = body.count("<url>")
        if check == "llms" and code == "200":
            body = sh(f"curl -s -m 12 '{url}'")
            seo[name]["has_mcp"] = "mcp" in body.lower()
except Exception as e:
    OUT["seo"] = {"err": str(e)[:60]}

# 9. 优化流程 + 订阅交付 (2026-08-23 用户定调: 关注优化/交付异常)
try:
    c = sqlite3.connect(DB)
    today_ts = time.strftime("%Y-%m-%d")
    # 优化流程
    opt = OUT.setdefault("opt", {})
    opt["today"] = c.execute(
        "SELECT COUNT(*) FROM optimize_log WHERE date=?", (today_ts,)).fetchone()[0]
    # 饿死检测: active 订阅, 今日无优化, 且最近 3 天无优化记录
    opt["starv"] = []
    for r in c.execute("SELECT id, substr(product,1,28) FROM product_subs WHERE status='active'"):
        sid, prod = r
        last_opt = c.execute(
            "SELECT ts FROM optimize_log WHERE product=? ORDER BY id DESC LIMIT 1",
            (prod,)).fetchone()
        if last_opt and last_opt[0] < today_ts:
            opt["starv"].append(f"sub{sid}:{prod}(近{last_opt[0][:10]})")
    # 订阅交付
    subs = OUT.setdefault("subs", {})
    subs["active"] = c.execute(
        "SELECT COUNT(*) FROM product_subs WHERE status='active'").fetchone()[0]
    subs["stalled"] = []
    for r in c.execute("SELECT id, substr(product,1,28) FROM product_subs WHERE status='active'"):
        sid, prod = r
        n = c.execute("SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='new'",
                      (sid,)).fetchone()[0]
        if n == 0:
            subs["stalled"].append(f"sub{sid}:{prod}(0候选)")
    subs["delivered_24h"] = c.execute(
        "SELECT COUNT(*) FROM delivered_log WHERE ts LIKE ?",
        (f"{time.strftime('%Y-%m-%d')}%",)).fetchone()[0]
except Exception as e:
    OUT["opt"] = {"err": str(e)[:60]}

print(json.dumps(OUT, ensure_ascii=False))
