#!/usr/bin/env python3
"""守门: 核对 .github/workflows/deploy.yml 里引用的脚本/目录是否都存在。

为什么需要 (2026-09-12 CI 事故): `scripts/gen_emails_by_sub.py` 与 `scripts/gen_queue.py`
在 f90e393 (V1 内容管线归档) 被删除, 但 deploy.yml 的触发路径 / py_compile 列表 / 打包列表
三处仍引用它们 → CI 的 py_compile 抛 FileNotFoundError, deploy job 直接挂, 报错还是一段
Python traceback (看不出"是工作流引用了不存在的文件")。这个检查把它变成一句话说清。

用法:
    python scripts/check_deploy_refs.py              # 默认查 deploy.yml; 缺失则退出码 1
    python scripts/check_deploy_refs.py 其它.yml      # 指定工作流 (便于自测)
"""
from __future__ import annotations

import glob
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
WF = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / ".github" / "workflows" / "deploy.yml"
# 扫**裸路径**即可 (带不带引号都算): py_compile / tar 的续行里就是裸路径,
# 而 2026-09-12 的 CI 事故恰恰出在续行里的裸路径 —— 只认引号会漏掉本要防的形态。
PAT = re.compile(r"(?<![\w/.-])((?:scripts|case_sources)/[A-Za-z0-9_./*-]+)")


def _strip_comments(text: str) -> str:
    """去掉 # 注释 —— 否则注释里提到的历史文件名会被误判为引用。"""
    out = []
    for ln in text.splitlines():
        s = ln.lstrip()
        if s.startswith("#"):
            continue
        out.append(ln.split("  #")[0])
    return "\n".join(out)


def main() -> int:
    if not WF.exists():
        print(f"找不到 {WF}")
        return 0
    text = _strip_comments(WF.read_text(encoding="utf-8"))
    refs = sorted(set(PAT.findall(text)))
    tracked = set(subprocess.run(["git", "ls-files"], capture_output=True, text=True,
                                 encoding="utf-8", cwd=str(ROOT)).stdout.split())
    missing: list[str] = []
    for r in refs:
        if "*" in r:
            if not glob.glob(str(ROOT / r)):
                missing.append(f"{r} (glob 无匹配)")
        elif not (ROOT / r).exists():
            missing.append(r + (" (曾被跟踪, 已删除)" if r in tracked else " (从未跟踪)"))

    if missing:
        print("deploy.yml 引用了不存在的文件 — CI 会在 py_compile 阶段挂掉:")
        for m in missing:
            print("  - " + m)
        print("修法: 从 .github/workflows/deploy.yml 移除这些路径 (或把文件恢复回仓库)。")
        return 1
    print(f"deploy.yml 引用的 {len(refs)} 个路径全部存在 (含 case_sources glob)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
