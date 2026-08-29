"""竞品标签回填 (2026-08-30 — competitor-identification-plan v3 步骤 1)。

范围 (深度分析核实 — 案例库只在库 2 个):
  gummysearch.yaml → is_competitor: true, competitor_type: direct
  scalestack.yaml  → is_competitor: false (误判 — 防再误判)
其余 19 个竞品不在案例库 — 不造案例 (不在库 = 不参与营销选材 — §〇)。
幂等: 已有 is_competitor 标记不覆盖 (人工改的优先级高)。

用法:
  python scripts/backfill_competitor.py          # 执行回填
  python scripts/backfill_competitor.py --dry-run # 预览
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 防止 scripts/ 下的模块劫持标准库 (inspect 教训)
sys.path = [p for p in sys.path if p != str(ROOT / "scripts")]

try:
    import yaml
except ImportError:  # 本地 python 无 yaml 时用 VPS venv
    print("❌ 需要 pyyaml: pip install pyyaml (或 VPS venv 运行)")
    sys.exit(1)

# 深度分析确认的标记 (v3 步骤 1 — 在库的才标)
MARKS = {
    "gummysearch": {"is_competitor": True, "competitor_type": "direct"},
    "scalestack": {"is_competitor": False, "competitor_type": ""},
}
VERIFIED = "2026-08-30"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cases_dir = ROOT / "knowledge" / "cases"
    done = skip = 0
    for slug, marks in MARKS.items():
        f = cases_dir / f"{slug}.yaml"
        if not f.exists():
            print(f"  ⏭️  {slug}.yaml 不在案例库 — 跳过 (不造案例)")
            skip += 1
            continue
        doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        if "is_competitor" in doc and doc.get("is_competitor") is not None:
            print(f"  ⏭️  {slug}.yaml 已有 is_competitor={doc.get('is_competitor')} — 幂等跳过")
            skip += 1
            continue
        if args.dry_run:
            print(f"  [dry] {slug}.yaml → {marks}")
            done += 1
            continue
        for k, v in marks.items():
            # 2026-08-30 review 修复: 原 `if v:` 对 False 不写入 —
            # is_competitor: false 漏写 (scalestack 误判标记落空) —
            # 改为显式: is_competitor 值 (True/False) 都写, 空值跳过
            if k == "is_competitor":
                doc[k] = bool(v)
            elif v:
                doc[k] = v
        doc["competitor_verified"] = VERIFIED
        # enrichment 记录 (manual_verified — 深度分析人工核实)
        enr = doc.setdefault("enrichment", {})
        enr.setdefault("fields", {}).setdefault("is_competitor", {})
        enr["fields"]["is_competitor"]["status"] = "manual_verified"
        f.write_text(yaml.safe_dump(doc, allow_unicode=True,
                                    sort_keys=False), encoding="utf-8")
        print(f"  ✅ {slug}.yaml → is_competitor={marks['is_competitor']}"
              f" (type={marks.get('competitor_type') or '—'})")
        done += 1
    print(f"\n完成: 标记 {done} / 跳过 {skip}"
          + (" (--dry-run 未写入)" if args.dry_run else ""))
    return 0


if __name__ == "__main__":
    main()
