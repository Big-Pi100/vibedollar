"""反向漂移判定 (ops_check.py §15) —— 白名单/判级的守卫 + 逆测 (2026-09-19)。

背景 (owner 已批 —— 上轮实测发现):
  `scripts/deploy_python.py --check-only` **只做正向比对** (仓库→线上) ——
  "线上多出来的文件"完全看不见。业务机上就躺着三个从未入库的 provider 文件
  (anysearch / kevsosmooth / prowlo)。线上跑的是没进版本库的代码, 这类漂移能
  长期潜伏, 而回滚时按仓库旧版覆盖就会把线上真身弄丢 (2026-09-13 事故:
  _pool_phase_supervisor.sh 的 C6/C2' 两个阶段就是这么丢的)。

本测试覆盖 (纯函数, 不碰线上也不碰 DB):
  R1-R2 判定: 野文件报警 / 在期望集里就不报
  R3    白名单**逐类**逆测: .pyc/__pycache__/备份/日志/状态戳/密钥/测试库/备份目录
  R4    显式白名单 (REVERSE_ALLOW_EXACT) 每条都放过
  R5    混合集: 只报野文件, 且排序稳定
  R6    ★逆测: 一份"全是白名单项"的线上文件集里塞一个合成野文件 → **必须**报出来
  R7    空/脏输入不炸 (读不到 ≠ 健康)
  R8    白名单质量: 每条都有原因, 且没有"*" 这种一票全放行的过宽模式
  R9    静态守卫: ops_check 采集 + inspect 渲染 + README 记载 + 三个 provider 文件
        必须在清单 expect 段里 (它们 2026-09-19 已收进仓库)
运行: python tests/test_reverse_drift.py
"""
import contextlib
import importlib.util
import io
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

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


def _load_ops_check():
    """按文件路径加载 ops_check (§15 的纯函数)。

    ⚠️ ops_check 的模块体是**采集脚本** (会在 stdout 打一整行 JSON, 并把自己目录
    插进 sys.path[0] —— scripts/ops/inspect.py 会遮蔽标准库 inspect, 见
    tests/test_pool_phase_flags.py 的注释) → 本测试吞掉它的输出, 用完立刻把目录
    从 sys.path 摘掉。
    """
    p = os.path.join(_ROOT, "scripts", "ops", "ops_check.py")
    if not os.path.exists(p):
        p = os.path.join(_ROOT, "ops", "ops_check.py")   # 业务机布局
    spec = importlib.util.spec_from_file_location("_ops_check_rd", p)
    m = importlib.util.module_from_spec(spec)
    with contextlib.redirect_stdout(io.StringIO()):
        spec.loader.exec_module(m)
    _od = os.path.dirname(os.path.abspath(p))
    while _od in sys.path:
        sys.path.remove(_od)
    return m


OC = _load_ops_check()
J, AL = OC.reverse_drift_judge, OC.reverse_drift_allowed
WILD = "vibedollar_v2/pipeline/__wild_probe__.py"

print("== R1-R2. 判定: 野文件报警 / 期望集内不报 ==")
_d = J([WILD], [])
check("R1 期望集里没有 → 报出来 (extra=1)", _d["extra_n"] == 1 and _d["extra"] == [WILD], str(_d))
_d = J([WILD], [WILD])
check("R2 在期望集里 (仓库有) → 不报", _d["extra_n"] == 0 and _d["allowed_n"] == 0, str(_d))

print("== R3. 白名单逐类逆测 (这些**不该**报警) ==")
_ALLOWED = [
    ("scripts/__pycache__/x.cpython-312.pyc", "字节码目录"),
    ("ops/pg_backup.pyc", "裸 .pyc"),
    ("_pool_phase.log", "日志"),
    ("_sub_catalog_c6.budget_hit", "接力预算戳"),
    ("_sub_catalog_c6.cursor", "接力游标"),
    ("_sub_catalog_c6.locked", "接力锁"),
    ("_fetch_rate.good", "运行状态戳"),
    ("_fetch_rate.step", "取货节奏档位下标 (2026-09-21 加入: 原先只放过 *.good)"),
    (".env", "业务机密钥"),
    ("vibedollar_v2/data/mcp_store.db", "历史 SQLite 测试库"),
    ("backup/deploy_20260919/x.py", "部署备份"),
    ("logs/health-20260919.md", "运行日志"),
]
_bad = [p for p, _why in _ALLOWED if not AL(p)]
check("R3 %d 类白名单项全部放过 (%s)" % (len(_ALLOWED), ", ".join(p for p, _ in _ALLOWED[:4]) + " …"),
      not _bad, "未放过: " + str(_bad))
_d = J([p for p, _ in _ALLOWED], [])
check("R3b 一整套白名单项喂进去 → 0 报警 / 放过 %d" % len(_ALLOWED),
      _d["extra_n"] == 0 and _d["allowed_n"] == len(_ALLOWED), str(_d))

print("== R3c. ★逆测: 代码树里的散落备份**必须**报警 (2026-09-21 清掉 158 个后收紧) ==")
# 这两条原本被白名单放过 —— 于是业务机上 158 个 .bak 一直沉默。owner 清掉后把
# 白名单收紧: 代码树(vibedollar_v2/scripts/ops)内出现 .bak 就是反向漂移。
_should_report = [
    ("vibedollar_v2/mcp_server.py.bak_20260909_005802", "带时间戳备份 (代码树内)"),
    ("vibedollar_v2/pipeline/x.py.bak", "裸 .bak (代码树内)"),
]
_still = [p for p, _w in _should_report if AL(p)]
check("R3c 代码树内 .bak 不再被白名单放过", not _still, "仍被放过: " + str(_still))
_d = J([p for p, _w in _should_report], [])
check("R3c2 它们进 extra (extra_n=2 / allowed_n=0)",
      _d["extra_n"] == 2 and _d["allowed_n"] == 0, str(_d))

