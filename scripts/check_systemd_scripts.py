#!/usr/bin/env python3
"""systemd/cron 直接执行的脚本 ↔ 仓库 一致性 (2026-09-13 owner 定调 ③)。

**事故背景**：`_pool_phase_supervisor.sh` 被 systemd 直接执行 (`pool-phase` 服务)，
却**从未入库** → 2026-09-13 我拿仓库里的旧版 (3 阶段 C2→P1→P2) 覆盖了线上真身
(**5 阶段** C2→C6→C2'→P1→P2，含 500–5,000 区间枚举 + 新行体检) —— 等于删掉两个
阶段，靠备份才发现。`ops_check.py` §12「运维脚本归属卫生」只覆盖
`/opt/vibedollar/ops` 与 `scripts/ops`，**根目录被 systemd 执行的脚本不在其内**
→ 漂移无人发现。

**2026-09-14 追加事故 (假警报)**：清单是"期望值"的**唯一来源** —— 我改了
`mcp_server.py` / `v3_scheduler.py` 却忘了 `--update`，巡检 §13 便把这两条报成
"线上 ≠ 仓库"；实际线上与 `HEAD` blob 的 LF 归一 md5 **逐字节相同**，真凶只是
清单停在旧提交。所以：**改了被 systemd/cron 执行的脚本，必须在同一次提交里
刷新清单**。`scripts/prepush_check.py` 第 10 项已把这条变成推前门禁。

**本工具**：维护清单 `scripts/systemd-scripts.json` = 每个"被 systemd/cron 直接
执行的脚本"的 `{live 路径, 仓库路径, 仓库内容 md5 (LF 归一)}`；`--check` 在业务机
比对线上文件 → **md5 不一致 / 文件缺失 / 清单外的 systemd 执行路径** = 漂移。
（2026-09-24 追加范围：业务机上那份**客户侧 skill 包** `publish/vibedollar-skill/SKILL*.md`
也纳入 md5 比对 —— 它不是"被执行的脚本", 但同样会**静默腐坏**：实测腐了两天无人报警。）
ops_check.py §13 会消费同一份清单 (每小时巡检自动报)。

**2026-09-19 (反向漂移)**：上面的 entries 是**正向**比对的期望值；清单现在还多带一段
`expect`（`{dirs, files}` = 业务机**应有文件**的 live 相对路径，范围/映射复用
`deploy_python.py` 的 `REVERSE_*` + `dest_of`），供 `ops_check.py` §15 做**反向**比对
（线上有 / 仓库无 / 不在白名单 → 🟡）。两段都由 `--update` 一起生成，也一起被第 10 项
推前门禁盯着 —— **改了业务机该有的文件，同一次提交里刷新清单**。

用法：
  python scripts/check_systemd_scripts.py --update     # 改完脚本后刷新清单 (需提交)
  python scripts/check_systemd_scripts.py --check      # 线上比对 (业务机)
  python scripts/check_systemd_scripts.py --list
"""
import argparse
import hashlib
import json
import os
import stat
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(REPO, "scripts", "systemd-scripts.json")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# 路径映射与"反向范围"的**单一真源**在 deploy_python.py (它是部署范围的定义者) ——
# 在这里再写一份必然分叉 (本仓库反复踩过的坑)。
from deploy_python import (  # noqa: E402
    REVERSE_LIVE_DIRS, REVERSE_REPO_DIRS, REVERSE_ROOT_FILES, REVERSE_SKIP_DIRS, dest_of)

