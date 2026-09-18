"""P1-2: 目标量纲**窗口按 tier** + 评论目标带量纲 (2026-09-17) —— 纯函数 + sqlite 端到端。

背景 (为什么会有 P1-2):
  帖目标 = min(posts_90d, 分档帽) —— 按**供给量纲**封顶; 评论目标却只能退化成**纯帽**,
  因为评论当时还没有量纲 (comments_90d 是 P0-3 才加的列)。unified 文档 §3.2 实测:
  90 天评论量 **不到 300 的 sub 占 50.7%** (17,680/34,899, 中位数仅 289)
  → 目标是纯帽时它**永远差着** → 每个 pass 白跑约 1 页、**入库 0**。
  (把评论帽从"平铺 3000"改成与帖同档后, 全目录评论请求 1,045,541 → 237,261 页;
   但根因是"无依据地拉", 量纲到位才真正闭合。)
  P1-2 = ① 评论目标 = min(**该 tier 窗口的**量纲, 分档帽), 量纲未知才回退纯帽;
          ② 量纲窗口**按 tier** 成为单一事实源 (TIER_DIM_WINDOW), 且取货窗 --days
             不许窄于它 —— unified §7 ③ "两个轴必须同上, 只改一个必然对不上"。

本测试跑**纯函数 + sqlite 端到端** (不碰 PG / 不碰生产库):
  A 段  目标函数 (帖 / 评 / 同源 / 窗口 / 守卫)
  B 段  真跑 plan() (sqlite 建最小 schema) —— 逐 sub 断言目标与**请求页数**
  C 段  逆测 (把 P1-2 关掉 → 断言必须失败)

逆测 (反向证据 —— 这些用例在**旧代码上必然失败**):
  R1 量纲 50 / 帽 300      → 评论目标必须 = 50      (旧: 300)
  R2 量纲 0                → 评论目标必须 = 0       (旧: 300 → 继续空转)
  R3 plan() 评论请求 c90=50 → 1 页                  (旧: 3 页); c90=0 → 0 页
  R4 deep sub 量纲已知为 0  → c_raw/c_req 归零       (旧: 4000 raw / 40 页)
  R5 取货窗 --days=7        → 抬到 90               (旧: 7 天窗 + 90 天量纲 = 缺口永不闭合)
  (R1-R4 的"旧实现"是一次性把 _target/_comment_target/_dim_value 三个函数换回改前版本,
   再真跑一遍 plan() —— 见 C 段的 _plan_old())

运行: python tests/test_sweep_dim_target.py
"""
import os
import sqlite3
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from scripts import shallow_pool_sweep as S  # noqa: E402
from vibedollar_v2.pipeline import post_store as P  # noqa: E402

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


SMALL = P.SHALLOW_KEEP_TOP          # 300
B20K = P.SUB_CAP_20K                # 1500
B100K = P.SUB_CAP_100K              # 800
SM = 5_000                          # 小档订户数 (<20k)
M20 = 50_000                        # 20k-100k
M100 = 200_000                      # >=100k

print("== A. 目标函数 ==")
check("A1a 档位帽只有一处 (300/1500/800): %s/%s/%s"
      % (S._band_cap(SM, SMALL), S._band_cap(M20, SMALL), S._band_cap(M100, SMALL)),
      (S._band_cap(SM, SMALL), S._band_cap(M20, SMALL), S._band_cap(M100, SMALL))
      == (300, 1500, 800))

# ── 评论目标: 带量纲 ──
check("A2a ★量纲 50 < 帽 300 → 目标 50 (= 它真有的那么多)",
      S._comment_target(SM, SMALL, 0, 50) == 50, str(S._comment_target(SM, SMALL, 0, 50)))
check("A2b 量纲 5000 > 帽 → 目标 = 帽 (档位仍生效)",
      (S._comment_target(SM, SMALL, 0, 5000),
       S._comment_target(M20, SMALL, 0, 5000),
       S._comment_target(M100, SMALL, 0, 5000)) == (300, 1500, 800))
check("A2c ★量纲 0 → 目标 0 (该 sub 不再产生评论请求 = 不空转)",
      S._comment_target(SM, SMALL, 0, 0) == 0)
check("A2d 量纲未知 (-1) → 回退纯帽 (与 P0-3 之前逐值一致)",
      S._comment_target(SM, SMALL, 0, -1) == 300
      and S._comment_target(M20, SMALL, 0, -1) == 1500
      and S._comment_target(M100, SMALL, 0, -1) == 800)
