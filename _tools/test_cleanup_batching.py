#!/usr/bin/env python3
"""白盒: cleanup_expired / cleanup_comments 的分批清理 (2026-09-13 加固)。

事故背景: 原实现单事务删 150 万+ 行 → 跑 4.5 小时全程持 RowExclusiveLock,
进程被杀整批回滚。本测试用假 conn 模拟"待删 150 万行", 断言:

  A) 分批: 150 万行 → 75 批 × 2 万, **每批都 commit** (进度持久)
  B) 物化只读: 待删集合由 INSERT...SELECT 建 (无 DELETE), 且查询里
     tier 判断与保底窗口都用 LOWER(sub) — 修大小写漂移误删
  C) 互斥: advisory lock 拿不到 → 直接跳过, 一条 DELETE 都不发
  D) 时间预算: 预算到 → 停止循环并打印剩余 (不无限跑)
  E) 收尾: 队列表 DROP + advisory unlock 一定执行 (池化连接不留残留)

用法: python _tools/test_cleanup_batching.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "sqlite")

from vibedollar_v2.pipeline import post_store as ps  # noqa: E402

FAILS = []


def check(cond, label):
    print(("  OK   " if cond else "  FAIL ") + label)
    if not cond:
        FAILS.append(label)


class FakeCursor:
    def __init__(self, row=None, rowcount=0, rows=None):
        self._row = row
        self.rowcount = rowcount
        self._rows = rows if rows is not None else []

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class FakeConn:
    """模拟一个含 N 行待删的队列表 + 逐批 rowcount 递减。"""

    def __init__(self, n_rows=1_500_000, lock=True, budget_exceeded_after=None):
        self.sql = []
        self.commits = 0
        self.n_rows = n_rows
        self.total = n_rows
        self.lock = lock
        self.batches = 0
        self.budget_after = budget_exceeded_after
        self.dropped = []
        self.unlocked = False
        self.analyzed = []

    def execute(self, sql, args=None):
        s = " ".join(sql.split())
        self.sql.append(s)
        if s.startswith("SELECT pg_try_advisory_lock"):
            return FakeCursor({"l": self.lock})
        if s.startswith("PRAGMA table_info"):
            # delivered_log 确有 post_id 列 (兼容桥返回 name 在第 1 位)
            return FakeCursor(rows=[(0, "post_id", "text", 1, "", 0)])
        if s.startswith("SELECT pg_advisory_unlock_all"):
            self.unlocked = True
            return FakeCursor({"u": True})
            self.unlocked = True
            return FakeCursor({"u": True})
        if s.startswith("SELECT COUNT(*)"):
            return FakeCursor({"c": self.n_rows})
        if s.startswith("DROP TABLE"):
            self.dropped.append(s)
            return FakeCursor()
        if s.startswith("ANALYZE"):
            self.analyzed.append(s.split()[1])
            return FakeCursor()
        if s.startswith("WITH d AS (DELETE"):
            batch = (args or (ps.CLEANUP_BATCH,))[0]
            n = min(batch, self.n_rows)
            self.n_rows -= n
            self.batches += 1
            return FakeCursor(rowcount=n)
        return FakeCursor()

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        pass


def run_cleanup(fake, fn="expired"):
    ps._conn = lambda: fake  # 注入假连接
    return ps.cleanup_expired() if fn == "expired" else ps.cleanup_comments()


print("\n[A] 150 万行 → 75 批 × 2 万, 每批 commit")
fake = FakeConn(n_rows=1_500_000)
n = run_cleanup(fake)
check(n == 1_500_000, "删除行数守恒 (实 %d)" % n)
check(fake.batches == 76, "批次数 = 75 实批 + 1 终止空批 (实 %d)" % fake.batches)
check(fake.commits >= 75, "提交次数 ≥ 批次数 (实 %d) — 进度持久" % fake.commits)
check(fake.n_rows == 0, "队列已清空")
del_sql = [s for s in fake.sql if s.startswith("WITH d AS (DELETE")]
check(all("LIMIT" in s for s in del_sql), "每条 DELETE 都带 LIMIT (有界事务)")
check(fake.dropped and fake.unlocked, "收尾: DROP 队列表 + advisory unlock 都执行")

print("\n[B] 大小写归一 + 物化为只读")
mat = [s for s in fake.sql if s.startswith("INSERT INTO _expired_ids")]
check(len(mat) == 2, "两条物化 INSERT (deep + 非deep) — 实 %d" % len(mat))
check(all(("LOWER(sub) IN (SELECT LOWER(sub) FROM sub_reserve" in s
           or "LOWER(p.sub) IN (SELECT LOWER(sub) FROM sub_reserve" in s
           or "LOWER(sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve" in s
           or "LOWER(p.sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve" in s) for s in mat),
      "tier 判断用 LOWER(sub) (大小写漂移不再误删)")
check(any("PARTITION BY LOWER(sub)" in s for s in mat),
      "每 sub 保底 3000 按 LOWER(sub) 分区 (不再被拼写拆散)")
check(all("sub IN (SELECT sub FROM sub_reserve" not in s for s in fake.sql),
      "不再出现区分大小写的 tier 判断")
check(not [s for s in fake.sql if s.startswith("DELETE FROM post_store WHERE created_utc")],
      "没有大单条 DELETE (已改物化+分批)")
check(all("post_id NOT IN (SELECT post_id FROM delivered_log" in s for s in mat)
      or all("NOT EXISTS (SELECT 1 FROM delivered_log d" in s for s in mat),
      "已交付帖保留豁免仍在 (两条物化都有)")
check(any("NOT EXISTS (SELECT 1 FROM (" in s for s in mat),
      "改用 NOT EXISTS 反连接 (EXPLAIN: NOT IN 退化成逐行重扫 110 万行 → 代价 1295 亿)")
check(not [s for s in fake.sql if "NOT IN (SELECT post_id FROM (" in s
           or "NOT IN ( SELECT post_id FROM (" in s],
      "不再出现 NOT IN(窗口子查询)")
check("ANALYZE" in " ".join(fake.sql), "结尾 ANALYZE (补规划器统计)")

print("\n[C] 互斥: 拿不到 advisory lock → 一条 DELETE 都不发")
fake2 = FakeConn(n_rows=999, lock=False)
n2 = run_cleanup(fake2)
check(n2 == 0, "返回 0")
check(not [s for s in fake2.sql if s.startswith("WITH d AS (DELETE")], "零 DELETE")
check(not [s for s in fake2.sql if s.startswith("INSERT INTO _expired_ids")], "零物化")

print("\n[D] 时间预算到 → 停止 (不无限跑)")
fake3 = FakeConn(n_rows=10_000_000)
_orig_time = ps.time.time
_t = {"n": 0.0}


def _fast_time():
    _t["n"] += 10_000  # 每次调用前进 ~2.8h → 第一轮就超预算
    return _t["n"]


ps.time.time = _fast_time
try:
    n3 = run_cleanup(fake3)
finally:
    ps.time.time = _orig_time
check(fake3.batches <= 2, "预算到即停 (实 %d 批)" % fake3.batches)
check(n3 == 0, "未清完时返回实删行数 (实 %d) — 剩余留在下轮" % n3)

print("\n[E] cleanup_comments 同构 (comment_id 队列 + LOWER(sub))")
fake4 = FakeConn(n_rows=50_000)
n4 = run_cleanup(fake4, fn="comments")
mat4 = [s for s in fake4.sql if s.startswith("INSERT INTO _expired_cids")]
del4 = [s for s in fake4.sql if s.startswith("WITH d AS (DELETE")]
check(n4 == 50_000, "评论删除行数守恒 (实 %d)" % n4)
check(len(mat4) == 2, "两条物化 INSERT")
check(all("comment_id" in s for s in del4), "DELETE 按 comment_id IN 队列")
check(any("PARTITION BY LOWER(sub)" in s for s in mat4), "评论保底窗口也按 LOWER(sub)")
check(any("ANALYZE comment_store" in s for s in fake4.sql), "评论表 ANALYZE")
check(fake4.unlocked, "advisory unlock 执行")

print("\n%s (%d 项失败)" % ("全部通过" if not FAILS else "失败: " + "; ".join(FAILS), len(FAILS)))
sys.exit(1 if FAILS else 0)
