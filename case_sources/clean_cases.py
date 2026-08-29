#!/usr/bin/env python3
"""#8 数据清洗脚本 — tagline 截断 + tech_stack 污染 (待 provider 完成后执行)。

审计 §1.3:
  ② tagline 系统性截断: 118 边界长度 (40/45/50/60/80/120/200) — 13 半截词
  ③ build.tech_stack 51% 污染: 29 header("Tech stack") + 2 nospace + 1 markdown
     + 7 garbage(时间戳等) — 共 39

清洗原则 (幂等): 只清污染值 (保留正常/空); 清空后待 StarterStory/未来抓取补。
"""
from __future__ import annotations

import glob
import re
import sys
from pathlib import Path

import yaml

CASES = Path(__file__).resolve().parent.parent / "knowledge" / "cases"
BOUNDARY = {40, 45, 50, 60, 80, 120, 200}
# 常见截断后缀 (LLM 生成被截 — 半截词): founde(er)/ema(il)/tio(n)/platfor(m)
TRUNC_TAILS = ("founde", "ema", "tio", "platfor", "managemen", "marketin",
               "automatio", "solutio", "applicatio", "busi", "produc")


def clean_tagline(t: str) -> str:
    """半截词截断 → 清空 (不可恢复); 完整保留。

    检测: 边界长度 + 半截后缀 (审计 §1.3 口径) — 或任意长度 + 明确截断后缀。
    """
    if not t:
        return t
    tail = re.search(r"([a-z]{2,10})$", t)
    if tail and tail.group(1) in TRUNC_TAILS:
        return ""
    if len(t) in BOUNDARY and re.search(r"[a-z] [a-z]$| [a-z]$", t):
        return ""  # 边界长度 + 半截词结尾
    return t


def clean_tech_stack(ts: str) -> str:
    """污染 tech_stack → 清空 (保留正常)。"""
    if not ts or not ts.strip():
        return ts
    s = ts.strip()
    if s.lower() == "tech stack":
        return ""
    if "\n" in s or s.lstrip().startswith("#"):
        return ""  # markdown
    if re.search(r"\d{1,2}:\d{2}", s):
        return ""  # YouTube 时间戳等垃圾
    if " " not in s and len(s) > 40:
        return ""  # 连续无空格长串 (转录垃圾)
    return ts


def main() -> int:
    stats = {"tagline_cleared": 0, "tagline_kept": 0,
             "tech_cleared": 0, "tech_kept": 0, "files": 0}
    for f in glob.glob(str(CASES / "*.yaml")):
        path = Path(f)
        case = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        changed = False
        # tagline
        tl = case.get("tagline") or ""
        new_tl = clean_tagline(tl)
        if new_tl != tl:
            case["tagline"] = new_tl
            stats["tagline_cleared"] += 1
            changed = True
        elif tl:
            stats["tagline_kept"] += 1
        # tech_stack
        bld = case.get("build")
        if isinstance(bld, dict):
            ts = bld.get("tech_stack") or ""
            new_ts = clean_tech_stack(ts)
            if new_ts != ts:
                bld["tech_stack"] = new_ts
                stats["tech_cleared"] += 1
                changed = True
            elif ts and ts.strip():
                stats["tech_kept"] += 1
        if changed:
            path.write_text(yaml.safe_dump(case, allow_unicode=True,
                                           sort_keys=False), encoding="utf-8")
            stats["files"] += 1
    print(f"完成: {stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