check("A2e override > 0 仍最优先 (一次性深挖, 会超保留上限)",
      S._comment_target(SM, SMALL, 3000, 50) == 3000
      and S._comment_target(SM, SMALL, 3000, -1) == 3000)

# ── 帖/评**同一个算法** (unified §2: "帖评可共用同一个 _target()") ──
_bad = [(v, n) for v in (0, 1, 50, 299, 300, 301, 800, 1500, 9000)
        for n in (SM, M20, M100)
        if S._comment_target(n, SMALL, 0, v) != S._target(n, v, SMALL)]
check("A3 ★帖评同源: 量纲已知时 评论目标 == 帖目标 (网格 27 点) %s" % (_bad[:3],), not _bad)
check("A3b 量纲未知时两者**故意**不同 (帖跳过 / 评回退纯帽 —— unified §3.2 的过渡态): "
      "帖=%s 评=%s" % (S._target(SM, -1, SMALL), S._comment_target(SM, SMALL, 0, -1)),
      S._target(SM, -1, SMALL) == 0 and S._comment_target(SM, SMALL, 0, -1) == 300)

# ── 窗口按 tier ──
check("A4a 窗口表按 tier: deep=%s 非deep=%s"
      % (S.dim_window_days(True), S.dim_window_days(False)),
      S.dim_window_days(True) == 90 and S.dim_window_days(False) == 90)
check("A4b _dim_value 按窗口选列: 90→主列 / 7→7d 列 / 未知→-1",
      (S._dim_value(900, 70, 90), S._dim_value(900, 70, 7), S._dim_value(-1, -1, 90))
      == (900, 70, -1))
check("A4c ★窗口换成 7 天: 帖/评目标都改读 7d 量纲 (两轴同源的那一半)",
      S._target(SM, 900, SMALL, 70, 7) == 70
      and S._comment_target(SM, SMALL, 0, 900, 7, 70) == 70)

# ── 两轴守卫 (unified §7 ③) ──
check("A5a 取货窗不许窄于量纲窗: eff_days(7)=%s eff_days(90)=%s eff_days(180)=%s"
      % (S.eff_days_for_dim(7), S.eff_days_for_dim(90), S.eff_days_for_dim(180)),
      (S.eff_days_for_dim(7), S.eff_days_for_dim(90), S.eff_days_for_dim(180))
      == (90, 90, 180))
check("A5b 只抬不压 (P1-3 已撤回: 更宽的窗不被削)",
      all(S.eff_days_for_dim(d) >= d for d in (1, 7, 30, 90, 365)))


# ── B. 真跑 plan() (sqlite 最小 schema) ──
def _mkdb(dims=True):
    """最小 schema: 只建 plan() 会查的表; dims=False 时 sub_catalog 缺四列量纲。"""
    db = sqlite3.connect(":memory:")
    for t, ddl in (
        ("post_store", "post_id TEXT, sub TEXT, created_utc INT"),
        # P2: fetched_at 是评论时间兜底列 (comment_ts_expr 要读它) —— 测试库必须有
        ("comment_store", "comment_id TEXT, sub TEXT, created_utc INT, fetched_at TEXT"),
        ("product_sub_list", "sub TEXT"),
        ("lead_pool", "subreddit TEXT, status TEXT, delivered_at TEXT, created_at TEXT"),
        ("sub_reserve", "sub TEXT, tier TEXT"),
    ):
        db.execute("CREATE TABLE %s (%s)" % (t, ddl))
    cols = ["display_name TEXT", "subscribers INT", "posts_90d INT"]
    if dims:
        cols += ["posts_7d INT", "comments_90d INT", "comments_7d INT"]
    db.execute("CREATE TABLE sub_catalog (%s)" % ", ".join(cols))
    return db


def _seed(db, dims=True):
    rows = [
        # display_name, subscribers, posts_90d, [posts_7d, comments_90d, comments_7d]
        ("cap_sub", SM, 1000, (1000, 50, 20)),        # ★量纲 50 < 帽 300
        ("unknown_sub", SM, 1000, (-1, -1, -1)),      # 未量体 → 回退纯帽
        ("zero_sub", SM, 1000, (1000, 0, 0)),         # 量纲 0 → 不产生请求
        ("big_sub", M100, 1000, (1000, 2000, 300)),   # 量纲 2000 > 帽 800
        ("deep_sub", SM, 1000, (1000, 0, 0)),         # deep + 量纲 0 → 闸门
        ("deep_has", SM, 1000, (1000, 100, 30)),      # deep + 量纲 100 → 深度口径
        ("no_posts", SM, -1, (-1, 500, 50)),          # 帖量纲未知 → 整条跳过 (帖口径不变)
    ]
    for dn, subs, p90, rest in rows:
        if dims:
            db.execute("INSERT INTO sub_catalog VALUES (?,?,?,?,?,?)",
                       (dn, subs, p90) + rest)
        else:
            db.execute("INSERT INTO sub_catalog VALUES (?,?,?)", (dn, subs, p90))
    db.execute("INSERT INTO sub_reserve VALUES ('deep_sub','deep')")
    db.execute("INSERT INTO sub_reserve VALUES ('deep_has','deep')")
    db.commit()


