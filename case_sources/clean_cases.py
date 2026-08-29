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

    2026-08-29 收官 review: 判定统一到 tagline_check (黑名单+白名单+
    边界启发式 — 覆盖 fr/to/st/ref 等实测半截尾词)。
    """
    from case_sources.tagline_check import is_truncated
    return "" if is_truncated(t) else t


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
        # 疑似竞品提示 (2026-08-30 — competitor-identification-plan v3
        # 步骤 5): description 规则判定 (官网/案例库描述=产品定位 — 非
        # 候选帖主题) — 只提示不自动标 is_competitor (宁缺毋错 — 人工
        # 确认)。manual_verified 已有判定不覆盖 (幂等)。
        _desc = str(case.get("description") or "").lower()
        _name = str(case.get("name") or "")
        if _desc and "reddit" in _desc:
            _SUSPECT = ("lead gen", "lead generation", "monitor", "intent",
                        "prospect", "find customer", "find first",
                        "demand", "audience research", "alternative")
            _hits = sum(1 for w in _SUSPECT if w in _desc)
            if _hits >= 1:
                enr = case.setdefault("enrichment", {})
                fld = enr.setdefault("fields", {}).setdefault(
                    "is_competitor", {})
                if fld.get("suspected") is not True and                         fld.get("status") != "manual_verified":
                    fld["suspected"] = True
                    changed = True
                    stats["suspect"] = stats.get("suspect", 0) + 1
                    print(f"  🔎 疑似竞品: {_name} — description 含 "
                          f"reddit+需求词 ({_hits} 命中) — 请人工确认后"
                          f"标 is_competitor")
        if changed:
            path.write_text(yaml.safe_dump(case, allow_unicode=True,
                                           sort_keys=False), encoding="utf-8")
            stats["files"] += 1
    print(f"完成: {stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
