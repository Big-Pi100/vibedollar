#!/usr/bin/env python3
"""blind_audit 守卫 —— 盲测隔离协议的可核验部分必须真的能抓到写入。

2026-09-21 事故 (docs/core/08 §3.9):
  ① 一个声称只读的盲测 subagent 自己找到 key, 把 31 条判定提交到了服务端;
  ② 修好后又发现**原实现是全局计数** —— 在生产库上跑, 别的租户的 agent 正常领判必然让它挂红
     (实测 Jev 影子跑窗口内其他 6 个订阅写了 +9 判定 / +43 入池)。长期挂红 = 教人忽略红灯。
     故改为 **--sub 限定: 只把该订阅自己的写入当作作废依据, 全局表只报 INFO**。

本测试钉住: 范围内计数一变就 FAIL/1; 只有全局表变 -> PASS/0 (不误报); 逐项一致 -> 0。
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


def run(scoped_b, scoped_f, glob_b=None, glob_f=None, sub_id=355, pipe_b=None, pipe_f=None):
    d = pathlib.Path(tempfile.mkdtemp())
    pb, pa = d / "b.json", d / "a.json"
    pb.write_text(json.dumps({"sub_id": sub_id, "scoped": scoped_b, "global": glob_b or {},
                              "pipeline": pipe_b or {}}), encoding="utf-8")
    pa.write_text(json.dumps({"sub_id": sub_id, "scoped": scoped_f, "global": glob_f or {},
                              "pipeline": pipe_f or {}}), encoding="utf-8")
    a = _A()
    a.before, a.after = str(pb), str(pa)
    return ba.cmd_diff(a)


def main() -> int:
    print("== blind_audit 守卫 (盲测隔离协议 §3.9) ==")
    same = {"scoring_feedback": 100, "lead_pool.new": 50, "delivered_log": 7}
    ck(run(same, dict(same)) == 0, "① 逐项一致 -> 0 (该轮可自证只读)")
    moved = dict(same)
    moved["scoring_feedback"] = 131
    ck(run(same, moved) == 1, "② scoring_feedback +31 -> 1 (正是 2026-09-21 那次事故的形状)")
    lp = dict(same)
    lp["lead_pool.rejected"] = 90
    ck(run(same, lp) == 1, "③ 判定写回的库存状态变化要报 (sent/delivered/rejected)")
    ck(run({"scoring_feedback": 100}, {"scoring_feedback": 100},
           pipe_b={"lead_pool.new": 50}, pipe_f={"lead_pool.new": 93}) == 0,
       "③b **管线自己的入池 (+43) 不判 FAIL** —— product_match 每 30min 跑, 不是 agent 写的")
    new = dict(same)
    new["usage_log"] = 7
    ck(run(same, new) == 1, "④ 范围内出现**新键**也报 (不是只比对已知键)")
    # ⑤ 本轮的关键修复: 只有全局表变 -> 不能判 FAIL (否则生产库上必然误报)
    ck(run(same, dict(same), {"optimize_events": 10}, {"optimize_events": 12}) == 0,
       "⑤ 只有全局表变 -> 0 (**不误报** —— 其他租户的流量会动它)")
    ck(run(same, moved, {"optimize_events": 10}, {"optimize_events": 12}) == 1,
       "⑥ 范围内变 + 全局也变 -> 1 (范围内的变化仍然要报)")
    ck("scoring_feedback" in ba.SUB_TABLES and "delivered_log" in ba.SUB_TABLES,
       "⑦ 可按订阅限定的表含判定表与交付表", ba.SUB_TABLES)
    ck("optimize_events" in ba.GLOBAL_TABLES and "lead_pool" not in ba.GLOBAL_TABLES,
       "⑧ 无 sub_id 的表进全局桶, 库存/判定不进全局桶", ba.GLOBAL_TABLES)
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