def _plan(dims=True):
    db = _mkdb(dims)
    _seed(db, dims)
    out = S.plan(db, small_cap=SMALL, tier="all", comments=True, days=90)
    return {r["sub"]: r for r in out}


print("== B. plan() 端到端 (sqlite) ==")
pl = _plan()
check("B0a 帖量纲未知的 sub 整条不进计划 (帖口径未被 P1-2 改动): no_posts 不在 %s"
      % sorted(pl), "no_posts" not in pl)
_r = pl.get("cap_sub") or {}
check("B1a ★cap_sub 评论目标 = 量纲 50 (不是帽 300): %s" % _r.get("comment_target"),
      _r.get("comment_target") == 50)
check("B1b ★cap_sub 评论请求 1 页 (缺口 50 / PAGE=%d): raw=%s req=%s"
      % (S.PAGE, _r.get("comment_raw"), _r.get("comment_requests")),
      (_r.get("comment_deficit"), _r.get("comment_raw"), _r.get("comment_requests"))
      == (50, 50, 1))
check("B1c 帖目标仍 = min(1000, 300) = 300: %s" % _r.get("target"), _r.get("target") == 300)
_r = pl.get("unknown_sub") or {}
check("B2a 未量体 sub 回退纯帽 300 (零回归): %s / req=%s"
      % (_r.get("comment_target"), _r.get("comment_requests")),
      _r.get("comment_target") == 300 and _r.get("comment_requests") == 3)
_r = pl.get("zero_sub") or {}
check("B3a ★量纲 0 → 评论目标 0 / 0 请求 (旧版这里发 3 页空转): tgt=%s raw=%s req=%s"
      % (_r.get("comment_target"), _r.get("comment_raw"), _r.get("comment_requests")),
      _r.get("comment_target") == 0 and _r.get("comment_raw") == 0
      and _r.get("comment_requests") == 0)
check("B3b 量纲 0 的 sub 仍留在计划里只为**帖** (帖缺口 300): 帖req=%s" % _r.get("requests"),
      _r.get("requests") == 3)
_r = pl.get("big_sub") or {}
check("B4a >=100k 档: 量纲 2000 被帽 800 封住: %s" % _r.get("comment_target"),
      _r.get("comment_target") == 800)
_r = pl.get("deep_sub") or {}
check("B5a ★deep + 量纲 0 → 不再翻 40 页: mode=%r raw=%s req=%s"
      % (_r.get("comment_mode"), _r.get("comment_raw"), _r.get("comment_requests")),
      _r.get("comment_mode") == "" and _r.get("comment_raw") == 0
      and _r.get("comment_requests") == 0)
_r = pl.get("deep_has") or {}
check("B5b deep + 量纲 100 → 仍走深度口径 (删这条分工 = P2-2, 未做): mode=%s req=%s"
      % (_r.get("comment_mode"), _r.get("comment_requests")),
      _r.get("comment_mode") == "depth"
      and _r.get("comment_requests") == S.DEEP_COMMENT_PAGES)
check("B5c 计划里带量纲与窗口字段 (观测用): dim_window=%s comments_90d=%s"
      % (pl["cap_sub"].get("dim_window"), pl["cap_sub"].get("comments_90d")),
      pl["cap_sub"].get("dim_window") == 90 and pl["cap_sub"].get("comments_90d") == 50)

# 缺列 (老库: 只有 posts_90d) → 不崩, 帖口径照旧, 评论退回纯帽
_pl_old2 = _plan(dims=False)
_o2 = _pl_old2.get("cap_sub") or {}
check("B6a 老库缺评论量纲列 → plan() 不崩, 帖目标照旧 300: %s" % _o2.get("target"),
      _o2.get("target") == 300)
check("B6b 老库评论量纲列缺失 → comments_90d=-1 + 评论目标回退纯帽 300: %s/%s"
      % (_o2.get("comments_90d"), _o2.get("comment_target")),
      _o2.get("comments_90d") == -1 and _o2.get("comment_target") == 300)


# ── C. 逆测 ──
print("== C. 逆测 (旧代码上这些断言必然失败) ==")