# 被 systemd 服务 / 接力看守 / cron **直接执行**的脚本 (live 路径 → 仓库相对路径)。
# 为什么手工列而不是全自动扫描: systemd 单元里 ExecStart 可能是
# `python -m 模块` / `uvicorn 模块:app` (无脚本路径), 自动推断易漏易错;
# 这里是**白名单式**清单 —— 新增一个被 systemd 执行的脚本时, 在 --update 前
# 先加到这里, 否则 §13 会把它报成"清单外漂移"。
ENTRIES = [
    # 服务入口
    ("/opt/vibedollar/_pool_phase_supervisor.sh", "_tools/pool_phase_supervisor.sh"),
    ("/opt/vibedollar/vibedollar_v2/mcp_server.py", "vibedollar_v2/mcp_server.py"),
    ("/opt/vibedollar/vibedollar_v2/v3_scheduler.py", "vibedollar_v2/v3_scheduler.py"),
    ("/opt/vibedollar/scripts/ops_server.py", "scripts/ops_server.py"),
    # 接力看守调用的脚本 (子进程直执行)
    ("/opt/vibedollar/scripts/sub_catalog.py", "scripts/sub_catalog.py"),
    ("/opt/vibedollar/scripts/backfill_sub_catalog.py", "scripts/backfill_sub_catalog.py"),
    ("/opt/vibedollar/scripts/shallow_pool_sweep.py", "scripts/shallow_pool_sweep.py"),
    # 2026-09-18 阶段6 (rules 补齐腿) 新增的两条子进程 —— 不登记就进不了漂移比对,
    # 而它们正是"新 sub 自动补 rules"的实现本体 (静默漂移 = owner 那条腿白加)。
    ("/opt/vibedollar/scripts/fetch_sub_rules.py", "scripts/fetch_sub_rules.py"),
    ("/opt/vibedollar/scripts/merge_sub_rules.py", "scripts/merge_sub_rules.py"),
    ("/opt/vibedollar/vibedollar_v2/pipeline/sub_rules.py",
     "vibedollar_v2/pipeline/sub_rules.py"),
    # cron 直执行 (归运维机 §12 白名单的也一并纳 md5 比对)
    ("/opt/vibedollar/ops/ops_check.py", "scripts/ops/ops_check.py"),
    ("/opt/vibedollar/ops/mkt_check.py", "scripts/ops/mkt_check.py"),
    ("/opt/vibedollar/ops/pg_backup.sh", "scripts/ops/pg_backup.sh"),
    # 2026-10-21: 原映射写的是 "ops/pg_backup.sh"（仓库根），但同目录的 .py 全在
    #   scripts/ops/ —— 仓库根根本没有 ops/，该条一直报"仓库里不存在"。统一到 scripts/ops/。
    # 2026-09-19 (反向漂移任务): ops_check 的**判定模块**。它一直被 deploy_python
    # 按 DEST_OVERRIDE 落到 ops/ 部署, 却不在清单里 → 内容无 md5 比对 (§13 看不见它),
    # 反向检查也会把它当成"线上多出来的文件"。纯函数判定模块静默漂移 = 判级口径分裂。
    ("/opt/vibedollar/ops/store_alerts.py", "scripts/ops/store_alerts.py"),
    # 2026-09-19 (反向漂移任务): 接力看守 c2_alive() 按**精确命令行**识别/启动的根目录
    # 脚本。它们**从未入库**(仓库只有 _tools/ 下的同内容副本), 于是内容无人比对 ——
    # 实测线上 _c2_supervisor2.sh 已被 _tools/c2_speedup.sh sed 成 --min-interval 2.5,
    # 而仓库那份还停在 3.6 → 任何人按仓库路径回滚都会**静默改掉生产节奏**。
    # (仓库侧真源 = **scripts/ 下的同名去下划线副本** —— 与 scripts/pool_phase_supervisor.sh
    #  同一模式。⚠️ 刻意不用 _tools/ 下的那份: _tools/ 是开发机上的**未跟踪**草稿目录
    #  (git ls-files 里只有 pool_phase_supervisor.sh 那一个被显式加过), 拿它当清单真源,
    #  别人 clone 出来就是空的 → 清单 md5 恒空 → §13 假红。)
    ("/opt/vibedollar/_c2_supervisor.sh", "scripts/c2_supervisor.sh"),
    ("/opt/vibedollar/_c2_supervisor2.sh", "scripts/c2_supervisor2.sh"),
    ("/opt/vibedollar/_start_pool_phase.sh", "scripts/start_pool_phase.sh"),
    # 2026-09-24 (**不是**"被执行的脚本", 但同样会腐): 业务机上放着一份**客户侧 skill 包**副本
    # (/opt/vibedollar/publish/vibedollar-skill/) —— 客户的 agent 读的是 git 子模块那份, 但线上这份
    # 会被人工/脚本读取与打包。实测它曾**腐了两天**(9-22 的老版本, 不含 09-24 的养号契约)而**无人报警**,
    # 因为 publish/ 既不在 ENTRIES 也不在反向范围。这里只纳**两份契约文档**的 md5 (不纳整个 publish/ 树 ——
    # 那会把 references/scripts/data 一起拉进来), 让 §13 每小时比对。
    ("/opt/vibedollar/publish/vibedollar-skill/SKILL.md",
     "publish/vibedollar-skill/SKILL.md"),
    ("/opt/vibedollar/publish/vibedollar-skill/SKILL.zh-CN.md",
     "publish/vibedollar-skill/SKILL.zh-CN.md"),
]
# 2026-09-19 (任务③ 根树 pipeline/ 漂移): 下面这棵树**不是**"被 systemd/cron 直接
# 执行"的脚本, 但它是**运行期被绝对包名导入的真源树** —— 业务机 /opt/vibedollar/pipeline
# 在 sys.path 里靠前时就是绝对包名 `pipeline.*` 的解析目标 (scripts/expand_post_store.py
# 与 cron 都 cd /opt/vibedollar; vibedollar_v2/** 与 scripts/** 里成片的
# `from pipeline.config import Config` 全部落到它身上)。它此前**既不在 deploy_python 的
# SCOPE, 也不在本 ENTRIES** → 内容漂移对 `--check-only` 与 §13 每小时巡检**都**不可见。
# 实测已漂移: pipeline/providers/arctic_shift_provider.py 仓库 c67ae5c1 ≠ 线上 c51e2e66。
# 与"手工列、不自动扫描"的原则不冲突: 这里扫的是**被显式声明的目录**, 不是整个仓库。
TREE_ENTRY_DIRS = ("pipeline",)
_TREE: list = []
for _d in TREE_ENTRY_DIRS:
    for _dp, _dn, _df in os.walk(os.path.join(REPO, _d)):
        _dn[:] = [x for x in _dn if x != "__pycache__"]
        for _fn in sorted(_df):
            if not _fn.endswith(".py"):        # 只要 py 源 (排除 *.bak-* / 数据文件)
                continue
            _rel = os.path.relpath(os.path.join(_dp, _fn), REPO).replace(os.sep, "/")
            _TREE.append(("/opt/vibedollar/" + _rel, _rel))
