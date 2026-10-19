"""C6 死带治理 + 判据的**静态/动态守卫**。

2026-09-18 建 (owner 拍板 ②③ + 带末端闭环); 2026-09-19 (owner 批"修" **两层假阳性**) 扩写。

那两层假阳性 (现场实测, 02:28–02:35 那遍):
  ① **判据错**: 旧写法 "rc=124 且 catalog 行数不变" → 把"页在推进、只是 upsert 幂等没有新行"
     误当卡死 (6 个带被记进 locked, 其中 4 个 last_progress_at 明明刷新了);
  ② **阈值错**: 旧窗固定 6h, 而接力每循环只跑一次阶段2 (循环 8~18h) → 6h 窗每循环必亮一次假 🟡。

本守卫分四组:
  A. 页数判据 (静态)     只有 "页数==0 且 rc=124" 才进 locked (reason=upstream_refused);
                         "有页无新行" 进**另一个**观察戳 (reason=no_new_rows); 日志措辞可区分。
  B. 页数判据 (动态真跑) 逆测 ①: 造"页数>0 无新行" → **不得**进 locked;
                         逆测 ②: 造"页数==0"     → 进 locked 且 reason=upstream_refused。
  C. 阈值/连续遍 (边界)  循环时长从日志量 → W = max(下限, (N-1)×循环); 纯函数边界 + 逆测。
  D. 两处口径一致 (漂移) 看守 C6_STALE_PRED 与 ops_check.C6_STALE_PRED 字面量必须逐字相同。
"""
import atexit
import os
import re
import shutil
import subprocess
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASSED = FAILED = SKIPPED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


def skip(name, why=""):
    global SKIPPED
    SKIPPED += 1
    print("  SKIP %s  %s" % (name, why))


with open(os.path.join(_ROOT, "scripts", "sub_catalog.py"), encoding="utf-8") as f:
    _SC = f.read()
with open(os.path.join(_ROOT, "_tools", "pool_phase_supervisor.sh"), encoding="utf-8") as f:
    SRC = f.read()
with open(os.path.join(_ROOT, "scripts", "ops", "ops_check.py"), encoding="utf-8") as f:
    _OC = f.read()
_PST = open(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "post_store.py"),
            encoding="utf-8").read()

print("== A. 页数判据 (静态: 只有页数==0 才是真零推进) ==")
check("A1 ★零推进判据 = **页数**(输出里 '本页 N 入库' 的行数), 不是 'catalog 行数不变'",
      re.search(r"grep -c -E '本页 \[0-9\]\+ 入库'", SRC) is not None,
      "切片输出没有统计页数")
check("A2 ★locked 只在 **页数==0 且 rc=124** 时写, reason=upstream_refused",
      re.search(r'if \[ "\$rc" = "124" \]; then\s+reason="upstream_refused"\s+'
                r'printf[^\n]*>> "\$C6_LOCKED_STAMP"', SRC) is not None,
      "locked 的写入没有与 '页数==0 且 rc=124' 绑在一起")
check("A3 ★'有页无新行' 进**另一个**观察戳 (reason=no_new_rows), 不混进 locked",
      re.search(r'reason="no_new_rows"\s+printf[^\n]*>> "\$C6_NOROWS_STAMP"',
                SRC) is not None and "C6_NOROWS_STAMP=" in SRC,
      "no_new_rows 没落到独立观察戳")
check("A4 零页但**非**时间片 (rc!=124) 也只观察 (实测 10k-50k: before=1970 被上游 400 → 0 页 rc=0)",
      "zero_pages_rc" in SRC, "缺零页非超时的归因")
check("A5 ★三种日志措辞可区分 (旧写法一律 '未走完' → 假 🟡 从这儿来)",
      "**零页**" in SRC and "no_new_rows" in SRC and "推进中 (pages=" in SRC
      and not [ln for ln in SRC.splitlines()
               if "未走完" in ln and not ln.strip().startswith("#")],
      "日志没能区分 零页/无新行/推进")
_oldclaim = [ln.strip() for ln in (SRC + "\n" + _OC).splitlines()
              if "多为上游 422 锁死" in ln and not ln.strip().startswith("#")]
