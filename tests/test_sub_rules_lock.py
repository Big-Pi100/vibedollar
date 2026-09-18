"""sub rules 链**互斥锁**的守卫 (2026-09-18 P0) —— **真跑**, 不是 mock。

覆盖 (全部用真实文件 + 真实子进程 + 真实 pid):
  L1 获取: 锁文件内容含 pid/entry/started/epoch/token/host/proc_start (人可归因)
  L2 ★第二个写入者被拒: **另一个进程**取同一把锁 → fail-closed (退出码 9), 原锁不被破坏
  L3 释放: 幂等 (重复释放无害), 且**只删自己的锁** (token 不匹配时不动别人的文件)
  L4 ★死 pid 回收: 持锁 pid 已不存在 → 可回收, 且**打日志**
  L5 ★锁龄回收: pid 活着但锁龄 > 阈值 → 可回收, 且**打日志** (阈值内则拒绝)
  L6 pid 复用回收 (Linux /proc 可比对 starttime 时)
  L7 ★异常路径也释放: with 块里抛异常 → 锁文件必须消失
  L8 重入: 持有者导出的 token + 活 pid → 子进程直接放行且**不写文件**; release 是 no-op
  L9 CLI 协议: acquire 打印的行必须能被阶段6 的 sed 解析出 token (契约测试)
  L10 status() 只读判据
  L11 坏锁 (空文件/无 pid) → 可回收 (否则一把坏锁会永久锁死整条腿)

为什么必须真跑: 这把锁是"停接力"从**流程**变**原语**的唯一载体 —— mock 掉 pid 判活/
O_EXCL 就等于没测 (而那正是它全部的价值所在)。
运行: python tests/test_sub_rules_lock.py
"""
import atexit
import io
import contextlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
from vibedollar_v2.pipeline import sub_rules_lock as LK   # noqa: E402

PASSED = 0
FAILED = 0
SKIPPED = 0
_TMP = []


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


def _cleanup():
    for d in _TMP:
        for _ in range(3):
            if not os.path.isdir(d):
                break
            shutil.rmtree(d, ignore_errors=True)


atexit.register(_cleanup)


def _mk():
    d = tempfile.mkdtemp(prefix="subrules_lock_")
    _TMP.append(d)
    return d, os.path.join(d, "rules.lock")


def _capture(fn, *a, **kw):
    """跑 fn 并把 stderr (锁的日志) 抓回来 —— 回收/重入的日志本身是被断言的对象。"""
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        out = fn(*a, **kw)
    return out, buf.getvalue()


def _child(path, *extra):
    """在**另一个进程**里跑锁 CLI (环境里去掉重入令牌 —— 否则子进程会走重入分支)。"""
    env = {k: v for k, v in os.environ.items() if k != LK.ENV_TOKEN}
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "vibedollar_v2.pipeline.sub_rules_lock",
         "--path", path, "acquire", "--entry", "child-proc", *extra],
        cwd=_ROOT, env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120)


def _write(path, *, pid, epoch=None, token="deadbeefdeadbeef", entry="stale",
           proc_start="-", host="h", started="2026-01-01T00:00:00+0800"):
    epoch = time.time() if epoch is None else epoch
    with open(path, "w", encoding="utf-8", newline=chr(10)) as f:
        f.write("pid=%s\nentry=%s\nstarted=%s\nepoch=%.0f\ntoken=%s\nhost=%s\n"
                "proc_start=%s\n" % (pid, entry, started, epoch, token, host, proc_start))


print("== L1. 获取: 锁文件内容可归因 ==")
_SENTINEL_PID = os.getpid()          # 用一个**确定活着**的 pid (本测试进程)
d1, p1 = _mk()
lk1, _log1 = _capture(LK.acquire, "unit-test-entry", path=p1)
info1 = LK._read_lock(p1)
check("L1 锁文件含 pid/entry/started/epoch/token/host/proc_start 七项",
      all(info1.get(k) for k in ("pid", "entry", "started", "epoch", "token", "host",
                                 "proc_start")),
      "info=%r" % (info1,))
check("L1b pid = 本进程 (%d), entry = 传入值, token 32 位十六进制" % _SENTINEL_PID,
      info1.get("pid") == str(_SENTINEL_PID) and info1.get("entry") == "unit-test-entry"
      and bool(re.fullmatch(r"[0-9a-f]{32}", info1.get("token") or "")),
      "info=%r" % (info1,))