ENTRIES = ENTRIES + _TREE

# 被 **直接执行** (调用处没有 `bash ` / `python ` 前缀) 的 live 路径 → 必须有可执行位。
# 2026-09-19 事故: ops/pg_backup.sh 由 cron `0 3 * * * /opt/vibedollar/ops/pg_backup.sh`
# 直接执行, 内容 md5 与仓库**逐字节相同** (所以 §13 的 md5 比对永远绿), 却在 09-17 部署时
# 丢了 +x → rc=126 "Permission denied", 连第 1 行都没跑到, backup.log 两天零输出。
# **md5 看不见权限**, 所以这一项必须单独比 (deploy_python.py 部署 .sh 时已改成 755)。
DIRECT_EXEC = {
    "/opt/vibedollar/ops/pg_backup.sh": "cron 直接执行 (0 3 * * *)",
}

ENTRIES = [(live, repo) for live, repo in ENTRIES if repo]   # 去掉占位/None


def md5_lf(path: str) -> str:
    """LF 归一 md5 (仓库 blob 与线上文件同口径 — 见部署纪律)。"""
    with open(path, "rb") as f:
        return hashlib.md5(f.read().replace(b"\r\n", b"\n")).hexdigest()


def reverse_scope_files() -> list:
    """业务机**该有的文件**集合 (live 相对路径) —— 供 ops_check.py §15 反向比对。

    为什么需要 (2026-09-19 owner 定调): 上面的 ENTRIES 只覆盖"被 systemd/cron
    直接执行"的十几个脚本, 而逆向漂移 (线上有/仓库无) 可以藏在任何目录里 ——
    实测业务机上躺着 vibedollar_v2/pipeline/providers/{anysearch,kevsosmooth,prowlo}
    _provider.py 三个从未入库的文件。
    范围与路径映射**复用 deploy_python.py 的单一真源** (REVERSE_* + dest_of),
    不在这里手写第二份 —— 两处各写一份必然分叉。
    """
    out = set()
    for d in REVERSE_REPO_DIRS:
        base = os.path.join(REPO, d)
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [x for x in dirnames if x not in REVERSE_SKIP_DIRS]
            for fn in filenames:
                if fn.endswith(".pyc"):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, fn), REPO)
                out.add(dest_of(rel.replace(os.sep, "/")))
    for fn in REVERSE_ROOT_FILES:
        out.add(dest_of(fn))
    # 清单登记的 live 路径 (含 DEST_OVERRIDE 改写过路径的那些) 一律算"应有"
    for live, _rel in ENTRIES:
        out.add(live[len("/opt/vibedollar/"):])
    return sorted(out)


