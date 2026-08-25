"""P3 行业词入词池 (2026-08-25): industry_keywords → word_queue 聚合。

ref_count = 引用产品数 (经 product_industries) — 词搜调度用
priority: 行业词低频 (M1: 覆盖广, 1 次搜索 N 产品受益 → 低频轮询)
"""
import os, sqlite3, sys, time

DB = os.environ.get("VIBEDOLLAR_DB", "/opt/vibedollar/data/mcp_store.db")

def run(dry=False):
    c = sqlite3.connect(DB)
    # 每行业词 → 引用产品数
    rows = c.execute("""
        SELECT k.kw, COUNT(DISTINCT pi.product_id) AS refs
        FROM industry_keywords k
        JOIN industries i ON i.industry_id = k.industry_id
        LEFT JOIN product_industries pi ON pi.industry_id = i.industry_id
        GROUP BY k.kw HAVING refs > 0
    """).fetchall()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    added = updated = 0
    for kw, refs in rows:
        ex = c.execute("SELECT ref_count FROM word_queue WHERE kw=?", (kw,)).fetchone()
        if dry:
            added += 1
            continue
        if ex:
            c.execute("UPDATE word_queue SET ref_count=ref_count+? WHERE kw=?", (refs, kw))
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
