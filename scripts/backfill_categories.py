"""一次性回填案例 category 字段（scripts/backfill_categories.py）

背景：enrich_cases.py 补了 tagline/methodology/build 等字段，但没补 category，
导致 knowledge 查询按 product_type 过滤时 category 匹配失效（470/483 为空）。

规则（与 pipeline/enrich_common.py 共用单一来源，纯规则低成本可重复）：
  1. 已有非空 category → 保留（不覆盖）
  2. tags 直接映射（saas/marketplace/utility/tool/app/ai 等已知品类词）
  3. 字段关键词规则：name/tagline/description/methodology.pain_points/
     core_insight/model.type/build.tools/acquisition 拼接后按规则表匹配，
     垂直品类（ecommerce/finance/health/education）优先于通用品类。

用法：
  python scripts/backfill_categories.py                # dry-run：只统计
  python scripts/backfill_categories.py --commit        # 写回 index.yaml + 案例 yaml
  python scripts/backfill_categories.py --limit 50      # 只处理前 N 个（调试）
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

import yaml

WORK_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORK_DIR))
from pipeline.enrich_common import infer_category  # noqa: E402

CASES_DIR = WORK_DIR / "knowledge" / "cases"
INDEX_PATH = CASES_DIR / "index.yaml"


def _atomic_write_text(path: Path, text: str) -> None:
    """原子写文本文件（tmp + os.replace）。"""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def load_index() -> dict:
    """读取 index.yaml；损坏返回 {"cases": []}。"""
    try:
        data = yaml.safe_load(INDEX_PATH.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return {"cases": []}
    if not isinstance(data, dict):
        return {"cases": []}
    data.setdefault("cases", [])
    return data


def load_detail(cid: str) -> dict:
    """读取单个案例详情 YAML；缺失/损坏返回 {}。"""
    path = CASES_DIR / f"{cid}.yaml"
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def run(commit: bool = False, limit: int | None = None, verbose: bool = False,
        recompute: bool = False) -> dict:
    """回填 category。

    Args:
        recompute: True 时忽略已有 category 强制按当前规则重算（规则升级后使用）；
                   False（默认）保留已有非空 category（幂等，只填空）。

    Returns:
        {"total", "filled", "unchanged", "empty", "distribution": Counter,
         "source_counter": Counter, "samples": [...]}
    """
    index = load_index()
    cases = index.get("cases") or []
    if limit is not None:
        cases = cases[:limit]

    filled = 0
    unchanged = 0
    empty = 0
    recomputed = 0
    distribution: Counter = Counter()
    source_counter: Counter = Counter()
    samples = []

    # 统计待写入的 (case, new_category) 变更
    changes: list[tuple[dict, str]] = []
    for case in cases:
        cid = str(case.get("id") or "")
        if not cid:
            continue
        old = str(case.get("category") or "").strip()
        detail = load_detail(cid)
        if recompute:
            # 强制重算：忽略 index 已有 category，只用 tags/关键词规则
            case_probe = dict(case)
            case_probe["category"] = ""
            new_cat, source = infer_category(case_probe, detail)
            if old and new_cat and new_cat != old:
                recomputed += 1
        else:
            new_cat, source = infer_category(case, detail)
        source_counter[source] += 1
        if new_cat:
            distribution[new_cat] += 1
        if not new_cat:
            empty += 1
            if verbose and len(samples) < 10:
                samples.append({
                    "id": cid,
                    "name": case.get("name", ""),
                    "old": old,
                    "new": "",
                    "source": source,
                })
        elif old == new_cat:
            unchanged += 1
        else:
            filled += 1
            changes.append((case, new_cat))
            if verbose and len(samples) < 10:
                samples.append({
                    "id": cid,
                    "name": case.get("name", ""),
                    "old": old,
                    "new": new_cat,
                    "source": source,
                })

    if commit:
        # ① 更新 index.yaml 的 category
        for case, new_cat in changes:
            case["category"] = new_cat
        _atomic_write_text(INDEX_PATH, yaml.safe_dump(
            index, allow_unicode=True, default_flow_style=False, sort_keys=False))

        # ② 同步写回案例详情 YAML（保持数据单一来源一致；无 category 字段则新增）
        for case, new_cat in changes:
            cid = str(case.get("id") or "")
            detail = load_detail(cid)
            if not detail:
                continue
            if str(detail.get("category") or "").strip() == new_cat:
                continue
            detail["category"] = new_cat
            _atomic_write_text(CASES_DIR / f"{cid}.yaml", yaml.safe_dump(
                detail, allow_unicode=True, default_flow_style=False, sort_keys=False))

    return {
        "total": len(cases),
        "filled": filled,
        "unchanged": unchanged,
        "empty": empty,
        "recomputed": recomputed,
        "distribution": distribution,
        "source_counter": source_counter,
        "samples": samples,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="回填案例 category 字段")
    parser.add_argument("--commit", action="store_true", help="写回 index.yaml + 案例 yaml（默认 dry-run）")
    parser.add_argument("--limit", type=int, default=None, help="只处理前 N 个案例（调试）")
    parser.add_argument("--verbose", action="store_true", help="打印抽样明细")
    parser.add_argument("--recompute", action="store_true",
                        help="忽略已有 category 强制重算（规则升级后用；默认保留已有）")
    args = parser.parse_args()

    result = run(commit=args.commit, limit=args.limit, verbose=args.verbose,
                 recompute=args.recompute)
    dist = result["distribution"]
    src = result["source_counter"]

    mode = "COMMIT" if args.commit else "DRY-RUN"
    if args.recompute:
        mode += " + RECOMPUTE"
    print(f"=== category 回填统计（{mode}）===")
    print(f"总案例: {result['total']}")
    print(f"新增填充: {result['filled']} | 已有保留: {result['unchanged']} | 仍为空: {result['empty']}"
          + (f" | 重算变更: {result['recomputed']}" if args.recompute else ""))
    print(f"推断来源: existing={src.get('existing', 0)} tags={src.get('tags', 0)} "
          f"keywords={src.get('keywords', 0)} empty={src.get('empty', 0)}")
    print("品类分布:")
    for cat, cnt in dist.most_common():
        print(f"  {cat:12s} {cnt}")

    if args.verbose and result["samples"]:
        print("\n抽样明细:")
        for s in result["samples"]:
            print(f"  [{s['id']}] {s['name']!r}: {s['old']!r} -> {s['new']!r} ({s['source']})")

    if not args.commit:
        print("\n(未写盘，加 --commit 生效)")


if __name__ == "__main__":
    main()