check("L1c 拿到的锁对象 token == 文件里的 token (释放时才认得出自己的锁)",
      lk1.token == info1.get("token"))
lk1.release()

print("== L2. ★第二个写入者必须被拒 (fail-closed) ==")
d2, p2 = _mk()
lk2, _ = _capture(LK.acquire, "first-writer", path=p2)
_before2 = open(p2, encoding="utf-8").read()
_rc2 = _child(p2)
check("L2 另一个进程取同一把锁 → 退出码 9 (与 3=上游不可用 区分)", _rc2.returncode == 9,
      "rc=%s out=%r err=%r" % (_rc2.returncode, _rc2.stdout[-200:], _rc2.stderr[-300:]))
check("L2b 拒绝时**明确报错** (含 fail-closed 与持有者信息), 不静默、不等待",
      "fail-closed" in (_rc2.stderr or "") and "pid=%s" % _SENTINEL_PID in (_rc2.stderr or ""),
      "err=%r" % (_rc2.stderr or "")[-300:])
check("L2c 被拒的进程**没有**改写原锁 (持有者仍是 first-writer)",
      open(p2, encoding="utf-8").read() == _before2
      and LK._read_lock(p2).get("entry") == "first-writer")
# 进程内第二个写入者同样被拒
_held_ok = True
try:
    LK.acquire("second-writer", path=p2)
    _held_ok = False
except LK.LockHeld:
    pass
check("L2d 同进程第二个写入者也抛 LockHeld (不返回一个'看起来能用'的锁)", _held_ok)

print("== L3. 释放: 幂等 + 只删自己的锁 ==")
check("L3 release() 删掉锁文件", lk2.release() and not os.path.exists(p2))
check("L3b 重复 release 是 no-op (第二次仍返回 True, 不抛)", lk2.release() is True)
_write(p2, pid=_SENTINEL_PID, token="someoneelse")
_lk_other = LK.SubRulesLock(p2, "mytoken", LK._read_lock(p2))
check("L3c token 不匹配时**不删**别人的锁 (回收竞争下的最后一道闸)",
      _lk_other.release() is False and os.path.exists(p2))
os.unlink(p2)

print("== L4. ★死 pid 回收 (要打日志) ==")
d4, p4 = _mk()
_write(p4, pid=999999, entry="died-without-release")
_lk4, _log4 = _capture(LK.acquire, "after-dead", path=p4)
check("L4 死 pid 的锁被回收, 新持有者拿到锁", LK._read_lock(p4).get("entry") == "after-dead")
check("L4b **回收动作留痕** (日志含 回收 + 原持有者信息)",
      "回收" in _log4 and "999999" in _log4, "log=%r" % _log4[:200])
check("L4c 回收后旧 token 失效: 旧持有者 release() 不会误删新锁",
      LK.SubRulesLock(p4, "deadbeefdeadbeef", {}).release() is False)
_lk4.release()

print("== L5. ★锁龄阈值 ==")
d5, p5 = _mk()
_write(p5, pid=_SENTINEL_PID, epoch=time.time() - 7 * 3600, entry="too-old")
_lk5, _log5 = _capture(LK.acquire, "after-stale", path=p5, stale_seconds=6 * 3600)
check("L5 pid 活着但锁龄 7h > 6h → 可回收 (并打日志)",
      LK._read_lock(p5).get("entry") == "after-stale" and "锁龄" in _log5,
      "log=%r" % _log5[:200])
_lk5.release()
_write(p5, pid=_SENTINEL_PID, epoch=time.time() - 60, entry="fresh")
_ok5 = True
try:
    LK.acquire("should-fail", path=p5, stale_seconds=6 * 3600)
    _ok5 = False
except LK.LockHeld:
    pass
check("L5b 逆测: 锁龄 60s (< 6h) + pid 活着 → **拒绝** (不会把正常持有者踢掉)", _ok5)
os.unlink(p5)

print("== L6. pid 复用 ==")
if not os.path.isdir("/proc") or LK._proc_start(_SENTINEL_PID) == "-":
    skip("L6 pid 复用回收", "本平台没有 /proc starttime (Windows) —— 业务机 Linux 上必跑")
else:
    d6, p6 = _mk()
    _write(p6, pid=_SENTINEL_PID, proc_start="1", entry="reused-pid")
    _lk6, _log6 = _capture(LK.acquire, "after-reuse", path=p6)
    check("L6 proc_start 与真实值不符 (pid 被复用) → 回收",
          LK._read_lock(p6).get("entry") == "after-reuse" and "复用" in _log6,
          "log=%r" % _log6[:200])
    _lk6.release()

