#!/usr/bin/env python3
"""Python/脚本变更的**规范部署** — 一条命令, 把"改了代码忘了部署/带了 CRLF/忘刷清单"
这三个反复出事的点一起管住 (owner 2026-09-14 "部署")。

为什么需要 (三次实测事故):
  1. **忘部署**: CI 只同步 `site/`(+ knowledge/case_sources/部分 scripts), `vibedollar_v2/**`
     与 `scripts/systemd-scripts.json` 全靠手工 scp —— 仓库改了线上没改, 静默漂移。
  2. **带 CRLF 上线**: Windows 工作区是 CRLF, 直接 scp 会把 CRLF 带上线 → §13 报"线上 ≠ 仓库"
     (2026-09-14 误当成代码漂移查了半天)。本脚本**一律 LF 归一后上传**。
  3. **忘刷清单**: 改了被 systemd 执行的脚本却不同步 `scripts/systemd-scripts.json`,
     巡检 §13 立刻报 🔴 假警报。本脚本会自动 `--update` 并一起部署。

用法:
    python scripts/deploy_python.py vibedollar_v2/mcp_server.py            # 部署 + 重启 + 复核
    python scripts/deploy_python.py vibedollar_v2/pipeline/outreach_advice.py --restart mcp-server
    python scripts/deploy_python.py --check-only                          # 只比对线上 vs 仓库
    python scripts/deploy_python.py --check-only --scope scripts/ops        # 换比对范围

纪律 (脚本会自己检查并提醒):
    · 部署前**先提交** —— 否则线上会领先仓库, 下一次比对就报漂移;
    · 改了被 systemd 执行的脚本 → 刷新后的清单**必须同一次提交**;
    · 部署后脚本自证: 双端 md5 一致 + `check_systemd_scripts.py --check` 漂移 0。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
HOST = "vibedollar"                 # ~/.ssh/config 别名 → 业务机 43.160.214.151
REMOTE_ROOT = "/opt/vibedollar"
SCOPE = ["vibedollar_v2", "scripts/ops/fetch_inbound.py",
         "scripts/ops/export_runlog.py",
         # 2026-09-19 (任务③): 根树 pipeline/** 与根 ops/pg_backup.sh 此前**不在任何
         # 范围**里 → 内容漂移对 --check-only 完全不可见 (实测根树
         # pipeline/providers/arctic_shift_provider.py 仓库 c67ae5c1 ≠ 线上 c51e2e66)。
         # 根树 pipeline 是**运行期真源**: 业务机 sys.path 靠前时绝对包名 pipeline.*
         # 解析到它 (vibedollar_v2/** 与 scripts/** 成片 `from pipeline.config import`)。
         "pipeline", "ops/pg_backup.sh"]   # 默认比对范围 = 业务机该有的那部分 (其余归运维机)
# 改这些文件要重启哪个服务 (vibedollar_v2/pipeline/* 被 mcp-server 与 v3-backend 共用)
SERVICE_OF = {
    "vibedollar_v2/mcp_server.py": ["mcp-server"],
    "vibedollar_v2/v3_scheduler.py": ["v3-backend"],
    "vibedollar_v2/pipeline/": ["mcp-server", "v3-backend"],
}
# 仓库路径 → 线上路径 (默认同名)。运维采集脚本按 scripts/ops/README.md 归属表要落到
# /opt/vibedollar/ops/ (巡检 SSH 与 cron 调用的**确切路径**), 不是 scripts/ops/。
DEST_OVERRIDE = {
    "scripts/ops/ops_check.py": "ops/ops_check.py",
    "scripts/ops/mkt_check.py": "ops/mkt_check.py",
    # ⚠️ pg_backup.sh 在仓库里的真源是**根目录** `ops/pg_backup.sh` (identity 映射);
    # 这一条是历史路径, 保留只为兼容老调用 (该仓库路径本身不存在)。
    "scripts/ops/pg_backup.sh": "ops/pg_backup.sh",
    # 2026-09-15: 清单(live)里它的路径是 /opt/vibedollar/_pool_phase_supervisor.sh ——
    # 缺这条映射时 install 会去建 /opt/vibedollar/_tools/ (不存在) 并整体失败,
    # 而 systemd 执行的是**线上那份**, 于是"部署成功"却一行没生效。
    "_tools/pool_phase_supervisor.sh": "_pool_phase_supervisor.sh",
    # 2026-09-19 (反向漂移任务): 根目录被接力看守识别/执行的三个脚本 —— 仓库副本在
    # scripts/ (跟踪得到), 线上真身在根目录。缺这几条映射时 `deploy_python.py
    # scripts/c2_supervisor2.sh` 会落到 /opt/vibedollar/scripts/ (没人执行那份) →
    # "部署成功"却一行没生效 (与下面 _pool_phase_supervisor.sh 是同一个坑)。
    "scripts/c2_supervisor.sh": "_c2_supervisor.sh",
    "scripts/c2_supervisor2.sh": "_c2_supervisor2.sh",
    "scripts/start_pool_phase.sh": "_start_pool_phase.sh",
    # 2026-09-17: ops_check 的判定模块 (纯函数) —— 它与 ops_check.py **同目录**
    # (业务机 /opt/vibedollar/ops/), 缺这条映射会落到 scripts/ops/ → import 失败.
    "scripts/ops/store_alerts.py": "ops/store_alerts.py",
    # 2026-09-23 (owner "做成巡检"): 采集/养号巡检项 —— 被运维机 inspect.py 用 SSH 调用
    # (确切路径 /opt/vibedollar/ops/monitor_check.py), 缺这条映射时反向漂移会把它当"野文件"
    # (实测 §15: 🟡 ops/monitor_check.py 线上有/仓库无), 而且 deploy 会落到 scripts/ops/ 没人调。
    "scripts/ops/monitor_check.py": "ops/monitor_check.py",
}


# 反向漂移 (线上有/仓库无) 的**范围** —— 2026-09-19 owner 定调。
# 为什么需要: 本脚本的 --check-only 只做**正向**比对 (仓库→线上); "线上多出来的
# 文件"完全看不见 —— 实测业务机上躺着三个从未入库的 provider 文件
# (kevsosmooth/prowlo/anysearch), 这类漂移可以长期潜伏 (线上跑的是没进版本库的代码)。
# 这里把范围定成**单一真源**: check_systemd_scripts.py 用它生成"业务机应有文件"清单
# (systemd-scripts.json 的 expect 段), ops_check.py §15 用那份清单做反向比对。
# 2026-09-19 (任务③): 加上根树 pipeline 与根 ops —— 两者都是"线上有、此前不在范围"
# 的真源树 (pipeline 是运行期被绝对包名导入的那棵; ops/ 是业务机 cron 调用的采集脚本目录)。
REVERSE_REPO_DIRS = ("vibedollar_v2", "scripts", "pipeline", "ops")   # 仓库侧: 生成期望集时扫的目录
REVERSE_LIVE_DIRS = ("vibedollar_v2", "scripts", "ops", "pipeline")  # 线上侧: 反向扫的目录
# 仓库根目录里**业务机也有的**运行文件 (手工列 —— 与 ENTRIES 同一个"白名单式清单"思路)。
# ⚠️ 刻意不用 "*.py"/"*.sh" 通配: 仓库根目录还放着开发期/测试文件 (sync_nav.py /
#    test_resume_feature.py), 而 tests 会往根目录丢临时脚本 —— 实测 test_pool_phase_flags
#    的 `_tmp_budget_*.sh` 与 prepush 并发时让期望清单每次都不一样 → 第 10 项假红。
REVERSE_ROOT_FILES = ("internal_api.py", "mailer.py")
# ⚠️ `scripts/site-verify/` 是**本地**站点验证台: 它的 chrome-profile* 目录有 2,504 个
# 文件 (浏览器 profile), 从不上业务机 —— 不排除就会把期望清单从 ~240 条吹到 2,709 条
# (清单每业务机每小时读一次, 体积要压住), 且会让"这些路径"被误当成业务机应有的东西。
REVERSE_SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", "node_modules",
                     "site-verify"}


def reverse_scope_hit(rel: str) -> bool:
    """部署 rel 后, 反向期望清单**可能**变了 (新增/改名/删除) → 该一起刷新。"""
    return ("/" not in rel) or (rel.split("/", 1)[0] in REVERSE_REPO_DIRS)


def dest_of(rel: str) -> str:
    return DEST_OVERRIDE.get(rel, rel)


def dest_mode(rel: str) -> int:
    """线上安装权限 —— **shell 脚本必须可执行**。

    2026-09-19 事故 (备份静默): 本脚本原来一律 `install -m 644`, 而
    `ops/pg_backup.sh` 是被 cron **直接执行**的 (调用处没有 `bash ` 前缀) →
    09-17 部署后丢了 +x, rc=126 "Permission denied", 连第一行都没跑到,
    backup.log 两天零输出, 而它的内容 md5 与仓库逐字节相同 (所以内容漂移检查永远绿)。
    修法: .sh 一律 755 —— 直执行能跑, `bash x.sh` 也能跑, 没有副作用。
    """
    return 0o755 if rel.endswith(".sh") else 0o644


def lf_md5(data: bytes) -> str:
    return hashlib.md5(data.replace(b"\r\n", b"\n")).hexdigest()


def sh(cmd: list[str], timeout: int = 120) -> tuple[int, str]:
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()


def run_remote(cmd: str, timeout: int = 120, tries: int = 3) -> tuple[int, str]:
    """ssh 跑一条命令 (SSH 偶发超时 → 有限重试, 这是环境常态)。"""
    last = (1, "")
    for i in range(tries):
        rc, out = sh(["ssh", "-o", "ConnectTimeout=25", HOST, cmd], timeout=timeout)
        if rc == 0:
            return rc, out
        last = (rc, out)
        if i < tries - 1:
            time.sleep(8)
    return last


def push_file(local: pathlib.Path, remote_tmp: str, tries: int = 3) -> bool:
    for i in range(tries):
        rc, _ = sh(["scp", "-o", "ConnectTimeout=25", str(local), f"{HOST}:{remote_tmp}"])
        if rc == 0:
            return True
        if i < tries - 1:
            time.sleep(8)
    return False


def services_for(rel: str) -> list[str]:
    if rel in SERVICE_OF:
        return SERVICE_OF[rel]
    for prefix, svcs in SERVICE_OF.items():
        if prefix.endswith("/") and rel.startswith(prefix):
            return svcs
    return []


def check_only(scope: list[str]) -> int:
    """比对线上 vs 仓库 (LF 归一 md5), 范围默认整个 vibedollar_v2 + scripts/ops。"""
    files: list[str] = []
    for s in scope:
        p = ROOT / s
        if p.is_file():
            files.append(s)
        else:
            files += sorted(str(f.relative_to(ROOT)).replace("\\", "/")
                            for f in p.rglob("*.py") if "__pycache__" not in str(f))
    if not files:
        print("范围里没有文件")
        return 2
    # 2026-10-15: **必须分批** —— 原来把所有文件拼成**一条** ssh 命令, 实测本机 (Windows)
    #   在 ~8KB 处被截断: 30 个文件 (7,684 字符) OK, 40 个 (10,152 字符) 直接
    #   `unexpected EOF while looking for matching '"'` —— 47 个文件的 `vibedollar_v2`
    #   全量比对根本跑不了 (与引号转义无关, 已用最小用例证伪)。每批 20 个约 5KB, 稳。
    BATCH = 20
    live: dict[str, str] = {}
    missing: list[str] = []
    for i in range(0, len(files), BATCH):
        chunk = files[i:i + BATCH]
        remote = "; ".join(
            f'if [ -f "{dest_of(f)}" ]; then echo "OK {dest_of(f)} '
            f'$(tr -d "\\r" < "{dest_of(f)}" | md5sum | cut -d\\  -f1)"; '
            f'else echo "MISSING {dest_of(f)}"; fi' for f in chunk)
        rc, out = run_remote(f"cd {REMOTE_ROOT} && {remote}", timeout=180)
        if rc != 0:
            print(f"读取线上失败 (第 {i // BATCH + 1} 批, {len(chunk)} 个文件): {out[:200]}")
            return 1
        for ln in out.splitlines():
            parts = ln.split()
            if len(parts) >= 3 and parts[0] == "OK":
                live[parts[1]] = parts[2]
            elif len(parts) >= 2 and parts[0] == "MISSING":
                missing.append(parts[1])
    drift, ok = [], 0
    for f in files:
        want = lf_md5((ROOT / f).read_bytes())
        got = live.get(dest_of(f))
        if got is None:
            continue
        if got == want:
            ok += 1
        else:
            drift.append(f)
    print(f"比对 {len(files)} 个文件: 一致 {ok} / 漂移 {len(drift)} / 线上缺失 {len(missing)}")
    for f in drift:
        print(f"  🔴 漂移: {f}")
    for f in missing:
        print(f"  🟡 线上缺失: {f}")
    print("  范围: " + ", ".join(scope))
    return 1 if (drift or missing) else 0


def _svc_ports(svcs: list[str]) -> dict:
    """从 systemd unit 的 ExecStart 里取每个服务的 --port (没有就不查)。"""
    out_map: dict = {}
    if not svcs:
        return out_map
    # 一个 unit 一个 unit 问 (2026-09-23 实测: systemctl show 的 ExecStart 里**不带 unit 名**,
    #   拼在一起查根本对不上号 —— 第一版就是这么写的, 结果 _svc_ports 返回空、检查被静默跳过)。
    for svc in svcs:
        rc, out = run_remote("systemctl show -p ExecStart --value " + svc, timeout=40)
        m = re.search(r"--port\s+(\d+)", out or "")
        if m:
            out_map[svc] = m.group(1)
    return out_map


def _svc_pids(svcs: list[str]) -> dict:
    """取每个 unit 的 MainPID —— 用来证明"起来的是**新实例**"。

    2026-10-15 事故: 部署 `mcp_server.py` 时老进程卡在 uvicorn 的
    `Waiting for application shutdown`，**一直占着 127.0.0.1:8769 直到 90s 超时被 SIGKILL**。
    于是"端口在听"检查在 18:38:2x 立刻通过 —— 而那一刻 cloudflared 已经在
    `connection refused`（公网真实请求失败）。**端口在听 ≠ 服务可用**，只认端口就是假绿。
    所以现在必须同时证明: ① 端口在听 ② MainPID 换了 ③ MCP `initialize` 真握手成功。
    """
    out_map: dict = {}
    for svc in svcs or []:
        rc, out = run_remote("systemctl show -p MainPID --value " + svc, timeout=40)
        out_map[svc] = (out or "").strip().split()[0] if (out or "").strip() else ""
    return out_map


# ══ 2026-10-15 (方案 C): 不停机部署 —— SO_REUSEPORT 保活实例 ══════════════════
# 思路: unit 的 ExecStart 带 `--reuse-port` ⇒ 同端口可并存两个实例。
#   部署时**先起一个"保活实例"(transient unit, 同一份 ExecStart)** → 等它就绪 →
#   再 `systemctl restart` 主 unit (其间保活实例一直在服务 → **零中断**) →
#   等主 unit 就绪 → 停保活实例。
# ⚠️ 为什么读 unit 的 ExecStart 而不是在脚本里另抄一份: 抄一份必然漂移
#   (历史教训: `deploy/mcp-server.service` 与线上就漂过 —— 线上多一个 VIBEDOLLAR_DB)。
def _exec_start_argv(svc: str) -> list[str]:
    """从 unit 取真实 argv (systemd 输出形如 `{ path=… ; argv[]=… ; … }`)。"""
    rc, out = run_remote("systemctl show -p ExecStart --value " + svc, timeout=40)
    m = re.search(r"argv\[\]=(.*?)\s*;\s*(?:ignore_errors|pid=|start_time|$)",
                  out or "", re.S)
    return m.group(1).split() if m else []


def _merged_env(svc: str) -> str:
    """unit 合并后的 Environment (含 drop-in), 原样透传给保活实例。"""
    rc, out = run_remote("systemctl show -p Environment --value " + svc, timeout=40)
    return " ".join((out or "").split())


def _port_owner_pids(port: str) -> set:
    """谁在监听该端口 (用 pid 证明"新实例真的绑上了")。

    ⚠️ 保活实例在跑时, **只打握手会假绿** —— 新实例 bind 失败也照样 200 (保活答的)。
    所以必须核对 **MainPID 出现在端口属主里**。
    """
    rc, out = run_remote("sudo ss -ltnp 2>/dev/null | grep ':%s '" % port, timeout=40)
    return set(re.findall(r"pid=(\d+)", out or ""))


def _start_keepserve(svc: str) -> str:
    """起一个保活实例 (transient unit, 同端口 + SO_REUSEPORT)。失败返回 ""。"""
    argv = _exec_start_argv(svc)
    if not argv or "--reuse-port" not in argv:
        print("   ℹ️ %s 的 ExecStart 无 --reuse-port → 退回普通重启(有停机)" % svc)
        return ""
    name = "mcp-keepsv-%d" % int(time.time())
    props = [
        "sudo", "systemd-run", "--unit=" + name, "--collect",
        "--property=EnvironmentFile=/opt/vibedollar/.env",
        "--property=WorkingDirectory=/opt/vibedollar",
        "--property=User=ubuntu", "--property=Group=ubuntu",
        "--property=TimeoutStopSec=15", "--property=Restart=no",
    ]
    env = _merged_env(svc)
    if env:
        props.append("--property=Environment=" + env)
    cmd = " ".join("'" + p + "'" for p in props) + " " + " ".join(argv)
    rc, out = run_remote(cmd, timeout=90)
    rc2, st = run_remote("systemctl is-active " + name, timeout=40)
    if (st or "").strip() != "active":
        print("   ⚠️ 保活实例没起来 (rc=%s) → %s" % (rc, (out or "")[:120].replace("\n", " ")))
        run_remote("sudo systemctl reset-failed " + name, timeout=40)
        return ""
    print("   ⏸ 保活实例已起: %s (同端口, SO_REUSEPORT) — 期间不中断" % name)
    return name


def _stop_keepserve(name: str) -> None:
    """停保活实例。2026-10-19 P0: 原来**不看返回码** —— stop 失败也静默通过，
    于是实例一直活着并在同端口分流请求（00:05 那个活了 15 小时才发现）。"""
    if not name:
        return
    rc, out = run_remote("sudo systemctl stop " + name, timeout=180)
    if rc == 0:
        return
    print("   ⚠️ 停保活实例失败 (rc=%s): %s —— 重试" % (rc, (out or "")[:100].replace("\n", " ")))
    rc2, out2 = run_remote("sudo systemctl kill " + name + " 2>/dev/null; "
                           "sudo systemctl stop " + name, timeout=180)
    if rc2 != 0:
        print("   ❌ 保活实例 %s 仍未被停 (rc=%s): %s" % (name, rc2, (out2 or "")[:100]))
        print("      它此刻仍在同一端口上按 SO_REUSEPORT 分流请求 —— 必须手工停掉")


def _sweep_stale_keepserve() -> int:
    """把所有残留的 mcp-keepsv-* 停掉（不管是不是本次起的）。

    2026-10-19 P0 事故：00:05 那次部署起的实例一直活到 15:45，与主 unit 同时
    监听 8769（SO_REUSEPORT）→ 约一半 MCP 请求由旧代码处理；而部署自证只验
    "端口在服务"，完全看不出来。只停"本次起的"不足以自愈，必须扫全量。
    """
    rc, out = run_remote(
        "systemctl list-units 'mcp-keepsv-*' --all --no-legend --plain 2>/dev/null "
        "| awk '{print $1}'", timeout=60)
    names = [n for n in (out or "").split() if n.startswith("mcp-keepsv-")]
    for n in names:
        run_remote("sudo systemctl stop " + n, timeout=120)
        run_remote("sudo systemctl reset-failed " + n, timeout=60)
    if names:
        print("   🧹 清掉 %d 个残留保活实例: %s" % (len(names), ", ".join(names)))
    return len(names)


def _verify_single_listener(ports: dict) -> list:
    """重启完成 + 停保活之后，每个端口必须只有 1 个监听进程。

    多于 1 个 = 有残留实例在分流（SO_REUSEPORT 允许多进程绑同端口），
    请求会随机打到旧代码 —— 这是 00:05 事故的直接检测点。
    """
    bad = []
    for svc, port in (ports or {}).items():
        pids = _port_owner_pids(port)
        if len(pids) > 1:
            bad.append("%s:%s 有 %d 个监听进程 %s" % (svc, port, len(pids), sorted(pids)))
    return bad


# MCP 真握手探针 (2026-10-15 A): 200 + 响应体里出现 serverInfo 才算"真在服务"。
# ⚠️ 两条踩过的坑，别再犯:
#   1) 探针串含 `%{http_code}` —— 拼串必须用 **+** 或 .format()，**绝不能用 % 格式化**
#      （`%{http_code}` 会被 Python 当格式符，实测直接 ValueError）。
#   2) payload **必须**用 json.dumps 生成。第一版手写拼接漏了一个引号
#      （`"capabilities":{},clientInfo` —— 少了 `"`），远端 JSON 非法 → curl 恒返
#      **400**，探针把"服务其实 8 秒就绪"误报成"未就绪"。
_MCP_PAYLOAD = json.dumps({
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2024-11-05", "capabilities": {},
               "clientInfo": {"name": "deploy-probe", "version": "1.0"}},
}, separators=(",", ":"))


def _probe_cmd(port: str, tries: int = 30) -> str:
    """远端就绪探针: 轮询"端口在听 **且** MCP initialize 真返回 200+serverInfo"。

    ⚠️ 三条踩过的坑，别再犯:
      1) `%{http_code}` 不能走 Python 的 % 格式化 (拼串必须用 +)。
      2) payload 必须 json.dumps (手写拼接漏过引号 → 恒 400)。
      3) 无论成败**都 exit 0**，只用 stdout 标记 —— `run_remote` 对非零 rc 会重试 3 次，
         探针自己的超时若也非零退出，会被放大成 **3 倍等待** (实测白等 229 秒)。
    ⚠️ 计时**必须在远端** (`PROBE_MS=`) —— 本机计时会把 SSH 往返算成停机
      (实测真的只停了 3 秒, 本机却报 41 秒), 那种"每次都误报"的告警等于噪声。
    """
    out = "/tmp/_dep_probe_" + port + ".out"
    return (
        "p0=$(date +%s%3N); ok=0; for i in $(seq 1 " + str(tries) + "); do "
        "if ss -ltn 2>/dev/null | grep -q ':" + port + " '; then "
        "code=$(curl -s -m 8 -o " + out + " -w '%{http_code}' "
        "-X POST http://127.0.0.1:" + port + "/mcp "
        "-H 'Content-Type: application/json' "
        "-H 'Accept: application/json, text/event-stream' "
        "-d '" + _MCP_PAYLOAD + "'); "
        "if [ \"$code\" = \"200\" ] && grep -q serverInfo " + out + "; then "
        "p1=$(date +%s%3N); echo PROBE_READY; echo PROBE_MS=$((p1-p0)); ok=1; break; fi; "
        "echo PROBE_WAIT code=$code; "
        "fi; sleep 2; done; "
        "if [ \"$ok\" = \"0\" ]; then p1=$(date +%s%3N); echo PROBE_TIMEOUT; "
        "echo PROBE_MS=$((p1-p0)); fi; "
        "rm -f " + out + "; exit 0"
    )


def _wait_ready(svcs: list[str], ports: dict, pids_before: dict,
                warn_s: int = 30) -> tuple[bool, list[str]]:
    """等服务真就绪。返回 (是否成功, 问题列表)。

    判定 = ① 有 --port 的服务: 端口在听 + MCP 握手 200/serverInfo
           ② 无端口但属 systemd 的服务: is-active
           ③ **所有**服务: MainPID 必须与重启前不同 (否则可能还在跑旧实例)
    计时在**远端**做 (见 _probe_cmd 的说明), 时间由调用方累加。
    """
    problems: list[str] = []
    global _PROBE_MS
    _PROBE_MS = 0
    for svc, pt in (ports or {}).items():
        rc, out = run_remote(_probe_cmd(pt), timeout=180)
        m = re.search(r"PROBE_MS=(\d+)", out or "")
        if m:
            _PROBE_MS += int(m.group(1))
        if "PROBE_READY" in (out or ""):
            print("   ✅ %s 端口 %s **真在服务** (MCP initialize 200 + serverInfo, 就绪耗时 %s)"
                  % (svc, pt, _fmt_ms(int(m.group(1)) if m else 0)))
        else:
            print("   ❌ %s 端口 %s 在 60s 内未就绪 (MCP 握手失败) —— 对外此刻是 502。"
                  " journalctl -u %s -n 50" % (svc, pt, svc))
            problems.append(svc)
    # 无端口的服务 (调度器之类) 只看 is-active
    for svc in [s for s in svcs if s not in (ports or {})]:
        rc, out = run_remote("systemctl is-active " + svc, timeout=40)
        state = (out or "").strip().split()[0] if (out or "").strip() else ""
        print("   %s %s (无 --port, 按 is-active 判)" % ("✅" if state == "active" else "❌", svc))
        if state != "active":
            problems.append(svc)
    # ③ 新实例证明
    pids_after = _svc_pids(svcs)
    for svc in svcs:
        a, b = (pids_before or {}).get(svc, ""), pids_after.get(svc, "")
        if a and b and a == b:
            print("   ❌ %s MainPID 未变 (%s) —— 可能仍是**重启前的旧实例**, 旧代码还在跑" % (svc, a))
            problems.append(svc)
            continue
        if not b or b == "0":
            print("   ❌ %s MainPID 为空/0 —— 进程没起来" % svc)
            problems.append(svc)
            continue
        print("   ✅ %s 新实例 (MainPID %s → %s)" % (svc, a or "?", b))
        # ④ 端口属主必须**包含**新 MainPID —— 保活实例在跑时, 只打握手会假绿
        #    (新实例 bind 失败也照样 200, 因为保活实例在答)。
        pt = (ports or {}).get(svc)
        if pt:
            owners = _port_owner_pids(pt)
            if b not in owners:
                print("   ❌ %s MainPID %s **不在端口 %s 的属主里** (%s) —— 新实例没绑上, "
                      "现在答的是别的实例" % (svc, b, pt, ",".join(sorted(owners)) or "无"))
                problems.append(svc)
            else:
                print("   ✅ %s 确在监听 127.0.0.1:%s (属主含 %s)" % (svc, pt, b))
    return (not problems), problems


_PROBE_MS = 0


def _fmt_ms(ms: int) -> str:
    """毫秒 → "1.2s"。用毫秒是因为**秒级取整会把 2 秒的真停机报成 0 秒**(实测踩过)。"""
    return "%.1fs" % (ms / 1000.0)


def deploy(files: list[str], restart: list[str] | None) -> int:
    staged: dict[str, bytes] = {}
    for rel in files:
        p = ROOT / rel
        if not p.is_file():
            print(f"❌ 文件不存在: {rel}")
            return 2
        raw = p.read_bytes()
        lf = raw.replace(b"\r\n", b"\n")
        if raw != lf:
            crlf = raw.count(b"\r\n")
            print(f"   {rel}: 工作区是 CRLF ({crlf} 行) → 已 LF 归一后上传")
        state = sh(["git", "status", "--porcelain", "--", rel])[1].strip()
        if state.startswith("??"):
            print(f"   {rel}: 未纳入 git (按约定不提交) — 仅部署, 无提交负担")
        elif state:
            print(f"⚠️  {rel} 有未提交改动 —— 线上会领先仓库, **请部署后立刻提交**")
        staged[rel] = lf
        print(f"   {rel}  lf_md5={lf_md5(lf)}  bytes={len(lf)}")

    tmpdir = pathlib.Path(os.environ.get("TEMP", "/tmp")) / f"vibedeploy_{int(time.time())}"
    tmpdir.mkdir(parents=True, exist_ok=True)
    for rel, data in staged.items():
        (tmpdir / pathlib.Path(rel).name).write_bytes(data)
        if not push_file(tmpdir / pathlib.Path(rel).name,
                         f"/tmp/{(pathlib.Path(rel).name)}.new"):
            print(f"❌ 上传失败: {rel} (SSH 不通就重试或稍后再来)")
            return 1

    ts = time.strftime("%Y%m%d_%H%M%S")
    cmds = [f"cd {REMOTE_ROOT}", f"mkdir -p backup/deploy_{ts}"]
    for rel in staged:
        dst_rel = dest_of(rel)
        if dst_rel != rel:
            print(f"   {rel} → 线上 {dst_rel} (按归属表改路径)")
        cmds.append(f'mkdir -p "$(dirname "backup/deploy_{ts}/{dst_rel}")"')
        cmds.append(f'cp -a "{dst_rel}" "backup/deploy_{ts}/{dst_rel}" 2>/dev/null || true')
        _m = oct(dest_mode(rel))[2:]
        cmds.append(f'install -m {_m} "/tmp/{pathlib.Path(rel).name}.new" "{dst_rel}"')
        if dest_mode(rel) != 0o644:
            print(f"   {rel} → 线上 {oct(dest_mode(rel))[2:]} (shell 脚本需可执行位)")
    # 2026-09-15: 顺手删掉上传中转文件 —— 它们不被任何东西消费, 却会在 /tmp 里
    # 一直堆积(内容与部署文件相同)。不在这里删, 就得每次手工清 /tmp。
    if staged:
        cmds.append("rm -f " + " ".join(
            f'"/tmp/{pathlib.Path(rel).name}.new"' for rel in staged))
    rc, out = run_remote(" && ".join(cmds), timeout=180)
    if rc != 0:
        print(f"❌ 远端安装失败: {out[:300]}")
        return 1
    print(f"   已安装 {len(staged)} 个文件 (旧版备份 backup/deploy_{ts}/)")

    # 清单: 只要有文件属于 systemd/cron 清单 **或** 落在反向漂移范围里, 就本地刷新
    # + 一起部署。
    # 2026-09-19: 原来只看 `staged & entries` —— 部署一个**新增的** vibedollar_v2
    # 文件时清单不刷 → 业务机上的 expect 段缺这条 → §15 报假 🟡 (与 §13 那次
    # "清单停在旧提交" 的假 🔴 是同一个坑)。范围判定用**前缀**而不是集合成员,
    # 正是因为"新文件此刻还没进清单"。
    manifest = ROOT / "scripts" / "systemd-scripts.json"
    try:
        import json
        entries = {e["repo"] for e in
                   json.loads(manifest.read_text(encoding="utf-8")).get("entries", [])}
    except Exception:  # noqa: BLE001
        entries = set()
    touched = sorted(set(staged) & entries)
    scope_hit = sorted([f for f in staged if reverse_scope_hit(f)])
    if touched or scope_hit:
        rc, out = sh([sys.executable, str(ROOT / "scripts" / "check_systemd_scripts.py"),
                      "--update"], timeout=60)
        _why = (", ".join(touched) + " 在清单内") if touched else (
            ", ".join(scope_hit[:3]) + " 在反向范围内")
        print("   清单刷新 (" + _why + ") — **记得和代码同一次提交**")
        if push_file(manifest, "/tmp/systemd-scripts.json.new"):
            # 2026-09-15: 末尾顺手删中转文件 —— 否则 /tmp 里会一直躺一个
            # systemd-scripts.json.new(正文与部署文件相同), 清完 /tmp 又会自己长回来。
            run_remote(f"cd {REMOTE_ROOT} && cp -a scripts/systemd-scripts.json "
                       f"backup/deploy_{ts}/systemd-scripts.json 2>/dev/null || true; "
                       f"install -m 644 /tmp/systemd-scripts.json.new scripts/systemd-scripts.json; "
                       f"rm -f /tmp/systemd-scripts.json.new",
                       timeout=60)
            print("   清单已同步到业务机")
        else:
            print("   ⚠️ 清单上传失败 — 业务机仍是旧清单, §13 会报漂移")

    svcs = sorted(set(restart if restart is not None
                      else [s for f in staged for s in services_for(f)]))
    if svcs:
        # 重启前的 MainPID —— 用来在就绪判定里证明"起来的是新实例"(见 _svc_pids 注释)
        pids_before = _svc_pids(svcs)
        ports = _svc_ports(svcs)
        # ── ① 保活实例 (方案 C): 先起一个同端口的临时实例顶着, 再重启主 unit ──
        #    只有当 unit 的 ExecStart 带 `--reuse-port` 才可能同端口并存; 起不来就退回
        #    普通重启 (有停机, 但绝不比改动前差)。
        keep = ""
        for svc in svcs:
            if svc in ports:
                keep = _start_keepserve(svc)
                if keep:
                    rc, out = run_remote(_probe_cmd(ports[svc], tries=20), timeout=180)
                    if "PROBE_READY" not in (out or ""):
                        print("   ⚠️ 保活实例 40s 内未就绪 → 停掉它, 退回普通重启(有停机)")
                        _stop_keepserve(keep)
                        keep = ""
                    else:
                        print("   ✅ 保活实例已在服务 (MCP 握手 200) —— 接下来重启主 unit 不会中断")
                break   # 只对第一个带端口的服务做 (本脚本一次只重启一个 HTTP 服务)
        # ⚠️ 计时在**远端**做: `systemctl restart` 本机往返含 SSH 延迟 (实测本次真停 3 秒,
        #   本机口算却成了 41 秒) —— 本机计时的告警每次都会误报, 等于没告警。
        rc, out = run_remote(
            "r0=$(date +%s%3N); sudo systemctl restart " + " ".join(svcs) +
            "; rc=$?; r1=$(date +%s%3N); echo RESTART_RC=$rc RESTART_MS=$((r1-r0))",
            timeout=300)
        m_rs = re.search(r"RESTART_MS=(\d+)", out or "")
        restart_ms = int(m_rs.group(1)) if m_rs else -1
        print(f"   重启: {' '.join(svcs)} (rc={rc}, 远端耗时 {_fmt_ms(max(restart_ms, 0))})")
        if rc != 0:
            print("   ⚠️ systemctl restart 非零退出 —— 继续做就绪判定, 结果以下面为准")
        # 2026-10-15 A: 就绪判定 = 端口在听 + MCP 真握手 + MainPID 换了 + **新 PID 是端口属主**。
        #   旧版只查 `ss` → 老进程占着端口时**立刻假绿**(实测把一次 95s 线上中断盖住)。
        ok, problems = _wait_ready(svcs, ports, pids_before)
        _stop_keepserve(keep)
        # 2026-10-19 P0: 不止停本次的 —— 历史遗留的 keepsv 会让请求打到旧代码
        _sweep_stale_keepserve()
        _dup = _verify_single_listener(ports)
        if _dup:
            print("   ❌ 端口上有多个监听实例 (SO_REUSEPORT 分流，请求会打到旧代码):")
            for _d in _dup:
                print("      " + _d)
            ok = False
            problems = list(problems or []) + _dup
        if keep:
            print("   停机时长: **对外 ≈0** —— 主 unit 重启耗时 %s, 期间由保活实例 %s 服务"
                  % (_fmt_ms(max(restart_ms, 0)), keep))
        else:
            downtime_ms = (max(restart_ms, 0)) + _PROBE_MS
            print("   停机时长: 约 %s (远端重启 %s + 真就绪探测 %s; "
                  "**不含** SSH 往返)" % (_fmt_ms(downtime_ms), _fmt_ms(max(restart_ms, 0)),
                                        _fmt_ms(_PROBE_MS)))
            if downtime_ms > 30000:
                print("   🟡 **停机 %s > 30s** —— 对外这一段时间是 502。"
                      " 若常是 90s 量级, 说明服务在等 TimeoutStopSec 被 SIGKILL "
                      "(见 deploy/mcp-server.service 的 TimeoutStopSec)。" % _fmt_ms(downtime_ms))
        if not ok:
            print("   ❌ 重启后服务未真就绪: %s —— 立刻看 journalctl -u %s -n 50"
                  % (", ".join(problems), problems[0] if problems else "?"))
            return 1
    elif restart is not None:
        # 2026-09-15: 原先把 --no-restart 也报成"未匹配到服务映射" —— 会让人
        # 以为映射表缺项 (映射表其实是全的), 进而漏掉"服务仍在跑旧代码"这件事。
        print("   (按 --no-restart 跳过重启 —— 文件已落盘, 但服务**仍在跑旧代码**, "
              "记得自己重启)")
    else:
        print("   (未匹配到服务映射, 未重启 —— 需要的话加 --restart <服务名>)")

    print("\n=== 自证 ===")
    pairs = [(rel, dest_of(rel)) for rel in staged]
    by_dst = {d: rel for rel, d in pairs}
    rc, out = run_remote(
        "cd " + REMOTE_ROOT + " && " +
        "; ".join(f'echo "{d} $(tr -d "\\r" < "{d}" | md5sum | cut -d\\  -f1) '
                  f'$(test -x "{d}" && echo x || echo -)"'
                  for _, d in pairs), timeout=120)
    bad: list[str] = []
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) >= 2 and parts[0] in by_dst:
            want = lf_md5(staged[by_dst[parts[0]]])
            same = parts[1] == want
            _needexec = dest_mode(by_dst[parts[0]]) == 0o755
            _gotexec = len(parts) >= 3 and parts[2] == "x"
            if not same or (_needexec and not _gotexec):
                bad.append(parts[0])
            _tag = "" if (same and (not _needexec or _gotexec)) else (
                " (丢了可执行位!)" if same else "")
            print(f"   {'✅' if same and (not _needexec or _gotexec) else '❌'} "
                  f"{parts[0]}  线上={parts[1][:12]} 仓库={want[:12]}"
                  f" mode_x={'x' if _gotexec else '-'}{_tag}")
    rc2, out2 = run_remote(f"cd {REMOTE_ROOT} && /opt/vibedollar/venv/bin/python "
                           f"scripts/check_systemd_scripts.py --check", timeout=120)
    print("   " + out2.replace("\n", "\n   "))
    return 1 if (bad or rc2 != 0) else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Python/脚本变更的规范部署 (LF 归一 + 清单 + 重启 + 自证)")
    ap.add_argument("files", nargs="*", help="仓库相对路径")
    ap.add_argument("--restart", default=None, help="逗号分隔的服务名 (默认按文件自动判定)")
    ap.add_argument("--no-restart", action="store_true", help="不重启")
    ap.add_argument("--check-only", action="store_true", help="只比对线上 vs 仓库, 不部署")
    ap.add_argument("--scope", default="", help="--check-only 的范围 (默认 vibedollar_v2 + scripts/ops)")
    a = ap.parse_args()
    if a.check_only:
        scope = [s.strip() for s in a.scope.split(",") if s.strip()] or SCOPE
        return check_only(scope)
    if not a.files:
        print("用法: python scripts/deploy_python.py <仓库相对路径> [...]  (或 --check-only)")
        return 2
    print(f"=== 部署 {len(a.files)} 个文件 → {HOST}:{REMOTE_ROOT} ===")
    restart = [] if a.no_restart else (
        [s.strip() for s in a.restart.split(",") if s.strip()] if a.restart else None)
    return deploy([f.replace("\\", "/") for f in a.files], restart)


if __name__ == "__main__":
    sys.exit(main())
