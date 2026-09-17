"""C2 选目标**在用优先** (2026-09-17 修) —— 回归 / 逆测 (sqlite, 不碰 PG)。

背景 (为什么这是修 bug 不是优化):
  接力看守的阶段1 门控 = 在用 sub 的 fetched=0 计数归零
  (_pool_phase_supervisor.plan_left)。原 select_targets 只按"桶 a→d + subscribers ASC",
  于是**没被任何产品用**的极小尾巴排在前面, 把门控所需的在用 sub 挡在后面。
  实测 (2026-09-17 10:50): 门控剩 2 个在用 sub (DAEX_Blockchain 5,923 订户 /
  UkraineOSINT 5,950), 它们前面压着 **52,709** 个更小的 fetched=0 行; 每批 1,000 请求
  × 阶段1 预算 48 轮 (≈45 小时) → **结构上永远轮不到** → 每个接力循环白耗 ~45 小时,
  C6/C2'/P1/P2 被推迟 ~2 天 (实测 P1 上次推进 865 分钟前 / P2 647 分钟前,
  评论面停在 448 个 sub)。而这 2 个 sub 一次请求就取到了 (手动各 1 请求: 3 帖 / 1 帖, 0 错)。

本测试覆盖:
  T1 ★逆测核心: 在用 sub 排在一堆更小的尾巴前面 (旧实现必然选不到它)
  T2 组内保持 subscribers ASC (先做便宜且高相关的)
  T3 组内保持桶序 (a→b→c→d)
  T4 尾巴不饿死 (用量给足时照旧全选, 只是排在在用之后)
  T5 过滤口径不变 (fetched/comments_90d/over18/num_posts 与非在用统计完全一致)
  T6 大小写归一 (lower) 在两处都生效
  T7 limit 生效
  T8 ★逆测: 用**旧选择逻辑**真跑同一份数据 → T1 的断言必须翻转

运行: python tests/test_c2_inuse_priority.py
"""
import os
import sqlite3
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from scripts import backfill_sub_catalog as C  # noqa: E402

PASSED = 0
FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


def mkdb():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE sub_catalog (display_name TEXT, subscribers INT, num_posts INT, "
               "over18 INT DEFAULT 0, fetched INT DEFAULT 0, posts_90d INT DEFAULT -1, "
               "comments_90d INT DEFAULT -1)")
    db.execute("CREATE TABLE sub_monitor (sub TEXT)")
    db.execute("CREATE TABLE product_sub_list (sub TEXT)")
    db.execute("CREATE TABLE comment_store (sub TEXT)")
    db.execute("CREATE TABLE lead_pool (subreddit TEXT)")
    return db


def add_cat(db, name, subs, num_posts=100, fetched=0, over18=0, p90=-1, c90=-1):
    db.execute("INSERT INTO sub_catalog VALUES (?,?,?,?,?,?,?)",
               (name, subs, num_posts, over18, fetched, p90, c90))


def old_select(db, bucket, limit):
    """2026-09-17 之前的实现 (只按桶 + 订阅数, 不看在用)。"""
    order = C.BUCKET_ORDER if bucket == "all" else [bucket]
    rows = []
    for b in order:
        if len(rows) >= limit:
            break
        need = limit - len(rows)
        got = db.execute(
            f"SELECT display_name, subscribers, num_posts FROM sub_catalog "
            f"WHERE {C.USABLE} AND {C.PENDING} AND {C.BUCKETS[b]} "
            f"ORDER BY subscribers ASC LIMIT ?", (need,)).fetchall()
        rows += [str(r[0]) for r in got]
    return rows


print("== T. C2 选目标: 在用优先 ==")
db = mkdb()
# 50 个极小尾巴 (订户 10..500) —— 旧实现会把它们排在最前
for i in range(50):
    add_cat(db, "tail%02d" % i, 10 + i * 10)
# 目标: 2 个在用 sub (搬自线上实测的那两个), 被 50 个尾巴压着
add_cat(db, "DAEX_Blockchain", 5923)
add_cat(db, "UkraineOSINT", 5950)
db.execute("INSERT INTO lead_pool VALUES ('daex_blockchain')")   # 顺手验 lower() 归一
db.execute("INSERT INTO comment_store VALUES ('UkraineOSINT')")
db.commit()

_old2 = old_select(db, "all", 2)
_new2 = C.select_targets("all", 2, conn=db)
check("T1a ★逆测: 旧实现 limit=2 里**没有**在用 sub (这就是门控卡住的原因): %s" % _old2,
      "DAEX_Blockchain" not in _old2 and "UkraineOSINT" not in _old2)
