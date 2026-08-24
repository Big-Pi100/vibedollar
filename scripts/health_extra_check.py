# -*- coding: utf-8 -*-
"""巡检补充查询：LLM 手动口径 + pipeline 详情 + daily 历史"""
import sqlite3
conn = sqlite3.connect('/opt/vibedollar/data/mcp_store.db')
cur = conn.cursor()

# 当日 LLM 手动口径 (文本比较, 避免 date() 跨日误判)
cur.execute("SELECT count(*), coalesce(sum(prompt_tokens),0), coalesce(sum(completion_tokens),0) FROM llm_usage WHERE ts >= ?", ('2026-08-24 00:00:00',))
c, pt, ct = cur.fetchone()
cost = pt/1e6*1.94 + ct/1e6*5.81
print(f"LLM_TODAY: calls={c} pt={pt} ct={ct} cost={cost:.2f}")
cur.execute("SELECT caller, count(*) FROM llm_usage WHERE ts >= ? GROUP BY caller ORDER BY count(*) DESC LIMIT 5", ('2026-08-24 00:00:00',))
for r in cur.fetchall():
    print(f"  caller={r[0]}: {r[1]}")

# 昨日对比
cur.execute("SELECT count(*), coalesce(sum(prompt_tokens),0), coalesce(sum(completion_tokens),0) FROM llm_usage WHERE ts >= ? AND ts < ?", ('2026-08-23 00:00:00', '2026-08-24 00:00:00'))
c2, pt2, ct2 = cur.fetchone()
print(f"LLM_YESTERDAY: calls={c2} cost={pt2/1e6*1.94+ct2/1e6*5.81:.2f}")

# pipeline 最近详情
cur.execute("SELECT event, ts, detail FROM run_log WHERE event IN ('pipeline','words','guard') ORDER BY ts DESC LIMIT 6")
for r in cur.fetchall():
    print(f"RUNLOG: {r[0]} {r[1]} | {(r[2] or '')[:90]}")

# daily 最近 3 条
cur.execute("SELECT ts, substr(detail,1,80) FROM run_log WHERE event='daily' ORDER BY ts DESC LIMIT 3")
for r in cur.fetchall():
    print(f"DAILY: {r[0]} | {r[1]}")

# pull 事件间隙分布 (最近 30 条, 检查是否有 5min 级异常间隔)
cur.execute("SELECT ts FROM run_log WHERE event='pull' ORDER BY ts DESC LIMIT 30")
rows = [r[0] for r in cur.fetchall()]
from datetime import datetime
gaps = []
for i in range(len(rows)-1):
    t0 = datetime.strptime(rows[i], '%Y-%m-%d %H:%M:%S')
    t1 = datetime.strptime(rows[i+1], '%Y-%m-%d %H:%M:%S')
    gaps.append((t0-t1).seconds)
print(f"PULL_GAPS: 最近30条间隔 {gaps}")

conn.close()