def build() -> dict:
    out = {"note": "systemd/cron 直接执行的脚本清单 (scripts/check_systemd_scripts.py --update 生成)",
           "entries": []}
    for live, rel in ENTRIES:
        src = os.path.join(REPO, rel)
        out["entries"].append({
            "live": live, "repo": rel,
            "md5": md5_lf(src) if os.path.exists(src) else "",
            "in_repo": os.path.exists(src),
            # 权限也必须进清单: 它是**期望值**的一部分 (md5 相同但丢了 +x 的服务照样死)
            "need_exec": bool(DIRECT_EXEC.get(live)),
            "exec_why": DIRECT_EXEC.get(live, ""),
        })
    # 反向漂移的"期望集" (2026-09-19): live 相对路径 + 要扫的线上目录。
    # ops_check.py §15 拿它判"线上有 / 仓库无 / 不在白名单" → 🟡。
    out["expect"] = {
        "note": "业务机应有文件 (live 相对路径); 反向漂移比对用 — 由 deploy_python 的范围生成",
        "dirs": list(REVERSE_LIVE_DIRS),
        "files": reverse_scope_files(),
    }
    return out


def load() -> dict:
    try:
        with open(MANIFEST, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"entries": []}


def cmd_update() -> int:
    m = build()
    with open(MANIFEST, "w", encoding="utf-8", newline="\n") as f:
        json.dump(m, f, ensure_ascii=False, indent=1)
        f.write("\n")
    miss = [e["repo"] for e in m["entries"] if not e["in_repo"]]
    print("清单已更新: %s (%d 条; 反向期望 %d 个文件, 目录 %s)"
          % (MANIFEST, len(m["entries"]), len(m["expect"]["files"]),
             ",".join(m["expect"]["dirs"])))
    if miss:
        print(f"⚠️ 仓库里不存在的条目 (需补/删): {miss}")
    return 0


