#!/usr/bin/env python3
"""V3 M7 实体化迁移 (2026-08-19 V3 方案 §5.1/里程碑 M7)。

1. product_subs 加 product_id 列 → 存量回填 (products 去重归并)
2. delivered_log 加 sub_id 列 → (api_key, url) join lead_pool 回填
3. 全量一致性校验 (无孤儿引用)

用法: python tools/v3_migrate_m7.py [--check-only]
幂等: 重复执行安全 (已迁移的跳过)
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


def migrate_product_id(c) -> dict:
    """product_subs.product → product_id (products 实体归并)。"""
    # 幂等建表 products + 列
    c.execute("""CREATE TABLE IF NOT EXISTS products (
        product_id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE, created_at TEXT)""")
    cols = {r[1] for r in c.execute("PRAGMA table_info(product_subs)").fetchall()}
    if "product_id" not in cols:
        c.execute("ALTER TABLE product_subs ADD COLUMN product_id INTEGER DEFAULT 0")

    # 存量回填: 去重提取产品 → products → 回填 product_id
    rows = c.execute(
        "SELECT id, product FROM product_subs WHERE product_id IS NULL OR product_id=0").fetchall()
    n = 0
    for sid, product in rows:
        product = (product or "").strip()
        if not product:
            continue
        c.execute("INSERT OR IGNORE INTO products (name, created_at) VALUES (?,?)",
                  (product, time.strftime("%Y-%m-%d %H:%M:%S")))
        pid = c.execute("SELECT product_id FROM products WHERE name=?",
                        (product,)).fetchone()[0]
        c.execute("UPDATE product_subs SET product_id=? WHERE id=?", (pid, sid))
        n += 1
    return {"product_subs_updated": n,
            "products_total": c.execute("SELECT COUNT(*) FROM products").fetchone()[0]}


def migrate_sub_id(c) -> dict:
    """delivered_log 加 sub_id → (api_key, url) join lead_pool 回填。"""
    cols = {r[1] for r in c.execute("PRAGMA table_info(delivered_log)").fetchall()}
    if "sub_id" not in cols:
        c.execute("ALTER TABLE delivered_log ADD COLUMN sub_id INTEGER DEFAULT 0")

    rows = c.execute(
        "SELECT d.id, d.api_key, d.url FROM delivered_log d "
        "WHERE d.sub_id IS NULL OR d.sub_id=0").fetchall()
    n = 0
    for did, api_key, url in rows:
        # lead_pool 找归属订阅 (同 api_key + 同 url)
        sub = c.execute(
            "SELECT sub_id FROM lead_pool WHERE api_key=? AND url=? "
            "ORDER BY id LIMIT 1", (api_key, url)).fetchone()
        if sub:
            c.execute("UPDATE delivered_log SET sub_id=? WHERE id=?", (sub[0], did))
            n += 1
        else:
            # 无 lead_pool 记录 → 按 api_key 的任意 active 订阅兜底 (或留 0)
            sub2 = c.execute(
                "SELECT id FROM product_subs WHERE api_key=? AND status='active' "
                "ORDER BY id LIMIT 1", (api_key,)).fetchone()
            if sub2:
                c.execute("UPDATE delivered_log SET sub_id=? WHERE id=?", (sub2[0], did))
                n += 1
    return {"delivered_updated": n}


def verify(c) -> dict:
    """一致性校验: 无孤儿引用。

    delivered_log.sub_id=0 分两类:
      - 历史遗留 (v2.2 订阅模式前 vibe_reddit/测试交付, api_key 无订阅) → 允许, 报告
      - 真孤儿 (api_key 有订阅但交付未归属) → 必须为 0
    """
    orphans_sub = c.execute(
        "SELECT COUNT(*) FROM product_subs s LEFT JOIN products p "
        "ON p.product_id = s.product_id WHERE s.product_id IS NULL OR s.product_id=0 "
        "OR p.product_id IS NULL").fetchone()[0]
    # 真孤儿: 该账号有订阅但交付 sub_id=0
    orphans_del = c.execute(
        "SELECT COUNT(*) FROM delivered_log d WHERE (d.sub_id IS NULL OR d.sub_id=0) "
        "AND EXISTS (SELECT 1 FROM product_subs ps WHERE ps.api_key=d.api_key)").fetchone()[0]
    # 历史遗留: 该账号无订阅 (v2.2 前交付)
    legacy_del = c.execute(
        "SELECT COUNT(*) FROM delivered_log d WHERE (d.sub_id IS NULL OR d.sub_id=0) "
        "AND NOT EXISTS (SELECT 1 FROM product_subs ps WHERE ps.api_key=d.api_key)").fetchone()[0]
    dup_products = c.execute(
        "SELECT name, COUNT(*) FROM products GROUP BY name HAVING COUNT(*)>1").fetchall()
    return {"orphan_product_subs": orphans_sub, "orphan_delivered": orphans_del,
            "legacy_delivered": legacy_del, "dup_products": len(dup_products)}


def main():
    check_only = "--check-only" in sys.argv
    c = _conn()
    try:
        if check_only:
            print("一致性校验:", verify(c))
            return
        r1 = migrate_product_id(c)
        r2 = migrate_sub_id(c)
        c.commit()
        v = verify(c)
        print("迁移结果:")
        print(f"  product_subs 回填: {r1['product_subs_updated']} (products 总 {r1['products_total']})")
        print(f"  delivered_log 回填: {r2['delivered_updated']}")
        print(f"  校验: 孤儿订阅={v['orphan_product_subs']} 真孤儿交付={v['orphan_delivered']} "
              f"历史遗留交付={v['legacy_delivered']} 重复产品={v['dup_products']}")
        ok = v["orphan_product_subs"] == 0 and v["orphan_delivered"] == 0 and v["dup_products"] == 0
        print("M7 迁移" + ("全部通过 ✅" if ok else "存在残留 ❌"))
    finally:
        c.close()


if __name__ == "__main__":
    main()
