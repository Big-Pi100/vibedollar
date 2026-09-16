"""sub 名大小写安全查询 —— 回归测试 (2026-09-16)。

背景 (实测审计):
  入库 sub 的大小写**不由我们决定** —— `upsert_posts` 取上游回包的 `subreddit`
  (provider 实测: 请求 sideproject / SIDEPROJECT 都返回 r/SideProject), 而
  `norm_sub` 只剥 r/ 前缀**不小写** → 线上 post_store 52.2% 行
  sub <> lower(sub) (3,345,586/6,403,242), comment_store 67,166 行。
  状态侧 (sub_pull_state / sub_monitor) 却混有小写名 (来源 lead_pool 与用户输入),
  实测 24 个 sub 是"小写状态名 vs 驼峰 post_store"的失配: saas/seo/ppc/sideproject…

  原缺陷: 几处 `WHERE sub=?` 是**精确**匹配 → 对这批 sub 恒返回 NULL:
    · `_check_pause_signals` 的"7 天无新帖 → 判死"永不触发 (死 sub 一直拉);
    · `_finalize_paused` 的"供给恢复 → 复活"永不触发 (该复活的反被 retire);
    · `reserve_sync` 深补拉守卫失效 → 已有 60d 语料仍被排 90d 深拉 (白烧额度);
    · `_sub_commitment_map` 的 `subreddit IN (清单)` 精确匹配 → 24 个 active sub
      查不到 lead_pool → gap 恒 0 → **付费订阅点名要的 sub 失去承诺保护**。

本测试覆盖:
  T1-T4  `post_sub_utc_bound`: 精确命中 / 小写兜底 / 反向兜底 / MAX 与 MIN 一致
  T5-T7  反证: 不存在的 sub → None; 空入参 → None; 前缀相近**不**误命中; agg 白名单
  T8-T12 `_sub_commitment_map`: 大小写无关关联 + **返回键仍是调用方原写** (契约不变)
         + 真无关联的 sub 仍为 0 (不能把"没有"变成"有")

运行 (纯 SQLite, 无需 PG):
    python tests/test_sub_case_lookup.py
"""
import os
import sys
import time
import sqlite3

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
os.environ["VIBEDOLLAR_DB_MODE"] = "sqlite"
_TMP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_test_case_lookup.db")
for _f in (_TMP, _TMP + "-wal", _TMP + "-shm"):
    if os.path.exists(_f):
        os.remove(_f)
os.environ["VIBEDOLLAR_DB"] = _TMP

from vibedollar_v2.pipeline import post_store, sub_pull  # noqa: E402

TODAY = time.strftime("%Y-%m-%d")
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
YEST = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 86400))
NOW_TS = int(time.time())
PASSED = 0
FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s %s" % (name, detail))


# ── 最小表结构 (函数只依赖列名) ──────────────────────────────
c = sqlite3.connect(":memory:")
c.executescript("""
CREATE TABLE post_store (pid INTEGER PRIMARY KEY, sub TEXT DEFAULT '',
                         title TEXT DEFAULT '', url TEXT DEFAULT '',
                         created_utc INTEGER DEFAULT 0);
CREATE TABLE lead_pool (id INTEGER PRIMARY KEY, sub_id INTEGER, api_key TEXT,
                        subreddit TEXT DEFAULT '', url TEXT DEFAULT '',
                        created_at TEXT DEFAULT '', status TEXT DEFAULT 'new');
CREATE TABLE api_keys (api_key TEXT PRIMARY KEY, tier TEXT, status TEXT DEFAULT 'active');
CREATE TABLE product_subs (id INTEGER PRIMARY KEY, api_key TEXT, status TEXT DEFAULT 'active');
""")

# post_store: 驼峰行 (上游写法) 与 全小写行 各一个 sub
t_old, t_mid, t_new = NOW_TS - 90 * 86400, NOW_TS - 30 * 86400, NOW_TS - 3600
for i, (sub, ts) in enumerate([("CaseSub", t_old), ("CaseSub", t_mid), ("CaseSub", t_new)]):
    c.execute("INSERT INTO post_store VALUES (?,?,?,?,?)", (i + 1, sub, "t", "u", ts))
for i, ts in enumerate([t_old, t_new]):
    c.execute("INSERT INTO post_store VALUES (?,?,?,?,?)", (100 + i, "lowersub", "t", "u", ts))