def cmd_check(prefix: str = "") -> int:
    m = load()
    entries = m.get("entries") or []
    if not entries:
        print("清单为空 — 先跑 --update 并部署清单")
        return 1
    drift, missing, noexec = [], [], []
    for e in entries:
        live = e["live"]
        if prefix:                      # 本地自测: /opt/vibedollar → prefix
            live = prefix + live[len("/opt/vibedollar"):]
        if not os.path.exists(live):
            missing.append(e["live"])
            continue
        if md5_lf(live) != (e.get("md5") or ""):
            drift.append(e["live"])
        # 权限: 内容一致 ≠ 能被执行 (2026-09-19 pg_backup.sh 静默事故)
        if e.get("need_exec") and not os.access(live, os.X_OK):
            noexec.append("%s (mode %s — %s; 修: chmod +x)"
                          % (e["live"], oct(stat.S_IMODE(os.stat(live).st_mode)),
                             e.get("exec_why") or "需可执行位"))
    for p in drift:
        print(f"🔴 漂移: {p} (线上 ≠ 仓库)")
    for p in noexec:
        print(f"🔴 不可执行 (内容与仓库一致但丢了 +x — 直接执行会 rc=126): {p}")
    for p in missing:
        print(f"🟡 缺失: {p}")
    print(f"检查 {len(entries)} 条: 漂移 {len(drift)} / 不可执行 {len(noexec)} / 缺失 {len(missing)}")
    return 1 if (drift or missing or noexec) else 0


def cmd_sync_remote() -> int:
    """刷新清单并下发到业务机（2026-10-31 加）。

    起因: 2026-10-30 手工 gzip/scp 传了 v3_scheduler.py 和 ops_check.py, 既没刷新清单
    也没下发 —— 巡检拿**业务机的旧清单**比对线上新文件, 报了 2 个根本不存在的漂移
    (线上/仓库/本地清单三方 md5 其实完全一致)。

    同类问题已经第四次:
      10-21 清单 md5 与仓库不一致
      10-30 改了 ops_check.py 没 --update（被 pre-push 第 10 项拦下）
      10-30 清单刷新了但没下发（同一天两次）
      10-31 巡检报出假漂移

    所以把「--update + 下发业务机 + 对端 --check 验证」合成一条:
      改完任何受 systemd/cron 执行的脚本 → 跑 --sync-remote 即可。
    """
    import gzip as _gz
    import subprocess

    rc = cmd_update()
    if rc:
        return rc

    src = os.path.join(REPO, "scripts", "systemd-scripts.json")
    remote = os.environ.get("VIBEDOLLAR_SSH_ALIAS", "vibedollar")
    target = "/opt/vibedollar/scripts/systemd-scripts.json"
    try:
        payload = _gz.compress(open(src, "rb").read())
        r = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", remote,
             f"gunzip > /tmp/_sys_manifest.json && sudo cp /tmp/_sys_manifest.json {target} && "
             f"cd /opt/vibedollar && python3 scripts/check_systemd_scripts.py --check"],
            input=payload, capture_output=True, timeout=180)
        out = (r.stdout or b"").decode("utf-8", "replace").strip()
        err = (r.stderr or b"").decode("utf-8", "replace").strip()
        if out:
            print(out)
        if r.returncode != 0:
            print(f"下发或对端校验失败 (rc={r.returncode}): {err[:300]}")
            return r.returncode
        print("清单已下发，并在业务机通过校验")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"下发失败: {e}")
        return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="systemd/cron 脚本 ↔ 仓库一致性")
    ap.add_argument("--update", action="store_true", help="刷新清单 (仓库侧)")
    ap.add_argument("--check", action="store_true", help="比对线上 (业务机)")
    ap.add_argument("--sync-remote", action="store_true",
                    help="刷新清单并下发业务机 (改完受管脚本用这个, 而不是只 --update)")
    ap.add_argument("--list", action="store_true", help="打印清单")
    ap.add_argument("--prefix", default="", help="--check 的路径前缀 (本地自测用)")
    a = ap.parse_args()
    if a.sync_remote:
        return cmd_sync_remote()
    if a.update:
        return cmd_update()
    if a.check:
        return cmd_check(a.prefix)
    m = load()
    for e in m.get("entries") or []:
        print(f"{e.get('md5','')[:12]}  {e['live']}  ← {e['repo']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
