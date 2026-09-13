#!/usr/bin/env python3
"""白盒: post_store._pg_ensure_schema 的"存在性检查 → 限时 DDL"守卫。

事故背景 (2026-09-13): PG 的 `CREATE INDEX IF NOT EXISTS` / `ALTER ... IF NOT
EXISTS` 先拿表锁再判存在 → 表上有 4h 长事务时, 每个进程启动/每请求都卡死。
本测试用假 conn 记录实发 SQL, 逐个断言:

  A) 对象齐全  → **一条 DDL 都不发** (事故现场线上就是这个状态 → 新进程秒起)
  B) 对象全缺  → 每个对象 1 条 DDL, 且 DDL 前设 lock_timeout / 后 RESET
  C) DDL 拿不到锁 (抛异常) → 吞掉不抛 + 返回 False (启动路径永不卡死/崩溃)
  D) catalog 查询本身失败 → 视为缺失 (仍能自愈), 且不抛

用法: python _tools/test_post_store_ddl_guard.py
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
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class FakeConn:
    """记录 SQL; 依据 exists 集合回答 catalog 查询; ddl_raises 模拟锁等待超时。"""

    def __init__(self, exists=(), ddl_raises=None, catalog_raises=False):
        self.sql = []
        self.exists = set(exists)
        self.ddl_raises = ddl_raises
        self.catalog_raises = catalog_raises
        self.commits = 0
        self.rollbacks = 0

    def execute(self, sql, args=None):
        s = " ".join(sql.split())
        self.sql.append(s)
        if s.startswith("SELECT 1 FROM information_schema.columns"):
            if self.catalog_raises:
                raise RuntimeError("catalog unavailable")
            return FakeCursor({"exists": 1} if args[1] in self.exists else None)
        if s.startswith("SELECT 1 FROM pg_indexes"):
            if self.catalog_raises:
                raise RuntimeError("catalog unavailable")
            return FakeCursor({"exists": 1} if args[0] in self.exists else None)
        if s.startswith("ALTER") or s.startswith("CREATE INDEX"):
            if self.ddl_raises:
                raise RuntimeError(self.ddl_raises)
            return FakeCursor(None)
        return FakeCursor(None)  # SET/RESET lock_timeout 等

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


ALL_COLS = [("post_store", "pid"), ("post_store", "tsv"), ("comment_store", "tsv"),
            ("comment_store", "created_utc")]
ALL_IX = ["idx_post_tsv_gin", "idx_post_sub_utc", "idx_comment_tsv_gin", "idx_comment_post_id"]
MISSING = [c for _, c in ALL_COLS] + ALL_IX  # 用列名/索引名做 exists 集合元素

print("\n[A] 对象齐全 (线上现状) — 必须零 DDL")
c = FakeConn(exists=MISSING)
ok = ps._pg_ensure_schema(c)
ddl = [s for s in c.sql if s.startswith("ALTER") or s.startswith("CREATE INDEX")]
check(ok is True, "返回 True")
check(ddl == [], "零 DDL (实发 %d 条)" % len(ddl))
check(not [s for s in c.sql if "lock_timeout" in s], "未设 lock_timeout (根本不需要)")
check(all("information_schema" in s or "pg_indexes" in s for s in c.sql), "只发 catalog SELECT")
print("     实发 SQL: %d 条" % len(c.sql))

print("\n[B] 对象全缺 — 每对象 1 条限时 DDL")
c = FakeConn(exists=())
ok = ps._pg_ensure_schema(c)
ddl = [s for s in c.sql if s.startswith("ALTER") or s.startswith("CREATE INDEX")]
check(ok is True, "返回 True")
check(len(ddl) == 8, "8 条 DDL (实发 %d)" % len(ddl))
check(len([s for s in c.sql if s.startswith("SET lock_timeout")]) == 8, "每条 DDL 前设 lock_timeout")
check(len([s for s in c.sql if s.startswith("RESET lock_timeout")]) == 8, "每条 DDL 后 RESET")
check("%s" in ddl[0] or "BIGSERIAL" in ddl[0], "pid 列 DDL 正确: %s" % ddl[0][:60])
check(any("idx_post_sub_utc" in s for s in ddl), "含 idx_post_sub_utc (原事故元凶)")
check(any("idx_comment_post_id" in s for s in ddl), "含 idx_comment_post_id (同批隐患)")
check(c.rollbacks == 0, "无回滚 (全成功)")

print("\n[C] DDL 拿不到锁 — 吞异常 + 返回 False + 不卡死")
c = FakeConn(exists=(), ddl_raises="canceling statement due to lock timeout")
ok = ps._pg_ensure_schema(c)
check(ok is False, "返回 False (调用方下次重试)")
check(c.rollbacks > 0, "已 rollback (清 aborted 事务)")
check(len([s for s in c.sql if s.startswith("SET lock_timeout")]) > 1, "其余对象仍继续尝试")
print("     (上面应出现 DDL 跳过告警 ×7)")

print("\n[D] catalog 查询失败 — 视为缺失 (自愈), 仍走限时 DDL, 不抛")
c = FakeConn(exists=(), catalog_raises=True)
try:
    ok = ps._pg_ensure_schema(c)
    check(ok is True, "返回 True (catalog 挂了但 DDL 成功 — 自愈)")
    check(len([s for s in c.sql if s.startswith("SET lock_timeout")]) == 8,
          "仍走限时 DDL ×7 (catalog 只用于省锁, 不是硬依赖)")
except Exception as e:  # noqa: BLE001
    check(False, "不得抛出: %r" % e)

print("\n[E] 静态审计: 生产 DDL 只剩 _pg_ensure_schema 一处")
from vibedollar_v2.pipeline.db import is_pg  # noqa: E402
check(is_pg() is True, "db.is_pg() 恒 True (SQLite 后端 2026-09-06 已移除)")
src = open(ps.__file__, encoding="utf-8").read().splitlines()
code = [l for l in src]  # 注释行排除 (2026-09-13: 事故说明注释里有 DDL 字样 — 同 R13/R15 假阳性教训)
def _is_code(i):
    return not src[i].strip().startswith("#")
helper_at = next(i for i, l in enumerate(src) if l.startswith("def _pg_ensure_schema("))
helper_end = next(i for i in range(helper_at + 1, len(src)) if src[i].startswith("def _conn("))
in_helper = [i for i in range(helper_at, helper_end)
             if _is_code(i) and ("CREATE INDEX" in src[i] or "ALTER TABLE" in src[i])]
outside = [i for i in range(len(src))
           if _is_code(i) and ("CREATE INDEX" in src[i] or "ALTER TABLE" in src[i])
           and not (helper_at <= i < helper_end)]
print("     helper 内 DDL 行: %d; helper 外: %d" % (len(in_helper), len(outside)))
check(len(in_helper) == 8, "helper 内 8 条 DDL (实 %d)" % len(in_helper))
for i in outside:
    ctx = "\n".join(src[max(0, i - 8):i + 1])
    guarded = ("not is_pg()" in ctx) or ("not in cols" in ctx) or ("not in ccols" in ctx)
    check(guarded, "helper 外 DDL 有存在性检查 (L%d): %s" % (i + 1, src[i].strip()[:58]))

print("\n%s (%d 项失败)" % ("全部通过" if not FAILS else "失败: " + "; ".join(FAILS), len(FAILS)))
sys.exit(1 if FAILS else 0)
