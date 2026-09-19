"""看守吞 SIGTERM (2026-09-19 owner 批"修" / 运维安全隐患) —— 静态 + 动态守卫。

背景 (为什么必须有这个测试):
  `_tools/pool_phase_supervisor.sh` (真源; 镜像 `scripts/pool_phase_supervisor.sh`) 旧写法是
      trap 'rules_lock_release' EXIT INT TERM
  处理器**只释锁、不退出**。bash 的 trapped-signal 语义是"处理器跑完**继续执行**原脚本"
  (不是像默认处置那样终止) → `systemctl stop pool-phase` 发完 SIGTERM 后看守**还在跑**
  (继续下一段阶段/继续 sleep) → systemd 只能等到 TimeoutStopSec (默认 90s, 现场 ~60s)
  再 SIGKILL (退出码 137) 才收得掉 → 停/起重叠时**两个看守并存** (现场发生过)。
修法: INT/TERM 处理器 = 释放锁 + 显式退出 (TERM→143=128+15, INT→130=128+2); EXIT 仍兜底。

覆盖:
  S1-S5 静态: 两份副本一致; TERM/INT trap 行**含 exit** 且含 rules_lock_release;
             旧的裸 `trap ... EXIT INT TERM` 不得残留; EXIT 兜底仍在; 退出码成对。
  D1-D3 动态 (**真跑 bash**): 把**真源里的 trap 行逐字抄进**一个假看守, 再由一个
             bash 驱动器起它 / 发信号 / 计时 / 收退出码 (不用 Windows 的
             Popen.send_signal —— 那是 TerminateProcess, 根本不投递 SIGTERM):
             D1 TERM → 数秒内消失 + 退出码 143 + 锁文件被清 + "越过 trap"标记不存在;
             D2 INT → 130 同理;
             D3 **差分对照**: 换回旧写法 → 同样发 TERM, 进程活过看门狗 (证明守卫能抓回归)。

运行: python tests/test_pool_phase_supervisor_term.py
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile

try:                                    # Windows 控制台是 GBK: 中文 print 需要 UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(_ROOT, "_tools", "pool_phase_supervisor.sh")
MIRROR = os.path.join(_ROOT, "scripts", "pool_phase_supervisor.sh")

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


with open(SRC, encoding="utf-8") as f:
    _SRC = f.read()
# 只看**代码行** (注释里会引用旧写法作为事故叙述 —— 那不是残留)
_CODE = "\n".join(ln for ln in _SRC.splitlines() if not ln.lstrip().startswith("#"))

try:
    _TRAPS = [ln.rstrip() for ln in _SRC.splitlines() if ln.lstrip().startswith("trap ")]
except Exception:  # noqa: BLE001
    _TRAPS = []
_CODE_TRAPS = [ln.rstrip() for ln in _CODE.splitlines() if ln.lstrip().startswith("trap ")]
_TERM = [t for t in _CODE_TRAPS if re.search(r"\bTERM\b", t)]
_INT = [t for t in _CODE_TRAPS if re.search(r"\bINT\b", t)]
_EXIT = [t for t in _CODE_TRAPS if re.search(r"\bEXIT\b", t)]

print("== S. 静态守卫: 看守的 INT/TERM 处理器必须「释锁 + 退出」 ==")
check("S1 ★TERM 处理器恰好一条, 且**同时**含 rules_lock_release 与 exit",
      len(_TERM) == 1 and "rules_lock_release" in _TERM[0] and "exit" in _TERM[0],
      str(_TERM))
check("S2 ★INT 处理器恰好一条, 且**同时**含 rules_lock_release 与 exit",
      len(_INT) == 1 and "rules_lock_release" in _INT[0] and "exit" in _INT[0],
      str(_INT))
check("S2b ★退出码按 Unix 信号语义成对: TERM→143 (128+15), INT→130 (128+2)",
      bool(re.search(r"exit\s+143", _TERM[0] if _TERM else ""))
      and bool(re.search(r"exit\s+130", _INT[0] if _INT else "")),
      "%s / %s" % (_TERM, _INT))
check("S3 ★旧的裸写法 (只释锁不退出) 不得残留在**代码**里",
      "trap 'rules_lock_release' EXIT INT TERM" not in _CODE,
      "回归了 —— systemctl stop 又要等 TimeoutStopSec")
check("S4 EXIT 兜底仍在 (异常/被 kill 也要释锁) 且与信号处理器分开注册",
      len(_EXIT) == 1 and "rules_lock_release" in _EXIT[0] and "exit" not in _EXIT[0],
      str(_EXIT))
check("S5 两份副本字节一致 (LF 归一 md5) —— 真源 _tools/ 与镜像 scripts/",
      hashlib.md5(open(SRC, "rb").read().replace(b"\r\n", b"\n")).hexdigest()
      == hashlib.md5(open(MIRROR, "rb").read().replace(b"\r\n", b"\n")).hexdigest())


def _to_bash_path(p):
    """Windows 路径 → WSL 可见路径 (E:\\x → /mnt/e/x)。非 Windows 原样返回。"""
    if os.name != "nt":
        return p
    p = p.replace("\\", "/")
    m = re.match(r"^([A-Za-z]):/", p)
    return ("/mnt/" + m.group(1).lower() + "/" + p[3:]) if m else p


BASH = os.environ.get("BASH_BIN") or shutil.which("bash") or shutil.which("bash.exe")

HARNESS = """#!/bin/bash
# 由 tests/test_pool_phase_supervisor_term.py 生成 —— 不是生产脚本。
# 目的: 把**真源里的 trap 行逐字搬过来**跑, 验证信号语义 (而不是另写一份"看起来像"的)。
set -u
DIR="$1"
RULES_LOCK_TOKEN="tok-$$"
LOGF="$DIR/sup.log"
log() { printf '%s\\n' "$*" >> "$LOGF"; }
printf 'x' > "$DIR/rules.lock"
rules_lock_release() {
  [ -n "${RULES_LOCK_TOKEN:-}" ] || return 0
  unset VIBEDOLLAR_SUB_RULES_LOCK_TOKEN
  RULES_LOCK_TOKEN=""
  rm -f "$DIR/rules.lock"
  return 0
}
__TRAPS__
printf 'x' > "$DIR/ready"
# 模拟看守主循环: 一段长前台命令 (bash 要等它跑完才执行 trap 处理器)
for i in $(seq 1 600); do sleep 0.1; done
printf 'x' > "$DIR/after_loop"
rm -f "$DIR/rules.lock"
"""

DRIVER = """#!/bin/bash
# 驱动器: 起假看守 → 等 ready → 发信号 → 计时 / 收退出码 / 查残留。
# 信号必须由 bash 自己 kill —— Windows 的 Popen.send_signal 走 TerminateProcess,
# 根本不投递 SIGTERM (实测: 锁不会释放, 退出码 1)。
set -u
set -m      # 开作业控制: 否则非交互 bash 的后台作业会把 SIGINT 设成忽略 → kill -INT 无效
DIR="$1"; SIG="$2"
bash "$DIR/fake_supervisor.sh" "$DIR" &
PID=$!
for i in $(seq 1 200); do [ -f "$DIR/ready" ] && break; sleep 0.05; done
if [ ! -f "$DIR/ready" ]; then echo "READY=0"; exit 0; fi
echo "READY=1"
# 看门狗: 到点还没停就 SIGKILL (旧写法必然走到这里 = 信号被吞)
( sleep 6; kill -9 "$PID" 2>/dev/null ) &
WD=$!
T0=$(date +%s.%N)
kill -"$SIG" "$PID" 2>/dev/null
wait "$PID"; RC=$?
T1=$(date +%s.%N)
kill "$WD" 2>/dev/null
EL=$(awk -v a="$T0" -v b="$T1" 'BEGIN{printf "%.3f", b-a}')
echo "ELAPSED=$EL"
echo "RC=$RC"
[ -e "$DIR/rules.lock" ] && echo "LOCK=1" || echo "LOCK=0"
[ -e "$DIR/after_loop" ] && echo "AFTER=1" || echo "AFTER=0"
echo "---SUPLOG---"
cat "$DIR/sup.log" 2>/dev/null || true
"""

_OLD_TRAP = "trap 'rules_lock_release' EXIT INT TERM"


def _write(d, name, text):
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return p


def _send(sig, traps):
    """起假看守 → 发信号 → 返回 dict(rc/elapsed/lock/after/alive/log)。"""
    d = tempfile.mkdtemp(prefix="vd_term_")
    try:
        _write(d, "fake_supervisor.sh", HARNESS.replace("__TRAPS__", "\n".join(traps)))
        drv = _write(d, "driver.sh", DRIVER)
        r = subprocess.run([BASH, _to_bash_path(drv), _to_bash_path(d), sig],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120)
        out = (r.stdout or "") + (r.stderr or "")
        kv = dict(re.findall(r"^(ELAPSED|RC|LOCK|AFTER|READY)=(.+)$", out, re.M))
        log = out.split("---SUPLOG---", 1)[1] if "---SUPLOG---" in out else ""
        rc = kv.get("RC")
        return {"ready": kv.get("READY") == "1",
                "rc": int(rc) if (rc or "").isdigit() else rc,
                "elapsed": float(kv.get("ELAPSED") or -1),
                "lock": kv.get("LOCK") == "1",
                "after": kv.get("AFTER") == "1",
                "log": log, "raw": out[-400:]}
    finally:
        shutil.rmtree(d, ignore_errors=True)


print("== D. 动态: 真跑 bash + 真发信号 (锁/退出码/耗时都是原始观测) ==")
if not BASH:
    print("  (跳过 D 段: 本机没有 bash —— 请在业务机/CI 上跑本测试以覆盖动态部分)")
else:
    _r = _send("TERM", _TRAPS)
    check("D1 ★SIGTERM (真源 trap 行) → 数秒内退出: rc=%s, %.2fs" % (_r["rc"], _r["elapsed"]),
          _r["rc"] == 143 and _r["elapsed"] < 5,
          "rc=%s dt=%s raw=%s" % (_r["rc"], _r["elapsed"], _r["raw"]))
    check("D1b ★退出前锁已释放 (无 _sub_catalog_rules.lock 类残留) 且**未越过 trap**",
          _r["lock"] is False and _r["after"] is False,
          "lock=%s after_loop=%s" % (_r["lock"], _r["after"]))
    check("D1c 可归因: 看守日志里有『收到 SIGTERM』那行",
          "SIGTERM" in _r["log"], repr(_r["log"][-120:]))

    _r2 = _send("INT", _TRAPS)
    check("D2 ★SIGINT → 同样释锁并退出: rc=%s, %.2fs" % (_r2["rc"], _r2["elapsed"]),
          _r2["rc"] == 130 and _r2["elapsed"] < 5
          and _r2["lock"] is False and _r2["after"] is False,
          "rc=%s dt=%s lock=%s after=%s" % (_r2["rc"], _r2["elapsed"],
                                            _r2["lock"], _r2["after"]))

    # D3 差分对照: 换回旧写法 → TERM 被**吞掉**, 进程活到看门狗 SIGKILL (rc=137)。
    #    这一条是"守卫不是永远绿"的证明 —— 它才是防回归的关键。
    _r3 = _send("TERM", [_OLD_TRAP])
    check("D3 ★差分对照: 旧写法下 TERM 后进程**活过看门狗** (rc=%s, %.2fs) —— 守卫能抓回归"
          % (_r3["rc"], _r3["elapsed"]),
          _r3["rc"] == 137 and _r3["elapsed"] >= 5,
          "rc=%s dt=%s after=%s" % (_r3["rc"], _r3["elapsed"], _r3["after"]))

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)
