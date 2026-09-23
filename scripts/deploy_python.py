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
    remote = "; ".join(
        f'if [ -f "{dest_of(f)}" ]; then echo "OK {dest_of(f)} '
        f'$(tr -d "\\r" < "{dest_of(f)}" | md5sum | cut -d\\  -f1)"; '
        f'else echo "MISSING {dest_of(f)}"; fi' for f in files)
    rc, out = run_remote(f"cd {REMOTE_ROOT} && {remote}", timeout=180)
    if rc != 0:
        print(f"读取线上失败: {out[:200]}")
        return 1
    live: dict[str, str] = {}
    missing: list[str] = []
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
        rc, out = run_remote("sudo systemctl restart " + " ".join(svcs), timeout=120)
        print(f"   重启: {' '.join(svcs)} (rc={rc})")
        time.sleep(3)
        rc, out = run_remote("systemctl is-active " + " ".join(svcs), timeout=60)
        print(f"   状态: {' '.join(out.split())}")
        if "inactive" in out or "failed" in out:
            print("❌ 服务没起来 — 立刻看 journalctl")
            return 1
        # 2026-09-23 事故 (§3.27): `systemctl is-active` **只说明进程在, 不代表在服务** ——
        #   实测一次部署连着重启两次, 第二次启动卡在"绑定端口"之前, is-active 仍报 active,
        #   而 cloudflared → 127.0.0.1:8769 已经是 **502** (MCP 全站不可用约 7 分钟, 靠
        #   我手动发现)。所以这里**必须等端口真的在听**: 从 unit 的 ExecStart 取 --port,
        #   逐个服务轮询 ss; 超时 = 部署失败 (非零退出), 别让"✅ 部署完成"盖住一次线上中断。
        for svc, pt in _svc_ports(svcs).items():
            # 注意: 用 if/then/fi 而不是 { ...; } —— 后者要写 {{ }} 做 % 转义, 实测容易漏掉
            #   (第一版就漏了, bash 报 "{{: command not found", 检查静默失效)。
            wait = ("for i in $(seq 1 20); do if ss -ltn 2>/dev/null | grep -q ':%s '; then "
                    "echo LISTEN_OK; exit 0; fi; sleep 2; done; echo LISTEN_TIMEOUT; exit 3" % pt)
            rc, out = run_remote(wait, timeout=120)
            if "LISTEN_OK" in (out or ""):
                print(f"   ✅ {svc} 端口 {pt} 在听")
            else:
                print(f"   ❌ {svc} 重启后 40s 内**没在监听** (端口 {pt}) —— MCP/接口此刻对外是 502。"
                      f" journalctl -u {svc} -n 50")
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
