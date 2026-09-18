"""v2.9 守卫: get_providers() 缺通道不得让整条链崩 (缺失通道隔离 + 明细 + 逆测)。

背景 (2026-09-20, owner 已批"修"):
  v2.8 的 get_providers() 在函数体里无条件 import 四个通道模块 —— 缺一个即
  ModuleNotFoundError, 其余可用通道一起陪葬; 调用方 scripts/expand_post_store.py
  只能靠 try/except + 二次 import 兜底。
  业务机实测: vibedollar_v2/ 树下没有 xpoz_provider.py / redditapis_provider.py
  (只存在于生产根 pipeline/ 树下), 同一份 __init__.py 在两棵树里行为不同。

本文件证明:
  ① 缺失通道**不抛异常** (返回空集合 / 部分集合)
  ② 可用集合 (reg.available) 与 skipped 明细 (name/module/reason/detail) 正确
  ③ 逆测: 把 provider 文件**真藏起来** (磁盘改名 + 清 import 缓存) → 仍返回其它
     可用通道, 并把缺失的那个明确标注出来
  ④ 真实仓库环境下 get_providers() 不抛且 arctic_shift 可用
  ⑤ 调用方 (scripts/expand_post_store.py) 按**显式返回值**判定, 不再静默兜底

运行: python tests/test_providers_registry.py      (pytest 也能收集)
"""
# ⚠️ 先钉住标准库 inspect/dataclasses: scripts/ops/inspect.py 会遮蔽标准库 inspect,
#    而 providers 的 dataclass 依赖它 (tests/test_arctic_inflight.py 头部记的是同一个坑)。
#    这两行必须在任何 sys.path 被别的模块污染**之前**执行。
import inspect  # noqa: F401
import dataclasses  # noqa: F401
import contextlib
import importlib
import itertools
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import vibedollar_v2.pipeline.providers as P  # noqa: E402

_ALPHA = "class AlphaProvider:\n    def __init__(self):\n        self.name = 'alpha'\n"
_BETA = "class BetaProvider:\n    def __init__(self):\n        self.name = 'beta'\n"
_BOOM_IMPORT = "import definitely_not_installed_pkg_xyz\n"
_BOOM_INIT = ("class GammaProvider:\n    def __init__(self):\n"
              "        raise RuntimeError('no api key')\n")

_SEQ = itertools.count()


class _FakePkg:
    """临时 provider 包 (真实磁盘文件) —— 可以随时把某个文件藏起来模拟缺失。

    每个实例用**唯一**包名 (否则上一个用例的 sys.modules 缓存会把新临时目录遮住,
    实测踩过: 新写的文件被当成 missing)。
    """

    def __init__(self, tmpdir):
        self.name = "_pvtest_providers_%d" % next(_SEQ)
        self.dir = os.path.join(tmpdir, self.name)
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, "__init__.py"), "w", encoding="utf-8"):
            pass

    def put(self, mod, src):
        with open(os.path.join(self.dir, mod + ".py"), "w", encoding="utf-8") as f:
            f.write(src)

    def hide(self, mod):
        """把 provider 文件藏起来: 磁盘改名 + 清 import 缓存 (真缺失, 不是 mock)。"""
        p = os.path.join(self.dir, mod + ".py")
        if os.path.exists(p):
            os.rename(p, p + ".hidden")
        # 已 import 过的模块必须一起摘掉: 否则 find_spec 会命中 sys.modules 里的缓存
        # (返回旧 spec), 模块照样"可用" —— 那不是真缺失, 逆测就不成立了。
        sys.modules.pop(self.name + "." + mod, None)
        importlib.invalidate_caches()

    def specs(self, mods):
        return tuple((n, self.name + "." + m, c, "test") for n, m, c in mods)

    def cleanup(self):
        for k in [k for k in list(sys.modules)
                  if k == self.name or k.startswith(self.name + ".")]:
            del sys.modules[k]


@contextlib.contextmanager
def _fake_env(*mods):
    """独立临时 provider 包环境; 退出时把 sys.path / sys.modules 收拾干净。"""
    with tempfile.TemporaryDirectory() as td:
        pkg = _FakePkg(td)
        for mod, src in mods:
            pkg.put(mod, src)
        sys.path.insert(0, td)
        try:
            yield pkg
        finally:
            if td in sys.path:
                sys.path.remove(td)
            pkg.cleanup()


def test_missing_provider_does_not_raise():
    """① 全缺 → 不抛异常, 返回空集合 + 全部落在 skipped 里。"""
    with _fake_env() as pkg:
        reg = P.get_providers(specs=(
            ("ghost", pkg.name + ".nope_provider", "Ghost", "t"),
            ("ghost2", pkg.name + ".nope2_provider", "Ghost2", "t")))
    assert list(reg) == [], "缺失通道不该产出实例"
    assert reg.available == []
    assert [s["name"] for s in reg.skipped] == ["ghost", "ghost2"]
    assert all(s["reason"] == "missing" for s in reg.skipped)


