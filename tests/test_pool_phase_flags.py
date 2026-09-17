"""语料接力的阶段参数 (tier / 切片预算) —— 决策的静态+动态守卫 (2026-09-17)。

背景 (为什么要有这个测试):
  这两个都是 owner 明确拍过的口径, 但都活在 **bash 脚本**里 (没有单元测试的天然入口):
    · 2026-09-17 "P2按全目录口径的计划" → P2 必须 --tier all (原来 hot) —— 只扫 171 个 sub
      时评论面停在 448 个 sub / 水位 1.1%;
    · 2026-09-17 "加" → P2 加**切片预算** P2_MAX_ROUNDS=24 (约 1 天/循环): 一轮全目录
      ≈ 9.5 天, 一口气跑完会把 C2 体检挡在外面 9.5 天, 而"没量体"的 9.6 万行
      (posts_90d<0) 根本不进 P2 计划 → 全目录永远收敛不了。
  所以把这两条固定成断言 (静态文本 + 真正 source 那个纯函数跑一遍), 免得日后被顺手改回去。

覆盖:
  S1-S6 静态: P2=tier all / P1=tier hot / 两份副本字节一致 / 无 --cap-hot 调用 / 预算默认值 /
             切片结束必须显式记日志
  D1-D4 动态: 真跑 rounds_budget() ── 默认/覆盖/未设/脏值 四类
             (Windows 上 bash 可能不可用 → 记为 SKIP; 业务机上必须真跑到)
运行: python tests/test_pool_phase_flags.py
"""
import os
import re as _re
import subprocess
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)          # 让 scripts.ops.* 可导入 (与其它 tests 一致)
CANON = os.path.join(_ROOT, "_tools", "pool_phase_supervisor.sh")
MIRROR = os.path.join(_ROOT, "scripts", "pool_phase_supervisor.sh")

PASSED = 0
FAILED = 0
SKIPPED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


def skip(name, why):
    global SKIPPED
    SKIPPED += 1
    print("  SKIP %s (%s)" % (name, why))


with open(CANON, encoding="utf-8") as f:
    SRC = f.read()
_CODE = chr(10).join(ln for ln in SRC.splitlines() if not ln.lstrip().startswith("#"))

print("== S. 静态守卫 ==")
check("S1 P2 = run_until_done P2 --tier all --both (全目录口径)",
      "run_until_done P2 --tier all --both" in SRC)
check("S1b P2 不再有 --tier hot", "run_until_done P2 --tier hot" not in SRC)
check("S2 P1 = run_until_done P1 --tier hot (只补在用的 hot 档)",
      "run_until_done P1 --tier hot" in SRC)
check("S3 接力看守两份副本**字节一致** (prepush 第 11 项的同一不变量)",
      open(CANON, "rb").read() == open(MIRROR, "rb").read())
check("S4 不再有 --cap-hot 的**调用** (注释里的历史说明不算; 2026-09-16 owner)",
      "--cap-hot" not in _CODE)
check("S5a P2 切片预算默认 24 轮 (约 1 天)",
      "P2_MAX_ROUNDS=${P2_MAX_ROUNDS:-24}" in SRC)
check("S5b P1 不限 (0 → 退回 400 轮硬上限)",
      "P1_MAX_ROUNDS=${P1_MAX_ROUNDS:-0}" in SRC)
check("S6 切片结束必须显式记日志 (不能静默截断)",
      "切片结束" in SRC and "非真完成" in SRC)

print("== D. 动态: 真跑 rounds_budget() ==")
# 片段必须**连变量默认值一起**取 (P2_MAX_ROUNDS=${P2_MAX_ROUNDS:-24} 在函数外),
# 否则 D1/D2 只会看到函数内的 400 兜底 —— 那样测的就不是真实行为。
_i = SRC.index("P1_MAX_ROUNDS=")
_fn = SRC[_i:SRC.index(chr(10) + "}" + chr(10), SRC.index("rounds_budget() {")) + 3]


