#!/usr/bin/env python3
"""存量订阅 domain 回填 — email-sub-linkage-fix (2026-08-29) 第 3 步。

对已有订阅: 探测官网域名 → UPDATE product_subs.domain (JOIN 邮箱键)。
幂等: 已回填 (domain 非空) 跳过; 探测失败留空 (C 人工兜底)。

用法:
  python scripts/backfill_sub_domain.py              # 全量 (含 SQLite/PG)
  python scripts/backfill_sub_domain.py --limit 10   # 限量 (测试)
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
# 关键: 移除脚本自身目录 — scripts/inspect.py 会劫持标准库 inspect
# (typing_extensions 依赖 inspect.signature — 2026-08-29 部署实测)
sys.path = [p for p in sys.path if p != str(Path(__file__).resolve().parent)]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, "/opt/vibedollar")  # 生产兼容

import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def _load_case_index() -> dict:
    """预加载知识库 name→domain 索引 (一次 — 2026-08-29 逐条 glob 太慢)。"""
    import glob
    import yaml
    idx = {}
    for f in glob.glob(str(ROOT / "knowledge" / "cases" / "*.yaml")):
        try:
            case = yaml.safe_load(Path(f).read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        nm = str(case.get("name") or "").strip().lower()
        u = str(case.get("url") or "").lower()
        m = re.search(r"https?://([a-z0-9.-]+\.[a-z]{2,})", u)
        if nm and m:
            idx[nm.split()[0]] = m.group(1).removeprefix("www.").split("/")[0]
    return idx


def _extract_domain(product: str, case_index: dict | None = None) -> str:
    """订阅 product 提取可靠域名 (2026-08-29 修复 — 泛词首词探测假阳性)。

    优先级:
      ① product 描述里的 https:// URL (正则提取 — 官网链接直取)
      ② 知识库案例 name 匹配 → 案例 url 的域名 (索引查 — 词长≥4 防泛词)
      ③ 均无 → 留空 (不探测泛词 — 避免 ai.com/tool.com 假阳性)
    """
    import re as _re
    # ① URL 提取
    m = _re.search(r"https?://([a-z0-9.-]+\.[a-z]{2,})", (product or "").lower())
    if m:
        d = m.group(1).removeprefix("www.").split("/")[0]
        if "." in d:
            return d
    # ② 知识库匹配 (索引 — 首词 ≥4 字符防泛词)
    first = (product or "").split()[0] if (product or "").split() else ""
    if len(first) >= 4 and case_index:
        return case_index.get(first.lower(), "")
    return ""  # ③ 留空 — 不猜


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    # 用 psql 子进程 (sudo -u postgres — 避免应用层 PG 连接 env 问题)
    import subprocess as _sp
    def _pg(sql: str) -> list[list[str]]:
        r = _sp.run(["sudo", "-u", "postgres", "psql", "-d", "vibedollar",
                     "-t", "-A", "-F", "|", "-c", sql],
                    capture_output=True, text=True)
        return [ln.split("|") for ln in r.stdout.strip().splitlines()
                if ln.strip()]

    rows = _pg("SELECT id, product FROM product_subs "
               "WHERE (domain IS NULL OR domain='') AND status='active' "
               "ORDER BY id")
    if args.limit:
        rows = rows[:args.limit]
    case_index = _load_case_index()
    updates = []
    ok = fail = 0
    for row in rows:
        sub_id = row[0]
        product = row[1] if len(row) > 1 else ""
        dom = _extract_domain(product or "", case_index)
        if dom:
            updates.append((sub_id, dom))
            ok += 1
            print(f"✅ sub{sub_id} {(product or '')[:25]}: {dom}")
        else:
            fail += 1
            print(f"⚠️  sub{sub_id} {(product or '')[:25]}: 无可靠域名")
    if updates:
        # 生成 UPDATE SQL 文件 → psql -f (错误可见 — 2026-08-29 静默失败修复)
        sql = "\n".join(
            f"UPDATE product_subs SET domain='{d}' WHERE id={sid};"
            for sid, d in updates)
        tmp = "/tmp/backfill_domain.sql"
        Path(tmp).write_text(sql, encoding="utf-8")
        r = _sp.run(["sudo", "-u", "postgres", "psql", "-d", "vibedollar",
                     "-v", "ON_ERROR_STOP=1", "-f", tmp],
                    capture_output=True, text=True)
        if r.returncode:
            print(f"❌ UPDATE 失败: {r.stderr[-300:]}")
        else:
            print(f"✅ UPDATE 生效: {len(updates)} 条")
    print(f"\n完成: 回填 {ok} / 留空 {fail} / 总数 {len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
