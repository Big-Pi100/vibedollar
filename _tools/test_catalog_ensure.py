#!/usr/bin/env python3
"""白盒: sub_catalog 写穿登记 (owner 2026-09-13 定调 ①/②)。

背景: sub_catalog 原先只由枚举扫描写 (--min 订阅门槛), 而 product_sub_list /
sub_monitor 的写入路径从不登记 → 用户/agent 要的 niche sub 不在目录 →
P2 (只遍历 sub_catalog) 补不了货、B3 发现也搜不到。实测: 207 锚点 45 个不在目录,
1156 个出过线索的 sub 145 个不在。

断言:
  A) catalog_ensure 缺行 → 插一行 (fetched=0/num_posts=-1) 并返回 True
  B) catalog_ensure 已有 → 不插, 返回 False (幂等)
  C) 空 sub / 带 r/ 前缀 → norm_sub 归一 (r/foo → foo)
  D) catalog_register_used SQL: 四路并集 + NOT EXISTS + ON CONFLICT (幂等)
  E) C2 选靶 USABLE 必须放行 num_posts<0 (写穿登记插入的行)

用法: python _tools/test_catalog_ensure.py
"""
import inspect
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


class Cur:
    def __init__(self, row=None, rowcount=0):
        self._row, self.rowcount = row, rowcount

    def fetchone(self):
        return self._row

    def fetchall(self):
        return []


class Conn:
    def __init__(self, exists=False):
        self.sql = []
        self.args = []
        self.commits = 0
        self.exists = exists

    def execute(self, sql, args=None):
        s = " ".join(sql.split())
        self.sql.append(s)
        self.args.append(args)
        if s.startswith("SELECT 1 FROM sub_catalog"):
            return Cur({"e": 1} if self.exists else None)
        if s.startswith("INSERT"):
            return Cur(rowcount=1)
        return Cur()

    def commit(self):
        self.commits += 1

    def close(self):
        pass


def _insert_args(c):
    """取 INSERT 语句的参数元组 (拼接成字符串便于断言)。"""
    return [str(a) for s, a in zip(c.sql, c.args) if s.startswith("INSERT")]


print("\n[A] 缺行 → 写穿登记一行 (fetched=0 / num_posts=-1)")
c = Conn(exists=False)
ok = ps.catalog_ensure("DogAdvice", conn=c)
ins = [s for s in c.sql if s.startswith("INSERT")]
check(ok is True, "返回 True (新登记)")
check(len(ins) == 1, "发出一条 INSERT (实 %d)" % len(ins))
check("sub_catalog" in ins[0] and "fetched" in ins[0], "插入 sub_catalog (含 fetched 列)")
check(any("DogAdvice" in a for a in _insert_args(c)), "用原始名登记 (display_name=DogAdvice)")

print("\n[B] 已有 → 不插 (幂等)")
c2 = Conn(exists=True)
ok2 = ps.catalog_ensure("dogadvice", conn=c2)
check(ok2 is False, "返回 False (已在目录)")
check(not [s for s in c2.sql if s.startswith("INSERT")], "零 INSERT")

print("\n[C] 归一: r/ 前缀 / 空格")
c3 = Conn(exists=False)
ps.catalog_ensure("  r/N8n ", conn=c3)
_a3 = _insert_args(c3)
check(any("N8n" in a for a in _a3), "r/ 前缀被剥 → 登记 N8n (实 %s)" % _a3)
check(not any("r/N8n" in a for a in _a3), "不带 r/ 前缀")
c4 = Conn(exists=False)
check(ps.catalog_ensure("", conn=c4) is False and not c4.sql, "空 sub → 不动作")

print("\n[D] catalog_register_used: 四路并集 + NOT EXISTS + ON CONFLICT")
src = inspect.getsource(ps.catalog_register_used)
for key in ("product_sub_list", "sub_monitor", "comment_store", "lead_pool"):
    check(key in src, "来源含 %s" % key)
check("NOT EXISTS" in src, "NOT EXISTS (只补缺失)")
check("ON CONFLICT" in src, "ON CONFLICT (幂等)")

print("\n[E] C2 选靶 USABLE 放行 num_posts<0")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts import backfill_sub_catalog as bsc  # noqa: E402
check("num_posts < 0" in bsc.USABLE,
      "USABLE 含 num_posts<0 (否则写穿登记的行永远补不上体量): %s" % bsc.USABLE)
check("num_posts >= 50" in bsc.USABLE, "原有 >=50 门槛仍在")

print("\n[F] 枚举门槛已下调到 50")
_txt = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "scripts", "sub_catalog.py"), encoding="utf-8").read()
check('default=50' in _txt, "sub_catalog.py --min 默认 50")
check("--register-used" in _txt, "CLI 有 --register-used 入口")

print("\n%s (%d 项失败)" % ("全部通过" if not FAILS else "失败: " + "; ".join(FAILS), len(FAILS)))
sys.exit(1 if FAILS else 0)
