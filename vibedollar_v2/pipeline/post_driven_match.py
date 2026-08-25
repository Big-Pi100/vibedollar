"""P4 帖驱动匹配 (2026-08-25): 新帖 → tsvector @@ 行业词 → 候选 (PG 模式)。

原理 (架构 §五-f Q1): 帖驱动 = 帖 tsvector @@ 行业词 (每帖 1 次查询, 非笛卡尔积)
  新帖入库 → 命中行业 → product_industries → 产品 (sub_id) → lead_pool 候选
  复杂度: 帖 × 命中词 (远小于 帖 × 总词数)
用法: python -m vibedollar_v2.pipeline.post_driven_match --backfill [--limit N]
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from vibedollar_v2.pipeline.db import db_conn

BATCH = 500


def _match_batch(c, offset_id, limit=BATCH):
    """匹配一批新帖 (pid > offset): 帖 tsvector @@ 行业词 → 产品候选。"""
    rows = c.execute("""
        SELECT p.pid, p.sub, p.title, p.url
        FROM post_store p WHERE p.pid > %s ORDER BY p.pid LIMIT %s
    """, (offset_id, limit)).fetchall()
    if not rows:
        return None, 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    made = 0
    max_id = rows[-1][0]
    for pid, sub, title, url in rows:
        if not url or not title:
            continue
        # 帖 → 命中行业 (预计算 tsv @@ 行业词 — 2026-08-25 G2 修复:
        # 用 post_store.tsv 列 [title+body 入库时预计算 + GIN 索引], 非查询时逐行)
        try:
            hits = c.execute("""
                SELECT DISTINCT k.industry_id, count(*) AS n
                FROM industry_keywords k, post_store p
                WHERE p.pid = %s AND p.tsv @@ websearch_to_tsquery('english', k.kw)
                GROUP BY k.industry_id
            """, (pid,)).fetchall()
        except Exception:
            c.rollback()  # 部分行业词 websearch 语法失败 — 回滚跳过该帖
            continue
        if not hits:
            continue
        # 行业 → 产品 (sub_id)
        for iid, n_hit in hits:
            subs = c.execute("""
                SELECT DISTINCT ps.id, ps.api_key FROM product_subs ps
                JOIN products p2 ON p2.product_id = ps.product_id
                JOIN product_industries pi ON pi.product_id = p2.product_id
                WHERE pi.industry_id = %s AND ps.status = 'active'
            """, (iid,)).fetchall()
            for sub_id, api_key in subs:
                try:
                    c.execute("""INSERT INTO lead_pool
                        (sub_id, api_key, url, title, subreddit, score, reason, intent, status, created_at)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,'', 'new', %s)
                        ON CONFLICT DO NOTHING""",
                              (sub_id, api_key, url, title[:200], sub, n_hit, f"industry:{iid}", now))
                    made += 1
                except Exception:
                    c.rollback()  # 事务中止恢复 — 防 InFailedSqlTransaction 连锁
                    break
        c.commit()
    return max_id, made


# R13 P1 (2026-08-25): 增量断点 — 原每轮 last_id=0 全表重扫 (2.4万帖 ×
# 2593 行业词 JOIN 每 30min — 持续负载浪费); 模块级断点进程内记忆,
# 只扫新帖 (重启后回扫一次可接受)
_LAST_PID = 0


def backfill(limit=100000):
    """全量回填: 现有 post_store → 候选 (帖驱动)。增量: 断点后只扫新帖。"""
    global _LAST_PID
    c = db_conn()
    c.execute("CREATE INDEX IF NOT EXISTS idx_lead_sub_url ON lead_pool (sub_id, url)")
    last_id = _LAST_PID
    total = 0
    t0 = time.time()
    while True:
        new_id, made = _match_batch(c, last_id)
        if new_id is None:
            break
        last_id = new_id
        _LAST_PID = new_id  # R13 P1: 断点持久化 (进程内)
        total += made
        print(f"  批次至 #{last_id}: +{made} 候选 (累计 {total})")
        if made == 0 and new_id == last_id:
            break
    c.close()
    print(f"回填完成: {total} 候选, {time.time()-t0:.0f}s")
    return total


if __name__ == "__main__":
    if "--backfill" in sys.argv:
        n = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 100000
        backfill(n)
    else:
        print("用法: --backfill [--limit N]")
