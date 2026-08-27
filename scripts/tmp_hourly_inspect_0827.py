#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vibedollar 每小时巡检脚本 - 全 JSON 输出（PG 生产库）"""
import json, subprocess, os, datetime

os.environ['PGOPTIONS'] = '-c statement_timeout=20000'
os.environ['PGPASSWORD'] = 'vibedollar_pg_2026'
PSQL = ['psql', '-h', '127.0.0.1', '-U', 'vibedollar', '-d', 'vibedollar', '-t', '-A', '-c']

def psql(sql):
    try:
        r = subprocess.run(PSQL + [sql], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return "ERR:" + (r.stderr.strip()[:200] or r.stdout.strip()[:200])
        return r.stdout.strip()
    except Exception as e:
        return "ERR:" + str(e)[:200]

def psql_lines(sql):
    out = psql(sql)
    if out.startswith('ERR'):
        return out
    return [l for l in out.split('\n') if l.strip()]

NOW = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
result = {'ts': NOW}

# ---- 1. 服务状态 ----
services = {}
for svc in ['mcp-server', 'v3-backend', 'cloudflared']:
    r = subprocess.run(['systemctl', 'is-active', svc], capture_output=True, text=True)
    services[svc] = r.stdout.strip()
result['services'] = services

uptime = {}
for svc in ['mcp-server', 'v3-backend']:
    r = subprocess.run(['systemctl', 'show', svc, '-p', 'ActiveEnterTimestamp', '--value'], capture_output=True, text=True)
    uptime[svc] = r.stdout.strip()
result['service_active_ts'] = uptime

# ---- 2. 调度心跳 run_log 最近 40 分钟 ----
ev_last = {}
for ev in ['pull', 'pull_sub', 'pipeline', 'words', 'word_kw', 'guard', 'guard_account', 'daily']:
    rows = psql_lines("SELECT ts, ok, left(detail,60) FROM run_log WHERE event='%s' ORDER BY ts DESC LIMIT 1" % ev)
    ev_last[ev] = rows
result['run_log_last'] = ev_last

ok0_40 = psql_lines("SELECT event, ts, ok, left(detail,60) FROM run_log WHERE ok=0 AND ts >= to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS') ORDER BY ts DESC LIMIT 20")
result['ok0_40min'] = ok0_40
ok0_24h = psql_lines("SELECT event, count(*) FROM run_log WHERE ok=0 AND ts >= to_char(now() - interval '24 hours', 'YYYY-MM-DD HH24:MI:SS') GROUP BY event ORDER BY count(*) DESC LIMIT 15")
result['ok0_24h'] = ok0_24h

pull_recent = psql_lines("SELECT ts, ok, left(detail,60) FROM run_log WHERE event='pull' AND ts >= to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS') ORDER BY ts DESC LIMIT 15")
result['pull_recent'] = pull_recent

# ---- 3. 数据健康 ----
lead = {}
for st in ['new', 'sent', 'delivered', 'rejected', 'expired']:
    v = psql("SELECT count(*) FROM lead_pool WHERE status='%s'" % st)
    lead[st] = v
lead['total'] = psql("SELECT count(*) FROM lead_pool")
result['lead_pool'] = lead

result['post_store'] = psql("SELECT count(*) FROM post_store")
result['post_store_fetched'] = psql("SELECT max(fetched_at) FROM post_store")

wq = {}
for st in ['pending', 'failed']:
    v = psql("SELECT count(*) FROM word_queue WHERE status='%s'" % st)
    wq[st] = v
wq['failed_active'] = psql("SELECT count(*) FROM word_queue WHERE status='failed' AND ref_count>0")
result['word_queue'] = wq

empty_kw = psql("SELECT count(*) FROM product_subs ps WHERE ps.status='active' AND NOT EXISTS (SELECT 1 FROM product_keywords pk WHERE pk.product_id=ps.product_id AND pk.status='active')")
result['empty_kw_subs'] = empty_kw
result['active_subs'] = psql("SELECT count(*) FROM product_subs WHERE status='active'")

subp_dist = psql_lines("SELECT current_interval, count(*) FROM sub_pull_state GROUP BY current_interval ORDER BY count(*) DESC")
result['sub_pull_state_dist'] = subp_dist
result['sub_pull_state_dense'] = psql("SELECT count(*) FROM sub_pull_state WHERE current_interval <= 600")

# ---- 4. LLM 成本 ----
llm_today = psql_lines("SELECT count(*), coalesce(sum(prompt_tokens),0), coalesce(sum(completion_tokens),0) FROM llm_usage WHERE ts LIKE to_char(now(),'YYYY-MM-DD') || '%'")
result['llm_today'] = llm_today
callers = psql_lines("SELECT caller, count(*) FROM llm_usage WHERE ts LIKE to_char(now(),'YYYY-MM-DD') || '%' GROUP BY caller ORDER BY count(*) DESC LIMIT 5")
result['llm_callers_top5'] = callers
result['llm_last'] = psql_lines("SELECT ts, caller FROM llm_usage ORDER BY ts DESC LIMIT 1")
result['llm_fail_today'] = psql("SELECT count(*) FROM llm_usage WHERE ts LIKE to_char(now(),'YYYY-MM-DD') || '%' AND ok=0")
result['llm_fail_24h'] = psql("SELECT count(*) FROM llm_usage WHERE ts >= to_char(now() - interval '24 hours', 'YYYY-MM-DD HH24:MI:SS') AND ok=0")

# ---- 5. 邮件链路 ----
env_path = None
for p in ['/opt/vibedollar/.env', '/opt/vibedollar/vibedollar_v2/.env', '/opt/vibedollar/vibedollar_v2/../.env']:
    if os.path.exists(p):
        env_path = p
        break
env_missing = []
env_keys = []
if env_path:
    with open(env_path, encoding='utf-8', errors='ignore') as f:
        env_content = f.read()
    for key in ['SMTP_HOST', 'SMTP_USER', 'SMTP_PASS', 'MAIL_PROXY_URL']:
        if ('%s=' % key) in env_content:
            env_keys.append(key)
        else:
            env_missing.append(key)
else:
    env_missing.append('.env not found')
result['mail_env_path'] = env_path
result['mail_env_keys'] = env_keys
result['mail_env_missing'] = env_missing

vc = psql_lines("SELECT created_at, email, verified FROM verification_codes ORDER BY created_at DESC LIMIT 3")
result['verification_codes_recent'] = vc

fail_mail = subprocess.run(['journalctl', '-u', 'mcp-server', '--since', '24 hours ago', '--no-pager'], capture_output=True, text=True, timeout=30)
mail_err = [l for l in fail_mail.stdout.split('\n') if ('邮件发送失败' in l or 'sent=False' in l)]
result['mail_fail_24h'] = mail_err[:10]

# ---- 6. 付款链路 ----
def curl_probe(url):
    try:
        r = subprocess.run(['curl', '-m', '10', '-s', '-o', '/dev/null', '-w', '%{http_code} %{time_total}', '-X', 'POST', url], capture_output=True, text=True, timeout=15)
        return r.stdout.strip() or r.stderr.strip()[:100]
    except Exception as e:
        return "ERR:" + str(e)[:100]

result['pay_creem'] = curl_probe('https://mcp.vibedollar.net/creem/checkout')
result['pay_wechat'] = curl_probe('https://pay.keyievolution.fun/api/pay/native')

# ---- 7. 系统资源 ----
df = subprocess.run(['df', '-h', '/'], capture_output=True, text=True).stdout
result['df_root'] = [l for l in df.split('\n') if l.strip()]
free = subprocess.run(['free', '-m'], capture_output=True, text=True).stdout
result['free_m'] = [l for l in free.split('\n') if l.strip()]
result['load'] = os.popen("cat /proc/loadavg").read().strip()

# ---- 8. 锁 ----
result['pg_idle_in_txn'] = psql_lines("SELECT count(*) FROM pg_stat_activity WHERE state='idle in transaction'")
result['pg_waiting'] = psql_lines("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'")

print(json.dumps(result, ensure_ascii=False, indent=1))
