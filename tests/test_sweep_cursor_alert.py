"""轮转游标"无推进"判据 (sweep_cursor_stall) —— 回归 / 逆测 (2026-09-17)。

背景 (为什么会有这个纯函数):
  P2 从 --tier hot 改成 **全目录口径** (owner: "P2按全目录口径的计划") 后, 游标键从
  sweep_cur:hot:both 变成 sweep_cur:all:both —— **旧键永远不再更新**。
  而原实现把阈值施加在**每一条**游标上 (阶段5 → 阈 150 分钟), 于是旧键那条
  (上次推进 1000+ 分钟前) 会**长期误报**:
      "轮转游标 hot:both 已 N 分钟无任何 sub 完成" → 每小时一封邮件。
  现判据 = **只看当前阶段对应模式**那条 (与"配置漂移守卫"同一条原则)。

本测试覆盖:
  T1 阶段5 + all:both 新鲜        → 不告警
  T2 阶段5 + all:both 停滞 200min → 告警
  T3 ★逆测: 阶段5 + 只有旧键 hot:both 陈旧 (all:both 新鲜) → **不告警** (旧实现必误报)
  T4 ★逆测: 阶段5 + all:both 与 hot:both 都陈旧 → 告警且指向 all:both
  T5 阶段4 + hot:posts 停滞 → 告警 (阈 45)
  T6 阶段4 + 只有 hot:both 陈旧 (:posts 新鲜) → 不告警
  T7 阶段1/2/3 (C2/C6/C2') → 本判据不适用, 永不告警
  T8 脏负载 (缺 at_age_min / -1 / 非数字) → 不告警
  T9 阶段5 的 :comments 单通道同样算数
  T10 阶段5 但阶段标签不是 P2 (例如 stage 解析拿到 P1) → 不告警 (宁漏不误报)

运行: python tests/test_sweep_cursor_alert.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from scripts.ops.ops_check import sweep_cursor_stall as f  # noqa: E402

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


def cur(age):
    return {"cur": "x", "obs": True, "rounds": 1, "subs_last": 5, "new_last": 9,
            "at_age_min": age}


print("== 1. 阶段5 (P2) ==")
check("T1 all:both 新鲜 (3 分钟) → 无告警",
      f({"all:both": cur(3)}, 5, "P2") == "")
check("T2 all:both 停滞 200 分钟 → 告警",
      "all:both" in f({"all:both": cur(200)}, 5, "P2")
      and "200" in f({"all:both": cur(200)}, 5, "P2"))
check("T3 ★逆测: 只有旧键 hot:both 陈旧 (1000 分钟), all:both 新鲜 → **不告警** %r"
      % f({"hot:both": cur(1000), "all:both": cur(2)}, 5, "P2"),
      f({"hot:both": cur(1000), "all:both": cur(2)}, 5, "P2") == "")
check("T4 ★两个都陈旧 → 告警且**指向当前键** all:both: %r"
      % f({"hot:both": cur(1000), "all:both": cur(300)}, 5, "P2"),
      "all:both" in f({"hot:both": cur(1000), "all:both": cur(300)}, 5, "P2"))
check("T9 阶段5 的 :comments 单通道也算数",
      f({"hot:comments": cur(300)}, 5, "P2") != "")
check("T10 阶段5 但标签不是 P2 → 不告警 (宁漏不误报)",
      f({"all:both": cur(9999)}, 5, "P1") == "")

print("== 2. 阶段4 (P1) ==")
check("T5 hot:posts 停滞 60 分钟 → 告警 (阈 45)",
      f({"hot:posts": cur(60)}, 4, "P1") != "")
check("T6 ★只有 hot:both 陈旧, hot:posts 新鲜 → 不告警",
      f({"hot:both": cur(800), "hot:posts": cur(1)}, 4, "P1") == "")

print("== 3. 边界 ==")
check("T7 阶段1/2/3 → 永不告警 (该判据只管 P1/P2)",
      all(f({"all:both": cur(9999)}, s, "P2") == "" for s in (1, 2, 3)))
check("T8 脏负载 (缺字段 / -1 / 非数字) → 不告警",
      f({"all:both": {"cur": "x"}}, 5, "P2") == ""
      and f({"all:both": {"at_age_min": -1}}, 5, "P2") == ""
      and f({"all:both": {"at_age_min": "??"}}, 5, "P2") == "")
check("T8b 空游标表 → 不告警", f({}, 5, "P2") == "" and f(None, 5, "P2") == "")

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)