print("== R4. 显式白名单 (REVERSE_ALLOW_EXACT) 每条都放过 ==")
_ex = OC.REVERSE_ALLOW_EXACT
_bad = [p for p in _ex if not AL(p)]
check("R4 显式白名单 %d 条全部放过" % len(_ex), not _bad, "未放过: " + str(_bad))
check("R4b 每条都写了原因 (白名单要**显式**, 不能只写路径)",
      all(len(str(v).strip()) >= 8 for v in _ex.values()))

print("== R5-R6. 混合集 + ★逆测 ==")
_mixed = [WILD, "scripts/ops_check.py", "_pool_phase.log", "vibedollar_v2/data/mcp_store.db"]
_d = J(_mixed, ["vibedollar_v2/mcp_server.py"])
check("R5 混合集: 只报野文件, 白名单/期望集都不报",
      _d["extra"] == [WILD] and _d["extra_n"] == 1 and _d["allowed_n"] == 3, str(_d))
# ★逆测: 线上文件集 = 全部显式白名单 + 一条通配白名单项 + 一个合成野文件
_neg = sorted(list(_ex) + ["_pool_phase.log", WILD])
_d = J(_neg, [])
check("R6 ★逆测: 全白名单里塞一个合成野文件 → **必须**报出来",
      _d["extra_n"] == 1 and _d["extra"] == [WILD] and _d["allowed_n"] == len(_neg) - 1,
      str(_d))
check("R6b ★逆测: 把野文件加进期望集 (即入库/白名单处理完) → 立刻转绿",
      J([WILD], [WILD])["extra_n"] == 0)
check("R6c 野文件路径确实不在任何白名单规则里",
      AL("vibedollar_v2/pipeline/__wild_probe__.py") == "")

print("== R7. 空/脏输入 ==")
check("R7 空输入 → 不报不炸", J([], [])["extra_n"] == 0)
check("R7b None → 不炸 (读不到 ≠ 健康, 由采集侧显式降级)",
      J(None, None)["extra_n"] == 0)
_d = J(["a/b.py", "c/d.py"], None)
check("R7c 期望集读不到 (None) → **全报** (宁可刷屏也不静默)",
      _d["extra_n"] == 2 and _d["extra"] == ["a/b.py", "c/d.py"], str(_d))
check("R7d extra 截断只影响明细, 计数是全量", J(["a%d.py" % i for i in range(20)], [])["extra_n"] == 20)

print("== R8. 白名单质量 ==")
_globs = OC.REVERSE_ALLOW_GLOBS
check("R8 每条通配都有原因", all(str(w).strip() for _p, w in _globs))
check("R8b 没有一票全放行的过宽模式 (* / ** / */** )",
      not [p for p, _ in _globs if p.strip() in ("*", "**", "*/**", "*/*", "/**")])
check("R8c __pycache__ 与 .pyc 都在白名单里 (解释器自建, 不是漂移)",
      any(p == "*.pyc" for p, _ in _globs) and any("__pycache__" in p for p, _ in _globs))
check("R8d backup/ 与 logs/ 都在白名单里 (owner 点名允许的)",
      any(p.startswith("backup/") for p, _ in _globs) and any(p.startswith("logs/") for p, _ in _globs))

print("== R9. 静态守卫 (采集/渲染/文档/期望集) ==")
with open(os.path.join(_ROOT, "scripts", "ops", "ops_check.py"), encoding="utf-8") as f:
    _src = f.read()
with open(os.path.join(_ROOT, "scripts", "ops", "inspect.py"), encoding="utf-8") as f:
    _ins = f.read()
check("R9 ops_check 采集 OUT['reverse_drift'] 且用纯函数判级",
      'OUT["reverse_drift"]' in _src and "reverse_drift_judge(" in _src)
check("R9b ops_check 缺 expect 段时**显式报未生效** (不许静默跳过)",
      "反向漂移**未生效**" in _src)
check("R9c inspect 渲染反向漂移 (进异常汇总 + 正文段)",
      "[反向漂移]" in _ins and "反向 (线上有 / 仓库无, §15)" in _ins)
with open(os.path.join(_ROOT, "scripts", "ops", "README.md"), encoding="utf-8") as f:
    _rm = f.read()
check("R9d README 记了这一条 (与正向漂移/运维机同步并列)", "反向漂移" in _rm and "§15" in _rm)

sys.path.insert(0, os.path.join(_ROOT, "scripts"))
import check_systemd_scripts as CSS  # noqa: E402
_mani = CSS.load()
_expect = set((_mani.get("expect") or {}).get("files") or [])
_NEED = {"vibedollar_v2/pipeline/providers/anysearch_provider.py",
         "vibedollar_v2/pipeline/providers/kevsosmooth_provider.py",
         "vibedollar_v2/pipeline/providers/prowlo_provider.py",
         "ops/ops_check.py", "ops/store_alerts.py", "_c2_supervisor2.sh"}
_missing = sorted(_NEED - _expect)
check("R9e 入库的 3 个 provider + DEST_OVERRIDE 映射路径 + 接力脚本都在清单 expect 里 "
      "(清单没 --update 就会漏)",
      not _missing, "缺: " + str(_missing))
check("R9f 清单 expect 段与仓库**实时**一致 (等价 prepush 第 10 项)",
      set(CSS.build()["expect"]["files"]) == _expect)

print()
print("=== %d PASSED / %d FAILED ===" % (PASSED, FAILED))
if __name__ == "__main__":
    sys.exit(1 if FAILED else 0)
