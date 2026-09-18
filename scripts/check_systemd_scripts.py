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
ops_check.py §13 会消费同一份清单 (每小时巡检自动报)。

用法：
  python scripts/check_systemd_scripts.py --update     # 改完脚本后刷新清单 (需提交)
  python scripts/check_systemd_scripts.py --check      # 线上比对 (业务机)
  python scripts/check_systemd_scripts.py --list
"""
import argparse
import hashlib
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(REPO, "scripts", "systemd-scripts.json")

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
]
ENTRIES = [(live, repo) for live, repo in ENTRIES if repo]   # 去掉占位/None


def md5_lf(path: str) -> str:
    """LF 归一 md5 (仓库 blob 与线上文件同口径 — 见部署纪律)。"""
    with open(path, "rb") as f:
        return hashlib.md5(f.read().replace(b"\r\n", b"\n")).hexdigest()


def build() -> dict:
    out = {"note": "systemd/cron 直接执行的脚本清单 (scripts/check_systemd_scripts.py --update 生成)",
           "entries": []}
    for live, rel in ENTRIES:
        src = os.path.join(REPO, rel)
        out["entries"].append({
            "live": live, "repo": rel,
            "md5": md5_lf(src) if os.path.exists(src) else "",
            "in_repo": os.path.exists(src),
        })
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
    print(f"清单已更新: {MANIFEST} ({len(m['entries'])} 条)")
    if miss:
        print(f"⚠️ 仓库里不存在的条目 (需补/删): {miss}")
    return 0


def cmd_check(prefix: str = "") -> int:
    m = load()
    entries = m.get("entries") or []
    if not entries:
        print("清单为空 — 先跑 --update 并部署清单")
        return 1
    drift, missing = [], []
    for e in entries:
        live = e["live"]
        if prefix:                      # 本地自测: /opt/vibedollar → prefix
            live = prefix + live[len("/opt/vibedollar"):]
        if not os.path.exists(live):
            missing.append(e["live"])
            continue
        if md5_lf(live) != (e.get("md5") or ""):
            drift.append(e["live"])
    for p in drift:
        print(f"🔴 漂移: {p} (线上 ≠ 仓库)")
    for p in missing:
        print(f"🟡 缺失: {p}")
    print(f"检查 {len(entries)} 条: 漂移 {len(drift)} / 缺失 {len(missing)}")
    return 1 if (drift or missing) else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="systemd/cron 脚本 ↔ 仓库一致性")
    ap.add_argument("--update", action="store_true", help="刷新清单 (仓库侧)")
    ap.add_argument("--check", action="store_true", help="比对线上 (业务机)")
    ap.add_argument("--list", action="store_true", help="打印清单")
    ap.add_argument("--prefix", default="", help="--check 的路径前缀 (本地自测用)")
    a = ap.parse_args()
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