def test_available_and_skipped_detail_correct():
    """② 可用集合与 skipped 明细逐字段正确; 返回值仍是 list (向后兼容)。"""
    with _fake_env(("alpha_provider", _ALPHA), ("beta_provider", _BETA)) as pkg:
        reg = P.get_providers(specs=pkg.specs([
            ("alpha", "alpha_provider", "AlphaProvider"),
            ("beta", "beta_provider", "BetaProvider"),
            ("xpoz", "xpoz_provider", "XpozProvider"),
            ("redditapis", "redditapis_provider", "RedditApisProvider")]))
        pkg_name = pkg.name

    assert reg.available == ["alpha", "beta"]
    assert reg.names() == ["alpha", "beta"]
    assert isinstance(reg, list) and len(reg) == 2
    assert [p.name for p in reg] == ["alpha", "beta"]      # 老写法照旧可迭代
    assert reg[0] is reg.get("alpha")                      # 索引照旧
    assert reg.get("alpha").__class__.__name__ == "AlphaProvider"
    assert reg.get("xpoz") is None

    assert [s["name"] for s in reg.skipped] == ["xpoz", "redditapis"]
    for s in reg.skipped:
        assert s["reason"] == "missing", s
        assert s["module"].startswith(pkg_name), s
        assert s["detail"], "缺失原因不能是空串"
    assert reg.unavailable == reg.skipped                  # 别名

    st = reg.status()
    assert st["total"] == 4
    assert st["available"] == ["alpha", "beta"]
    assert [s["name"] for s in st["skipped"]] == ["xpoz", "redditapis"]
    assert len(st["providers"]) == 4


def test_hidden_provider_file_still_returns_others():
    """③ 逆测: 真把 provider 文件藏起来 → 其它通道照常返回, 缺失的被标注。"""
    with _fake_env(("alpha_provider", _ALPHA), ("beta_provider", _BETA)) as pkg:
        specs = pkg.specs([("alpha", "alpha_provider", "AlphaProvider"),
                           ("beta", "beta_provider", "BetaProvider")])
        before = P.get_providers(specs=specs)
        assert before.available == ["alpha", "beta"]
        assert before.skipped == []

        pkg.hide("beta_provider")                           # ← 文件被藏起来了
        after = P.get_providers(specs=specs)

    assert after.available == ["alpha"], "藏掉 beta 不该影响 alpha"
    assert [s["name"] for s in after.skipped] == ["beta"]
    assert after.skipped[0]["reason"] == "missing"
    assert after.get("beta") is None
    assert len(after) == 1


def test_import_error_and_init_error_are_isolated():
    """① 的加强: import 失败 / 构造失败同样只影响本通道 (不炸整条链)。"""
    with _fake_env(("alpha_provider", _ALPHA),
                   ("boom_import_provider", _BOOM_IMPORT),
                   ("boom_init_provider", _BOOM_INIT)) as pkg:
        reg = P.get_providers(specs=pkg.specs([
            ("alpha", "alpha_provider", "AlphaProvider"),
            ("bad_import", "boom_import_provider", "GammaProvider"),
            ("bad_init", "boom_init_provider", "GammaProvider"),
            ("noclass", "alpha_provider", "NoSuchClass")]))

    assert reg.available == ["alpha"]
    reasons = {s["name"]: s["reason"] for s in reg.skipped}
    assert reasons == {"bad_import": "import_error", "bad_init": "init_error",
                       "noclass": "import_error"}, reasons
    assert all(s["detail"] for s in reg.skipped)


def test_real_repo_get_providers_no_raise_and_nonempty():
    """④ 真实仓库/业务机环境: 不抛异常, 至少一个通道可用, 明细自洽。"""
    reg = P.get_providers()
    assert isinstance(reg, list)
    assert len(reg) >= 1, "真实环境下至少要有一个可用通道"
    assert "arctic_shift" in reg.available, (
        "扩池/采集依赖 arctic_shift; 不可用时明细: %s" % reg.skipped)
    assert len(reg.available) + len(reg.skipped) == len(P.PROVIDER_SPECS)
    for s in reg.skipped:
        assert s["reason"] in ("missing", "import_error", "init_error"), s
        assert s["detail"], s
    assert reg.get("arctic_shift") is not None


def test_expand_post_store_uses_explicit_registry():
    """⑤ 调用方按显式返回值判定 —— 通道缺失时明确报错, 不静默换实现兜底。"""
    import importlib.util as iu

    path = os.path.join(ROOT, "scripts", "expand_post_store.py")
    _old = os.environ.pop("VIBEDOLLAR_DB_MODE", None)
    try:
        spec = iu.spec_from_file_location("_expand_post_store_under_test", path)
        mod = iu.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        if _old is None:
            os.environ.pop("VIBEDOLLAR_DB_MODE", None)
        else:
            os.environ["VIBEDOLLAR_DB_MODE"] = _old

    # 缺 arctic_shift → 必须显式报错 (原实现会静默再 import 一个顶上)
    real = P.get_providers
    missing = P.ProviderRegistry([], [P.ProviderInfo(
        "arctic_shift", "pipeline.providers.arctic_shift_provider",
        "ArcticShiftProvider", "missing", "模块文件不存在")])
    try:
        P.get_providers = lambda *a, **k: missing
        raised = False
        try:
            mod._provider()
        except mod.ProviderUnavailable as e:
            raised = True
            assert "arctic_shift" in str(e) and "missing" in str(e)
        assert raised, "arctic_shift 缺失时必须明确报错 (不能静默兜底换实现)"
    finally:
        P.get_providers = real

    # 真实环境: 按返回值取通道照常可用
    reg = P.get_providers()
    prov = mod._provider(reg)
    assert getattr(prov, "name", "") == "arctic_shift"
    assert hasattr(prov, "fetch_subreddit_posts")


if __name__ == "__main__":
    import traceback

    _fns = [v for k, v in sorted(globals().items())
            if k.startswith("test_") and callable(v)]
    _pass = _fail = 0
    for _fn in _fns:
        try:
            _fn()
            print("  PASS %s" % _fn.__name__)
            _pass += 1
        except Exception:  # noqa: BLE001
            print("  FAIL %s" % _fn.__name__)
            traceback.print_exc()
            _fail += 1
    print()
    print("PASSED=%d FAILED=%d" % (_pass, _fail))
    sys.exit(1 if _fail else 0)
