#!/usr/bin/env python3
"""(词 x sub) 排除格的守卫 (2026-09-21)。

由来: 搜索面是 (词表 x sub 清单) 的笛卡尔积, 而质量信号是 per (词, sub) ——
实测同一个词能在一个 sub 95%、在另一个 sub 0% (closed testing 95% / b2bmarketing 13%)。
本文件钉住三件事:
  ① 纯函数 is_excluded / pair_exclude_set 的语义 (大小写不敏感 / 读失败不炸管线);
  ② 生效点必须在写 scored_posts **之前** (排除可撤销, 写进去就回不来了);
  ③ 服务端只执行不决策 —— list 走 read 桶, 且没有任何按阈值自动排除的代码。
"""
from __future__ import annotations

import pathlib
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAILS = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


class _Cur:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class _Conn:
    def __init__(self, rows=None, boom=False):
        self.rows = rows or []
        self.boom = boom

    def execute(self, sql, args=()):
        if self.boom:
            raise RuntimeError("boom")
        return _Cur(self.rows)


def main() -> int:
    print("== (词 x sub) 排除格守卫 ==")
    from vibedollar_v2.pipeline import product_match as pm

    ck(pm.is_excluded({("closed testing", "b2bmarketing")}, "Closed Testing", "B2BMarketing") is True,
       "排除格a 命中判定大小写不敏感")
    ck(pm.is_excluded({("closed testing", "b2bmarketing")}, "closed testing", "SaaS") is False,
       "排除格b 只排除声明过的那一格 (同词在别的 sub 不受影响)")
    ck(pm.is_excluded(set(), "x", "y") is False and pm.is_excluded(None, "x", "y") is False,
       "排除格c 空集/None 一律不排除")
    ck(pm.is_excluded({("a", "b")}, None, None) is False,
       "排除格d None 参数不炸 (不误伤)")

    got = pm.pair_exclude_set(_Conn([("Closed Testing", "B2BMarketing"), ("x", "SaaS")]), 355)
    ck(got == {("closed testing", "b2bmarketing"), ("x", "saas")},
       "排除格e 从库里读出并统一小写", got)
    ck(pm.pair_exclude_set(_Conn(boom=True), 355) == set(),
       "排除格f 读失败返回空集 —— 排除是优化, 绝不能因为它挂掉整条管线")

    m = src("vibedollar_v2/pipeline/product_match.py")
    body = m.split("def _pool_raw(")[1].split(chr(10) + "def ")[0]
    ck("pair_exclude_set(c, sub_id)" in body, "排除格g 入池路径加载了排除格")
    i_excl = body.find("is_excluded(_excl")
    i_scored = body.find("INSERT OR IGNORE INTO scored_posts")
    ck(i_excl > 0 and i_scored > 0 and i_excl < i_scored,
       "排除格h **在写 scored_posts 之前**跳过 (否则撤销后这些帖再也回不来)",
       "excl@%d scored@%d" % (i_excl, i_scored))
    ck("excluded_pairs_skipped" in body, "排除格i 回执带本轮少捞条数 (可对账)")

    mc = src("vibedollar_v2/mcp_server.py")
    tb = mc.split("def vibe_pair_exclude(")[1].split("@mcp.tool()")[0]
    ck("_require_auth_read(headers) if mode == \"list\"" in tb,
       "排除格j list 是纯读 (走 read 桶, 与 vibe_sub_list_update 同款)")
    ck("CREATE TABLE IF NOT EXISTS pair_kw_exclude" in mc and "removed_at" in tb,
       "排除格k 表存在且撤销是软删 (历史留痕)")
    ck("阈值" in tb and "不决策" in tb,
       "排除格l 工具文本写明「服务端只执行不决策」(防有人后来加自动阈值)")
    # 反向: 代码里不许出现"按交付率自动排除"这类隐藏语义机制
    bad = re.findall(r"pair_kw_exclude[^;]{0,200}(delivered_rate|PAIR_LOW_RATE)", mc)
    ck(not bad, "排除格m 反向: 排除表不读交付率 —— 服务端不自己算阈值停捞", bad)
    # 2026-09-21 实测坑: 插入时 removed_at 写空字符串, 而查询判 removed_at IS NULL —— 空串 IS NULL
    #   为假, 于是 add 成功但 list 永远 0 条 (线上实测才发现)。两端都要能兼容两种写法。
    ck("removed_at IS NULL OR removed_at=''" in mc and "removed_at IS NULL OR removed_at=''" in m,
       "排除格n 判空同时兼容空串与 NULL (只判 IS NULL 会读不到)")
    ck("WHERE sub_id=? AND removed_at IS NULL ORDER BY id" not in mc,
       "排除格o 反向: 没有留下只判 IS NULL 的旧写法")
    print()
    if FAILS:
        print("FAILED %d:" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