def _posix(p):
    """Windows 盘符路径 → Git bash 认的 /c/... 形式 (否则 bash 收到 C:Users... 报 127)。"""
    q = p.replace(chr(92), "/")
    if len(q) > 1 and q[1] == ":":
        q = "/" + q[0].lower() + q[2:]
    return q


def budget(tag, setvar=None):
    """跑真实的 rounds_budget() (连默认值一起 source) —— 返回它输出的轮次上限。

    三个已踩过的坑 (都别改回去):
      ① 不能走 bash -c: Windows 上 ${!v} 会被命令行桥接吃掉 (报 "invalid indirect expansion"),
         落成**文件**跑就正常 → 每次都写临时脚本;
      ② 临时脚本写在仓库根、只传**相对名** + cwd: 这台开发机的 bash 是 WSL (/mnt/c/...),
         传绝对 Windows 路径必 rc=127 → 记 SKIP (业务机 Linux 上必须真跑到);
      ③ 覆盖值**写在脚本里**而不是走 env: Windows→WSL 的环境变量传导不可靠
         (实测 P2_MAX_ROUNDS=48 到不了 bash)。
    setvar = (变量名, 值) 或 None (不覆盖, 测默认)。
    """
    fd, path = tempfile.mkstemp(dir=_ROOT, prefix="_tmp_budget_", suffix=".sh")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline=chr(10)) as fh:
            fh.write("#!/bin/bash" + chr(10))
            if setvar:
                fh.write("%s=%s" % (setvar[0], setvar[1]) + chr(10))
            fh.write(_fn + chr(10) + 'echo "$(rounds_budget %s)"' % tag + chr(10))
        r = subprocess.run(["bash", os.path.basename(path)], capture_output=True,
                           encoding="utf-8", errors="replace", cwd=_ROOT)
        out = (r.stdout or "").strip()
        if r.returncode != 0 and not out:
            print("    [dbg] rc=%s stderr=%r" % (r.returncode, (r.stderr or "")[:160]))
            return None
        return out
    except Exception as e:  # noqa: BLE001
        print("    [dbg] %s: %s" % (type(e).__name__, str(e)[:120]))
        return None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


_d1 = (budget("P1", ("P1_MAX_ROUNDS", "0")), budget("P2"))
_d2 = budget("P2", ("P2_MAX_ROUNDS", "48"))
_d2b = budget("P2", ("P2_MAX_ROUNDS", "1"))
_d3 = budget("P9")
_d4 = [budget("P2", ("P2_MAX_ROUNDS", v)) for v in ("abc", "0", "-5", " ")]
if None in (_d1 + (_d2, _d2b, _d3)) or None in _d4:
    skip("D1-D4 动态预算断言", "本机 bash 跑不了临时脚本 —— 业务机 Linux 上必跑")
else:
    check("D1 默认: P1 → 400 (不限) / P2 → 24 (切片) -> %s / %s" % _d1,
          _d1 == ("400", "24"))
    check("D2 覆盖生效: P2_MAX_ROUNDS=48 → 48 / =1 → 1 (得 %s / %s)" % (_d2, _d2b),
          (_d2, _d2b) == ("48", "1"))
    check("D3 未设 (新标签 P9) → 400 (退回硬上限, 即不限) (得 %s)" % _d3, _d3 == "400")
    # 脏值语义: 非数字/0/负数 → 400 (退回硬上限); **空值算未设** → 落回默认 (P2 = 24)。
    check("D4 脏值 abc/0/负 → 400, 空值 → 默认 24 (得 %s)" % (_d4,),
          _d4 == ["400", "400", "400", "24"])

