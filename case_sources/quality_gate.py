#!/usr/bin/env python3
"""质量校验闸门 (P2, 设计 §八 #15 — 案例入库前校验)。

必过项 (设计 §3.2 强制):
  ① description 非空 (≥20 字符 — 真实内容不是占位)
  ② business.revenue_mrr 有值 (>0 — 桶估计/抓取均可)
  ③ tagline 非截断 (半截词 — 复用 #8 清洗逻辑)
  ④ build.tech_stack 无污染 (Tech stack 标题/markdown/时间戳)

不合格 → reasons 列表 (拒收 — case_discoverer 下一批再试)。

用法:
  python -m case_sources.quality_gate --case activecampaign   # 单案例
  python -m case_sources.quality_gate --all                   # 全库扫描
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CASES = ROOT / "knowledge" / "cases"

# 复用 #8 清洗判定
TRUNC_TAILS = ("founde", "ema", "tio", "platfor", "managemen", "marketin",
               "automatio", "solutio", "applicatio", "busi", "produc")
BOUNDARY = {40, 45, 50, 60, 80, 120, 200}


def _tagline_ok(t: str) -> bool:
    if not t:
        return True  # 空 tagline 不判失败 (可选字段)
    tail = re.search(r"([a-z]{2,10})$", t)
    if tail and tail.group(1) in TRUNC_TAILS:
        return False
    if len(t) in BOUNDARY and re.search(r"[a-z] [a-z]$| [a-z]$", t):
        return False
    return True


def _tech_ok(ts: str) -> bool:
    if not ts or not ts.strip():
        return True  # 空不判失败
    s = ts.strip()
    if s.lower() == "tech stack":
        return False
    if "\n" in s or s.lstrip().startswith("#"):
        return False
    if re.search(r"\d{1,2}:\d{2}", s):
        return False
    if " " not in s and len(s) > 40:
        return False
    return True


def validate(case: dict) -> dict:
    """单案例校验 → {ok, reasons: [...]}。"""
    reasons = []
    desc = str(case.get("description") or "").strip()
    if len(desc) < 20:
        reasons.append(f"description 缺失/过短 ({len(desc)} 字符 < 20)")
    mrr = (case.get("business") or {}).get("revenue_mrr")
    if not mrr:
        reasons.append("revenue_mrr 无值 (强制字段)")
    if not _tagline_ok(str(case.get("tagline") or "")):
        reasons.append("tagline 截断 (半截词)")
    ts = str((case.get("build") or {}).get("tech_stack") or "")
    if not _tech_ok(ts):
        reasons.append("tech_stack 污染")
    return {"ok": not reasons, "reasons": reasons}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="", help="单案例 id")
    ap.add_argument("--all", action="store_true", help="全库扫描")
    args = ap.parse_args()

    if args.case:
        import yaml
        f = CASES / f"{args.case}.yaml"
        if not f.exists():
            print("案例不存在")
            return 1
        case = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        r = validate(case)
        print(json.dumps({"case": args.case, **r}, ensure_ascii=False,
                         indent=1))
        return 0

    if args.all:
        import yaml
        n = ok = 0
        fails = []
        for f in sorted(glob.glob(str(CASES / "*.yaml"))):
            try:
                case = yaml.safe_load(Path(f).read_text(encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                fails.append((Path(f).stem, ["yaml 解析失败"]))
                continue
            r = validate(case)
            n += 1
            if r["ok"]:
                ok += 1
            else:
                fails.append((Path(f).stem, r["reasons"]))
        print(f"全库: {ok}/{n} 合格 ({ok/n*100:.0f}%)")
        print(f"不合格: {len(fails)} 个")
        for cid, reasons in fails[:8]:
            print(f"  - {cid}: {reasons}")
        return 0

    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
