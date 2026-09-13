#!/usr/bin/env python3
"""P1 线上验证: L1 抽样/视图 + L2 批量校验 + tick 接续步 + 帖级正文可得性。

只读为主 (L2 会写 lead_pool.thread_*, 默认 --write 才写; 不加则 dry-run)。
用法: PYTHONPATH=/opt/vibedollar /opt/vibedollar/venv/bin/python _tools/verify_p1_live.py [--write]
"""
import json
import os
import sys

sys.path.insert(0, "/opt/vibedollar")
WRITE = "--write" in sys.argv

from vibedollar_v2.pipeline import sub_safety as ss  # noqa: E402


def jp(label, obj):
    print(f"=== {label} ===")
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


print("=== [0] schema ===")
print("  ensure_schema:", ss.ensure_schema())

print("\n=== [1] L1 抽样 3 个真实 sub (每个 2 请求) ===")
for sub in ("SaaS", "buildinpublic", "ClaudeAI"):
    st = ss.sample_sub(sub)
    if not st:
        print(f"  {sub}: None (429/空样本)")
        continue
    ok = ss.upsert_safety(sub, st)
    print(f"  {sub}: 评论 n={st['c_sample_n']} 移除率={st['c_removal_rate']} | "
          f"帖 n={st['p_sample_n']} 删帖率={st['p_removal_rate']} | "
          f"automod={st['automod_rate']} flair={st['flair_rate']} "
          f"时段={st['top_hours']} 写入={ok}")

print("\n=== [2] 视图 (MCP 工具返回体) ===")
jp("vibe_sub_safety('ClaudeAI')", ss.safety_view("ClaudeAI"))
jp("未知 sub", ss.safety_view("__no_such_sub_xyz__"))

print("=== [3] tick 接续步 (走到第 15 轮应触发, 第 16/30 轮不触发) ===")
for i in range(1, 16):
    r = ss.step(0)
    if i in (14, 15):
        print(f"  tick {i}: {json.dumps(r, ensure_ascii=False, default=str)[:200]}")
for i in range(16, 31):
    r = ss.step(0)
    if i in (16, 30):
        print(f"  tick {i}: {json.dumps(r, ensure_ascii=False, default=str)[:150]}")

print("\n=== [4] L2 批量精确校验 (帖 100/请求) ===")
r = ss.refresh_leads(limit=20, dry_run=not WRITE)
jp(f"refresh_leads(limit=20, dry_run={not WRITE})", r)

print("=== [5] ④ 帖级正文可得性 (url → post_store) ===")
jp("body_availability", ss.body_availability())

print("=== [6] sub_safety 落库概况 ===")
c = ss._conn()
try:
    n = c.execute("SELECT count(*) FROM sub_safety").fetchone()
    print("  rows =", n[0])
    best = c.execute("SELECT sub, c_removal_rate, c_sample_n, p_removal_rate, flair_rate, "
                     "top_hours FROM sub_safety ORDER BY c_removal_rate DESC NULLS LAST "
                     "LIMIT 5").fetchall()
    for b in best:
        print("   ", list(b))
finally:
    c.close()
