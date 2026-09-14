"""[已停用 · 依赖表已清理] P4 帖驱动匹配 (2026-08-25): 新帖 → tsvector @@ 行业词 → 候选 (PG 模式)。

状态 (2026-09-12):
  · 调度已于 2026-08-28 关闭 (v3_scheduler `if False and is_pg()` — owner 拍板:
    "行业词入池违背 V2 复兴定调, 需数据基础 ≥10万条评分-交付, 阶段 3 重建");
  · 其依赖的 `industry_keywords` / `product_industries` 已于 2026-09-12 从生产库
    清理 (owner 定调「都清理」) → **本模块当前不可运行**。
  恢复路径 (阶段 3): scripts/industry/seed_words.py → map_products.py 重建两张表,
  再恢复调度。见 docs/pg-schema-producers-consumers-20260912.md §4.7。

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
from vibedollar_v2.pipeline.db import db_conn, url_hash as _url_hash

BATCH = 500
# R34 (2026-08-26): backfill 硬超时 (对齐词搜索 R8 的 300s) — 防重启后
# 全量重扫同步阻塞调度 (3h31min 停摆实证) — 独立常量便于调整
BACKFILL_TIMEOUT_SEC = 300


def _load_cursor() -> int:
    """R34: 断点持久化读 — pd_cursor 表 (DB — 重启不丢) → 增量恢复。"""
    try:
        c = db_conn()
        try:
            r = c.execute("SELECT value FROM pd_cursor WHERE key='last_pid'").fetchone()
            if r and r[0]:
                return int(r[0])
        finally:
            c.close()
    except Exception:  # noqa: BLE001 — 断点读失败退化为进程内
        pass
    return 0


def _save_cursor(pid: int) -> None:
    """R34: 断点持久化写 — 每批后存 (崩溃最多重扫 1 批 500 帖)。"""
    try:
        c = db_conn()
        try:
            c.execute("""INSERT INTO pd_cursor (key, value) VALUES ('last_pid', ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (str(pid),))
            c.commit()
        finally:
            c.close()
    except Exception:  # noqa: BLE001 — 断点写失败不影响匹配
        pass


def _match_batch(c, offset_id, limit=BATCH):
    """匹配一批新帖 (pid > offset): 帖 tsvector @@ 行业词 → 产品候选。

    2026-09-12: 前置表已清理 → 快速失败 (比 "relation does not exist" 清楚)。
    """
    _ok = c.execute("SELECT count(1) FROM information_schema.tables "
                    "WHERE table_name IN ('industry_keywords','product_industries')"
                    ).fetchone()[0]
    if _ok < 2:
        raise RuntimeError(
            "post_driven_match 已停用且依赖表已清理 (2026-09-12): "
            "industry_keywords / product_industries 不存在。"
            "恢复步骤见本模块 docstring / docs/pg-schema-producers-consumers-"
            "20260912.md §4.7")
    rows = c.execute("""
        SELECT p.pid, p.sub, p.title, p.url
        FROM post_store p WHERE p.pid > %s ORDER BY p.pid LIMIT %s
    """, (offset_id, limit)).fetchall()
    if not rows:
        return None, 0, {}
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    made = 0
    by_sub = {}  # R35 P0-③: subreddit → 本轮新增数
    max_id = rows[-1][0]
    for pid, sub, title, url in rows:
        if not url or not title:
            continue
        # 帖 → 命中行业 (预计算 tsv @@ 行业词 — 2026-08-25 G2 修复:
        # 用 post_store.tsv 列 [title+body 入库时预计算 + GIN 索引], 非查询时逐行)
        try:
            # R35 (2026-08-27 候选质量修复 P0-①): 带命中词 kw —
            # 每行业取命中数最大词 (DISTINCT ON + count DESC — 行为
            # 确定) → 入池带 kw → 用户评分可关联行业词 (断点 2 解除)
            hits = c.execute("""
                SELECT DISTINCT ON (k.industry_id) k.industry_id, k.kw, count(*) AS n
                FROM industry_keywords k, post_store p
                WHERE p.pid = %s AND p.tsv @@ websearch_to_tsquery('english', k.kw)
                  AND k.status='active'
                GROUP BY k.industry_id, k.kw
                ORDER BY k.industry_id, count(*) DESC
            """, (pid,)).fetchall()
        except Exception:
            c.rollback()  # 部分行业词 websearch 语法失败 — 回滚跳过该帖
            continue
        if not hits:
            continue
        # 行业 → 产品 (sub_id)
        for iid, kw, n_hit in hits:
            subs = c.execute("""
                SELECT DISTINCT ps.id, ps.api_key FROM product_subs ps
                JOIN products p2 ON p2.product_id = ps.product_id
                JOIN product_industries pi ON pi.product_id = p2.product_id
                WHERE pi.industry_id = %s AND ps.status = 'active'
            """, (iid,)).fetchall()
            for sub_id, api_key in subs:
                try:
                    # 2026-08-28 (综合修复 5.2): 加 body 列 (停用中 — 重建时补真 body)
                    # C5 (§2.4.2): 唯一键 = (sub_id, url_hash) — 插入需带 md5(url)
                    c.execute("""INSERT INTO lead_pool
                        (sub_id, api_key, url, url_hash, title, body, subreddit, score, reason, intent, kw, kw_type, status, created_at, delivered_at, sent_at)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'',%s,'industry', 'new', %s, '', '')
                        ON CONFLICT DO NOTHING""",
                              (sub_id, api_key, url, _url_hash(url),
                               title[:200], "",
                               sub, n_hit, f"industry:{iid}", kw, now))
                    made += 1
                    # R35 P0-③: by_sub 聚合 (record_sub 数据源 — sub=subreddit)
                    by_sub[sub] = by_sub.get(sub, 0) + 1
                except Exception:
                    c.rollback()  # 事务中止恢复 — 防 InFailedSqlTransaction 连锁
                    break
        c.commit()
    return max_id, made, by_sub