# 前缀相近的干扰行 (验证是等值匹配, 不是 LIKE/前缀)
c.execute("INSERT INTO post_store VALUES (?,?,?,?,?)", (200, "case", "t", "u", NOW_TS))
c.commit()

print("== 1. post_sub_utc_bound (MIN/MAX, 大小写安全) ==")
check("T1 精确命中 (驼峰入参 vs 驼峰行)",
      post_store.post_sub_utc_bound(c, "CaseSub", "max") == t_new,
      str(post_store.post_sub_utc_bound(c, "CaseSub", "max")))
check("T2 核心: 小写入参 → 兜底命中驼峰行 (修复前 None)",
      post_store.post_sub_utc_bound(c, "casesub", "max") == t_new,
      str(post_store.post_sub_utc_bound(c, "casesub", "max")))
check("T3 反向: 驼峰入参 → 兜底命中全小写行 (修复前 None)",
      post_store.post_sub_utc_bound(c, "LOWERSUB", "max") == t_new,
      str(post_store.post_sub_utc_bound(c, "LOWERSUB", "max")))
check("T4 MIN 同口径 (大小写两种写法结果一致)",
      post_store.post_sub_utc_bound(c, "casesub", "min") == t_old
      and post_store.post_sub_utc_bound(c, "CaseSub", "min") == t_old,
      str(post_store.post_sub_utc_bound(c, "casesub", "min")))

print("== 2. 反证 (不能把没有变成有 / 不能误命中近似名) ==")
check("T5a 不存在的 sub → None",
      post_store.post_sub_utc_bound(c, "nosuchsub", "max") is None)
check("T5b 空入参 → None",
      post_store.post_sub_utc_bound(c, "", "max") is None
      and post_store.post_sub_utc_bound(c, None, "max") is None)
check("T6 前缀相近不误命中 (case vs casexyz)",
      post_store.post_sub_utc_bound(c, "casexyz", "max") is None,
      str(post_store.post_sub_utc_bound(c, "casexyz", "max")))
try:
    post_store.post_sub_utc_bound(c, "CaseSub", "avg")
    check("T7 agg 白名单 → ValueError", False, "没抛异常")
except ValueError:
    check("T7 agg 白名单 → ValueError (不拼接外部输入)", True)

print("== 3. _sub_commitment_map (大小写无关关联 + 契约不变) ==")
c.execute("INSERT INTO api_keys VALUES ('k1','starter','active')")
c.execute("INSERT INTO product_subs VALUES (1,'k1','active')")
c.execute("INSERT INTO api_keys VALUES ('k2','pro','active')")
c.execute("INSERT INTO product_subs VALUES (2,'k2','active')")
# lead_pool 用**驼峰**写法; 当日 0 条 → gap=2 (starter 日线 800/30=27)
c.execute("INSERT INTO lead_pool VALUES (1,1,'k1','SaaS','u','','new')")
c.execute("INSERT INTO lead_pool VALUES (2,1,'k1','SaaS','u',?, 'new')", (YEST,))
# 第二条: pro 订阅, 当日 1 条 (<100) → gap=1
c.execute("INSERT INTO lead_pool VALUES (3,2,'k2','ProPlan','u',?, 'new')", (NOW,))

g1 = sub_pull._sub_commitment_map(c, ["saas"], NOW)
check("T8 小写入参 vs lead_pool 驼峰 'SaaS' → gap=2 (修复前 0)",
      g1.get("saas") == 2, str(g1))
check("T8b 返回键是调用方原写 ('saas'), 契约不变",
      list(g1.keys()) == ["saas"], str(list(g1.keys())))
g2 = sub_pull._sub_commitment_map(c, ["SaaS"], NOW)
check("T9 驼峰入参同样命中 → gap=2",
      g2.get("SaaS") == 2, str(g2))
g3 = sub_pull._sub_commitment_map(c, ["saas", "SaaS"], NOW)
check("T10 同一 sub 的两种大小写写法都回填 (by_low 列表)",
      g3.get("saas") == 2 and g3.get("SaaS") == 2, str(g3))
g4 = sub_pull._sub_commitment_map(c, ["proplan"], NOW)
check("T11 gap=1 (当日 1 条 < 日线 100)",
      g4.get("proplan") == 1, str(g4))
g5 = sub_pull._sub_commitment_map(c, ["nosuchsub"], NOW)
check("T12 反证: 真无 lead_pool 关联 → 0 (不能把'没有'变成'有')",
      g5 == {"nosuchsub": 0}, str(g5))

print("\n=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
sys.exit(1 if FAILED else 0)
