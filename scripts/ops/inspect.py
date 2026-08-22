#!/usr/bin/env python3
"""vibedollar 运维巡检 (运维机 43.160.194.26 执行, SSH 到业务机 214.151 检查)。

cron 每小时触发 (cron 触发型, 非常驻 — 内存约束 268M)。
只读巡检, 不修改业务机任何东西。报告 → QQ SMTP 邮件 + 本地存档。

用法: python3 /opt/vibedollar-ops/scripts/inspect.py [--quiet]
"""
import subprocess, sys, time, smtplib, os, json
from email.mime.text import MIMEText
from pathlib import Path

BIZ_USER = "ubuntu"
BIZ_HOST = "43.160.214.151"
SSH_KEY = "/home/ubuntu/.ssh/vibedollar_ops"
ENV_PATH = "/opt/vibedollar-ops/.env"
REPORT_DIR = "/opt/vibedollar-ops/reports"
MAIL_TO = "690861018@qq.com"
DB = "/opt/vibedollar/data/mcp_store.db"

def load_env():
    env = {}
    p = Path(ENV_PATH)
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip("'\"")
    return env

def ssh(cmd, timeout=40):
    """SSH 到业务机执行命令, 返回 stdout 文本。失败返回 ''。"""
    r = subprocess.run(
        ["ssh", "-i", SSH_KEY, "-o", "ConnectTimeout=20",
         "-o", "StrictHostKeyChecking=accept-new",
         f"{BIZ_USER}@{BIZ_HOST}", cmd],
        capture_output=True, text=True, timeout=timeout)
    return r.stdout.strip()

def ssh_ok(cmd, timeout=40):
    r = subprocess.run(
        ["ssh", "-i", SSH_KEY, "-o", "ConnectTimeout=20",
         "-o", "StrictHostKeyChecking=accept-new",
         f"{BIZ_USER}@{BIZ_HOST}", cmd],
        capture_output=True, text=True, timeout=timeout)
    return r.returncode == 0, r.stdout.strip()

def send_mail(subject, body, env):
    try:
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = env.get("SMTP_USER", "mr.bigpi100@qq.com")
        msg["To"] = MAIL_TO
        import ssl
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL(env.get("SMTP_HOST", "smtp.qq.com"),
                              int(env.get("SMTP_PORT", "465")),
                              timeout=30, context=ctx) as s:
            s.login(env.get("SMTP_USER", "mr.bigpi100@qq.com"),
                    env.get("SMTP_PASS", ""))
            s.sendmail(msg["From"], [MAIL_TO], msg.as_string())
        return True
    except Exception as e:
        print(f"[mail] FAIL: {e}")
        return False