print("== T. C2 尾巴切片 (与 P2 切片**成对**: 否则阶段1 门控=0 时一条 C2 都不跑) ==")
check("T1 阶段1 = wait_c2_inuse (在用门控) + c2_tail_slice (尾巴)",
      "wait_c2_inuse() {" in SRC and "c2_tail_slice() {" in SRC
      and "wait_c2_inuse          #" in SRC and "c2_tail_slice          #" in SRC)
check("T2 尾巴切片默认 16 批/循环 (2026-09-17 8→16, 两腿 ~7 天收敛), 可 0 关",
      "C2_TAIL_ROUNDS=${C2_TAIL_ROUNDS:-16}" in SRC
      and "C2_TAIL_ROUNDS=0 可关" in SRC)
check("T3 尾巴切片跑的是同一支 C2 脚本 (--bucket all)",
      "c2_tail_slice" in SRC and SRC.count("--bucket all --max-requests 1000") >= 3)

# 与 backfill_sub_catalog.PENDING **同口径**的漂移守卫 (两边各写一遍 SQL, 必须一致)
with open(os.path.join(_ROOT, "scripts", "backfill_sub_catalog.py"), encoding="utf-8") as f:
    _PY = f.read()
_j = _PY.index("PENDING = (")
_pend = _PY[_j:_PY.index(")", _j)]
check("T4 C2_PENDING_SQL 与 backfill_sub_catalog.PENDING 同口径 (fetched/posts_90d/comments_90d)",
      all(t in SRC for t in ("COALESCE(fetched,0)=0", "posts_90d < 0", "comments_90d < 0"))
      and all(t in _pend for t in ("fetched", "posts_90d < 0", "comments_90d < 0")))

print("== R. 取货节奏自适应阶梯 (A1, 吞吐稿 §3) ==")
_call = [ln for ln in _CODE.splitlines()
         if ln.strip().startswith("--min-interval $(fetch_interval)")]
check("R1 四处 **调用**都走 $(fetch_interval) (每条是 --min-interval ... 起头), 不再硬编码 2.5 (得 %d 条)"
      % len(_call),
      len(_call) == 4 and "--min-interval 2.5" not in _CODE)
check("R2 撞 429 的四个分支都调 rate_backoff, 成功分支都调 rate_good",
      _CODE.count("rate_backoff") >= 4 and _CODE.count("rate_good") >= 4)
_lad = _re.search(r'FETCH_RATE_STEPS=\$\{FETCH_RATE_STEPS:-"([^"]+)"\}', SRC).group(1).split()
check("R3 阶梯从快到慢且 2.5 兜底 (实为 %s)" % " ".join(_lad),
      _lad[0] == "0.5" and _lad[-1] == "2.5"
      and all(float(a) < float(b) for a, b in zip(_lad, _lad[1:])))
check("R4 档位/计数落盘 (重启不清零)",
      "RATE_STEP_FILE=${RATE_STEP_FILE:-/opt/vibedollar/_fetch_rate.step}" in SRC
      and "RATE_GOOD_FILE=${RATE_GOOD_FILE:-/opt/vibedollar/_fetch_rate.good}" in SRC)

