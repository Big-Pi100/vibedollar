#!/usr/bin/env python3
"""养号体检 (account_ramp) 的守卫 —— owner: "karma 值的提升 (养号) 的确是个问题"。

要点: ① 证据优先级 (实测被删 > 归档数值门槛 > 归档只说有门槛);
      ② 门槛差/ETA 算得对; ③ 边界: 服务端**不代养号** (只给门槛/路由/复测)。
跑法: python tests/test_account_ramp.py
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


spec = importlib.util.spec_from_file_location(
    "ramp", ROOT / "vibedollar_v2/pipeline/account_ramp.py")
ar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ar)
MCP = (ROOT / "vibedollar_v2/mcp_server.py").read_text(encoding="utf-8", errors="replace")


def main():
    print("== ① 证据优先级 ==")
    a = ar.classify_sub(sub="SaaS", gates={}, have_karma=1, archive_removal_rate=0.08)
    ck(a["state"] == ar.POSTABLE, "①a 无门槛 + 未被删 -> 现在就能发", a["state"])
    b = ar.classify_sub(sub="startups", gates={"gate_karma": 100}, have_karma=1)
    ck(b["state"] == ar.GATE_UNMET and b["gap"] == 99, "①b 有数值门槛未达 -> gate_unmet + gap", b)
    c = ar.classify_sub(sub="sb", gates={}, gates_stated=["gate_karma"], have_karma=1)
    ck(c["state"] == ar.GATE_UNKNOWN, "①c 只说有门槛没数值 -> gate_unknown (不猜)", c["state"])
    d = ar.classify_sub(sub="webdev", gates={}, posted_n=3, removed_n=1, have_karma=100)
    ck(d["state"] == ar.SELF_REMOVED,
       "①d 本账号实测被删 -> self_removed (优先于门槛判定)", d["state"])
    e = ar.classify_sub(sub="ads", gates={}, have_karma=100, archive_removal_rate=0.4)
    ck(e["state"] == ar.HIGH_REMOVAL, "①e 归档移除率偏高 -> high_removal (可发但谨慎)", e["state"])
    f = ar.classify_sub(sub="age", gates={"gate_account_age": 365}, have_age=30)
    ck(f["state"] == ar.GATE_UNMET and "只能等" in f["why"], "①f 账号年龄门槛 -> 只能等", f["why"][:40])
    print("== ② 计划: 门槛差 + ETA ==")
    items = [a, b, c, d]
    p = ar.build_plan(items, have_karma=1, have_age=30)
    ck(p["postable_now"] == ["SaaS"] and p["ramp_first"] == ["startups"], "②a 路由正确", p)
    ck(p["target_karma"] == 100 and p["karma_gap"] == 99, "②b 目标/差值正确", (p["target_karma"], p["karma_gap"]))
    ck(p["eta_days"] == [6, 19], "②c ETA 区间 (按 5-15 karma/天)", p["eta_days"])
    ck(p["avoid"] == ["webdev"], "②d 实测被删的社区进 avoid 列表")
    ck(len(p["steps"]) >= 3, "②e 有可执行步骤")
    print("== ③ 边界: 不代养号 ==")
    ck("不代养号" in p["boundary"] and "spam" in p["boundary"],
       "③a 计划里写明服务端不代发/不刷 karma")
    print("== ④ 接线 ==")
    ck("def vibe_account_ramp(" in MCP and "vibe_account_ramp" in MCP,
       "④a 工具已注册")
    ck("account_karma_log" in MCP and "INSERT INTO account_karma_log" in MCP,
       "④b profile 更新时写 karma 快照 (养号趋势)")
    ck('"next": nxt' in MCP and "vibe_outreach_profile" in MCP,
       "④c 回执带 next (没填档案时先让填)")
    print()
    if FAILS:
        print("FAILED %d:" % len(FAILS))
        for x in FAILS:
            print("  - " + x)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