print("== L7. ★异常路径也必须释放 ==")
d7, p7 = _mk()
try:
    with LK.acquire("boom", path=p7):
        raise RuntimeError("模拟业务异常")
except RuntimeError:
    pass
check("L7 with 块里抛异常 → 锁文件已释放 (上下文管理器 __exit__)", not os.path.exists(p7))

print("== L8. 重入 (阶段6 持锁 → 子进程放行) ==")
d8, p8 = _mk()
lk8, _ = _capture(LK.acquire, "supervisor-阶段6", path=p8)
_body8 = open(p8, encoding="utf-8").read()
os.environ[LK.ENV_TOKEN] = lk8.token
try:
    lk8b, _log8 = _capture(LK.acquire, "child-leg", path=p8)
    check("L8 token 一致 + pid 活着 → 重入放行 (reentrant=True), **不改写**锁文件",
          lk8b.reentrant and open(p8, encoding="utf-8").read() == _body8)
    check("L8b 重入者的 release 是 no-op (不能把持有者的锁删掉)",
          lk8b.release() is True and os.path.exists(p8))
finally:
    os.environ.pop(LK.ENV_TOKEN, None)
_refused8c = True
try:
    LK.acquire("no-token-writer", path=p8)      # env 令牌已清 → 走正常获取路径
    _refused8c = False
except LK.LockHeld:
    pass
check("L8c 逆测: 令牌失效 (env 清掉) → 同一时刻再取锁必须被拒 (重入不是万能钥匙)",
      _refused8c)
lk8.release()

print("== L9. CLI 协议 (阶段6 的 sed 依赖它) ==")
d9, p9 = _mk()
_rc9 = _child(p9, "--stale-seconds", "21600")
_tok9 = ""
_m = re.search(r"^LOCKED token=([^ ]+)", _rc9.stdout or "", re.M)
check("L9 CLI acquire 退出 0 且 stdout 首行形如 LOCKED token=<hex> [path=… pid=… entry=…]",
      _rc9.returncode == 0 and bool(_m), "rc=%s out=%r" % (_rc9.returncode, _rc9.stdout))
_tok9 = _m.group(1) if _m else ""
check("L9b ★CLI acquire 后锁文件**仍在盘上** (CLI 的语义=把锁留给调用者; 若它注册 atexit "
      "会在退出瞬间删掉 = 等于没加锁)", os.path.exists(p9),
      "exists=%s" % os.path.exists(p9))
_rc9b = subprocess.run(
    [sys.executable, "-m", "vibedollar_v2.pipeline.sub_rules_lock", "--path", p9,
     "release", "--token", _tok9], cwd=_ROOT, capture_output=True, text=True,
    encoding="utf-8", errors="replace", timeout=120)
check("L9c CLI release --token 能删掉它 (阶段6 rules_lock_release 的契约)",
      _rc9b.returncode == 0 and not os.path.exists(p9),
      "rc=%s out=%r" % (_rc9b.returncode, _rc9b.stdout))

print("== L10. status() 只读判据 ==")
d10, p10 = _mk()
check("L10 无锁时 held=False", LK.status(p10).get("held") is False)
_s10 = LK.status(p10)
_lk10, _ = _capture(LK.acquire, "status-probe", path=p10)
_s10 = LK.status(p10)
check("L10b 有锁时 held=True / reclaimable=False (活 pid + 新锁龄)",
      _s10.get("held") is True and _s10.get("reclaimable") is False, "s=%r" % (_s10,))
_lk10.release()

print("== L11. 坏锁必须可回收 (否则一把坏锁锁死整条腿) ==")
d11, p11 = _mk()
open(p11, "w", encoding="utf-8").close()          # 空文件
_lk11, _log11 = _capture(LK.acquire, "after-broken", path=p11)
check("L11 空锁文件 → 回收并拿到锁", LK._read_lock(p11).get("entry") == "after-broken")
_lk11.release()
_write(p11, pid="", entry="no-pid")
_lk11b, _ = _capture(LK.acquire, "after-nopid", path=p11)
check("L11b 有内容但没有 pid → 同样回收", LK._read_lock(p11).get("entry") == "after-nopid")
_lk11b.release()

print("")
print("=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
if SKIPPED:
    print("(%d SKIP)" % SKIPPED)
print("PASSED=%d FAILED=%d SKIPPED=%d" % (PASSED, FAILED, SKIPPED))
sys.exit(1 if FAILED else 0)
