"""429 限流中断的关键路径守卫 (2026-09-19 "429 死代码" 修复)。

事故 (线上实证): scripts/expand_post_store.py 的 90 天滚动循环里, "遇 429 中断该轮"
的判据写死从 **v2 树** (`vibedollar_v2.pipeline.providers.arctic_shift_provider`) 读
`_RATE_LIMITED`, 而实例来自 `get_providers()` —— 它按 PROVIDER_SPECS 里的**绝对包名**
`pipeline.providers.arctic_shift_provider` 装载, 业务机上解析到**根树**
`/opt/vibedollar/pipeline/providers/arctic_shift_provider.py`。两个模块对象、两份
标志 ⇒ `flag 恒 0` ⇒ 中断**永不触发**, 限流窗口被静默跨过 (该窗口的帖永久缺失)。
雪上加霜: 根树那份 provider **根本没有** `_RATE_LIMITED` 这个变量。

本测试守着修好之后的三条不变量 (纯内存, 无 DB / 无网络):
  R1-R3 标志从**实例所属模块**读 (含真模块: v2 树设标志**不影响**根树实例)
  S1-S3 scroll 循环**按预期中断** (设标志 → 只拉 1 个窗口; 不设 → 拉满 90 个)
  V1-V3 **不静默吞异常** (模块缺失 / 无标志 / 值不可解析 → 可见日志 + 不中断)

运行: python tests/test_expand_post_store_rate_limit.py
"""
import io
import os
import sys
import time
import types

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "scripts"))

import expand_post_store as E  # noqa: E402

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


def _mk_tree(modname, flag):
    """造一棵"树"(模块) + 一个属于它的 provider 实例工厂。

    为什么用合成模块: 真实两棵树在 Windows 开发机上不一定都能 import, 而本测试要
    验的是"**按实例所属模块**读标志"这条逻辑本身 —— 模块名是唯一输入。
    """
    m = types.ModuleType(modname)
    m._RATE_LIMITED = flag
    cls = type("P_" + modname.replace(".", "_"), (), {})
    cls.__module__ = modname
    m.Prov = cls
    sys.modules[modname] = m
    return m, cls


class _StubProv:
    """最小 provider 替身: 每次 fetch 记一笔, 返回非空 (走 _save 分支)。"""

    def __init__(self, calls, on_call=None):
        self.calls = calls
        self.on_call = on_call

    def fetch_subreddit_posts(self, sub, limit=100, days=1, before=None):
        self.calls.append(before)
        if self.on_call:
            self.on_call()
        return [{"source_id": "x%d" % len(self.calls)}]


def _drive(prov, modname="_t_tree_a"):
    """在打桩环境下跑一次 scroll 循环, 返回 (stat, fetch 次数, stdout)。

    替身实例必须**归属**到某棵"树"(模块) —— 被测逻辑看的正是 `type(prov).__module__`,
    所以这里显式把替身类的 __module__ 指到合成模块上 (否则它属于 __main__, 没有标志)。
    """
    type(prov).__module__ = modname
    _old = (E._provider, E._save, E._register_sub)
    E._provider = lambda reg=None: prov
    E._save = lambda posts: len(posts)
    E._register_sub = lambda sub: {"registered": False}
    buf = io.StringIO()
    _so = sys.stdout
    sys.stdout = buf
    try:
        _sub, stat = E._expand_one("r/test", 0.0, True)
    finally:
        sys.stdout = _so
        E._provider, E._save, E._register_sub = _old
    return stat, len(prov.calls), buf.getvalue()


print("== R. 标志读自**实例所属模块** ==")
_A, _CA = _mk_tree("_t_tree_a", 0.0)
_B, _CB = _mk_tree("_t_tree_b", 0.0)
_inst_a = _CA()
_A._RATE_LIMITED = 1700000000.0
check("R1 实例模块里设标志 → 读得到 (值就是它的)",
      E._rate_limited_until(_inst_a) == 1700000000.0,
      str(E._rate_limited_until(_inst_a)))
_A._RATE_LIMITED = 0.0
_B._RATE_LIMITED = time.time()
check("R2 ★逆测: 另一棵树设标志 → **不影响**本实例 (只认实例所属模块)",
      E._rate_limited_until(_inst_a) == 0.0, str(E._rate_limited_until(_inst_a)))
