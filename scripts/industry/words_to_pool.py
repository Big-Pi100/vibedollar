"""P3 行业词入词池 (2026-08-25): industry_keywords → word_queue 聚合。

ref_count = 引用产品数 (经 product_industries) — 词搜调度用
priority: 行业词低频 (M1: 覆盖广, 1 次搜索 N 产品受益 → 低频轮询)

2026-08-25 Review 4 修复:
  W1: sqlite3.connect → db_conn() 双后端 (原写 SQLite 与主系统 PG 分裂)
  W2: ref_count 叠加 += → 重算 = (全量聚合语义 — 每次运行翻倍)
  W3: 显式 setdefault PG (防环境未设默认 sqlite)
"""
import os, sys, time

os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
DB = os.environ.get("VIBEDOLLAR_DB", "/opt/vibedollar/data/mcp_store.db")

def run(dry=False):
    _root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if _root not in sys.path:
        sys.path.insert(0, _root)
    from vibedollar_v2.pipeline.db import db_conn
    c = db_conn()
    # 每行业词 → 引用产品数
    rows = c.execute("""
        SELECT k.kw, COUNT(DISTINCT pi.product_id) AS refs
        FROM industry_keywords k
        JOIN industries i ON i.industry_id = k.industry_id
        LEFT JOIN product_industries pi ON pi.industry_id = i.industry_id
        GROUP BY k.kw HAVING COUNT(DISTINCT pi.product_id) > 0
    """).fetchall()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    added = updated = 0
    for kw, refs in rows:
        ex = c.execute("SELECT ref_count FROM word_queue WHERE kw=?", (kw,)).fetchone()
        if dry:
            added += 1
            continue
        if ex:
            # W2 (2026-08-25): 全量聚合语义 — 重算赋值 (原 += 每次运行翻倍)
            c.execute("UPDATE word_queue SET ref_count=? WHERE kw=?", (refs, kw))
            updated += 1
        else:
            c.execute("""INSERT OR IGNORE INTO word_queue
                (kw, ref_count, status, attempts, next_run_at)
                VALUES (?,?, 'pending', 0, ?)""", (kw, refs, now))
            added += 1
    c.commit()
    n = c.execute("SELECT COUNT(*) FROM word_queue").fetchone()[0]
    print(f"行业词入池: 新增 {added} / 更新 {updated} | word_queue 总数 {n} (dry={dry})")
    c.close()

if __name__ == "__main__":
    run(dry="--dry-run" in sys.argv)