check("A6 ★假阳性文案退役: 看守与巡检的**非注释**行都不许再断言 '多为上游 422 锁死'",
      not _oldclaim, "旧断言还在: %s" % _oldclaim[:2])
check("A7 两个戳都**每遍重置** (不会跨遍残留假记录) + locked 追加 + 观察戳定义",
      "C6_LOCKED_STAMP=" in SRC and '>> "$C6_LOCKED_STAMP"' in SRC
      and ': > "$C6_LOCKED_STAMP"' in SRC and ': > "$C6_NOROWS_STAMP"' in SRC
      and "C6_NOROWS_STAMP=" in SRC,
      "缺 stamp 定义/追加/重置之一")
check("A8 片级退避封顶 10s (②: 实测 40s 退避让 60s 一片只够 1 页)",
      '"CATALOG_RETRY_SLEEPS", "10 10 10"' in _SC
      and "for _attempt in (20, 40, 60)" not in _SC)
check("A9 退避可覆盖且脏值不炸 (try/except 兜底)",
      "CATALOG_RETRY_SLEEPS" in _SC and "_sleeps = [10, 10, 10]" in _SC)
check("A10 sub_catalog 区分 上游应答无行=带末端 与 请求失败 (否则 last_pass_done_at 永不写)",
      'not d.get("error")' in _SC and "视为该带末端" in _SC)
check("A11 ★把 last_pass_done_at 当'已喂到'的正判据: 走到末端/每页推进都清零连续遍账本",
      _PST.count("no_progress_passes=0") >= 2
      and "no_progress_passes INTEGER DEFAULT 0" in _PST
      and "no_progress_passes" in _PST,
      "post_store 没维护连续遍账本")

print()
print("== B. 页数判据 (动态真跑 c6_enumerate) ==")
# 抽 C6 全段 (从阈值/节奏戳注释头到 c2_rerun) —— 动态真跑, 不是 grep 源码。
_ci = SRC.index("# ── 循环时长 / 阈值 W / 节奏戳")
_C6FN = SRC[_ci:SRC.index("c2_rerun() {", _ci)]
_PRED_LINE = [ln for ln in SRC.splitlines() if ln.startswith("C6_STALE_PRED=")][0]