# 真模块交叉验证: 业务机上就是"实例在根树 / 标志被写在 v2 树"这个组合。
try:
    from pipeline.providers import arctic_shift_provider as _ROOT_ASP
    import vibedollar_v2.pipeline.providers.arctic_shift_provider as _V2_ASP
    _real = _ROOT_ASP.ArcticShiftProvider()
    check("R3 ★真模块: 根树 provider 现在**有** _RATE_LIMITED (此前根本没有这个变量)",
          hasattr(_ROOT_ASP, "_RATE_LIMITED"), "根树模块缺 _RATE_LIMITED")
    _V2_ASP._RATE_LIMITED = time.time()
    check("R4 ★真模块逆测: 只改 v2 树的标志 → 根树实例读到 0 (这就是原死代码的形状)",
          E._rate_limited_until(_real) == 0.0, str(E._rate_limited_until(_real)))
    _ROOT_ASP._RATE_LIMITED = time.time()
    check("R5 ★真模块: 改**实例所属模块**(根树) 的标志 → 立刻读到 (修复后生效)",
          E._rate_limited_until(_real) > 0, str(E._rate_limited_until(_real)))
    _ROOT_ASP._RATE_LIMITED = 0.0
    _V2_ASP._RATE_LIMITED = 0.0
except Exception as _e:  # noqa: BLE001
    check("R3-R5 真模块交叉验证可执行", False, "%s: %s" % (type(_e).__name__, _e))

print("== S. scroll 循环按预期中断 ==")
_A._RATE_LIMITED = 0.0
_st, _n, _out = _drive(_StubProv([]))
check("S1 无标志 → 90 个窗口全部拉完 (基线, 顺带证明循环本身是通的)",
      _n == 90 and _st["new"] == 90, "calls=%d stat=%s" % (_n, _st))
_A._RATE_LIMITED = time.time()
_st2, _n2, _out2 = _drive(_StubProv([]))
check("S2 ★(实例模块设标志) → scroll 循环**中断**, 只拉了 1 个窗口",
      _n2 == 1, "calls=%d" % _n2)
check("S3 中断时**打印**了可见的 429 说明 (不是静默 break)",
      "429" in _out2 and "滚动中断" in _out2, _out2[-160:])
_A._RATE_LIMITED = time.time() - E.RATE_LIMIT_WINDOW - 1
_st3, _n3, _out3 = _drive(_StubProv([]))
check("S4 标志已过期 (>%ds) → 不中断 (窗口外不应误伤)" % E.RATE_LIMIT_WINDOW,
      _n3 == 90, "calls=%d" % _n3)
_A._RATE_LIMITED = 0.0

print("== V. 不静默吞异常 (可见日志) ==")
_orphan_cls = type("P_orphan", (), {})
_orphan_cls.__module__ = "_t_tree_gone"
sys.modules.pop("_t_tree_gone", None)
_buf = io.StringIO()
_so = sys.stdout
sys.stdout = _buf
try:
    _v = E._rate_limited_until(_orphan_cls())
finally:
    sys.stdout = _so
check("V1 实例模块不在 sys.modules → 返回 0 **且打印可见警告** (原实现是 except: pass)",
      _v == 0.0 and "不在 sys.modules" in _buf.getvalue(), _buf.getvalue()[:120])
_C, _CC = _mk_tree("_t_tree_norl", 0.0)
del _C._RATE_LIMITED
_buf2 = io.StringIO()
sys.stdout = _buf2
try:
    _v2 = E._rate_limited_until(_CC())
finally:
    sys.stdout = _so
check("V2 模块存在但没有 _RATE_LIMITED → 返回 0 **且打印可见警告**",
      _v2 == 0.0 and "没有 _RATE_LIMITED" in _buf2.getvalue(), _buf2.getvalue()[:120])
_mk_tree("_t_tree_bad", 0.0)
sys.modules["_t_tree_bad"]._RATE_LIMITED = "not-a-number"
_CBad = sys.modules["_t_tree_bad"].Prov
_buf3 = io.StringIO()
sys.stdout = _buf3
try:
    _v3 = E._rate_limited_until(_CBad())
finally:
    sys.stdout = _so
check("V3 标志值不可解析 → 返回 0 **且打印可见警告** (不抛、不静默)",
      _v3 == 0.0 and "不可解析" in _buf3.getvalue(), _buf3.getvalue()[:120])

print("\n=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
sys.exit(1 if FAILED else 0)
