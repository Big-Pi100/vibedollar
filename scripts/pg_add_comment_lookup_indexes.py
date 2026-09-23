#!/usr/bin/env python3
"""comment_store 两条**查询路径缺失的索引** (一次性迁移, §3.31)。

为什么要这个脚本 (owner 2026-09-24: "触达建议…每次拉取都很慢?"):

实测 (2026-09-24 凌晨, comment_store = 11,236,390 行 / 8.3 GB):
  · 一次 `vibe_outreach_advice` = **25–44 秒** (同一线索连调两次一样慢 → 无缓存);
  · cProfile 定位到**两条**全表扫描 (8.3 GB Parallel Seq Scan), 与"线索多寡"无关:
      ① `top_replies` → `_ask_counts` / `_ask_samples`:
         `WHERE parent_id IN (…) AND (body ILIKE … ×15)` —— **parent_id 无索引**
         → 各 12 s, 合计 ~24 s (即使该 sub 一条候选都没有, 也要扫全表);
      ② `style_corpus` 的跨 sub 分布:
         `SELECT author, sub, COUNT(*), SUM(score) … WHERE author IN (…)`
         —— **author 无索引** → 8–12 s。
  两者相加 ≈ 一次建议的全部耗时。加上索引后应回落到**亚秒级**。

为什么**不**放进 `post_store._pg_ensure_schema`:
  2026-09-13 事故 —— `CREATE INDEX IF NOT EXISTS` 在**每请求的 init 路径**上抢表锁
  4 小时 (PG 先拿锁再判断对象是否存在), 所有新进程卡在 init_tables (见 post_store.py
  的 `_PG_SCHEMA_DONE` / `_pg_try_ddl` 注释)。11M 行 / 8.3 GB 的索引构建要**几分钟**,
  放进热路径等于重演该事故 —— 所以走**一次性迁移脚本**:
    · `CREATE INDEX CONCURRENTLY` = 不阻塞采集写入 (pull 腿照常入库);
    · 先查 `pg_indexes` (纯 SELECT) → 幂等, 可反复跑;
    · 构建失败会留下 INVALID 索引 → 本脚本先 `DROP INDEX CONCURRENTLY` 再重建。

用法:
    python scripts/pg_add_comment_lookup_indexes.py            # dry-run (只报缺哪些)
    python scripts/pg_add_comment_lookup_indexes.py --apply    # 建索引 (可重复跑)
    python scripts/pg_add_comment_lookup_indexes.py --verify    # 只跑 EXPLAIN 对比
"""
from __future__ import annotations

import argparse
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

sys.path.insert(0, ".") if "." not in sys.path else None

# (索引名, 建索引子句, 为什么)
INDEXES = [
    ("idx_comment_author_sub",
     "ON comment_store (author, lower(sub)) INCLUDE (score)",
     "style_corpus 跨 sub 分布: author IN (…) GROUP BY author, sub (count+sum) "
     "→ 索引覆盖 (INCLUDE score) = Index Only Scan, 不再 8.3GB 全表扫"),
    ("idx_comment_parent_id",
     "ON comment_store (parent_id)",
     "top_replies 追问统计/取样: parent_id IN (…) AND body ILIKE … "
     "→ Bitmap Index Scan, 不再各 12s 全表扫"),
]

# 验证: 两条**真实**查询形状 (与业务代码逐字同形, 只是参数取一个已知有数据的 sub)
_VERIFY = [
    ("author 分布", "SELECT author, sub, COUNT(*), SUM(COALESCE(score,0)) "
                    "FROM comment_store WHERE author IN ('x','y') GROUP BY author, sub"),
    ("parent_id 追问", "SELECT parent_id, COUNT(1) FROM comment_store "
                       "WHERE parent_id IN ('t1_x','t1_y') AND body ILIKE '%share%' "
                       "GROUP BY parent_id"),
]


