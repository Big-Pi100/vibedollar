#!/usr/bin/env python3
"""blind_audit 守卫 —— 盲测隔离协议的可核验部分必须真的能抓到写入。

2026-09-21 事故 (docs/core/08 §3.9): 一个声称只读的盲测 subagent 自己找到 key, 把 31 条判定
提交到了服务端 -> 「只读」从口头承诺变成**必须核验的事实**。
本测试钉住: 计数变一项就 FAIL/退出码 1; 逐项一致才 PASS/0。改坏了必须红。
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("blind_audit", ROOT / "scripts" / "blind_audit.py")
ba = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ba)

FAILS = []


class _A:
    pass


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def run(before: dict, after: dict) -> int:
    d = pathlib.Path(tempfile.mkdtemp())
    pb, pa = d / "b.json", d / "a.json"
    pb.write_text(json.dumps({"tables": before}), encoding="utf-8")
    pa.write_text(json.dumps({"tables": after}), encoding="utf-8")
    a = _A()
    a.before, a.after = str(pb), str(pa)
    return ba.cmd_diff(a)


def main() -> int:
    print("== blind_audit 守卫 (盲测隔离协议 §3.9) ==")
    same = {"scoring_feedback": 100, "lead_pool.new": 50, "optimize_events": 2760}
    ck(run(same, dict(same)) == 0, "① 逐项一致 -> 0 (该轮可自证只读)")
    moved = dict(same)
    moved["scoring_feedback"] = 131
    ck(run(same, moved) == 1, "② scoring_feedback +31 -> 1 (正是 2026-09-21 那次事故的形状)")
    lp = dict(same)
    lp["lead_pool.new"] = 40
    ck(run(same, lp) == 1, "③ 库存被领走也报 (lead_pool 按状态分计数)")
    new = dict(same)
    new["usage_log"] = 7
    ck(run(same, new) == 1, "④ 出现**新表**也报 (不是只比对已知键)")
    ck("scoring_feedback" in ba.TABLES and "optimize_events" in ba.TABLES,
       "⑤ 覆盖面含判定表与台账表", ba.TABLES)
    ck("lead_pool" not in ba.TABLES,
       "⑥ 库存**按状态分键**而不是整表计数 (否则领走一条又被补一条会漏报)", ba.TABLES)
    print()
    if FAILS:
        print("FAILED %d:" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
