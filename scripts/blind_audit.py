#!/usr/bin/env python3
"""盲测写审计 —— 把"盲测 agent 只读不写"从口头承诺变成可核验的事实。

背景 (2026-09-21 事故): 一个被要求"只读隔离包里三个文件"的盲测 subagent 自己找到了 API key,
把 31 条判定直接提交到了服务端 (scoring_feedback 一次性写入 31 行, 内容与它的产物逐条一致)。
判定本身没被污染 (提交发生在 verdict 产出之后), 但**能自证的盲测者不是盲测者** ——
隔离包只隔离了"读", 没有隔离"凭据"。

协议 (见 docs/core/08-incidents-conventions.md §3.9):
  1. 隔离包里**只放输入文件**; 凭据 (api_key / .env / key 文件) 一律不进、也不留在可及路径;
  2. 跑前跑后各打一次快照;
  3. `diff` 报出任何写入 -> 该轮盲测**按协议作废** (不是因为结果一定被污染, 而是因为无法自证)。

用法 (在服务器 /opt/vibedollar 下):
  venv/bin/python scripts/blind_audit.py snapshot --out /tmp/blind_before.json
  <跑盲测>
  venv/bin/python scripts/blind_audit.py snapshot --out /tmp/blind_after.json
  venv/bin/python scripts/blind_audit.py diff --before /tmp/blind_before.json --after /tmp/blind_after.json
diff 退出码: 0 = 无写入, 1 = 有写入 (作废), 2 = 用法错。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:  # noqa: BLE001
    pass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

# 盲测期间**只该有 0 行**写入的表 (按行数快照)。表不存在就跳过 (向前兼容)。
TABLES = ["scoring_feedback", "optimize_events", "kw_change_log", "delivered_log", "usage_log"]


def _conn():
    from vibedollar_v2.pipeline.metrics import _conn as _c
    return _c()


def snapshot() -> dict:
    conn = _conn()
    out: dict = {"tables": {}}
    try:
        for t in TABLES:
            try:
                n = conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
                out["tables"][t] = int(n or 0)
            except Exception:  # noqa: BLE001 — 表不存在/无权限就跳过
                try:
                    conn.rollback()
                except Exception:  # noqa: BLE001
                    pass
        try:
            for st, n in conn.execute("SELECT status, COUNT(*) FROM lead_pool GROUP BY 1").fetchall():
                out["tables"]["lead_pool." + str(st)] = int(n or 0)
        except Exception:  # noqa: BLE001
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    return out


def cmd_snapshot(a) -> int:
    s = snapshot()
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(s, fh, ensure_ascii=False, indent=1, sort_keys=True)
    print("快照 -> %s (%d 个计数)" % (a.out, len(s["tables"])))
    return 0


def cmd_diff(a) -> int:
    b = json.load(open(a.before, encoding="utf-8"))["tables"]
    f = json.load(open(a.after, encoding="utf-8"))["tables"]
    keys = sorted(set(b) | set(f))
    changed = [(k, b.get(k, 0), f.get(k, 0), f.get(k, 0) - b.get(k, 0)) for k in keys
               if b.get(k, 0) != f.get(k, 0)]
    if not changed:
        print("[PASS] 盲测窗口内无任何写入 (计数逐项一致, %d 项) —— 该轮可自证只读" % len(keys))
        return 0
    print("[FAIL] 盲测窗口内出现写入 —— 按协议该轮盲测作废:")
    for k, x, y, d in changed:
        print("   %-28s %8d -> %-8d (%+d)" % (k, x, y, d))
    print("   说明: 不是因为结果一定被污染 (写可能发生在产出之后), 而是**无法自证**。")
    print("   处置: 重跑该轮, 且隔离包不得含凭据 (见 docs/core/08 §3.9)。")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="盲测写审计 (隔离协议的可核验部分)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s1 = sub.add_parser("snapshot")
    s1.add_argument("--out", required=True)
    s1.set_defaults(fn=cmd_snapshot)
    s2 = sub.add_parser("diff")
    s2.add_argument("--before", required=True)
    s2.add_argument("--after", required=True)
    s2.set_defaults(fn=cmd_diff)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