# R13 P1 (2026-08-25): 增量断点 — 原每轮 last_id=0 全表重扫 (2.4万帖 ×
# 2593 行业词 JOIN 每 30min — 持续负载浪费); 模块级断点进程内记忆,
# 只扫新帖 (重启后回扫一次可接受)
_LAST_PID = 0


def backfill(limit=100000, from_zero=False):
    """全量回填: 现有 post_store → 候选 (帖驱动)。增量: 断点后只扫新帖。

    R34 (2026-08-26): 断点持久化 (pd_cursor — 重启不丢) + 5min 硬超时
    (对齐词搜索 — 防全扫同步阻塞调度) — --from-zero 强制全量 (手动)。
    """
    global _LAST_PID
    c = db_conn()
    try:
        # C5 (§2.4.2): 唯一键已改 (sub_id, url_hash) — 原先在这里重建的
        # idx_lead_sub_url(sub_id, url) 是废旧索引 (67 MB 冗余), 不再建;
        # (sub_id, url_hash) 的索引由 _init_db 的唯一索引 uq_lead_pool_sub_urlhash
        # 覆盖, 这里无需再建副本。
        c.execute("CREATE TABLE IF NOT EXISTS pd_cursor (key TEXT PRIMARY KEY, value TEXT)")
        c.commit()
    except Exception:  # noqa: BLE001
        pass
    last_id = 0 if from_zero else (_load_cursor() or _LAST_PID)
    if from_zero:
        _LAST_PID = 0
    total = 0
    by_sub = {}  # R35 P0-③: subreddit → 新增 (record_sub 数据源)
    t0 = time.time()
    while True:
        if time.time() - t0 > BACKFILL_TIMEOUT_SEC:
            print(f"  ⏱ {BACKFILL_TIMEOUT_SEC}s 超时 — 断点 #{last_id} — 下轮续跑")
            break
        new_id, made, bs = _match_batch(c, last_id)
        if new_id is None:
            break
        last_id = new_id
        _LAST_PID = new_id  # R13 P1: 断点持久化 (进程内)
        _save_cursor(new_id)  # R34: DB 断点 (崩溃重扫 ≤1 批)
        total += made
        for k, v in bs.items():
            by_sub[k] = by_sub.get(k, 0) + v
        print(f"  批次至 #{last_id}: +{made} 候选 (累计 {total})")
        if made == 0 and new_id == last_id:
            break
    c.close()
    print(f"回填完成: {total} 候选, {time.time()-t0:.0f}s")
    return {"total": total, "by_sub": by_sub}


if __name__ == "__main__":
    if "--backfill" in sys.argv:
        n = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 100000
        backfill(n, from_zero="--from-zero" in sys.argv)  # R34: 手动全量重置
    else:
        print("用法: --backfill [--limit N]")