class _AutoCur:
    """autocommit 游标 (CREATE INDEX CONCURRENTLY 不能在事务块里跑)。

    为什么不用 db.db_conn(): 那是**池化 + 短事务**语义 (psycopg2 默认非 autocommit),
    CONCURRENTLY 在事务块里会直接报错; 这里自成一条专用连接, 用完即关。
    """

    def __init__(self):
        import psycopg2
        from vibedollar_v2.pipeline import db as _db
        self.conn = psycopg2.connect(_db._PG_DSN)
        self.conn.autocommit = True
        self.cur = self.conn.cursor()

    def execute(self, sql, args=None):
        self.cur.execute(sql, args) if args else self.cur.execute(sql)
        return self.cur

    def fetchone(self):
        return self.cur.fetchone()

    def fetchall(self):
        return self.cur.fetchall()

    def close(self):
        try:
            self.cur.close()
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass


def _conn() -> "_AutoCur":
    return _AutoCur()


def _index_state(c, name: str) -> str:
    """'ok' / 'invalid' / '' —— 纯 catalog 查询, 不拿表锁。"""
    try:
        r = c.execute("SELECT i.indisvalid FROM pg_index i "
                      "JOIN pg_class t ON t.oid = i.indexrelid WHERE t.relname = %s",
                      (name,)).fetchone()
        if not r:
            return ""
        return "ok" if r[0] else "invalid"
    except Exception as e:  # noqa: BLE001
        print(f"[index] 索引状态检查失败 {name}: {e!r}", flush=True)
        return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="comment_store 查询路径索引 (一次性迁移)")
    ap.add_argument("--apply", action="store_true", help="真的建索引 (默认只报告)")
    ap.add_argument("--verify", action="store_true", help="只跑 EXPLAIN ANALYZE 对比")
    a = ap.parse_args()

    c = _conn()
    try:
        if a.verify:
            return _verify(c)
        missing = []
        for name, clause, why in INDEXES:
            st = _index_state(c, name)
            print(f"  {name:26s} {st or '(缺失)':8s} — {why}", flush=True)
            if st != "ok":
                missing.append((name, clause, st))
        if not missing:
            print("\n两条索引都在且有效 —— 无需动作。", flush=True)
            return 0
        if not a.apply:
            print(f"\n缺 {len(missing)} 条索引 (dry-run; 加 --apply 建)。", flush=True)
            return 0
        bad = 0
        for name, clause, st in missing:
            t0 = time.time()
            if st == "invalid":
                print(f"[index] {name} 是 INVALID (上次构建失败) → 先 DROP", flush=True)
                c.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            print(f"[index] 建 {name} … (CONCURRENTLY, 不阻塞写入)", flush=True)
            try:
                c.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} {clause}")
            except Exception as e:  # noqa: BLE001
                print(f"[index] {name} 构建失败: {e!r}", flush=True)
                bad += 1
                continue
            st2 = _index_state(c, name)
            print(f"[index] {name} → {st2 or '(未知)'} 用时 {time.time() - t0:.1f}s", flush=True)
            if st2 != "ok":
                bad += 1
        print("", flush=True)
        _verify(c)
        return 1 if bad else 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def _verify(c) -> int:
    print("== EXPLAIN ANALYZE (业务同形查询) ==", flush=True)
    for label, sql in _VERIFY:
        try:
            rows = c.execute("EXPLAIN (ANALYZE, BUFFERS) " + sql).fetchall()
            plan = " | ".join(str(r[0]) for r in rows)
            node = ""
            for key in ("Index Only Scan", "Bitmap Index Scan", "Index Scan", "Seq Scan"):
                if key in plan:
                    node = key
                    break
            exec_ms = ""
            for line in plan.split(" | "):
                if "Execution Time" in line:
                    exec_ms = line.strip()
            print(f"  {label:16s} {node or '?':18s} {exec_ms}", flush=True)
            print(f"      {plan[:150]}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"  {label}: EXPLAIN 失败 {e!r}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
