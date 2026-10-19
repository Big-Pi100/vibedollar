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
import atexit
import os
import re as _re
import shutil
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
atexit.register(shutil.rmtree, _tmpd, ignore_errors=True)  # 2026-10-19: 兜住失败路径
_trace = (
    "#!/bin/bash" + chr(10)
    # 覆盖值写在脚本里 (Windows→WSL 的环境变量传导不可靠, 与 budget() 同一个坑)
    # 2026-09-18: 用**相对名** + cwd=_tmpd —— 绝对 Windows 路径进 WSL bash 会被反斜杠吃掉,
    #   于是文件落在**仓库根**且每次跑都留一份 (实测根目录攒了 36 个 "E:vibedollar_tmp_rate_*"),
    #   临时目录再 rmtree 也清不到它们。相对名两边看到同一个文件, 且随 _tmpd 一起被清。
    + "RATE_STEP_FILE=step" + chr(10)
    + "RATE_GOOD_FILE=good" + chr(10)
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
_fd, _tp = tempfile.mkstemp(dir=_tmpd, prefix="_tmp_ladder_", suffix=".sh")
_env = dict(os.environ)
_env["RATE_STEP_FILE"] = "step"      # 相对名: 与脚本内一致, 且只落在 _tmpd (见上)
_env["RATE_GOOD_FILE"] = "good"
try:
    with os.fdopen(_fd, "w", encoding="utf-8", newline=chr(10)) as _fh:
        _fh.write(_trace)
    _r = subprocess.run(["bash", os.path.basename(_tp)], capture_output=True,
                        encoding="utf-8", errors="replace", cwd=_tmpd, env=_env)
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

print("== U14-U20. P3 三条巡检指标 (C6 收尾归因 / created_utc=0 占比 / C2 净速率 ETA) ==")
# 背景: 三条都是"判定口径"活在脚本里的东西 —— 与 U1-U13 一样抽成纯函数才测得动。
#   (a) C6 stale_bands **归因**: 2026-09-18 起"一遍已试完全部 stale 带"(多为上游 422
#       锁死)与"预算到点"**都**落 budget_hit 戳 → 不区分 = 把 422 锁死误报成预算不够;
#   (b) created_utc=0 占比 (P2 的存量指标; >10% → 🟡);
#   (c) C2 尾巴 ETA 改**净速率**口径 (旧"连续跑"口径把 ETA 低估约 2 倍)。
from scripts.ops.ops_check import (  # noqa: E402
    comment_created_zero_level as _cz, c6_end_reason as _cer,
    c6_stamp_level as _csl, c2_net_rate as _cnr, c2_eta_days as _ced)

check("U14 实测存量 6.6% (33,270/504,501) → **不报** (常态就是 6~7%, 否则天天 🟡): "
      + str(_cz(33270, 504501)[0]), _cz(33270, 504501)[0] == "")
check("U14b 边界: 10.00%% 不报 / 10.10%% → 🟡 (阈值是 **> 10**)",
      _cz(100, 1000)[0] == "" and _cz(101, 1000)[0] == "🟡")
check("U14c ★逆测: 33%% → 🟡 且文案指向'新写入也在丢时间'(不许只说'有 0')",
      _cz(330, 1000)[0] == "🟡" and "upsert" in _cz(330, 1000)[1])
check("U14d 无数据 (0 行) → 不误报 (表空由别的判据管)", _cz(0, 0)[0] == "")

check("U15 ★两种收尾必须**区分开**: 预算到点 vs 一遍喂完全部带(有带零页推进)",
      "时间预算" in _csl(3, "budget", 1.0)[1]
      and "一遍已试完全部带" in _csl(3, "all_tried", 1.0)[1]
      and _csl(3, "budget", 1.0)[1] != _csl(3, "all_tried", 1.0)[1])
check("U15b ★逆测: all_tried 文案**不许**再把零推进断言成 '上游 422 锁死'"
      " (owner 2026-09-19 批修 —— 实测那种带 4/6 其实页在推进); 只有 refused_n>0 才能这么说",
      "422" not in _csl(2, "all_tried", 1.0)[1]
      and "被上游拒绝 (upstream_refused" not in _csl(2, "all_tried", 1.0)[1]
      and "被上游拒绝 (upstream_refused" in _csl(2, "all_tried", 1.0, 2)[1]
      and "时间预算到点" not in _csl(2, "all_tried", 1.0)[1])
check("U15c stale_bands=0 → 不报; 戳龄 >= 24h → 不报 (陈旧戳不刷屏)",
      _csl(0, "budget", 1.0)[0] == "" and _csl(3, "all_tried", 25.0)[0] == "")
check("U15d 日志里找不到归因 → 仍 🟡 但**明说**找不到 (不瞎猜成预算)",
      _csl(3, "", 1.0)[0] == "🟡" and "归因" in _csl(3, "", 1.0)[1]
      and "时间预算" not in _csl(3, "", 1.0)[1])
check("U15e c6_end_reason 取**最后一条**收尾行 (日志是追加的)",
      _cer("一遍已试完全部带 … 时间预算到点提前结束") == "budget"
      and _cer("时间预算到点提前结束 … 一遍已试完全部带") == "all_tried")
check("U15f 阶段2 正常完成 → done (调用方不据此告警); 措辞 2026-09-19 随判据改过",
      _cer("C6 本遍结束 — 各带均已喂到 (页在推进 8 个)") == "done"
      and _cer("一遍已试完全部 stale 带") == "")

_n2 = _cnr([(1000, 100000), (1000 + 4 * 3600, 86000)])
check("U16 ★净速率 = 基线窗口内最早↔最晚的待补差 ÷ 实际耗时 (14,000/4h = 3,500/h): %s" % (_n2,),
      _n2["basis"] == "log" and _n2["rate"] == 3500 and _n2["delta"] == 14000)
check("U16b 只有 1 个循环起点 / 零推进 / 倒退 → 退回实测兜底 3,250/h (basis=default)",
      _cnr([(1000, 100000)])["basis"] == "default"
      and _cnr([(1000, 100000)])["rate"] == 3250
      and _cnr([(1000, 100000), (1000 + 4 * 3600, 100000)])["basis"] == "default"
      and _cnr([(1000, 100000), (1000 + 4 * 3600, 120000)])["basis"] == "default")
# ★现场教训 (2026-09-18): 看守被 systemd 三连重启 → 最后两条头只隔 0.2h → 算出 1,283/h
#   (真值 ~2,700)。所以必须"最早↔最晚"取基线 + 跨度下限。
_n2c = _cnr([(1000, 100000), (1000 + 4 * 3600, 90000), (1000 + 4 * 3600 + 720, 89743)])
check("U16b2 ★短窗失真防护: 基线取最早↔最晚 (4.2h → 2,442/h), **不是**最后两条 "
      "(0.2h → 1,283/h): %s" % (_n2c,),
      _n2c["basis"] == "log" and _n2c["span_h"] == 4.2 and _n2c["rate"] == 2442)
check("U16b3 基线跨度 < 1h (重启密集) → 退回兜底, 不用失真值",
      _cnr([(1000, 100000), (1000 + 720, 99743)])["basis"] == "default")
check("U16b4 基线跨度 > 48h (太老, 不代表现在) → 退回兜底",
      _cnr([(1000, 100000), (1000 + 72 * 3600, 50000)])["basis"] == "default")
check("U16c ★逆测: 净口径 ETA **必然大于**旧'连续跑'口径 (后者低估约 2 倍): "
      "净 %.1f 天 vs 瞬时 %.1f 天" % (_ced(98739, 3250), _ced(98739, 6500)),
      _ced(98739, 3250) > _ced(98739, 6500) and _ced(98739, 6500) == 0.6)
check("U16d 边界: 待补 0 → 0.0 天; 速率 0 → None (不编数字)",
      _ced(0, 3250) == 0.0 and _ced(100, 0) is None)

check("U17 静态: ops_check 采集三条 + inspect **渲染**三条 (采了没人看 = 白采)",
      '_pool["c2_net_rate"]' in _OC and 'c2_eta_days(_pool.get("c2_pending")' in _OC
      and "c6_end_reason(_txtw)" in _OC and "c6_stamp_level(_bstale" in _OC
      and "comment_created_zero_level(" in _OC
      and "净速率" in _IN and "C6 分带腿" in _IN and "评论时间基准" in _IN)
check("U18 ★ETA 不再用'近 1 小时体检行数'直接算 (瞬时口径退役, 只留对照值警示)",
      '_pool["c2_eta_days"] = round(' not in _OC
      and '_pool["c2_eta_days_cont"]' in _OC and '_pool["c2_net_rate"]' in _OC)
check("U19 C6 戳解析用 stamp 里的 stale_bands (格式不变: elapsed=/max=/stale_bands=/catalog=)",
      "stale_bands=(\\d+)" in _OC          # 源码里的正则字面量 (戳格式不变)
      and "budget_hit_stale_bands" in _OC and "budget_hit_reason" in _OC)
check("U20 ★占比指标读的是**原始列** (兜底后就不存在 0 了): 不走兜底表达式",
      "COUNT(*) FILTER (WHERE COALESCE(created_utc,0)=0)" in _OC
      and "MIN(COALESCE(NULLIF" not in _OC)

print("== C6. 阶段2 单片时间片 (2026-09-18 P0: 每循环都留 stale 带) ==")
# 背景: 旧写法一次 --band auto 跑到带末 → 实测一次阶段2 用掉 769s(预算 600s) 只推进了部分带,
# 每循环都剩带未喂 → stamp _sub_catalog_c6.budget_hit 常驻 → 巡检恒 🟡(真截断被噪音掩蔽)。
# 修法: 每片 <= C6_BAND_SECONDS, 片间重新认领**最旧**带(--band auto 语义) → 600s 内 8 带各喂到一次。
check("C6-1 单带时间片默认 60s (8 带 ×(60+10)s = 560s < unit 的 600s 预算)",
      "C6_BAND_SECONDS=${C6_BAND_SECONDS:-60}" in SRC)
check("C6-2 带调用被 timeout 包住 + **指定带** (不再 auto: auto 会把 422 锁死的带反复喂上来)",
      'timeout "$C6_BAND_SECONDS" $PY -u -m scripts.sub_catalog --scan --band "$band"' in SRC
      and "--scan --band auto" not in SRC)
check("C6-3 ★开片前先判预算 (否则会开一片注定跑不完的活 —— 旧实测 769s/600s 才收手)",
      'if [ $((elapsed + C6_BAND_SECONDS)) -gt "$C6_MAX_SECONDS" ]; then' in SRC)
check("C6-4 截断仍**可见**: stamp 格式与 ops_check 解析口径不变 (elapsed=/max=/stale_bands=/catalog=)",
      "elapsed=%ss max=%ss stale_bands=%s catalog=%s" in SRC and "band_slice=" not in SRC
      and SRC.count('c6_stamp "') >= 3)
check("C6-5 时间片到点记 rc=124 + 该带下轮续跑 (不 break 整个阶段)",
      'if [ "$rc" = "124" ]' in SRC and "slice_note" in SRC)
check("C6-6 ★一遍内每带最多试一片 (被上游拒绝的带不能独吞 600s) —— pending 列表 + 试过记账 + 收手归因",
      "c6_bands_pending() {" in SRC and 'tried=" "' in SRC and 'case "$tried" in' in SRC
      and "一遍已试完全部带" in SRC)

# 2026-09-19: 片段起点往前挪到"阈值/节奏戳"注释头 —— 循环时长/W/连续遍那批**纯函数**也在
# 里面 (c6_cycle_min / c6_stale_min / c6_stale_where), 动态真跑才盖得住整条判据。
_ci = SRC.index("# ── 循环时长 / 阈值 W / 节奏戳")
_c6fn = SRC[_ci:SRC.index("c2_rerun() {", _ci)]
_PRED_LINE = [ln for ln in SRC.splitlines() if ln.startswith("C6_STALE_PRED=")][0]


def _c6_case(budget, slice_s, stale0, fake_body, pre_stamp=False, bands=None):
    """真跑 c6_enumerate() (stub 掉 psql/$PY/log)。文件名用**相对名** + cwd=临时目录:
    Windows 绝对路径进 bash 会被反斜杠转义(与 R5 同一个坑), 相对名两边才看得到同一个文件。"""
    d = tempfile.mkdtemp(dir=_ROOT, prefix="_tmp_c6_")
    # 2026-10-19: 本函数原来**没有**任何清理 → 每次调用在仓库根留一个目录
    # (实测 _tmp_c6_* 攒了 46 个)。atexit 兜底。
    atexit.register(shutil.rmtree, d, ignore_errors=True)
    with open(os.path.join(d, "stale.txt"), "w", encoding="utf-8", newline=chr(10)) as fh:
        fh.write(str(stale0))
    with open(os.path.join(d, "fakepy"), "w", encoding="utf-8", newline=chr(10)) as fh:
        fh.write("#!/bin/bash" + chr(10) + fake_body + chr(10))
    if pre_stamp:
        with open(os.path.join(d, "stamp.txt"), "w", encoding="utf-8", newline=chr(10)) as fh:
            fh.write("old stamp" + chr(10))
    _bands = bands if bands else ["b%d" % _k for _k in range(1, 9)]
    with open(os.path.join(d, "bands.txt"), "w", encoding="utf-8", newline=chr(10)) as fh:
        fh.write(chr(10).join(_bands) + chr(10))
    tp = os.path.join(d, "run.sh")
    with open(tp, "w", encoding="utf-8", newline=chr(10)) as fh:
        fh.write(chr(10).join([
            "#!/bin/bash",
            "C6_MAX_SECONDS=%s" % budget,
            "C6_BAND_SECONDS=%s" % slice_s,
            "C6_STALE_PASSES=2",
            'C6_BUDGET_STAMP="stamp.txt"',
            'C6_LOCKED_STAMP="locked.txt"',
            'C6_NOROWS_STAMP="norows.txt"',
            'C6_RHYTHM_STAMP="rhythm.txt"',
            _PRED_LINE,          # 共享谓词 (与 ops_check 逐字同一条)
            'LOG="log.txt"',
            'STALE="stale.txt"',
            'PY="bash fakepy"',   # $PY -u -m ... → bash fakepy -u -m ...
            'log() { echo "$*" >> "$LOG"; }',
            'sleep() { :; }      # 片间 10s 不真等 (2026-09-19: 完成条件已不看 stale)',
            'psql_t() { echo 1; }',
            'catalog_n() { echo 100; }',
            'band_brief() { echo "认领 [0-5000]"; }',
            _c6fn,
            # stub 必须在 _c6fn **之后** —— 片段里定义了真的同名函数 (走 psql_t)
            'bands_stale_n() { cat "$STALE"; }',
            'c6_note_outcome() { :; }',
            'c6_ensure_ledger() { return 0; }',
            'c6_bands_pending() { cat bands.txt; }',
            "c6_enumerate",
            'echo "STALE=$(cat "$STALE")"',
            'echo "STAMP=$(test -f "$C6_BUDGET_STAMP" && echo yes || echo no)"',
        ]) + chr(10))
    try:
        r = subprocess.run(["bash", os.path.basename(tp)], capture_output=True,
                           encoding="utf-8", errors="replace", cwd=d)
    except Exception as e:  # noqa: BLE001
        print("    [dbg] %s: %s" % (type(e).__name__, str(e)[:120]))
        return None
    out = (r.stdout or "") + (r.stderr or "")
    vals = {}
    for ln in out.splitlines():
        k = ln.split("=", 1)[0] if "=" in ln else ""
        if k in ("STALE", "STAMP"):
            vals[k] = ln.split("=", 1)[1].strip()
    try:
        with open(os.path.join(d, "log.txt"), encoding="utf-8", errors="replace") as fh:
            lg = fh.read()
    except OSError:
        lg = ""
    return vals, lg, out, d


# 假 python 用**字面**相对名 (它是不继承未 export 变量的子进程 —— 用 $STALE 会写不进去)
_dec1 = 'n=$(cat stale.txt); echo $((n > 1 ? n - 1 : 0)) > stale.txt; exit 0'
_done = 'echo "枚举到末尾"; echo 0 > stale.txt; exit 0'
# 2026-09-19: 片间 sleep 已被 stub 掉, 所以"预算真被耗尽"要用**真睡**的假片才造得出来。
_slowish = '/bin/sleep 1; echo "  页 1: 本页 3 入库 — 累计 3"; exit 0'   # 1s < 片 2s → rc=0
# 慢带被片砍掉: 不改 stale (真实判据下被砍的带**不会**因此变不 stale) —— 模拟 422 零页。
_slow = 'exec /bin/sleep 30'
_nop = 'exit 0'   # 零页且 rc=0: 实测 10k-50k (before=1970 被上游 400) / 初始游标 0 的带
_cs = {"D0": _c6_case(3, 60, 8, _dec1),
       "D1": _c6_case(10, 4, 8, _slowish),   # 片 4s ≫ 假片 1s → 不会被 timeout 砍(消抖)
       "D2": _c6_case(600, 60, 8, _done, pre_stamp=True),
       "D3": _c6_case(40, 3, 8, _slow),
       "D4": _c6_case(600, 5, 3, _nop, bands=["b1", "b2", "b3"])}
if any(_v is None for _v in _cs.values()) or any(not _cs[_k][0] for _k in _cs):
    skip("C6-D0..D3 动态: 真跑 c6_enumerate()", "本机 bash 跑不了临时脚本 —— 业务机 Linux 上必跑")
else:
    _v = {k: _cs[k][0] for k in _cs}
    _lg = {k: _cs[k][1] for k in _cs}
    _trunc = "时间预算到点提前结束(非完成)"
    check("C6-D0 ★逆测: 片(60s) > 预算(3s) → 立刻收手, 留 stamp、stale 不动 (得 %s, log=%s)"
          % (_v["D0"], _trunc in _lg["D0"]),
          _v["D0"].get("STAMP") == "yes" and _v["D0"].get("STALE") == "8"
          and _trunc in _lg["D0"])
    check("C6-D1 ★真截断: 预算 10s / 片 4s(假片真睡 1s) → stamp 可见 + 已试过的带点名 + "
          "有页推进的片按'推进中'记(不进观察戳) (得 %s)" % (_v["D1"],),
          _v["D1"].get("STAMP") == "yes" and _trunc in _lg["D1"]
          and "本遍已试:" in _lg["D1"] and "upstream_refused" not in _lg["D1"]
          and "no_new_rows: pages=1" in _lg["D1"])
    check("C6-D2 ★本遍全部带喂到即清 stamp (完成条件已与'stale==0'解耦) (得 %s)" % (_v["D2"],),
          _v["D2"].get("STAMP") == "no" and "C6 本遍结束" in _lg["D2"]
          and "走到带末端" in _lg["D2"])
    check("C6-D4 ★逆测: 每个带都零推进(模拟 422 锁死) → 一遍内各试一片后**收手**, 不空转、留戳可归因 (得 %s)"
          % (_v["D4"],),
          _v["D4"].get("STAMP") == "yes" and _v["D4"].get("STALE") == "3"
          and all(("带 [%s]" % _b) in _lg["D4"] for _b in ("b1", "b2", "b3")))
    check("C6-D3 ★逆测: 慢带被 3s 片砍掉 → 每片 rc=124 + 归因 upstream_refused(页数=0), 该带下轮续跑 (得 %s, rc124×%d)"
          % (_v["D3"], _lg["D3"].count("rc=124 时间片到点(3s)")),
          _lg["D3"].count("rc=124 时间片到点(3s)") >= 2
          and _v["D3"].get("STAMP") == "yes" and "upstream_refused" in _lg["D3"])
    import shutil as _sh
    for _k in _cs:
        _sh.rmtree(_cs[_k][3], ignore_errors=True)

print()
print("PASSED=%d FAILED=%d SKIPPED=%d" % (PASSED, FAILED, SKIPPED))
sys.exit(1 if FAILED else 0)