# 片段要**连变量默认值一起**取 (FETCH_RATE_STEPS 等在函数外), 否则动态跑出来是空值
_i = SRC.index("FETCH_RATE_STEPS=")
_fn2 = SRC[_i:SRC.index(chr(10) + "# ── 阶段1 的", _i)]
_tmpd = tempfile.mkdtemp(dir=_ROOT, prefix="_tmp_rate_")
_trace = (
    "#!/bin/bash" + chr(10)
    # 覆盖值写在脚本里 (Windows→WSL 的环境变量传导不可靠, 与 budget() 同一个坑)
    + "RATE_STEP_FILE=\"%s\"" % os.path.join(_tmpd, "step") + chr(10)
    + "RATE_GOOD_FILE=\"%s\"" % os.path.join(_tmpd, "good") + chr(10)
    + "log() { echo LOG \"$*\"; }" + chr(10)
    + _fn2 + chr(10)
    + "echo start=$(fetch_interval)" + chr(10)
    + "rate_backoff; echo b1=$(fetch_interval)" + chr(10)
    + "rate_backoff; echo b2=$(fetch_interval)" + chr(10)
    + "rate_backoff; echo b3=$(fetch_interval)" + chr(10)
    + "rate_backoff; echo b4=$(fetch_interval)" + chr(10)
    + "rate_good; echo g1=$(fetch_interval)" + chr(10)
    + "rate_good; rate_good; echo g2=$(fetch_interval)" + chr(10)
    + "rate_good; echo g3=$(fetch_interval)" + chr(10)
)
_fd, _tp = tempfile.mkstemp(dir=_ROOT, prefix="_tmp_ladder_", suffix=".sh")
_env = dict(os.environ)
_env["RATE_STEP_FILE"] = os.path.join(_tmpd, "step")
_env["RATE_GOOD_FILE"] = os.path.join(_tmpd, "good")
try:
    with os.fdopen(_fd, "w", encoding="utf-8", newline=chr(10)) as _fh:
        _fh.write(_trace)
    _r = subprocess.run(["bash", os.path.basename(_tp)], capture_output=True,
                        encoding="utf-8", errors="replace", cwd=_ROOT, env=_env)
    _out = (_r.stdout or "") + (_r.stderr or "")
    _vals = {}
    for _ln in _out.splitlines():
        for _k in ("start", "b1", "b2", "b3", "b4", "g1", "g2", "g3"):
            if _ln.startswith(_k + "="):
                _vals[_k] = _ln.split("=", 1)[1].strip()
    if _r.returncode != 0 or not _vals:
        skip("R5 阶梯动态走一遍", "本机 bash 跑不了 (%s)" % _out.strip()[:80])
    else:
        # 期望值从**阶梯常量**推出来 —— 以后调整档位(如 A1→A2)不用改测试
        _slow = _lad[-1]
        _exp_b = [_lad[0]] + [_lad[min(k, len(_lad) - 1)] for k in (1, 2, 3, 4)]
        _got_b = [_vals.get("start"), _vals.get("b1"), _vals.get("b2"),
                  _vals.get("b3"), _vals.get("b4")]
        check("R5 ★动态: 起步 %s → 连撞 4 次 429 逐档降到 %s 并**停住** (得 %s)"
              % (_lad[0], _slow, _got_b), _got_b == _exp_b)
        _got_g = [_vals.get("g1"), _vals.get("g2"), _vals.get("g3")]
        # 干净计数从 0 起: 第 1 次 rate_good → 1 (不动), 第 2 次 → 到 RATE_GOOD_ROUNDS=3 → 升一档并清零,
        # 第 3 次 → 1 (不动)。所以 g1=最慢档, g2=g3=升一档后的值。
        check("R6 ★动态: 干净第 1 次不动、到第 %d 次才升档到 %s (得 %s)"
              % (3, _lad[-2], _got_g), _got_g == [_slow, _lad[-2], _lad[-2]])
finally:
    for _p in (_tp,):
        try:
            os.unlink(_p)
        except OSError:
            pass
    import shutil
    shutil.rmtree(_tmpd, ignore_errors=True)

print("== U. 上游错误率判级 (A1 的观测面) ==")
from scripts.ops.ops_check import upstream_error_level as _ul  # noqa: E402
check("U1 全 0 → 不报", _ul(0, 0, 0)[0] == "" and _ul(1000, 0, 0)[0] == "")
check("U2 429 少 (4) 不报, 到 5 才 🟡 (2026-09-17: 3→5, 碎限流不刷屏)",
      _ul(1000, 4, 0)[0] == "" and _ul(1000, 5, 0)[0] == "🟡")