def _old_dim_value(v_main, v_7d, window_days):
    """P1-2 之前: 量纲只用于帖; 评论没有量纲, 也没有任何按量纲的闸门。"""
    return -1


def _old_target(subscribers, posts_90d, small_cap, *a, **kw):
    """P1-2 之前的帖目标 (直接读 posts_90d, 不区分窗口)。"""
    p90 = max(0, int(posts_90d or 0))
    return 0 if p90 <= 0 else min(p90, S._band_cap(subscribers, small_cap))


def _old_comment_target(subscribers, small_cap, override=0, *a, **kw):
    """P1-2 之前的评论目标: 纯帽 (评论没有量纲)。"""
    if int(override or 0) > 0:
        return int(override)
    return S._band_cap(subscribers, small_cap)


def _plan_old():
    """把 P1-2 **整体关掉** (三个函数换回旧实现) 真跑一遍 plan()。"""
    db = _mkdb()
    _seed(db)
    keep = (S._comment_target, S._target, S._dim_value)
    S._comment_target, S._target, S._dim_value = (
        _old_comment_target, _old_target, _old_dim_value)
    try:
        return {r["sub"]: r for r in S.plan(db, small_cap=SMALL, tier="all",
                                            comments=True, days=90)}
    finally:
        S._comment_target, S._target, S._dim_value = keep


_old_pl = _plan_old()
_o = _old_pl.get("cap_sub") or {}
check("R1 ★旧实现: cap_sub 评论目标 = 300 (纯帽) ≠ 新实现 50 → 断言对改动敏感",
      _o.get("comment_target") == 300 and pl["cap_sub"]["comment_target"] == 50)
_o = _old_pl.get("zero_sub") or {}
check("R2 ★旧实现: 量纲 0 的 sub 仍发 3 页空转 (req=%s), 新实现 0 页"
      % _o.get("comment_requests"),
      _o.get("comment_requests") == 3
      and pl["zero_sub"]["comment_requests"] == 0)
_o = _old_pl.get("deep_sub") or {}
check("R3 ★旧实现: deep + 量纲 0 仍翻 %s 页 (无闸门), 新实现 0 页"
      % _o.get("comment_requests"),
      _o.get("comment_requests") == S.DEEP_COMMENT_PAGES
      and pl["deep_sub"]["comment_requests"] == 0)
check("R4 ★窗口守卫: 旧版 --days=7 就真发 7 天窗 (与 90 天量纲对不上)",
      S.eff_days_for_dim(7) == 90)

print("== B. B1: 评论量纲顺带回写 (只填 -1, 不覆盖) ==")
_b = sqlite3.connect(":memory:")
_b.execute("CREATE TABLE sub_catalog (display_name TEXT, subscribers INT, posts_90d INT, "
           "posts_7d INT, comments_7d INT, comments_90d INT, updated_at TEXT)")
_b.execute("INSERT INTO sub_catalog VALUES ('fill_me', 1000, 500, 50, -1, -1, '')")
_b.execute("INSERT INTO sub_catalog VALUES ('has_dim', 1000, 500, 50, 7, 70, '')")
_b.execute("INSERT INTO sub_catalog VALUES ('null_dim', 1000, 500, 50, NULL, NULL, '')")
_b.commit()
check("F1 量纲 = -1 → 写入并返回 True",
      P.catalog_fill_comment_dims("fill_me", 9, 90, conn=_b) is True
      and _b.execute("SELECT comments_7d, comments_90d FROM sub_catalog "
                     "WHERE display_name='fill_me'").fetchone() == (9, 90))
check("F2 ★已有量纲**绝不覆盖** (返回 False, 值不变)",
      P.catalog_fill_comment_dims("has_dim", 99, 990, conn=_b) is False
      and _b.execute("SELECT comments_90d FROM sub_catalog "
                     "WHERE display_name='has_dim'").fetchone()[0] == 70)
check("F3 NULL 也算缺 → 填",
      P.catalog_fill_comment_dims("null_dim", 1, 11, conn=_b) is True
      and _b.execute("SELECT comments_90d FROM sub_catalog "
                     "WHERE display_name='null_dim'").fetchone()[0] == 11)
check("F4 新值本身是 -1 → 不写",
      P.catalog_fill_comment_dims("fill_me", 5, -1, conn=_b) is False)
check("F5 目录里没有这个 sub → 返回 False (不报错)",
      P.catalog_fill_comment_dims("nope_sub", 1, 2, conn=_b) is False)
