#!/usr/bin/env python3
"""tagline 错位修复: description 优先重建 tagline。

背景 (2026-08-13): enrich 阶段 LLM 串扰导致 62+ 案例 tagline 错位
(如 Ahrefs tagline="AI-writing assistant", Doist="AI resume builder")。
description 字段来自官方页抓取, 可信 → 用 description 重建 tagline。

三层策略:
  1. description 非空且与 tagline 无重叠 (确诊错位) → 用 description 前 N 字重建
  2. description 空 → 保留 (待批量抓取后用 --fetch 补)
  3. tagline 与 description 有重叠 (正常) → 不动

用法:
  python scripts/fix_taglines.py            # dry-run 诊断
  python scripts/fix_taglines.py --commit   # 重建 (description 优先)
"""
import argparse
import re
import sys
from pathlib import Path

import yaml

WORK_DIR = Path(__file__).parent.parent
CASES_DIR = WORK_DIR / "knowledge" / "cases"
TAGLINE_MAX = 120  # tagline 截断长度


def tokens(s: str) -> set:
    s = (s or "").lower()
    s = re.sub(r"[^a-z0-9\s\u4e00-\u9fff]", " ", s)
    return set(w for w in s.split() if len(w) > 3)


def diagnose() -> dict:
    """扫描全部案例, 返回 {mismatch: [...], ok: [...], no_desc: [...]}"""
    mismatch, ok, no_desc = [], [], []
    for f in sorted(CASES_DIR.glob("*.yaml")):
        if f.name == "index.yaml":
            continue
        try:
            d = yaml.safe_load(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        desc = (d.get("description") or "").strip()
        tag = (d.get("tagline") or "").strip()
        name = (d.get("name") or "").strip()
        if not desc:
            no_desc.append((name, tag[:40], f.name))
            continue
        if not tag:
            # 无 tagline 但有 description → 应补
            mismatch.append((name, "", desc[:60], f.name))
            continue
        overlap = tokens(tag) & tokens(desc)
        if len(overlap) < 2:
            mismatch.append((name, tag[:50], desc[:60], f.name))
        else:
            ok.append((name, f.name))
    return {"mismatch": mismatch, "ok": ok, "no_desc": no_desc}


def rebuild_tagline(desc: str, name: str) -> str:
    """从 description 生成 tagline: 去掉公司名前缀, 截断"""
    t = desc.strip()
    # 去掉 "X is a/an ..." 前缀 (如 "Ahrefs is an SEO toolset" → "SEO toolset")
    # 2026-08-14 修复: 此前只剥 name 前缀, 残留 "is an/is a/was a" 开头
    low = t.lower()
    if name:
        nlow = name.lower()
        if low.startswith(nlow[:8]):
            t = t[len(name):].lstrip(" :.,-")
    # 剥 "is a/an/was a/an" 残留
    m = re.match(r"^(?:is|was|it's|it is)\s+(?:an?|the)?\s+", t, re.I)
    if m:
        t = t[m.end():]
    t = re.sub(r"\s+", " ", t).strip()
    return t[:TAGLINE_MAX]


def main() -> int:
    parser = argparse.ArgumentParser(description="tagline 错位修复 (dry-run 默认)")
    parser.add_argument("--commit", action="store_true", help="真正写入 YAML")
    parser.add_argument("--recompute", action="store_true",
                        help="重建所有 description 非空的 tagline (忽略现有 tagline 对比)")
    args = parser.parse_args()

    result = diagnose()
    mismatch = result["mismatch"]
    no_desc = result["no_desc"]
    ok = result["ok"]

    print(f"=== tagline 诊断 ===")
    print(f"正常: {len(ok)} | 确诊错位(description 可修复): {len(mismatch)} | description 空(待抓取): {len(no_desc)}")
    print()
    # recompute: 所有 description 非空的案例都重建 (含正常但有 "is a/an" 残留前缀的)
    targets = mismatch
    if args.recompute:
        targets = []
        for f in sorted(CASES_DIR.glob("*.yaml")):
            if f.name == "index.yaml":
                continue
            try:
                d = yaml.safe_load(f.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            desc = (d.get("description") or "").strip()
            name = (d.get("name") or "").strip()
            if desc:
                targets.append((name, (d.get("tagline") or "")[:50], desc[:60], f.name))
    if not args.commit:
        print("错位样本 (前 10):")
        for name, tag, desc, fname in targets[:10]:
            print(f"  {name[:22]:<24} tag={tag!r}")
            print(f"  {'':<24} desc={desc!r}")
        print(f"\n[Dry-run] 未修改。加 --commit 用 description 重建 {len(targets)} 个 tagline。")
        return 0

    # 重建
    fixed = 0
    for name, _tag, desc, fname in targets:
        path = CASES_DIR / fname
        d = yaml.safe_load(path.read_text(encoding="utf-8"))
        new_tag = rebuild_tagline(desc, name)
        if new_tag:
            d["tagline"] = new_tag
            path.write_text(
                yaml.safe_dump(d, allow_unicode=True, sort_keys=False, default_flow_style=False),
                encoding="utf-8",
            )
            fixed += 1
    print(f"[Commit] 已重建 {fixed} 个 tagline (用 description 前 {TAGLINE_MAX} 字)")
    print(f"待抓取: {len(no_desc)} 个 description 空案例 (跑 batch_fetch 补)")

    # 同步 index.yaml (如 index 含 tagline 需更新)
    return 0


if __name__ == "__main__":
    sys.exit(main())
