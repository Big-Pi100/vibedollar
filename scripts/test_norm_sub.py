#!/usr/bin/env python3
"""norm_sub 自测 (2026-09-10 — lstrip("r/") 字符集剥离 BUG 回归)。

纯 assert, 无第三方依赖。用法 (仓库根):
    python scripts\\test_norm_sub.py

覆盖: r/ 前缀 / 大小写 / 前导斜杠 / 小写 r 开头 (BUG 回归) / 大写开头 /
      空白 / 空值 / "rr/foo" (旧行为会剥成 foo)。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vibedollar_v2.subname import norm_sub  # noqa: E402

# (输入, 期望)
CASES = [
    # ── r/ 前缀剥离 (期望行为, 旧代码也对) ───────────────────
    ("r/dogs", "dogs"),
    ("R/Dogs", "Dogs"),          # 前缀大小写不敏感, sub 名大小写保留
    ("/r/dogs", "dogs"),         # 前导 "/" 容忍
    ("r/Reactivedogs", "Reactivedogs"),
    ("  r/Reactivedogs  ", "Reactivedogs"),
    # ── BUG 回归: 小写 r 开头的 sub 名不得被剥坏 ─────────────
    ("reactivedogs", "reactivedogs"),      # 旧: eactivedogs
    ("roastmystartup", "roastmystartup"),  # 旧: oastmystartup
    ("rover", "rover"),                    # 旧: ove
    ("r/reactivedogs", "reactivedogs"),    # 真前缀 + 小写 r 名 → 只剥一层
    # ── 大写开头 sub 名 (旧代码也安全 — 但需锁定语义) ────────
    ("RoverPetSitting", "RoverPetSitting"),
    # ── 边界 ─────────────────────────────────────────────────
    ("rr/foo", "rr/foo"),        # 旧: foo (只剥一个 "r/", 且 rr/ 非前缀)
    ("/foo", "foo"),             # 前导 "/" 剥离
    ("//r/foo", "foo"),          # 多个前导 "/" 后再剥 r/
    ("dogs", "dogs"),            # 无前缀原样
    ("  dogs  ", "dogs"),        # 首尾空白
    ("", ""),
    (None, ""),
    ("   ", ""),
    ("r/", ""),                  # 只有前缀 → 空
    ("/", ""),
]

failures = []
for raw, want in CASES:
    got = norm_sub(raw)
    if got != want:
        failures.append(f"  FAIL norm_sub({raw!r}) = {got!r}, want {want!r}")

# 类型契约: 任何输入都返回 str
for raw in (None, "", 0, 123, [], {}, b"r/dogs"):
    got = norm_sub(raw)
    if not isinstance(got, str):
        failures.append(f"  FAIL norm_sub({raw!r}) 返回 {type(got).__name__}, 期望 str")

if failures:
    print("FAILED:")
    print("\n".join(failures))
    print(f"\n{len(failures)} 例失败 / 共 {len(CASES)} 例")
    sys.exit(1)

print(f"ALL OK ({len(CASES)} 例 + 类型契约)")
