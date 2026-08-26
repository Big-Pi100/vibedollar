# -*- coding: utf-8 -*-
"""vibedollar 每小时巡检 - PG 数据查询脚本（只读）"""
import psycopg2
from datetime import datetime, timedelta

conn = psycopg2.connect(host='127.0.0.1', user='vibedollar', password='vibedollar_pg_2026', dbname='vibedollar')
cur = conn.cursor()
now = datetime.now()
print("NOW:", now.strftime('%Y-%m-%d %H:%M:%S'))

# ========== 1. run_log 调度心跳（最近 40 分钟） ==========
print("\n=== RUN_LOG (last 40min per event) ===")
cutoff = now - timedelta(minutes=40)
cur.execute("""
  SELECT event, ts, ok, left(detail, 60) FROM run_log
  WHERE ts::timestamp >= %s ORDER BY ts DESC LIMIT 200
""", (cutoff,))
rows = cur.fetchall()
if not rows:
    print("NO run_log rows in last 40min!")
else:
    events = {}
    for e, ts, ok, det in rows:
        events.setdefault(e, []).append((ts, ok, det))
    for e in ['pull', 'pipeline', 'words', 'guard', 'daily']:
        lst = events.get(e, [])
        if lst:
            lst = lst[:5]
            print(f"[{e}] count(40min)={len(events[e])}")
            for ts, ok, det in lst:
                print(f"   {ts} ok={ok} {det}")
        else:
            print(f"[{e}] NONE in last 40min")
    # 全部事件概览
    print("all events 40min:", {e: len(v) for e, v in events.items()})
    # ok=0 事件
    fails = [(e, ts, det) for e, ts, ok, det in rows if not ok]
    print("ok=0 events 40min:", len(fails))
    for e, ts, det in fails[:10]:
        print(f"   FAIL {e} {ts} {det}")

# ========== 2. lead_pool 状态分布 ==========
print("\n=== LEAD_POOL ===")
cur.execute("SELECT status, count(*) FROM lead_pool GROUP BY status ORDER BY count(*) DESC")
for s, c in cur.fetchall():
    print(f"  {s}: {c}")

# ========== 3. post_store 规模 ==========
print("\n=== POST_STORE ===")
cur.execute("SELECT count(*), max(fetched_at) FROM post_store")
c, m = cur.fetchone()
print(f"  total={c} latest_fetched={m}")

# ========== 4. word_queue 状态分布 + 活跃词 failed 占比 ==========
print("\n=== WORD_QUEUE ===")
cur.execute("SELECT status, count(*) FROM word_queue GROUP BY status ORDER BY count(*) DESC")
for s, c in cur.fetchall():
    print(f"  {s}: {c}")
cur.execute("SELECT count(*) FROM word_queue WHERE ref_count > 0")
print(f"  active(ref_count>0) total: {cur.fetchone()[0]}")
# 活跃词 failed 占比（2026-08-21 口径: ref_count>0）
cur.execute("""
  SELECT
    (SELECT count(*) FROM word_queue WHERE status='failed' AND ref_count>0) AS active_failed,
    (SELECT count(*) FROM word_queue WHERE status='pending') AS pending
""")
af, pd = cur.fetchone()
denom = af + pd
ratio = af / denom * 100 if denom else 0
print(f"  active_failed(ref>0)={af} pending={pd} ratio={ratio:.2f}%")

# ========== 5. 空订阅检查 ==========
print("\n=== EMPTY SUBS (product_keywords active=0 but sub active) ===")
cur.execute("""
  SELECT ps.id, ps.product, ps.status,
         (SELECT count(*) FROM product_keywords pk WHERE pk.product_id = ps.product_id AND pk.status='active') AS active_kws
  FROM product_subs ps
  WHERE ps.status='active'
  ORDER BY ps.id
""")
rows = cur.fetchall()
print(f"  active subs total: {len(rows)}")
empty = [r for r in rows if r[3] == 0]
print(f"  empty subs: {len(empty)}")
for r in empty[:10]:
    print(f"    sub_id={r[0]} product={r[1]} status={r[2]} active_kws={r[3]}")

