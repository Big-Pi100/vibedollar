#!/usr/bin/env python3
"""慢速修复无 desc 的错位 tagline（24 个高频错位词案例）

背景 (2026-08-14): enrich LLM 串扰 + 抓取失败双重原因, 24 个案例 tagline 错位
(如 Cursor="AI-powered Amazon product research tool", 实为 AI 代码编辑器)。
这些无 description 无法本地修复 → 慢速抓官方页 (3s 间隔 + 重试) 获取真实 desc。

用法:
  python scripts/fix_bad_taglines.py            # 扫描并尝试抓取 (dry-run, 只显示)
  python scripts/fix_bad_taglines.py --commit  # 抓取成功则重建 tagline 写入 YAML
"""
import argparse
import re
import sys
import time
from pathlib import Path

import yaml

WORK_DIR = Path(__file__).parent.parent
CASES_DIR = WORK_DIR / "knowledge" / "cases"
sys.path.insert(0, str(WORK_DIR))
from pipeline.batch_fetch_starter import fetch_business_page  # noqa: E402

# 高频错位词 (enrich LLM 串扰特征)
SUSPICIOUS = ['resume builder', 'ai-powered', 'workout tracking', 'excel formulas',
              'essay', 'bank statement', 'note-taking', 'journaling', 'manifesting']
FETCH_DELAY = 3  # 请求间隔秒 (防 Starter Story 限流)
MAX_RETRY = 2    # 每案例最多抓取次数


def find_bad() -> list[dict]:
    bad = []
    for f in sorted(CASES_DIR.glob("*.yaml")):
        if f.name == "index.yaml":
            continue
        try:
            d = yaml.safe_load(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        desc = (d.get("description") or "").strip()
        tag = (d.get("tagline") or "").strip()
        if desc:
            continue
        tl = tag.lower()
        if any(t in tl for t in SUSPICIOUS) and tag:
            bad.append({"name": d.get("name", ""), "tagline": tag,
                        "file": f.name, "slug": _slug(d)})
    return bad


def _slug(case: dict) -> str:
    """从 sources URL 提取 slug, 否则从 name 生成"""
    for src in case.get("sources") or []:
        if isinstance(src, dict):
            m = re.search(r"starterstory\.com/businesses/([^/?#]+)", str(src.get("url") or ""))
            if m:
                return m.group(1)
    name = case.get("name", "").lower()
    return re.sub(r"[^a-z0-9-]+", "-", name).strip("-")


def fetch_desc(slug: str, name: str) -> str:
    """慢速抓取官方页 desc (重试 + 间隔)"""
    for _ in range(MAX_RETRY):
        try:
            r = fetch_business_page(slug, name, timeout=10)
            desc = (r or {}).get("desc") or ""
            if desc:
                return desc
        except Exception:  # noqa: BLE001
            pass
        time.sleep(FETCH_DELAY)
    return ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 个 (0=全部)")
    args = parser.parse_args()

    bad = find_bad()
    if args.limit:
        bad = bad[:args.limit]
    print(f"待修复错位 tagline: {len(bad)}")
    if not bad:
        return 0

    fixed, failed = 0, []
    for i, c in enumerate(bad, 1):
        desc = fetch_desc(c["slug"], c["name"])
        if desc:
            # 重建 tagline: 去 "X is a/an" 前缀
            t = desc.strip()
            low = t.lower()
            if c["name"] and low.startswith(c["name"].lower()[:8]):
                t = t[len(c["name"]):].lstrip(" :.,-")
            m = re.match(r"^(?:is|was|it's|it is)\s+(?:an?|the)?\s+", t, re.I)
            if m:
                t = t[m.end():]
            t = re.sub(r"\s+", " ", t).strip()[:120]
            print(f"[{i}/{len(bad)}] ✅ {c['name']}: {t[:55]}")
            if args.commit:
                path = CASES_DIR / c["file"]
                d = yaml.safe_load(path.read_text(encoding="utf-8"))
                d["tagline"] = t
                d["description"] = desc[:200]
                path.write_text(
                    yaml.safe_dump(d, allow_unicode=True, sort_keys=False, default_flow_style=False),
                    encoding="utf-8",
                )
            fixed += 1
        else:
            print(f"[{i}/{len(bad)}] ❌ {c['name']}: 抓取失败 (限流/下架)")
            failed.append(c["name"])
        time.sleep(FETCH_DELAY)

    print(f"\n完成: 修复 {fixed} | 失败 {len(failed)}")
    if failed:
        print(f"失败列表 (需人工/重试): {', '.join(failed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
