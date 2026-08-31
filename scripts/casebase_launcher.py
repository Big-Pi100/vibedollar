#!/usr/bin/env python3
"""casebase_launcher.py — 案例库→订阅自动启动器 (2026-08-31)。

设计 (docs/marketing/casebase-launcher-design-20260831.md):
  管线冷启动根因修复 — A1 选材源 = 已有订阅候选 (鸡生蛋) — 本启动器
  从案例库选案例 → 登记 subscriptions → 触发 sub_operator 真实 B4
  订阅链 — 管线首次能自启动。

流程:
  ① 读案例库 (knowledge/cases/*.yaml)
  ② 过滤: 已订阅 (product_subs.product 含案例名) / 已登记
           (subscriptions.case_name) / 竞品 (is_competitor)
  ③ 挑选: 描述完整优先 (tagline/description 词数 — 组装 ≥20 词描述
           的前提 — 2026-08-31 review: 官网/邮箱无字段 — 探测属 A1 草稿
           阶段 — 订阅了邮箱探测不到的案例由 A1 标记待人工补)
  ④ 组装: name + tagline + description → ≤4000 字符
  ⑤ 登记: subscriptions (status=采集中 — 填补 A1 改'候选足'后的
           '采集中'无写入者 — 与 B4 语义一致)
  ⑥ 触发: sub_operator --subscribe (真实订阅链 — 竞品检查/负载分配/
           vibe_subscribe/回写)

用法 (VPS):
  python casebase_launcher.py --run --n=3    # 建 3 个订阅
  python casebase_launcher.py --dry-run      # 只看会选谁
"""
import argparse
import os
import sqlite3
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)
KB_DIR = os.path.join(ROOT, "knowledge", "cases")
if not os.path.isdir(KB_DIR):
    KB_DIR = "/opt/vibedollar/knowledge/cases"
DB = "/opt/vibedollar/marketing/marketing.db"


def _load_cases() -> list[dict]:
    """读案例库 yaml — 返回 [{name, tagline, description, is_competitor}]。"""
    import glob
    import yaml
    out = []
    for f in glob.glob(os.path.join(KB_DIR, "*.yaml")):
        try:
            doc = yaml.safe_load(open(f, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        name = str(doc.get("name") or "").strip()
        if not name:
            continue
        tagline = str(doc.get("tagline") or "").strip()
        desc = str(doc.get("description") or "").strip()
        out.append({
            "name": name,
            "tagline": tagline,
            "description": desc,
            "is_competitor": bool(doc.get("is_competitor")),
            "words": len((tagline + " " + desc).split()),
        })
    return out


def _already_subscribed(conn, name: str) -> bool:
    """已订阅/已登记过滤 — name 出现在 product_subs.product 或
    subscriptions.case_name 前缀。"""
    import os
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
    from vibedollar_v2.pipeline.db import db_conn
    try:
        pg = db_conn()
        r = pg.execute(
            "SELECT 1 FROM product_subs WHERE product LIKE ? LIMIT 1",
            (name[:30] + "%",)).fetchone()
        pg.close()
        if r:
            return True
    except Exception:  # noqa: BLE001
        pass
    r2 = conn.execute(
        "SELECT 1 FROM subscriptions WHERE case_name LIKE ? LIMIT 1",
        (name[:20] + "%",)).fetchone()
    return bool(r2)


def _build_desc(c) -> str:
    """组装 ≥20 词描述 (≤4000 字符)。"""
    # name 后加 ":" — 保证按 ":" 截产品名有效 (无冒号 → split 失效 → slug
    # 全描述超长 — OSError 36 — 2026-08-31)
    parts = [c["name"] + ":"]
    if c["tagline"]:
        parts.append(c["tagline"])
    if c["description"]:
        parts.append(c["description"])
    desc = " ".join(parts)
    # 2026-08-31 review: <20 词由挑选层跳过 (宁缺勿猜) — 这里不补通用话术
    return desc[:4000]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="真实执行 (登记+触发订阅)")
    ap.add_argument("--dry-run", action="store_true", help="只看候选不执行")
    ap.add_argument("--n", type=int, default=3, help="本次建几个订阅 (默认 3)")
    args = ap.parse_args()

    if not args.run and not args.dry_run:
        print("用法: --run 或 --dry-run")
        return

    cases = _load_cases()
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    # 过滤
    cands = []
    for c in cases:
        if c["is_competitor"]:
            continue
        if _already_subscribed(conn, c["name"]):
            continue
        cands.append(c)

    # 挑选: 描述完整优先 (词数降序 — 组装 ≥20 词前提)
    # 2026-08-31 review: <20 词案例**跳过不订阅** (宁缺勿猜 — 原实现
    # 兜底补通用话术 "Independent software product..." — 词表生成基于
    # 通用话术 → 订阅搜索跑偏全噪音 — 宁可少订阅不可假订阅)
    cands = [c for c in cands if c["words"] >= 20]
    cands.sort(key=lambda c: c["words"], reverse=True)
    picks = cands[: args.n]

    print(f"案例库 {len(cases)} | 过滤后候选 {len(cands)} | 本次选 {len(picks)}")
    if args.dry_run:
        for c in picks:
            print(f"  [dry] {c['name']} ({c['words']} 词)")
        conn.close()
        return

    # 登记 + 触发
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    made = 0
    for c in picks:
        desc = _build_desc(c)
        conn.execute(
            "INSERT INTO subscriptions (case_name, status, created_at, "
            "updated_at) VALUES (?,?,?,?)",
            (desc, "采集中", now, now))
        made += 1
        print(f"  ✅ 登记 {c['name']} (采集中 — {c['words']} 词描述)")
    conn.commit()
    conn.close()
    print(f"登记 {made} 条 — 触发 sub_operator 订阅链...")

    if made:
        r = subprocess.run(
            ["/opt/vibedollar/venv/bin/python",
             os.path.join(HERE, "sub_operator.py"), "--subscribe"],
            capture_output=True, text=True, timeout=180)
        print(r.stdout[-500:] if r.stdout else r.stderr[-400:])
    print("完成")


if __name__ == "__main__":
    main()