# ========== 6. sub_pull_state 间隔分布（异常 5min 密集 = D1 复发） ==========
print("\n=== SUB_PULL_STATE ===")
cur.execute("SELECT count(*), min(last_pull_at), max(last_pull_at) FROM sub_pull_state")
c, mn, mx = cur.fetchone()
print(f"  subs={c} last_pull range: {mn} ~ {mx}")
cur.execute("SELECT current_interval, count(*) FROM sub_pull_state GROUP BY current_interval ORDER BY count(*) DESC LIMIT 8")
for iv, cnt in cur.fetchall():
    print(f"  interval {iv}: {cnt} subs")
# 最近 40 分钟每个 sub 的拉取次数（5min 密集检测: >8 次/40min ≈ <5min 间隔）
cur.execute("""
  SELECT sub, count(*) FROM sub_pull_state
  WHERE last_pull_at != '' AND last_pull_at >= to_char(%s, 'YYYY-MM-DD HH24:MI:SS')
  GROUP BY sub HAVING count(*) > 8 ORDER BY count(*) DESC LIMIT 10
""", (cutoff,))
dense = cur.fetchall()
if dense:
    print("  DENSE pulls (>8/40min):", dense)
else:
    print("  dense pulls: none")

# ========== 7. LLM 成本 ==========
print("\n=== LLM USAGE (local date) ===")
# llm_usage.ts 存本地时间 text；PG 服务器时区可能为 UTC，用 Asia/Shanghai 显式转换
for dlabel, cond in [("TODAY", "date(ts) = (now() AT TIME ZONE 'Asia/Shanghai')::date"),
                     ("YESTERDAY", "date(ts) = ((now() AT TIME ZONE 'Asia/Shanghai') - interval '1 day')::date")]:
    cur.execute(f"""
      SELECT count(*), coalesce(sum(prompt_tokens),0), coalesce(sum(completion_tokens),0),
             coalesce(sum(CASE WHEN ok = 1 THEN 1 ELSE 0 END),0), coalesce(sum(CASE WHEN ok = 0 THEN 1 ELSE 0 END),0)
      FROM llm_usage WHERE {cond}
    """)
    c, pt, ct, okc, failc = cur.fetchone()
    cost = pt * 1.94 / 1e6 + ct * 5.81 / 1e6
    print(f"  {dlabel}: calls={c} prompt={pt} completion={ct} ok={okc} fail={failc} est_cost=¥{cost:.2f}")
cur.execute("""
  SELECT caller, count(*) FROM llm_usage WHERE date(ts) = (now() AT TIME ZONE 'Asia/Shanghai')::date
  GROUP BY caller ORDER BY count(*) DESC LIMIT 5
""")
print("  caller top5 today:")
for cl, cnt in cur.fetchall():
    print(f"    {cl}: {cnt}")
# 今日最后一次调用时间
cur.execute("SELECT max(ts) FROM llm_usage WHERE date(ts) = (now() AT TIME ZONE 'Asia/Shanghai')::date")
print(f"  last call today: {cur.fetchone()[0]}")

# ========== 8. email_verifications 最近注册 ==========
print("\n=== EMAIL VERIFICATIONS (recent 3) ===")
cur.execute("SELECT email, created_at, verified, fail_count FROM email_verifications ORDER BY created_at DESC LIMIT 3")
for r in cur.fetchall():
    print(f"  {r[1]} {r[0]} verified={r[2]} fail_count={r[3]}")

# ========== 8b. verification_codes 最近注册 ==========
print("\n=== VERIFICATION_CODES (recent 3) ===")
try:
    cur.execute("SELECT email, created_at, verified FROM verification_codes ORDER BY created_at DESC LIMIT 3")
    rows = cur.fetchall()
    if rows:
        for r in rows:
            print(f"  {r[1]} {r[0]} used={r[2]}")
    else:
        print("  (empty)")
except Exception as ex:
    print(f"  query failed: {ex}")

# ========== 8c. lead_pool sent 计数 ==========
cur.execute("SELECT count(*) FROM lead_pool WHERE status='sent'")
print(f"\n=== LEAD_POOL sent count: {cur.fetchone()[0]} ===")

conn.close()
print("\nDONE")