check("T1b ★新实现 limit=2 = 两个在用 sub (2923 订户的尾巴不再插队): %s"
      % [r["sub"] for r in _new2], [r["sub"] for r in _new2] == ["DAEX_Blockchain", "UkraineOSINT"])
check("T1c in_use 标记为真", all(r["in_use"] for r in _new2))

_new6 = C.select_targets("all", 6, conn=db)
check("T2 组内保持 subscribers ASC: %s" % [r["sub"] for r in _new6[:3]],
      [r["sub"] for r in _new6[:2]] == ["DAEX_Blockchain", "UkraineOSINT"])
check("T4 ★尾巴不饿死: limit=6 → 2 在用 + 4 尾巴, 尾巴仍在 (只是排在后面): %s"
      % [r["sub"] for r in _new6[2:]],
      len(_new6) == 6 and all(not r["in_use"] for r in _new6[2:]))

# 桶序在"在用"组内保持 (a < b < c < d)
db2 = mkdb()
add_cat(db2, "in_b", 30000)          # 桶 b (20k-100k)
add_cat(db2, "in_a_big", 19000)      # 桶 a, 订户更大
add_cat(db2, "tail_small", 5)
db2.execute("INSERT INTO product_sub_list VALUES ('IN_B')")
db2.execute("INSERT INTO product_sub_list VALUES ('in_a_big')")
db2.commit()
_r = C.select_targets("all", 3, conn=db2)
check("T3 组内桶序保持 (桶 a 的 19k 在用 > 桶 b 的 30k 在用): %s" % [r["sub"] for r in _r],
      [r["sub"] for r in _r] == ["in_a_big", "in_b", "tail_small"])

# 过滤口径不变
db3 = mkdb()
add_cat(db3, "done", 100, fetched=1, p90=500, c90=50)      # 已量完 → 不进
add_cat(db3, "nsfw", 100, over18=1)                        # NSFW → 不进
add_cat(db3, "toosmall", 100, num_posts=10)                # 体量<50 且已知 → 不进
add_cat(db3, "need_c90", 100, fetched=1, p90=500, c90=-1)  # 只缺评论量纲 (P0-3 重测) → 进
add_cat(db3, "fresh", 100)                                 # 全新 → 进
db3.execute("INSERT INTO sub_monitor VALUES ('need_c90')")
db3.commit()
_r3 = [r["sub"] for r in C.select_targets("all", 10, conn=db3)]
check("T5 过滤口径不变: 只选 {need_c90, fresh} (已量完/NSFW/体量不足 都不进): %s" % _r3,
      sorted(_r3) == ["fresh", "need_c90"])
check("T6 大小写归一: sub_monitor 里的小写 need_c90 命中小写行 → in_use=True",
      [r["in_use"] for r in C.select_targets("all", 10, conn=db3) if r["sub"] == "need_c90"] == [True])
check("T6b lead_pool 大小写混杂也命中 (daex_blockchain → DAEX_Blockchain)",
      any(r["sub"] == "DAEX_Blockchain" and r["in_use"] for r in C.select_targets("all", 99, conn=db)))

_p1 = C.select_targets("all", 1, conn=db)
check("T7 limit 生效 (limit=1 → 1 条)", len(_p1) == 1 and _p1[0]["sub"] == "DAEX_Blockchain")
check("T7b bucket 过滤仍生效 (只选桶 b)", all(
    r["bucket"] == "b" for r in C.select_targets("b", 5, conn=db2)))

print("== P. A3-b 预取接线 (同一个 C2 脚本) ==")
_C2 = open(os.path.join(_ROOT, "scripts", "backfill_sub_catalog.py"), encoding="utf-8").read()
check("P1 C2 用 ThreadPoolExecutor 预取, 且只重叠 HTTP (DB 写仍在主循环)",
      "ThreadPoolExecutor" in _C2 and "_fut[k] = _ex.submit(prov.fetch_subreddit_posts" in _C2
      and "posts = _fu.result()" in _C2)
check("P2 ★预取受在途数管辖: 默认 (1) 时 _ex 为 None → 完全退回老的串行行为",
      "if _inh > 1:" in _C2 and "_inh = arctic_max_inflight()" in _C2
      and "posts = prov.fetch_subreddit_posts(" in _C2)
check("P3 收尾 shutdown (别让残留线程拖住进程退出)", "_ex.shutdown(wait=False)" in _C2)

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)