check("U3 429 ≥20 → 🔴 (持久限流)", _ul(5000, 20, 0)[0] == "🔴")
check("U4 只看比率: 422@0.5%% → 不报 / 1.5%% → 🟡 / 6%% → 🔴 (得 %s/%s/%s)"
      % (_ul(1000, 0, 5)[0], _ul(1000, 0, 15)[0], _ul(1000, 0, 60)[0]),
      (_ul(1000, 0, 5)[0], _ul(1000, 0, 15)[0], _ul(1000, 0, 60)[0]) == ("", "🟡", "🔴"))
check("U5 比率把 429+422 合并算 (100 请求里各 1 → 2%% → 🟡)", _ul(100, 1, 1)[0] == "🟡")
check("U6 无请求计数时不崩 (只看 429 绝对数)", _ul(0, 25, 0)[0] == "🔴")

with open(os.path.join(_ROOT, "scripts", "ops", "ops_check.py"), encoding="utf-8") as f:
    _OC = f.read()
with open(os.path.join(_ROOT, "scripts", "ops", "inspect.py"), encoding="utf-8") as f:
    _IN = f.read()
check("U7 ops_check 采集 upstream/rate_step/rate_iv, inspect 渲染出来 (否则提速是盲开)",
      '_pool["upstream"]' in _OC and '_pool["rate_step"]' in _OC and '_pool["rate_iv"]' in _OC
      and "上游错误" in _IN and "取货节奏第" in _IN)
check("U8 ★inspect 不再把该段告警**硬编码成 🔴** (2026-09-17 owner 指出: 与异常汇总的 🟡 矛盾)",
      "- 🔴 {pool.get('alert')}" not in _IN and '- %s %s" % (pool.get("status")' in _IN)
print("== A3. 在途数可配置 (ARCTIC_MAX_INFLIGHT) ==")
# 函数级断言在 tests/test_arctic_inflight.py —— **不能在这个文件里 import provider**:
#   本文件先 import 了 scripts.ops.ops_check, 它把自己目录插进 sys.path[0] →
#   scripts/ops/inspect.py 会**遮蔽标准库 inspect** → provider 的 dataclass import 直接炸。
check("A3f 看守里 export 了它 (生产 = 2)", "export ARCTIC_MAX_INFLIGHT=${ARCTIC_MAX_INFLIGHT:-2}" in SRC)

print("== U10-U13. 语料进度/量纲/广度 (owner \"补\") ==")
from scripts.ops.ops_check import corpus_progress_alerts as _cp  # noqa: E402
_lv, _tx = _cp(36000, 20000, 700)
check("U10 计划内覆盖 55%% → 不报, 文本带三个数 (%s | %s)" % (_lv, _tx[:60]),
      _lv == "" and "20000/36000" in _tx and "700 sub" in _tx)
check("U11 计划内覆盖 5%% (即 >90%% 未覆盖) → 🟡", _cp(36000, 1800, 700)[0] == "🟡")
check("U12 评论语料 0 个 sub → 🔴 (取货面断了)", _cp(36000, 18000, 0)[0] == "🔴")
check("U12b 计划为 0 (还没量体) → 不误报", _cp(0, 0, 700)[0] == "")
check("U13 静态: ops_check 采集待补/ETA/B1/B2-a, inspect 渲染进度与量纲",
      '_pool["c2_pending"]' in _OC and '_pool["c2_eta_days"]' in _OC
      and '_pool["b1_filled"]' in _OC and '_pool["b2a_skipped"]' in _OC
      and "- 进度: C2 待补" in _IN and "- 量纲: 计划内覆盖" in _IN
      and "省请求 (B1/B2-a" in _IN)

check("U9 节奏档位显示真实 --min-interval (从看守日志解析, 不写死 1.0s)",
      "取货节奏" in _OC and "rate_iv" in _OC and "1.0s)" not in _IN)

print()
print("PASSED=%d FAILED=%d SKIPPED=%d" % (PASSED, FAILED, SKIPPED))
sys.exit(1 if FAILED else 0)
