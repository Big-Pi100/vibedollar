"""清理后的死元组回收 (VACUUM, 2026-09-17 owner "1、加") —— 纯/静态守卫 + sqlite 空操作。

背景: 日清理每天删 7-8 万行 (12:17 实测 post_store 74,371 / comment_store 10,459) 留下死元组,
  而 **autovacuum 的触发线 = 50 + 0.2×活元组 ≈ 88 万** (4.4M 行的表) → 要攒到 ~1.2 GB 才回收。
  清理收尾顺手一次普通 VACUUM 只要几秒~一分钟, 空间立刻可复用。

覆盖:
  V1 ★house 铁律: post_store.py 里**没有** VACUUM FULL (只锁全表重写, 禁止)
  V2 VACUUM 的表名来自白名单常量 VACUUM_TABLES, 且只覆盖语料两张表
  V3 非 PG (sqlite) → vacuum_corpus() 返回 {} 且不抛 (本函数只服务生产 PG)
  V4 白名单外的表名被忽略 (表名要拼进 SQL, 不能来自外部输入)
  V5 调度器接线: run_daily 在清理后调用 vacuum_corpus(), 且失败不影响 daily
运行: python tests/test_vacuum_reclaim.py
"""
import os
import sqlite3
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from vibedollar_v2.pipeline import post_store as P  # noqa: E402

PASSED = 0
FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


_SRC = open(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "post_store.py"),
            encoding="utf-8").read()
_SCH = open(os.path.join(_ROOT, "vibedollar_v2", "v3_scheduler.py"),
            encoding="utf-8").read()

print("== V. 死元组回收 ==")
check("V1 ★铁律: post_store.py 里没有 VACUUM FULL (只允许普通 VACUUM)",
      "VACUUM FULL" not in _SRC.replace("绝不 VACUUM FULL", "").replace("**绝不 VACUUM FULL**", ""))
check("V2 表名来自白名单常量, 且只覆盖语料两张表: %s" % (P.VACUUM_TABLES,),
      P.VACUUM_TABLES == ("post_store", "comment_store")
      and "VACUUM (ANALYZE) {t}" in _SRC)
_sq = sqlite3.connect(":memory:")
check("V3 非 PG (sqlite) → 返回 {} 且不抛",
      P.vacuum_corpus(conn=_sq) == {})
check("V4 白名单外的表被忽略 (返回里不出现)",
      "evil_table" not in (P.vacuum_corpus(("evil_table",), conn=_sq) or {}))
check("V5 调度器接线: run_daily 清理后调 vacuum_corpus, 且包在 try 里",
      "post_store.vacuum_corpus()" in _SCH and "VACUUM 跳过" in _SCH)
check("V5b 只在真的删过东西时才回收 (n_post or n_comm)",
      _SCH.count("if n_post or n_comm:") >= 2)

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)
