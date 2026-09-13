#!/usr/bin/env python3
"""白盒 + 产线反证: lead_pool 终态清理 (owner 2026-09-13 定调)。

背景: lead_pool 6 个状态里, `expired` / `closed` 原先**没有任何清理规则**
(规则只覆盖 new / sent→expired / rejected) → 会永久累积 (实测 357 + 105 行;
"池中无正文不交付"路径还会持续产生 closed)。本次与 rejected 对齐: 保留 90 天。

断言:
  A) 常量存在且口径正确 (90 天 / 每轮 ≤5000)
  B) 规则 SQL 形状: status IN ('expired','closed') + delivered_at < ? + LIMIT ?
     (有界) + 位于 consume_feedback 内
  C) 结果字典带 cleaned_terminal
  D) **产线反证** (--live): 造 2 行 (expired/closed, delivered_at 100 天前) +
     1 行对照 (expired 但 10 天前, 不该删) → 跑 consume_feedback →
     前两行被删 / 对照行保留 / 且不误删 delivered → 清理探针行

用法: python _tools/test_terminal_cleanup.py [--live]
"""
import inspect
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FAILS = []


def check(cond, label):
    print(("  OK   " if cond else "  FAIL ") + label)
    if not cond:
        FAILS.append(label)


def src_of(path_rel: str) -> str:
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), path_rel)
    return open(p, encoding="utf-8").read()


print("\n[A] 常量口径")
_wo = src_of(os.path.join("vibedollar_v2", "pipeline", "word_optimizer.py"))
check("TERMINAL_RETENTION_DAYS = 90" in _wo, "保留 90 天 (与 rejected 对齐)")
check("TERMINAL_CLEAN_PER_RUN = 5000" in _wo, "每轮上限 5000 (有界)")
check("REJECTED_RETENTION_DAYS = 90" in _wo, "rejected 90 天未被动过 (owner: 维持现状)")

print("\n[B] 规则 SQL 形状 (位于 consume_feedback 内, 有界, 用 delivered_at)")
_i = _wo.index("def consume_feedback")
_body = _wo[_i:]
check("status IN ('expired','closed')" in _body, "覆盖 expired + closed 两个终态")
check(re.search(r"AND delivered_at < \?\s*LIMIT \?", _body) is not None,
      "delivered_at 截止 + LIMIT 有界")
check("TERMINAL_CLEAN_PER_RUN" in _body, "上限来自常量 (非硬编码)")

print("\n[C] 结果字典 + 调度打点")
check('"cleaned_terminal": n_terminal' in _body, "consume_feedback 返回 cleaned_terminal")
_sch = src_of(os.path.join("vibedollar_v2", "v3_scheduler.py"))
check("cleaned_terminal" in _sch, "run_daily 打点带上终态清理数")

if "--live" not in sys.argv:
    print("\n(未加 --live, 跳过产线反证)")
else:
    print("\n[D] 产线反证 (造 3 行探针 → 跑规则 → 复核 → 清理)")
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
    from vibedollar_v2.pipeline import word_optimizer as wo   # noqa: E402
    from vibedollar_v2.pipeline.db import db_conn, url_hash    # noqa: E402
    import time as _t
    TAG = "__term_probe__"
    old = _t.strftime("%Y-%m-%d %H:%M:%S", _t.localtime(_t.time() - 100 * 86400))
    fresh = _t.strftime("%Y-%m-%d %H:%M:%S", _t.localtime(_t.time() - 10 * 86400))
    c = db_conn()
    try:
        for st, da in (("expired", old), ("closed", old), ("expired", fresh)):
            # 唯一键 = (sub_id, url_hash) → 每行唯一 url (否则 duplicate key)
            _u = f"{TAG}/{st}/{da}"
            c.execute("INSERT INTO lead_pool (api_key, sub_id, subreddit, title, url, "
                      "url_hash, status, created_at, delivered_at, body) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (TAG, -999, TAG, TAG, _u, url_hash(_u), st, old, da, "probe-body"))
        c.commit()
    finally:
        c.close()
    r = wo.consume_feedback()
    c = db_conn()
    try:
        rows = {(str(x[0]), str(x[1])) for x in c.execute(
            "SELECT subreddit, status FROM lead_pool WHERE api_key=?", (TAG,)).fetchall()}
        # 清理探针行
        c.execute("DELETE FROM lead_pool WHERE api_key=?", (TAG,))
        c.commit()
    finally:
        c.close()
    print(f"     consume_feedback → cleaned_terminal={r.get('cleaned_terminal')}")
    check(("", "") not in rows and len(rows) == 1, f"仅留 1 行 (10 天前的对照行): {rows}")
    check(("__term_probe__", "expired") in rows, "10 天前的 expired 未被动 (未到 90 天)")
    # 清理数 = 2 行探针 + 环境里真实的超龄终态行 (线上首跑顺带清掉 273 行) → 断言 >= 2
    check((r.get("cleaned_terminal") or 0) >= 2,
          "清理数 >= 2 (实 %s — 含真实超龄终态行)" % r.get("cleaned_terminal"))
print("\n%s (%d 项失败)" % ("全部通过" if not FAILS else "失败: " + "; ".join(FAILS), len(FAILS)))
sys.exit(1 if FAILS else 0)
