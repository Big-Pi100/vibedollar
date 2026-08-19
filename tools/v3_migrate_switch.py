#!/usr/bin/env python3
"""V3 全量切换迁移 (2026-08-19, V2→V3)。

1. keyword_monitor → product_keywords (source_products 逗号列表 → 各 product_id)
2. product_subs 加 product_en 列 (翻译缓存, V3 打分用英文)
3. sub_monitor active → sub_pull_state 行 (10min 起步, tick 接管)
4. job_queue 标记 (V3 接管, 不再消费)

用法: python tools/v3_migrate_switch.py
幂等: 重复执行安全
"""
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(ROOT / "data" / "mcp_store.db")))


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(str(DB_PATH), timeout=15)


def migrate(c) -> dict:
    r = {}

    # 1. keyword_monitor → product_keywords
    n_kw = 0
    rows = c.execute(
        "SELECT kw, source_products, status FROM keyword_monitor").fetchall()
    for kw, src, status in rows:
        if status != "active":
            continue
        products = [p.strip() for p in (src or "").split(",") if p.strip()]
        for prod in products:
            pid = c.execute("SELECT product_id FROM products WHERE name=?",
                            (prod,)).fetchone()
            if not pid:
                continue
            c.execute("INSERT OR IGNORE INTO product_keywords "
                      "(product_id, kw, status, created_at) VALUES (?,?,?,?)",
                      (pid[0], kw, "active", time.strftime("%Y-%m-%d %H:%M:%S")))
            n_kw += 1
    r["keyword_monitor_migrated"] = n_kw

    # 2. product_subs 加 product_en 列
    cols = {x[1] for x in c.execute("PRAGMA table_info(product_subs)").fetchall()}
    if "product_en" not in cols:
        c.execute("ALTER TABLE product_subs ADD COLUMN product_en TEXT DEFAULT ''")
        r["product_en_col"] = "added"
    else:
        r["product_en_col"] = "exists"

    # 3. sub_monitor active → sub_pull_state (幂等) — 1h 起步 (§10.5 校准, review 修正)
    n_sub = 0
    for (sub,) in c.execute("SELECT sub FROM sub_monitor WHERE status='active'"):
        c.execute("INSERT OR IGNORE INTO sub_pull_state "
                  "(sub, current_interval, created_at) VALUES (?, 3600, ?)",
                  (sub, time.strftime("%Y-%m-%d %H:%M:%S")))
        n_sub += 1
    r["sub_pull_state_seeded"] = n_sub

    # 4. word_queue 引用计数重算 (product_keywords 迁移后)
    n_q = 0
    for (kw,) in c.execute(
            "SELECT DISTINCT kw FROM product_keywords WHERE status='active'"):
        rc = c.execute("SELECT COUNT(*) FROM product_keywords "
                       "WHERE kw=? AND status='active'", (kw,)).fetchone()[0]
        c.execute("INSERT INTO word_queue (kw, ref_count, status, created_at) "
                  "VALUES (?,?,?,?) ON CONFLICT(kw) DO UPDATE SET ref_count=?",
                  (kw, rc, "pending", time.strftime("%Y-%m-%d %H:%M:%S"), rc))
        n_q += 1
    r["word_queue_synced"] = n_q

    # 5. job_queue 标记 (V3 接管, 丢弃存量)
    r["job_queue_leftover"] = c.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]
    c.execute("UPDATE job_queue SET status='failed', "
              "last_error='V3 switch: job_queue retired' "
              "WHERE status IN ('pending','running')")
    return r


def main():
    c = _conn()
    try:
        r = migrate(c)
        c.commit()
        print("V2→V3 切换迁移:", r)
        print("完成 ✅ (备份: mcp_store.db.bak_v3switch_*)")
    finally:
        c.close()


if __name__ == "__main__":
    main()