def main():
    quiet = "--quiet" in sys.argv
    env = load_env()
    ts = time.strftime("%Y-%m-%d %H:%M")
    ts_file = time.strftime("%Y%m%d-%H%M")
    issues = []  # (level, item)

    # 0. SSH 可达性
    ok, _ = ssh_ok("echo ping")
    if not ok:
        body = (f"# vibedollar 巡检报告 {ts}\n\n## 🔴 业务机 SSH 不可达\n"
                f"{BIZ_HOST} 连接失败——机器可能宕机或网络断开。\n"
                f"备份数据在运维机 /opt/vibedollar-ops/backup/（不受影响）。")
        Path(REPORT_DIR).mkdir(parents=True, exist_ok=True)
        Path(f"{REPORT_DIR}/health-{ts_file}.md").write_text(body, encoding="utf-8")
        print(body)
        if not quiet:
            send_mail(f"[vibedollar巡检] {ts} 🔴", body, env)
        return 1

    # 1. 服务状态
    svc = {}
    for s in ["mcp-server", "v3-backend", "cloudflared", "creem-pay"]:
        okv, out = ssh_ok(f"systemctl is-active {s} 2>/dev/null || echo inactive")
        svc[s] = out.strip() or "unknown"
        if svc[s] != "active":
            issues.append(("🔴", f"服务 {s}: {svc[s]}"))

    # 2. 调度心跳 (最近事件)
    hb = ssh("""/opt/vibedollar/venv/bin/python -c "
import sqlite3
c = sqlite3.connect('/opt/vibedollar/data/mcp_store.db')
for e in ('pull_sub','pipeline','words','guard','daily'):
    r = c.execute('SELECT ts, ok, substr(detail,1,50) FROM run_log WHERE event=? ORDER BY id DESC LIMIT 1', (e,)).fetchone()
    print(e, '|', r[0] if r else '-', '|', 'ok=' + str(r[1]) if r else '')
c.close()" """)
    hb_ok = True
    now_ts = time.time()
    for line in hb.splitlines()[:5]:
        parts = line.split("|")
        if len(parts) >= 2 and parts[1].strip() != "-":
            try:
                evt_ts = time.mktime(time.strptime(parts[1].strip(), "%Y-%m-%d %H:%M:%S"))
                age = (now_ts - evt_ts) / 60
                if parts[0].strip() == "pull_sub" and age > 15:
                    issues.append(("🔴", f"sub_pull 心跳超时 {int(age)}min"))
                    hb_ok = False
                if parts[0].strip() in ("pipeline", "words") and age > 60:
                    issues.append(("🟡", f"{parts[0].strip()} 超过 60min 未跑"))
            except Exception:
                pass

    # 3. 数据健康
    data = ssh(f"""sqlite3 {DB} "
    SELECT 'lead_new', COUNT(*) FROM lead_pool WHERE status='new'
    UNION ALL SELECT 'lead_sent', COUNT(*) FROM lead_pool WHERE status='sent'
    UNION ALL SELECT 'lead_delivered', COUNT(*) FROM lead_pool WHERE status='delivered'
    UNION ALL SELECT 'post_store', COUNT(*) FROM post_store
    UNION ALL SELECT 'word_pending', COUNT(*) FROM word_queue WHERE status='pending'
    UNION ALL SELECT 'word_failed_ref', COUNT(*) FROM word_queue WHERE status='failed' AND ref_count>0
    UNION ALL SELECT 'word_active', COUNT(*) FROM word_queue WHERE ref_count>0;" 2>/dev/null""" if ssh_ok(f"which sqlite3")[0] else "")
    data_lines = {}
    if data:
        for line in data.splitlines():
            parts = line.split("|")
            if len(parts) == 2:
                data_lines[parts[0].strip()] = parts[1].strip()
    failed_ref = int(data_lines.get("word_failed_ref", "0") or 0)
    active = int(data_lines.get("word_active", "0") or 0)
    pending = int(data_lines.get("word_pending", "0") or 0)
    failed_ratio = failed_ref / (pending + failed_ref) if (pending + failed_ref) > 0 else 0
    if failed_ratio > 0.3:
        issues.append(("🟡", f"活跃词 failed 占比 {failed_ratio:.0%}"))
    lead_sent = int(data_lines.get("lead_sent", "0") or 0)
    if lead_sent > 20:
        issues.append(("🟡", f"候选积压 sent={lead_sent}（用户未评分）"))

    # 4. 邮件注册链路
    mail_cfg, _ = ssh_ok("grep -cE 'SMTP_HOST|SMTP_USER|SMTP_PASS|MAIL_PROXY_URL' /opt/vibedollar/.env 2>/dev/null")
    if mail_cfg and int(mail_cfg) < 3:
        issues.append(("🔴", "SMTP 配置缺失（用户收不到验证码）"))
    reg_fail, out = ssh_ok("journalctl -u mcp-server --since '24 hours ago' 2>/dev/null | grep -c '邮件发送失败\\|sent=False' || echo 0")
    if reg_fail and int(out or 0) > 0:
        issues.append(("🔴", f"24h 内邮件发送失败 {out} 次"))

    # 5. 付款链路 (curl 探测)
    for name, url, expect in [
        ("Creem 海外支付", "https://mcp.vibedollar.net/creem/checkout", "4xx"),
        ("微信支付网关", "https://pay.keyievolution.fun/api/pay/native", "4xx"),
    ]:
        code, out = ssh_ok(f"curl -s -m 12 -o /dev/null -w '%{{http_code}}' -X POST '{url}'")
        if code and out:
            c = int(out)
            if c >= 500 or c == 0:
                issues.append(("🔴", f"付款端点 {name}: HTTP {out}"))
        else:
            issues.append(("🟡", f"付款端点 {name}: 探测失败"))

    # 6. 系统资源
    res = ssh("df -h / | tail -1; free -m | head -2 | tail -1")
    disk_pct, mem_line = "", ""
    for line in res.splitlines():
        if "/" in line and line.strip().startswith("/dev"):
            disk_pct = line.split()[4].rstrip("%")
        elif "Mem" in line:
            parts = line.split()
            if len(parts) >= 3:
                used, total = int(parts[2]), int(parts[1])
                mem_line = f"{used}/{total}MB ({used * 100 // total}%)"
    if disk_pct and int(disk_pct) > 85:
        issues.append(("🟡", f"磁盘使用 {disk_pct}%"))
    if not disk_pct:
        issues.append(("🟡", "资源信息读取失败"))

    # 7. LLM 成本
    cost = ssh("""/opt/vibedollar/venv/bin/python -c "
import sqlite3
c = sqlite3.connect('/opt/vibedollar/data/mcp_store.db')
r = c.execute(\\"SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0), COALESCE(SUM(completion_tokens),0) FROM llm_usage WHERE date(created_at,'localtime')=date('now','localtime')\\").fetchone()
if r:
    n, pt, ct = r
    cost = pt * 1.94e-6 + ct * 5.81e-6
    print(f'调用 {n} 次 | tokens {pt}/{ct} | ¥{cost:.2f}')
c.close()" """)

    # 汇总报告
    status = "🔴 异常" if any(l == "🔴" for l, _ in issues) else (
        "🟡 警告" if issues else "✅ 正常")
    lines = [f"# vibedollar 巡检报告 {ts}  [{status}]"]
    lines.append(f"\n## 服务状态")
    for s, st in svc.items():
        mark = "✅" if st == "active" else "🔴"
        lines.append(f"- {mark} {s}: {st}")
    lines.append(f"\n## 调度心跳")
    for l in hb.splitlines()[:5]:
        lines.append(f"- {l}")
    lines.append(f"\n## 数据健康")
    for k, v in data_lines.items():
        lines.append(f"- {k}: {v}")
    if failed_ratio:
        lines.append(f"- 活跃词 failed 占比: {failed_ratio:.0%}")
    lines.append(f"\n## 邮件注册链路")
    lines.append(f"- SMTP 配置: {'✅' if mail_cfg and int(mail_cfg) >= 3 else '🔴'}")
    lines.append(f"- 24h 发送失败: {out if reg_fail else '0'}")
    lines.append(f"\n## 付款链路")
    for name, url, expect in [
        ("Creem 海外支付", "https://mcp.vibedollar.net/creem/checkout", "4xx"),
        ("微信支付网关", "https://pay.keyievolution.fun/api/pay/native", "4xx"),
    ]:
        code, out = ssh_ok(f"curl -s -m 12 -o /dev/null -w '%{{http_code}}' -X POST '{url}'")
        lines.append(f"- {name}: HTTP {out if code else 'fail'}")
    lines.append(f"\n## LLM 成本: {cost or '读取失败'}")
    lines.append(f"## 系统资源: 磁盘 {disk_pct or '?'}% / 内存 {mem_line or '?'}")
    lines.append(f"\n## 异常汇总")
    if not issues:
        lines.append("(无)")
    else:
        for lvl, item in issues:
            lines.append(f"- {lvl} {item}")
    body = "\n".join(lines)

    Path(REPORT_DIR).mkdir(parents=True, exist_ok=True)
    Path(f"{REPORT_DIR}/health-{ts_file}.md").write_text(body, encoding="utf-8")
    print(body)
    if not quiet:
        ok_send = send_mail(f"[vibedollar巡检] {ts} {status}", body, env)
        if not ok_send:
            print("[mail] 发送失败——邮件链路可能断")
    return 0

if __name__ == "__main__":
    sys.exit(main())
