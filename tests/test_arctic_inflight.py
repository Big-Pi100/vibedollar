"""A3: 上游在途数可配置 (ARCTIC_MAX_INFLIGHT) —— 纯函数守卫。

背景 (2026-09-17, owner "开始"; 依据 docs/fetch-throughput-efficiency-20260917.md §3.1 A3):
  provider 里原来写死 threading.Semaphore(1) —— 全进程严格 1 请求在途 (2026-08 "2+ worker →
  422 风暴" 之后加的保险)。实测生产 IP 2 在途 x22 + 3 在途 x15 **全 200 零错**, 且 A2 (0.5s 塑形)
  连续 3h 429=0/422=0 → 把它变成可配置 (默认仍是 1), 生产由看守 export 2。

⚠️ 这个文件**故意单独存在**: 它只 import provider。若放进 test_pool_phase_flags.py (那里先 import
   了 scripts.ops.ops_check), ops_check 会把自己的目录插进 sys.path[0] → scripts/ops/inspect.py
   遮蔽标准库 inspect → provider 的 dataclass 直接炸 (实测真踩到)。

运行: python tests/test_arctic_inflight.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from vibedollar_v2.pipeline.providers.arctic_shift_provider import (  # noqa: E402
    arctic_max_inflight as mi)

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


_old = os.environ.pop("ARCTIC_MAX_INFLIGHT", None)
try:
    print("== A3. ARCTIC_MAX_INFLIGHT ==")
    check("A1 未设 → 1 (老行为, 串行)", mi() == 1)
    os.environ["ARCTIC_MAX_INFLIGHT"] = "2"
    check("A2 设 2 → 2 (A3 的生产值)", mi() == 2)
    os.environ["ARCTIC_MAX_INFLIGHT"] = "9"
    check("A3 上限硬夹在 4 (再多就是当年那场 422 风暴的形态)", mi() == 4)
    os.environ["ARCTIC_MAX_INFLIGHT"] = "abc"
    check("A4 脏值 → 退回 1 (最保守)", mi() == 1)
    os.environ["ARCTIC_MAX_INFLIGHT"] = "0"
    check("A5 0 → 1 (绝不能是 0: Semaphore(0) 会死等)", mi() == 1)
    os.environ["ARCTIC_MAX_INFLIGHT"] = "-3"
    check("A6 负数 → 1", mi() == 1)
finally:
    if _old is None:
        os.environ.pop("ARCTIC_MAX_INFLIGHT", None)
    else:
        os.environ["ARCTIC_MAX_INFLIGHT"] = _old

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)