_sw = open(os.path.join(_ROOT, "scripts", "shallow_pool_sweep.py"), encoding="utf-8").read()
check("F6 取货腿回写接的是**同一个公式** (import estimate_dimensions, 不另写) + 有最小样本闸",
      "from scripts.backfill_sub_catalog import estimate_dimensions" in _sw
      and "COMMENT_DIM_MIN_SAMPLE = 10" in _sw
      and "catalog_fill_comment_dims(" in _sw
      and "len(_rows) >= COMMENT_DIM_MIN_SAMPLE" in _sw
      and "covered_90d" in _sw)   # 截断样本不写 (实测 r/movies 会算出 0)

# ── D. P2 评论时间基准兜底 (plan 端到端 + 逆测) ────────────────────────────────
# 背景: comment_store.created_utc=0 占 6.6% (33,270/504,501)。旧写法
#   `MIN(created_utc) ... WHERE created_utc > 0` 会把"时间列全 0"的 sub 判成
#   **从未覆盖** → deep 口径每轮重翻 40 页。P2 改成 COALESCE(NULLIF(created_utc,0),
#   epoch(fetched_at)) (唯一表达式 post_store.comment_ts_expr)。
print("== D. P2 评论时间基准兜底 (plan + 逆测) ==")
_now = int(time.time())
_fmt = lambda ts: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))  # noqa: E731
_old_fetch = _fmt(_now - 200 * 86400)
_dbD = _mkdb()
_seed(_dbD)
_dbD.execute("INSERT INTO sub_catalog VALUES (?,?,?,?,?,?)",
             ("deep_zero", SM, 1000, 1000, 100, 30))
_dbD.execute("INSERT INTO sub_catalog VALUES (?,?,?,?,?,?)",
             ("deep_mix", SM, 1000, 1000, 100, 30))
_dbD.execute("INSERT INTO sub_reserve VALUES ('deep_zero','deep')")
_dbD.execute("INSERT INTO sub_reserve VALUES ('deep_mix','deep')")
# deep_zero: **全部评论 created_utc=0** (模拟存量未回填), fetched_at = 200 天前
_dbD.execute("INSERT INTO comment_store (comment_id, sub, created_utc, fetched_at) "
             "VALUES ('z1','deep_zero',0,?)", (_old_fetch,))
_dbD.execute("INSERT INTO comment_store (comment_id, sub, created_utc, fetched_at) "
             "VALUES ('z2','deep_zero',0,?)", (_old_fetch,))
# deep_mix: 一行 0 (兜底) + 一行**真实 300 天前** (真值更老 → MIN 必须取真值)
_dbD.execute("INSERT INTO comment_store (comment_id, sub, created_utc, fetched_at) "
             "VALUES ('m1','deep_mix',0,?)", (_old_fetch,))
_dbD.execute("INSERT INTO comment_store (comment_id, sub, created_utc, fetched_at) "
             "VALUES ('m2','deep_mix',?,?)", (_now - 300 * 86400, _old_fetch))
_dbD.commit()
_plD = {r["sub"]: r for r in S.plan(_dbD, small_cap=SMALL, tier="all",
                                    comments=True, days=90)}
_z = _plD.get("deep_zero") or {}
check("D1 ★全 0 的 sub 也有评论最老时间 (= fetched_at 兜底, 不是 0): %s"
      % _z.get("comment_oldest"), int(_z.get("comment_oldest") or 0) > 0)
check("D2 ★兜底后该 sub 判为「窗内已覆盖」→ **0 个评论请求** (旧: 每轮 40 页): "
      "mode=%r req=%s" % (_z.get("comment_mode"), _z.get("comment_requests")),
      _z.get("comment_mode") == "" and _z.get("comment_requests") == 0)
_old_sql = _dbD.execute(
    "SELECT MIN(created_utc) FROM comment_store WHERE created_utc > 0 "
    "AND lower(sub)='deep_zero'").fetchone()[0]
check("D3 ★逆测: 旧写法 (WHERE created_utc>0) 对这个 sub 返回 %s → 会被当成"
      "「从未覆盖」(旧实现 40 页/轮)" % (_old_sql,), _old_sql is None)
_m = _plD.get("deep_mix") or {}
check("D4 混合行: MIN 取**真值** (300 天前), 不被兜底值抬高: %s"
      % _m.get("comment_oldest"),
      int(_m.get("comment_oldest") or 0) == _now - 300 * 86400)
check("D5 兜底表达式出自**唯一**一处 (post_store.comment_ts_expr)",
      "NULLIF(created_utc,0)" in P.comment_ts_expr(conn=_dbD)
      and "fetched_at" in P.comment_ts_expr(conn=_dbD))

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)
