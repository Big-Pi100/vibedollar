"""sub rules 分析链的**互斥锁** (2026-09-18 P0, owner 已同意) —— 把"停接力"从**流程**变成**原语**。

**为什么需要** (owner 2026-09-18 P0): 阶段6 (rules 补齐) 与**所有手工入口**
(`fetch_sub_rules` / `sub_rules` / `merge_sub_rules` 的批量模式) 是同一批行的**并发写入者**。
在此之前, "别在接力跑的时候手工跑"只写在文档/注释里 —— 没有任何结构性保障:
两个写入者交错跑, 合并腿会把分析腿还没分析的行标成"已分析"(线上实测 3,804 行),
或者两边同时整块重写 `rules_json` 互相覆盖。**流程纪律挡不住"某天有人直接跑了一条命令"**。

**口径** (写死在实现里):
  · **原子获取**: `open(path, O_CREAT|O_EXCL)` —— 拿到就是拿到, 拿不到就是别人拿着;
  · **fail-closed**: 锁被**活着的** pid 持有时, 第二个写入者**明确报错 + 非零退出**
    (`REFUSED_EXIT=9`), **不等待、不超时绕过、不静默继续**;
  · **可回收**: 持锁 pid 已死 / pid 被复用 / 锁龄超阈值 (`--stale-seconds`, 默认 6h) →
    回收并**打日志**(回收动作必须可见, 否则"谁把别人的锁删了"永远查不出来);
  · **重入**: 进程树内**持有者自己**的子进程 (`VIBEDOLLAR_SUB_RULES_LOCK_TOKEN` 与锁文件
    里的 token 相同 **且** 记录的 pid 还活着) 直接放行 —— 阶段6 在外层持锁后要依次调用
    三条腿, 子进程再抢一次锁会**自杀**。放行不写文件、release 是 no-op;
  · **退出必释放**: 锁对象在 `atexit` 注册 release, 调用方用 try/finally/with 更保险;
    进程被 SIGKILL 时 atexit 不跑 —— 这正是"死 pid 回收"存在的意义。

**锁文件内容** (人可读, 便于事后归因): `pid / entry / started / epoch / token / host /
proc_start` 逐行 `key=value`。**entry** = 入口名 (阶段6 / fetch_sub_rules / sub_rules /
merge_sub_rules / 回填脚本), 让人一眼看出"上次是谁没释放"。

用法:
    python -m vibedollar_v2.pipeline.sub_rules_lock status
    python -m vibedollar_v2.pipeline.sub_rules_lock acquire --entry "手工 merge"
    python -m vibedollar_v2.pipeline.sub_rules_lock release --token <token>

退出码: 0 = 成功; **9 = 锁被占用 (fail-closed 拒绝)**; 2 = 用法错。
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import socket
import sys
import time
import uuid

# 锁文件路径: 与 `_sub_catalog_*.budget_hit` / `_sub_catalog_c6.cursor` 同一目录 (业务机
#   /opt/vibedollar/), 便于 ops 一眼看到"rules 链现在谁在跑"。
DEFAULT_LOCK_PATH = "/opt/vibedollar/_sub_catalog_rules.lock"
# 锁龄上限 (秒): 超过即视为**陈旧**可回收。6h 的依据: 阶段6 单循环最长约 40 分钟
#   (24 片 × 1000 sub, 实测 39分32秒 + 配对腿), 加一个数量级仍不会被正常持有者撞上;
#   而"死了但 pid 还被复用/容器内 pid 看不到"的极端情形下, 6h 也能兜住。
DEFAULT_STALE_SECONDS = 6 * 3600
ENV_PATH = "VIBEDOLLAR_SUB_RULES_LOCK"           # 覆盖锁路径 (测试/演练用)
ENV_TOKEN = "VIBEDOLLAR_SUB_RULES_LOCK_TOKEN"    # 重入令牌 (持有者导出给子进程)
REFUSED_EXIT = 9                                  # 与 3 (=上游不可用/REFUSE) **区分开**


class LockHeld(RuntimeError):
    """锁被**活着的** pid 持有 —— 调用方必须 fail-closed (报错 + 非零退出)。"""

    def __init__(self, info: dict, path: str):
        self.info = info or {}
        self.path = path
        super().__init__(
            "sub rules 锁被占用 (fail-closed 拒绝): %s\n"
            "  持有者: pid=%s entry=%s started=%s host=%s"
            % (path, self.info.get("pid", "?"), self.info.get("entry", "?"),
               self.info.get("started", "?"), self.info.get("host", "?")))


def lock_path(path: str | None = None) -> str:
    return (path or os.environ.get(ENV_PATH) or DEFAULT_LOCK_PATH)


def _now() -> float:
    return time.time()


def _stamp(epoch: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(epoch if epoch else _now()))


def _log(msg: str) -> None:
    """锁的日志一律走 **stderr** —— 调用方可能把 stdout 当数据解析 (CLI 协议)。"""
    sys.stderr.write("[sub_rules_lock] %s\n" % msg)
    try:
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass


def _pid_alive(pid: int) -> bool:
    """pid 是否活着。EPERM = 存在但不属于我 (仍是活着); 其余 OSError = 不存在。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        return _pid_alive_win(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _pid_alive_win(pid: int) -> bool:
    """Windows 的判活 —— **绝不能用 os.kill(pid, 0)**。

    实测踩到的坑: Windows 上 os.kill 的语义是 **TerminateProcess** (只有
    CTRL_C_EVENT/CTRL_BREAK_EVENT 例外), 传信号 0 会把**持锁者直接杀掉** ——
    判活变成"杀人"。改用 OpenProcess(SYNCHRONIZE) + WaitForSingleObject(0):
    句柄拿得到且未 signaled = 还活着。
    判不了时返回 True = **当作活着** (fail-closed: 宁可让陈旧锁多留一会儿, 也不能误删
    一个正常持有者的锁 —— 那是两个写入者同时进场的根因)。
    """
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        SYNCHRONIZE = 0x00100000
        WAIT_TIMEOUT = 0x102          # 258: 进程还活着
        _ERROR_ACCESS_DENIED = 5
        h = k32.OpenProcess(SYNCHRONIZE, False, int(pid))
        if not h:
            return k32.GetLastError() == _ERROR_ACCESS_DENIED
        try:
            return k32.WaitForSingleObject(h, 0) == WAIT_TIMEOUT
        finally:
            k32.CloseHandle(h)
    except Exception:  # noqa: BLE001
        return True


def _proc_start(pid: int) -> str:
    """进程启动时刻 (Linux /proc/<pid>/stat 第 22 字段, 自 boot 起的 jiffies)。

    用途: **区分"同一个 pid"与"pid 被复用"** —— 只判 os.kill(pid,0) 的话, 一个死掉的
    持锁者把 pid 让给了新进程时, 锁会被误判成"活着"而永远收不回来。
    取不到 (非 Linux / 权限不足) 返回 "-" = 不做复用判定 (退化为 pid + 锁龄两条判据)。
    """
    try:
        with open("/proc/%d/stat" % int(pid), "rb") as f:
            raw = f.read().decode("utf-8", "replace")
        # comm 字段可能含空格/括号 → 从**最后一个** ')' 之后切
        tail = raw.rsplit(")", 1)[-1].split()
        return tail[19]           # state 是 tail[0] → starttime 是第 22 字段 = tail[19]
    except Exception:  # noqa: BLE001
        return "-"


def _read_lock(path: str) -> dict:
    """读锁文件 → dict (读不到/空/坏 → {})。"""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return {}
    out: dict = {}
    for ln in txt.splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _reclaim_reason(info: dict, stale_seconds: int, now: float) -> str:
    """可回收原因 (空串 = 持有者仍活着且不陈旧 → **不可回收**)。"""
    if not info:
        return "锁文件为空或读不出 (坏锁)"
    pid = info.get("pid")
    if not pid:
        return "锁文件没有 pid"
    if not _pid_alive(pid):
        return "持锁 pid %s 已不存在" % pid
    ps = info.get("proc_start") or "-"
    if ps != "-":
        cur = _proc_start(int(pid))
        if cur != "-" and cur != ps:
            return "pid %s 已被复用 (proc_start %s ≠ %s)" % (pid, cur, ps)
    try:
        epoch = float(info.get("epoch"))
    except (TypeError, ValueError):
        return "锁文件没有可解析的 epoch (坏锁)"
    # ⚠️ 写侧用 "%.0f" 落 epoch = 四舍五入, 可能**向上取整** → now-epoch 会是 -0.x 秒。
    #   所以钳到 0 (不把"刚刚获取的锁"当成 0 秒前就过期); 真正不可解析的 epoch 已在上面拦掉。
    age = max(0.0, now - epoch)
    if stale_seconds and age > stale_seconds:
        return "锁龄超阈值 (%.0fs > %ds)" % (age, stale_seconds)
    return ""


def _content(entry: str, token: str, owner_pid: int) -> str:
    epoch = _now()
    return ("pid=%d\nentry=%s\nstarted=%s\nepoch=%.0f\ntoken=%s\nhost=%s\nproc_start=%s\n"
            % (owner_pid, entry, _stamp(epoch), epoch, token,
               socket.gethostname(), _proc_start(owner_pid)))


class SubRulesLock:
    """一次成功的持锁。`reentrant=True` 表示"我所在的进程树已经持有它" (不写文件)。"""

    def __init__(self, path: str, token: str, info: dict, reentrant: bool = False):
        self.path = path
        self.token = token
        self.info = info or {}
        self.reentrant = reentrant
        self._released = False

    def __repr__(self) -> str:  # pragma: no cover - 只为日志好看
        return "<SubRulesLock %s entry=%s pid=%s%s>" % (
            self.path, self.info.get("entry"), self.info.get("pid"),
            " reentrant" if self.reentrant else "")

    def release(self) -> bool:
        """释放 (只有 **token 相同** 才删 —— 防止删掉回收后新持有者的锁)。幂等。"""
        if self._released:
            return True
        self._released = True
        if self.reentrant:
            return True                       # 别人持的锁, 子进程无权删
        try:
            cur = _read_lock(self.path)
        except Exception:  # noqa: BLE001
            cur = {}
        if not cur:
            return True                       # 已被回收/删掉: 无事可做
        if cur.get("token") and cur.get("token") != self.token:
            _log("⚠️ 释放被跳过: 锁文件已被别人接管 (token %s ≠ 我的 %s) — 不删别人的锁"
                 % (str(cur.get("token"))[:8], self.token[:8]))
            return False
        try:
            os.unlink(self.path)
            return True
        except OSError as e:
            _log("⚠️ 释放失败 (unlink %s): %r" % (self.path, e))
            return False

    def __enter__(self) -> "SubRulesLock":
        return self

    def __exit__(self, *exc) -> bool:
        self.release()                        # ★异常路径也必须释放
        return False


def acquire(entry: str, path: str | None = None, stale_seconds: int | None = None,
            owner_pid: int | None = None, quiet: bool = False,
            register_atexit: bool = True) -> SubRulesLock:
    """获取锁。**原子**(O_EXCL); 被活着的 pid 持有 → 抛 LockHeld (**不等待**)。

    entry       : 入口名 (写进锁文件, 事后归因用)。
    owner_pid   : 记录哪个 pid 是持有者 (默认 = 本进程)。阶段6 传 `$$` (看守进程),
                  这样产生锁文件的小 helper 退出后锁**依然算活着**。
    stale_seconds: 锁龄上限 (None → 默认 6h; 0 → 关闭锁龄判据, 只认 pid)。
    register_atexit: 本进程退出时自动释放 (进程内长期持有者要; **一次性 CLI 必须关掉**)。
    重入        : 环境变量里的 token 与锁文件一致 且 记录的 pid 活着 → 直接返回 (不写文件)。

    ⚠️ 为什么要有 register_atexit: 一次性 CLI (阶段6 调的那个 helper) 的行为是"**写下锁文件
       然后立刻退出**" —— 若它注册了 atexit, 退出瞬间就把锁删了 = 等于没加锁 (实测被守卫
       LK9 逮住: CLI acquire 后 LOCKBEFORE=no)。所以 CLI 一律 register_atexit=False;
       进程内使用 (fetch/merge/sub_rules) 用默认 True, 正常/异常退出都会还锁。
    """
    path = lock_path(path)
    stale = DEFAULT_STALE_SECONDS if stale_seconds is None else int(stale_seconds)
    owner_pid = int(owner_pid) if owner_pid else os.getpid()
    token = uuid.uuid4().hex

    # ── 重入 (进程树内): 持有者导出的 token == 锁文件里的 token, 且它记录的 pid 还活着 ──
    env_tok = os.environ.get(ENV_TOKEN) or ""
    cur = _read_lock(path)
    if env_tok and cur and cur.get("token") == env_tok and _pid_alive(cur.get("pid")):
        if not quiet:
            _log("重入: 本进程树已持有 %s (entry=%s pid=%s) — 不重复抢锁"
                 % (path, cur.get("entry"), cur.get("pid")))
        return SubRulesLock(path, env_tok, cur, reentrant=True)

    body = _content(entry, token, owner_pid)
    d = os.path.dirname(path) or "."
    tmp = "%s.tmp.%s" % (path, token[:8])

    for _attempt in (1, 2, 3):
        # ① 原子新建 (正常路径)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            cur = _read_lock(path)
            why = _reclaim_reason(cur, stale, _now())
            if not why:
                raise LockHeld(cur, path) from None
            # ② 回收: **先写临时文件再 os.replace** (原子替换), 之后**回读校验 token** ——
            #    两个回收者同时动手时, 只有一个能让自己的 token 留在文件里, 另一个回读
            #    发现不是自己 → 抛 LockHeld (fail-closed), 不会出现"两个都以为拿到了"。
            _log("⚠️ 回收陈旧锁 %s: %s (原持有者 pid=%s entry=%s started=%s)"
                 % (path, why, cur.get("pid"), cur.get("entry"), cur.get("started")))
            try:
                with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                    f.write(body)
                os.replace(tmp, path)
            except OSError as e:
                _log("回收写入失败 (%r) — 重试" % (e,))
                continue
            back = _read_lock(path)
            if back.get("token") != token:
                raise LockHeld(back, path) from None
            lk = SubRulesLock(path, token, back)
            if register_atexit:
                atexit.register(lk.release)
            return lk
        else:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(body)
            lk = SubRulesLock(path, token, _read_lock(path) or {"pid": owner_pid,
                                                               "entry": entry})
            if register_atexit:
                atexit.register(lk.release)
            return lk
    raise LockHeld(_read_lock(path), path)     # 三次都没抢到 → fail-closed


def status(path: str | None = None) -> dict:
    """当前锁状态 (只读): {path, held, alive, stale_seconds_ok, info, reclaim_reason}。"""
    path = lock_path(path)
    info = _read_lock(path)
    if not info:
        return {"path": path, "held": False, "info": {}}
    why = _reclaim_reason(info, DEFAULT_STALE_SECONDS, _now())
    return {"path": path, "held": True, "reclaimable": bool(why),
            "reclaim_reason": why, "info": info}


def refuse(entry: str, exc: LockHeld) -> int:
    """统一的 **fail-closed** 拒绝出口: 明确报错 + 非零退出 (REFUSED_EXIT)。"""
    sys.stderr.write(
        "❌ %s 未取到 sub rules 互斥锁 —— **拒绝继续** (fail-closed, 不等待/不绕过)\n%s\n"
        "  并发写入者会互相覆盖 rules_json / 把没分析过的行标成已分析。\n"
        "  若确认上一次是异常退出 (持锁 pid 已死), 锁会在下一次获取时自动回收并打日志。\n"
        % (entry, exc))
    return REFUSED_EXIT


def hold(entry: str, **kw) -> SubRulesLock:
    """便捷入口 = acquire (供 with 使用)。"""
    return acquire(entry, **kw)


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description="sub rules 链互斥锁 (fail-closed)")
    ap.add_argument("--path", default="", help="锁文件路径 (默认 %s / 环境变量 %s)"
                    % (DEFAULT_LOCK_PATH, ENV_PATH))
    sub = ap.add_subparsers(dest="cmd")
    p_ac = sub.add_parser("acquire", help="获取锁 (拿到才退出 0; 被占 → 9)")
    p_ac.add_argument("--entry", required=True, help="入口名 (阶段6 / fetch_sub_rules / …)")
    p_ac.add_argument("--pid", type=int, default=0, help="记录为持有者的 pid (默认本进程)")
    p_ac.add_argument("--stale-seconds", type=int, default=DEFAULT_STALE_SECONDS)
    p_st = sub.add_parser("status", help="打印锁状态 (只读)")
    p_rl = sub.add_parser("release", help="按 token 释放 (幂等)")
    p_rl.add_argument("--token", required=True)
    a = ap.parse_args(argv)
    path = (a.path or "").strip() or None

    if a.cmd == "acquire":
        try:
            # ★register_atexit=False: CLI 的语义是"**把锁留在盘上**"给调用者 (阶段6 的看守
            #   进程 / 手工运维), 不是自己持有 —— 注册 atexit 会在退出瞬间把锁删掉, 等于没加锁。
            lk = acquire(a.entry, path=path, stale_seconds=a.stale_seconds,
                         owner_pid=a.pid or None, register_atexit=False)
        except LockHeld as e:
            return refuse(a.entry, e)
        # 机器可读的一行 (阶段6 的 bash 侧解析 token); 其余信息走 stderr (人看)
        print("LOCKED token=%s path=%s pid=%s entry=%s"
              % (lk.token, lk.path, lk.info.get("pid"), a.entry))
        return 0
    if a.cmd == "status":
        st = status(path)
        print(json.dumps(st, ensure_ascii=False, indent=1))
        return 0 if not st.get("held") else (0 if not st.get("reclaimable") else 1)
    if a.cmd == "release":
        lk = SubRulesLock(lock_path(path), a.token, _read_lock(lock_path(path)))
        ok = lk.release()
        print("RELEASED" if ok else "SKIP (token 不匹配或已被接管)")
        return 0 if ok else 1
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
