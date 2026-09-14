#!/usr/bin/env python3
"""§18.3 收尾工具: 枚举所有 INSERT, 报出"仍省略了曾被污染列"的位置 + 原文。

用法:
  python _tools/enum_explicit_columns.py          # 只报告 (工作清单)
  python _tools/enum_explicit_columns.py --check  # 有遗漏则退出码 1 (可当回归门禁)

背景: §13.11 实测这些列曾被"被多重转义的默认值"写脏 —— 说明对应的 INSERT **省略**了它们。
现在默认值已修 + 有自愈守卫, 但显式写更清晰 (也不再依赖默认值)。
"""

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

# 曾被污染(即被 INSERT 省略)的列 —— 按表列出"应当显式写"的列
REQUIRED = {
    "delivered_log": ["outcome", "marked_at", "last_revisit"],
    "lead_pool": ["delivered_at", "sent_at"],
    "scoring_feedback": ["sys_verdict", "replied_at", "reply"],
    "sub_feedback": ["status", "top_kws"],
    "sub_pull_state": ["paused_at", "last_pull_at"],
    "sub_monitor": ["last_observed"],
    "product_keywords": ["removed_at"],
    "product_subs": ["track_type"],
    "api_keys": ["last_active_at"],
}

FILES = sorted(
    list((ROOT / "vibedollar_v2").rglob("*.py"))
)

PAT = re.compile(r"INSERT\s+(?:OR\s+IGNORE\s+)?INTO\s+(\w+)\s*\(([^)]*)\)", re.I | re.S)


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def main() -> int:
    only = "--check" in sys.argv
    bad = 0
    total = 0
    for f in FILES:
        try:
            txt = f.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            continue
        for m in PAT.finditer(txt):
            table = m.group(1).lower()
            # 归一: 连 Python 字符串拼接的引号一起去掉 (否则 "sys_verdict 会被当成缺列)
            cols = [re.sub(r'["\s]', '', c) for c in norm(m.group(2)).split(",") if c.strip()]
            need = REQUIRED.get(table)
            if not need:
                continue
            # 跳过被注释掉的代码块 (行首 # 或该行匹配点之前有 #)
            line_start = txt.rfind("\n", 0, m.start()) + 1
            if "#" in txt[line_start:m.start()]:
                continue
            total += 1
            miss = [c for c in need if c not in cols]
            if not miss:
                continue
            bad += 1
            line = txt[:m.start()].count("\n") + 1
            print(f"-- {f.relative_to(ROOT)}:{line}  {table}  缺: {', '.join(miss)}")
            if not only:
                print("   ---- SRC ----")
                for s in txt[m.start():m.start() + 420].splitlines()[:6]:
                    print("   | " + s.rstrip())
                print("   ---- END ----")
    print(f"\n  共 {total} 处 INSERT 涉及这些表; 仍需显式化 {bad} 处")
    return 1 if (bad and only) else 0


if __name__ == "__main__":
    raise SystemExit(main())
