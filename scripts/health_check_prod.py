# -*- coding: utf-8 -*-
"""vibedollar 生产环境只读巡检脚本（在 VPS 上执行）"""
import sqlite3, datetime, json, sys

DB = '/opt/vibedollar/data/mcp_store.db'
conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
cur = conn.cursor()
now = datetime.datetime.now()
cutoff40 = (now - datetime.timedelta(minutes=40)).strftime('%Y-%m-%d %H:%M:%S')
today = now.strftime('%Y-%m-%d')

def q(sql, args=()):
    try:
        cur.execute(sql, args)
        return cur.fetchall()
    except Exception as e:
        print(f'  ERR[{sql[:60]}]: {e}')
        return []

print('===== 1. 调度心跳 run_log 最近40分钟 =====')
rows = q("SELECT event, ts, ok, substr(detail,1,60) d FROM run_log WHERE ts > ? ORDER BY ts DESC LIMIT 40", (cutoff40,))
if not rows:
    print('  (最近40分钟无 run_log 记录)')
for r in rows:
    print(f"  {r['event']} | {r['ts']} | ok={r['ok']} | {r['d']}")

print('===== 2. lead_pool 状态分布 =====')
rows = q("SELECT status, count(*) c FROM lead_pool GROUP BY status ORDER BY c DESC")
for r in rows:
    print(f"  {r['status']}: {r['c']}")
lead_total = sum(r['c'] for r in rows) if rows else 0
print(f"  lead_pool 总数: {lead_total}")

print('===== 3. post_store 规模 =====')
rows = q("SELECT count(*) c FROM post_store")
print(f"  post_store 总数: {rows[0]['c'] if rows else 0}")

print('===== 4. word_queue 状态分布 =====')
rows = q("SELECT status, count(*) c FROM word_queue GROUP BY status ORDER BY c DESC")
for r in rows:
    print(f"  {r['status']}: {r['c']}")

print('===== 4b. 活跃词池 failed 占比 (2026-08-21 口径: 只统计 ref_count>0) =====')
try:
    failed_active = q("SELECT count(*) c FROM word_queue WHERE status='failed' AND ref_count > 0")
    pending_all = q("SELECT count(*) c FROM word_queue WHERE status='pending'")
    failed_active_cnt = failed_active[0]['c'] if failed_active else 0
    pending_cnt = pending_all[0]['c'] if pending_all else 0
    denom = pending_cnt + failed_active_cnt
    ratio = failed_active_cnt / denom * 100 if denom else 0
    print(f"  pending={pending_cnt}, failed(ref>0)={failed_active_cnt}, 占比={ratio:.1f}%")
except Exception as e:
    print(f"  ERR: {e}")

print('===== 5. 词表空订阅 (active 订阅 + 词数=0) =====')
try:
    rows = q("""SELECT s.id, s.api_key, s.product, s.status,
                (SELECT count(*) FROM product_keywords pk WHERE pk.product_id = s.product_id AND pk.status = 'active') kw_cnt
                FROM product_subs s
                WHERE s.status = 'active' ORDER BY s.id""")
    empty_subs = [r for r in rows if r['kw_cnt'] == 0]
    if rows:
        print(f"  active 订阅总数: {len(rows)}")
    if empty_subs:
        for r in empty_subs[:10]:
            print(f"  EMPTY: sub_id={r['id']} api_key={r['api_key']} product={r['product']} status={r['status']} kw_cnt={r['kw_cnt']}")
        print(f"  词表空订阅数: {len(empty_subs)}")
    else:
        print("  无词表空订阅")
except Exception as e:
    print(f"  ERR: {e}")

print('===== 6. sub_pull_state 间隔分布 =====')
try:
    rows = q("""SELECT sub, current_interval, last_pull_at FROM sub_pull_state
                ORDER BY last_pull_at DESC LIMIT 20""")
    for r in rows:
        print(f"  sub={r['sub']} interval={r['current_interval']} last_pull={r['last_pull_at']}")
    total = q("SELECT count(*) c FROM sub_pull_state")
    print(f"  sub_pull_state 总数: {total[0]['c'] if total else 0}")
except Exception as e:
    print(f"  ERR: {e}")

print('===== 7. LLM 成本 (今日) =====')
try:
    rows = q("""SELECT count(*) c, coalesce(sum(prompt_tokens),0) pt, coalesce(sum(completion_tokens),0) ct
                FROM llm_usage WHERE date(ts,'localtime') = date('now','localtime')""")
    if rows and rows[0]['c']:
        c, pt, ct = rows[0]['c'], rows[0]['pt'], rows[0]['ct']
        cost = pt / 1e6 * 1.94 + ct / 1e6 * 5.81
        print(f"  调用数: {c}, prompt_tokens: {pt}, completion_tokens: {ct}")
        print(f"  估算成本: ¥{cost:.2f} (in ¥1.94/M + out ¥5.81/M)")
        rows2 = q("""SELECT caller, count(*) c, sum(prompt_tokens) pt, sum(completion_tokens) ct
                     FROM llm_usage WHERE date(ts,'localtime') = date('now','localtime')
                     GROUP BY caller ORDER BY c DESC LIMIT 5""")
        for r in rows2:
            print(f"  caller={r['caller']}: 调用{r['c']}, pt={r['pt']}, ct={r['ct']}")
    else:
        print("  今日无 llm_usage 记录")
except Exception as e:
    print(f"  ERR: {e}")

print('===== 8. 最近事件时间点 (各事件最近一次) =====')
rows = q("""SELECT event, max(ts) last_ts FROM run_log WHERE event IN ('pull','pipeline','words','guard','daily')
            GROUP BY event""")
for r in rows:
    print(f"  {r['event']}: {r['last_ts']}")

print('===== 9. pull 事件节奏 (最近15条) =====')
rows = q("SELECT ts FROM run_log WHERE event='pull' ORDER BY ts DESC LIMIT 15")
import datetime as _dt
for i, r in enumerate(rows):
    if i > 0:
        t1 = _dt.datetime.strptime(rows[i]['ts'], '%Y-%m-%d %H:%M:%S')
        t0 = _dt.datetime.strptime(rows[i-1]['ts'], '%Y-%m-%d %H:%M:%S')
        print(f"  {rows[i]['ts']}  (+{(t0-t1).seconds}s)")
    else:
        print(f"  {r['ts']}  (最新)")

print('===== 10. 最近40分钟 ok=0 失败事件 =====')
rows = q("SELECT event, ts, substr(detail,1,60) d FROM run_log WHERE ts > ? AND ok = 0 ORDER BY ts DESC LIMIT 10", (cutoff40,))
if not rows:
    print("  无失败事件")
for r in rows:
    print(f"  FAIL: {r['event']} | {r['ts']} | {r['d']}")

conn.close()
print('===== DONE =====')