def _mk(d, name, txt):
    with open(os.path.join(d, name), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(txt if txt.endswith("\n") else txt + "\n")


def _run(body, *, budget=600, slice_s=60, bands=("b1",), stale="0", catalog="100",
         log="", timeout_s=120):
    """真跑 c6_enumerate() —— stub 掉 psql_t/$PY/log/sleep。文件名**相对名** + cwd=临时目录."""
    d = tempfile.mkdtemp(dir=_ROOT, prefix="_tmp_c6g_")
    # 2026-10-19: 测试失败路径会跳过下面的 rmtree → 仓库根攒垃圾
    # (实测攒了 100 个 _tmp_* 目录)。atexit 兜住所有正常退出路径,
    # 进程被 kill 的情况由 .gitignore 的 `_tmp_*/` 遮挡。
    atexit.register(shutil.rmtree, d, ignore_errors=True)
    _mk(d, "fakepy", "#!/bin/bash\n" + body)
    _mk(d, "bands.txt", "\n".join(bands))
    _mk(d, "stale.txt", stale)
    _mk(d, "catalog.txt", catalog)
    _mk(d, "log.txt", log)
    _mk(d, "outcomes.txt", "")
    script = "\n".join([
        "#!/bin/bash",
        "C6_MAX_SECONDS=%s" % budget,
        "C6_BAND_SECONDS=%s" % slice_s,
        "C6_STALE_PASSES=2",
        'C6_BUDGET_STAMP="stamp.txt"',
        'C6_LOCKED_STAMP="locked.txt"',
        'C6_NOROWS_STAMP="norows.txt"',
        'C6_RHYTHM_STAMP="rhythm.txt"',
        _PRED_LINE,
        'LOG="log.txt"',
        'PY="bash fakepy"',
        'log() { echo "$*" >> "$LOG"; }',
        "sleep() { :; }",            # 真跑不等 10s (片间 sleep)
        "psql_t() { echo 1; }",
        "catalog_n() { cat catalog.txt; }",
        _C6FN,
        # ⚠️ 这几个在 _C6FN **里面**也定义了 → 必须放在片段**之后**才盖得住。
        "bands_stale_n() { cat stale.txt; }",
        'c6_note_outcome() { echo "$1=$2" >> outcomes.txt; }',
        "c6_ensure_ledger() { return 0; }",
        "c6_bands_pending() { cat bands.txt; }",
        "c6_enumerate",
        'echo "STAMP=$(test -f "$C6_BUDGET_STAMP" && echo yes || echo no)"',
        'echo "LOCKED=$(tr "\\n" ";" < locked.txt 2>/dev/null)"',
        'echo "NOROWS=$(tr "\\n" ";" < norows.txt 2>/dev/null)"',
        'echo "OUTCOMES=$(tr "\\n" ";" < outcomes.txt 2>/dev/null)"',
        'echo "RHYTHM=$(cat rhythm.txt 2>/dev/null)"',
    ]) + "\n"
    _mk(d, "run.sh", script)
    try:
        r = subprocess.run(["bash", "run.sh"], capture_output=True, encoding="utf-8",
                           errors="replace", cwd=d, timeout=timeout_s)
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(d, ignore_errors=True)
        return None, str(e)
    try:
        with open(os.path.join(d, "log.txt"), encoding="utf-8", errors="replace") as fh:
            lg = fh.read()
    except OSError:
        lg = ""
    out = (r.stdout or "") + (r.stderr or "")
    vals = {}
    for ln in out.splitlines():
        for _k in ("STAMP", "LOCKED", "NOROWS", "OUTCOMES", "RHYTHM"):
            if ln.startswith(_k + "="):
                vals[_k] = ln.split("=", 1)[1].strip()
    shutil.rmtree(d, ignore_errors=True)
    return vals, lg


_FAKE_422_KILLED = ('echo "  页 1: 无数据/超时 → 加时间窗 180 天"; '
                    'echo "  ⚠️ 请求失败 HTTP Error 422: Unprocessable Entity"; '
                    "/bin/sleep 30")
_FAKE_PAGES_NO_ROWS = ('echo "  页 1: 本页 25 入库 — 累计 25 (游标 1 — 00:00:00)"; exit 124')
_FAKE_ZERO_RC0 = ('echo "  页 1: 时间窗自适应连续失败 9 次 — 停 (已 0 页)"; '
                  'echo "目录扫描: 新增/更新 0 | 跳过 0 (游标 0 页 — subs 10000-50000, '
                  '带 10k-50k)  ⏸ 未到末尾, 续跑游标 0"')
_FAKE_END = ('echo "  页 1: 上游应答无行 (data 空) → 视为该带末端"; '
             'echo "目录扫描: 新增/更新 0 | 跳过 0 (游标 0 页 — subs 50-100, 带 50-100)  '
             '✅ 枚举到末尾"')

_g1 = _run(_FAKE_422_KILLED, slice_s=2, bands=("b_422",), stale="1")
_g2 = _run(_FAKE_PAGES_NO_ROWS, bands=("b_rows",), stale="1")
_g3 = _run(_FAKE_ZERO_RC0, bands=("b_rc0",), stale="1")
_g4 = _run(_FAKE_END, bands=("b_end",), stale="1")
if _g1[0] is None:
    skip("B1..B9 动态真跑", "本机 bash 跑不了临时脚本: %s" % _g1[1])
else:
    _v1, _l1 = _g1
    check("B1 ★逆测② '页数==0 且 rc=124' → 进 locked 且 reason=upstream_refused (locked=%r)"
          % _v1.get("LOCKED"), "b_422" in (_v1.get("LOCKED") or "")
          and "reason=upstream_refused" in (_v1.get("LOCKED") or ""))
    check("B2 日志措辞区分 (零页 + upstream_refused): %r"
          % [x for x in _l1.splitlines() if "b_422" in x][:1],
          "**零页**" in _l1 and "upstream_refused" in _l1)
    check("B3 该带**没**进观察戳 (locked 与观察戳互斥)", "b_422" not in (_v1.get("NOROWS") or ""))
    _v2, _l2 = _g2
    check("B4 ★逆测① '页数>0 但 catalog 不变' → **不得**进 locked (locked=%r)"
          % _v2.get("LOCKED"), not (_v2.get("LOCKED") or "").strip())
    check("B5 ★同一片进观察戳 reason=no_new_rows, 且算**喂到** (outcome=%r, norows=%r)"
          % (_v2.get("OUTCOMES"), _v2.get("NOROWS")),
          "reason=no_new_rows" in (_v2.get("NOROWS") or "")
          and "b_rows=1" in (_v2.get("OUTCOMES") or ""))
    check("B6 日志明说 '无新行 … 不写 locked': %r"
          % [x for x in _l2.splitlines() if "b_rows" in x][:1],
          "no_new_rows" in _l2 and "不写 locked" in _l2)
    _v3, _l3 = _g3
    check("B7 零页 + rc=0 (实测 10k-50k: before=1970 被上游 400) → 只观察, 不进 locked",
          not (_v3.get("LOCKED") or "").strip()
          and "reason=zero_pages_rc0" in (_v3.get("NOROWS") or "")
          and "b_rc0=0" in (_v3.get("OUTCOMES") or ""))
    _v4, _l4 = _g4
    check("B8 走到带末端 (last_pass_done_at 的正判据) → 算喂到, 两个戳都不写",
          "b_end=1" in (_v4.get("OUTCOMES") or "")
          and not (_v4.get("LOCKED") or "").strip()
          and not (_v4.get("NOROWS") or "").strip())
    check("B9 节奏戳落盘 (阈值可见): %r" % _v4.get("RHYTHM"),
          "cycle_h=" in (_v4.get("RHYTHM") or "") and "stale_h=" in (_v4.get("RHYTHM") or "")
          and "n=2" in (_v4.get("RHYTHM") or ""))

print()
print("== C. 阈值 / 连续遍判级 (由节奏推得 + 边界逆测) ==")
_SNIP = ("echo \"CYCLE=$(c6_cycle_min)\"\n"
         "echo \"STALE_MIN=$(c6_stale_min)\"\n"
         "echo \"STALE_H=$(c6_stale_hours)\"\n"
         "echo \"WHERE=$(c6_stale_where 7.3)\"")


def _bash_fn(snippet, files=None, env_lines=()):
    d = tempfile.mkdtemp(dir=_ROOT, prefix="_tmp_c6f_")
    # 2026-10-19: 测试失败路径会跳过下面的 rmtree → 仓库根攒垃圾
    # (实测攒了 100 个 _tmp_* 目录)。atexit 兜住所有正常退出路径,
    # 进程被 kill 的情况由 .gitignore 的 `_tmp_*/` 遮挡。
    atexit.register(shutil.rmtree, d, ignore_errors=True)
    for k, v in (files or {}).items():
        _mk(d, k, v)
    script = "\n".join(["#!/bin/bash", 'LOG="cyc.log"', _PRED_LINE,
                         *env_lines, _C6FN, snippet]) + "\n"
    _mk(d, "fn.sh", script)
    try:
        r = subprocess.run(["bash", "fn.sh"], capture_output=True, encoding="utf-8",
                           errors="replace", cwd=d, timeout=60)
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(d, ignore_errors=True)
        return None, str(e)
    shutil.rmtree(d, ignore_errors=True)
    return ((r.stdout or "") + (r.stderr or "")), ""


_log_cyc = "\n".join([
    "[2026-09-19 00:00:00] 阶段2: C6 分带轮转 (补覆盖) —— 目录 1 行",
    "[2026-09-19 04:10:00] 阶段2: C6 分带轮转 (补覆盖) —— 目录 2 行",
    "[2026-09-19 05:00:00] 阶段2: C6 分带轮转 (补覆盖) —— 目录 3 行",
]) + "\n"
_c_ok = _bash_fn(_SNIP, files={"cyc.log": _log_cyc})
if _c_ok[0] is None or "CYCLE=" not in (_c_ok[0] or ""):
    skip("C1..C6 纯函数真跑", "本机 bash 跑不了: %s" % (_c_ok[1] or _c_ok[0])[:120])
else:
    _out = _c_ok[0]
    _g = dict(re.findall(r"(CYCLE|STALE_MIN|STALE_H|WHERE)=([^\n]*)", _out))
    check("C1 ★循环时长 = 日志里相邻两条阶段2 head 的**最大**间隔 (250min, 夹在 [4,24]h): %r"
          % _g.get("CYCLE"), _g.get("CYCLE") == "250")
    check("C2 ★W = max(下限 6h, (N-1)×循环) —— N=2 / 循环 250min → 360min: %r" % _g.get("STALE_MIN"),
          _g.get("STALE_MIN") == "360")
    check("C3 阈值以小时显示 (报告里要看得见): %r" % _g.get("STALE_H"), _g.get("STALE_H") == "6.0")
    check("C4 ★共享谓词把 N 与 W 都填进去了 (三个占位符一个不剩)",
          "%s" not in (_g.get("WHERE") or "") and "7.3 hours" in (_g.get("WHERE") or "")
          and "no_progress_passes, 0) >= 2" in (_g.get("WHERE") or ""))
    _c2 = _bash_fn(_SNIP, files={"cyc.log": "[2026-09-19 00:00:00] 阶段2: C6 分带轮转 x\n"})
    _g2 = dict(re.findall(r"(CYCLE|STALE_MIN|STALE_H)=([^\n]*)", _c2[0] or ""))
    check("C5 逆测: 日志里量不出循环 → 兜底 600min (10h) 而不是 0/空: %r" % _g2,
          _g2.get("CYCLE") == "600" and _g2.get("STALE_MIN") == "600"
          and _g2.get("STALE_H") == "10.0")
    _c3 = _bash_fn(_SNIP, files={"cyc.log": "no headers\n"},
                   env_lines=("C6_STALE_PASSES=3",))
    _c4 = _bash_fn(_SNIP, files={"cyc.log": "no headers\n"},
                   env_lines=("C6_STALE_PASSES=9",))
    _g3 = dict(re.findall(r"(STALE_MIN)=([^\n]*)", _c3[0] or ""))
    _g4 = dict(re.findall(r"(STALE_MIN)=([^\n]*)", _c4[0] or ""))
    check("C6 边界: N=3 → W=(3-1)×10h=1200min; N 极大 → 夹到上限 48h=2880min (%r/%r)"
          % (_g3, _g4), _g3.get("STALE_MIN") == "1200" and _g4.get("STALE_MIN") == "2880")

_p1 = _bash_fn("c6_min_h 59; echo; c6_min_h 1440; echo", files={"cyc.log": "x\n"})
check("C6b 小时格式化边界 (59min→0.9 / 1440min→24.0): %r" % (_p1[0] or "").replace("\n", "/"),
      (_p1[0] or "").split("\n")[0].strip() == "0.9"
      and len((_p1[0] or "").split("\n")) > 1
      and (_p1[0]).split("\n")[1].strip() == "24.0")

sys.path.insert(0, _ROOT)
from scripts.ops.ops_check import (  # noqa: E402
    c6_leg_age_level as _cla, c6_rhythm_stale_h as _crh, c6_stale_level as _csl2,
    c6_stale_sql as _css, c6_stamp_level as _cstl, C6_STALE_PRED as _PRED,
    C6_STALE_PRED_TIME as _PREDT)
check("C7 ★节奏戳解析: 正常/缺/脏 三态 (缺→None 让调用方走兜底并明说)",
      _crh("2026-09-19 02:26:46 cycle_h=7.3 n=2 stale_h=7.3") == (7.3, 2, 7.3)
      and _crh("") is None and _crh("garbage") is None
      and _crh("cycle_h=x n=2 stale_h=1") is None)
check("C8 谓词填充与看守同一条 (两处都含两个时间戳 + 连续遍)",
      "last_progress_at" in _css(7.3, 2) and "last_pass_done_at" in _css(7.3, 2)
      and "no_progress_passes, 0) >= 2" in _css(7.3, 2)
      and _css(7.3, 2).count("7.3 hours") == 2)
check("C9 降级谓词是完整谓词的**前缀** (两个时间戳口径永不漂移)",
      _PRED.startswith(_PREDT) and "no_progress_passes" not in _PREDT)
check("C10 ★判级边界: 0 个停滞→不报; 部分→🟡点名; **全部且 running**→🟡卡死; 全部但不 running→不报卡死",
      _csl2(0, 8, True, 2, 7.3)[0] == "" and _csl2(2, 8, True, 2, 7.3)[0] == "🟡"
      and "所有分带" in _csl2(8, 8, True, 2, 7.3)[1]
      and "所有分带" not in (_csl2(8, 8, False, 2, 7.3)[1] or ""))
check("C11 ★逆测: 兜底阈值必须在文案里**明说**兜底 (不许假装是量出来的)",
      "兜底" in _csl2(8, 8, True, 2, 24.0, "default")[2]
      and "兜底" not in _csl2(8, 8, True, 2, 7.3, "rhythm")[2])
check("C12 ★整条腿停摆的边界: 阈值=max(2×循环,36h) → 24.9h 不报 / 40h 报; 缺戳不报",
      _cla(7.3, 24.9, False)[0] == "" and _cla(7.3, 40.0, False)[0] == "🟡"
      and _cla(18.0, 30.0, False)[0] == "" and _cla(7.3, None, None)[0] == "")
check("C13 ★all_tried 文案不再断言 422; 只有 refused_n>0 才把带归因成上游拒绝",
      "422" not in _cstl(2, "all_tried", 1.0)[1]
      and "被上游拒绝 (upstream_refused" not in _cstl(2, "all_tried", 1.0)[1]
      and "**没有** upstream_refused" in _cstl(2, "all_tried", 1.0)[1]
      and "被上游拒绝 (upstream_refused" in _cstl(2, "all_tried", 1.0, 2)[1]
      and "**不是**预算不够" in _cstl(2, "all_tried", 1.0)[1])
check("C14 陈旧戳 (>24h) 与 stale_bands=0 都不报",
      _cstl(3, "all_tried", 25.0)[0] == "" and _cstl(0, "budget", 1.0)[0] == "")

print()
print("== D. 两处 stale 口径一致 (静态漂移守卫) ==")


def _py_pred_src(text):
    m = re.search(r"^C6_STALE_PRED = \((.*?)\)\s*$", text, re.S | re.M)
    return " ".join("".join(re.findall(r'"([^"]*)"', m.group(1))).split()) if m else ""


def _sh_pred_src(text):
    m = re.search(r'^C6_STALE_PRED="(.*)"\s*$', text, re.M)
    return " ".join(m.group(1).split()) if m else ""


_d1 = _sh_pred_src(SRC)
_d2 = _py_pred_src(_OC)
check("D1 ★看守与 ops_check 的 C6_STALE_PRED **逐字相同** (先例 = RULES_PENDING_SQL)",
      bool(_d1) and _d1 == _d2, "看守=%r / ops_check=%r" % (_d1[:60], _d2[:60]))
check("D2 ★谓词必须同时含两个时间戳 (只看 last_progress_at = owner 指出的第二层假阳性)",
      _d1.count("last_progress_at") == 1 and _d1.count("last_pass_done_at") == 1
      and _d1.count("no_progress_passes") == 1)
check("D3 ★ops_check 的逐带判级用的是**同一条谓词** (不是另写一个 3h/24h 窗口)",
      "$(c6_stale_where" in SRC and "_pred = (c6_stale_sql(" in _OC
      and "CASE WHEN " + chr(34) + " + _pred" in _OC
      and "_age > 24" not in _OC and "_gage > 3" not in _OC)
check("D4 节奏戳是阈值的**唯一真源** (ops_check 读它; 读不到才兜底且明说)",
      "C6_RHYTHM_STAMP=" in SRC and "_C6_RHYTHM" in _OC
      and "C6_STALE_WINDOW_DEFAULT_H" in _OC and "stale_src" in _OC)
check("D5 pgrep 自匹配已修 (否则 'C6 在跑' 恒真 → 又一枚假阳性)",
      "pgrep -af 'scripts[.]sub_catalog --scan'" in _OC
      and "pgrep -f 'scripts.sub_catalog --scan'" not in _OC)

print()
print("PASSED=%d FAILED=%d SKIPPED=%d" % (PASSED, FAILED, SKIPPED))
sys.exit(1 if FAILED else 0)
