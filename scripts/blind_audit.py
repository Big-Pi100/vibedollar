#!/usr/bin/env python3
"""盲测写审计 —— 把"只读不写"从口头承诺变成可核验的事实。

背景 (2026-09-21 事故): 一个被要求"只读隔离包里三个文件"的盲测 subagent 自己找到了 API key,
把 31 条判定直接提交到了服务端。判定本身没被污染, 但**能自证的盲测者不是盲测者**。

协议 (见 docs/core/08 §3.9): ① 隔离包只放输入文件, 凭据不进; ② 跑前跑后各打一次快照;
③ diff 报出任何写入 -> 该轮作废。

⚠️ 2026-09-21 修 (实测误报): 最初是**全局计数** —— 在生产库上跑, 别的租户的 agent 正常领判
  必然让审计挂红 (实测一次 Jev 影子跑窗口内: 其他 6 个订阅写了 +9 条判定 / +43 条入池)。
  长期挂红 = 教会大家忽略红灯 (与 _fetch_rate.step / 反向漂移白名单同族教训)。
  现在支持 --sub 限定: **只把该订阅自己的写入当作作废依据**; 全局表的变化只报 INFO。
  无 --sub 时退回全局判定 (单租户/静默环境仍然适用)。

用法 (在服务器 /opt/vibedollar 下):
  venv/bin/python scripts/blind_audit.py snapshot --sub 355 --out /tmp/before.json
  <跑盲测>
  venv/bin/python scripts/blind_audit.py snapshot --sub 355 --out /tmp/after.json
  venv/bin/python scripts/blind_audit.py diff --before /tmp/before.json --after /tmp/after.json
diff 退出码: 0 = 无写入 (或只有全局表噪音), 1 = 该订阅被写入 (作废), 2 = 用法错。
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

# 有 sub_id 的表 —— 可按订阅限定 (盲测的作废依据只看这些)
SUB_TABLES = ("lead_pool", "scoring_feedback", "delivered_log")
# 无 sub_id 的表 —— 只能全局计数, 其他租户的流量也会动; 只报 INFO, 不作为作废依据
GLOBAL_TABLES = ("optimize_events", "kw_change_log", "usage_log")
# 2026-09-21 再分一层: lead_pool.new 增加是 **product_match 管线自己入池** (每 30min),
#   不是 agent 写的 —— 只有 new 变少 (被领走) 或 sent/delivered/rejected 变化才是 agent 动作。
#   所以 new 进 pipeline 桶 (INFO), 其余进 scoped (作废依据)。
PIPELINE_KEYS = ("lead_pool.new",)


def _conn():
    from vibedollar_v2.pipeline.metrics import _conn as _c
    return _c()


def snapshot(sub_id: int | None = None) -> dict:
    conn = _conn()
    out: dict = {"sub_id": sub_id, "scoped": {}, "global": {}, "pipeline": {}}
    try:
        for t in SUB_TABLES:
            try:
                if sub_id:
                    if t == "lead_pool":
                        for st, n in conn.execute(
                                "SELECT status, COUNT(*) FROM lead_pool WHERE sub_id=? GROUP BY 1",
                                (sub_id,)).fetchall():
                            _k = "lead_pool." + str(st)
                            out["pipeline" if _k in PIPELINE_KEYS else "scoped"][_k] = int(n or 0)
                    else:
                        n = conn.execute("SELECT COUNT(*) FROM %s WHERE sub_id=?" % t,
                                         (sub_id,)).fetchone()[0]
                        out["scoped"][t] = int(n or 0)
                else:
                    if t == "lead_pool":
                        for st, n in conn.execute(
                                "SELECT status, COUNT(*) FROM lead_pool GROUP BY 1").fetchall():
                            _k = "lead_pool." + str(st)
                            out["pipeline" if _k in PIPELINE_KEYS else "scoped"][_k] = int(n or 0)
                    else:
                        n = conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
                        out["scoped"][t] = int(n or 0)
            except Exception:  # noqa: BLE001 — 表不存在/无 sub_id 就跳过
                try:
                    conn.rollback()
                except Exception:  # noqa: BLE001
                    pass
        for t in GLOBAL_TABLES:
            try:
                n = conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
                out["global"][t] = int(n or 0)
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
    s = snapshot(a.sub)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(s, fh, ensure_ascii=False, indent=1, sort_keys=True)
    print("快照 -> %s (范围=%s, %d 项 + %d 全局项)" % (
        a.out, ("sub %s" % a.sub) if a.sub else "全局 (无限定)",
        len(s["scoped"]), len(s.get("global", {})) + len(s.get("pipeline", {}))))
    return 0


def _delta(b: dict, f: dict):
    keys = sorted(set(b) | set(f))
    return [(k, b.get(k, 0), f.get(k, 0), f.get(k, 0) - b.get(k, 0)) for k in keys
            if b.get(k, 0) != f.get(k, 0)]


def cmd_diff(a) -> int:
    B = json.load(open(a.before, encoding="utf-8"))
    F = json.load(open(a.after, encoding="utf-8"))
    ch = _delta(B.get("scoped", {}), F.get("scoped", {}))
    ph = _delta(B.get("pipeline", {}), F.get("pipeline", {}))
    if ph:
        print("[INFO] 管线自己的入池变化 (%d 项) —— 不作为作废依据 (product_match 每 30min 跑):" % len(ph))
        for k, x, y, d in ph:
            print("   %-28s %8d -> %-8d (%+d)" % (k, x, y, d))
    gh = _delta(B.get("global", {}), F.get("global", {}))
    scope = ("sub %s" % B.get("sub_id")) if B.get("sub_id") else "全局"
    if gh:
        print("[INFO] 全局表有变化 (%d 项) —— **不作为作废依据** (其他租户的流量也会动):" % len(gh))
        for k, x, y, d in gh:
            print("   %-28s %8d -> %-8d (%+d)" % (k, x, y, d))
    if not ch:
        print("[PASS] 盲测窗口内该范围 (%s) 无任何写入 —— 该轮可自证只读" % scope)
        return 0
    print("[FAIL] 盲测窗口内 %s 出现写入 —— 按协议该轮盲测作废:" % scope)
    for k, x, y, d in ch:
        print("   %-28s %8d -> %-8d (%+d)" % (k, x, y, d))
    print("   说明: 不是因为结果一定被污染 (写可能发生在产出之后), 而是**无法自证**。")
    print("   处置: 重跑该轮, 且隔离包不得含凭据 (见 docs/core/08 §3.9)。")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="盲测写审计 (隔离协议的可核验部分)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s1 = sub.add_parser("snapshot")
    s1.add_argument("--out", required=True)
    s1.add_argument("--sub", type=int, default=None,
                    help="只审计这个订阅 (推荐: 盲测跑哪个订阅就限定哪个)")
    s1.set_defaults(fn=cmd_snapshot)
    s2 = sub.add_parser("diff")
    s2.add_argument("--before", required=True)
    s2.add_argument("--after", required=True)
    s2.set_defaults(fn=cmd_diff)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
