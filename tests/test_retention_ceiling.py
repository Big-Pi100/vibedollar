"""保留规则「上限语义 + 30 天浅窗」—— 回归 / 逆测 (2026-09-16, owner 决策 P0-4)。

背景 (为什么会有这个测试):
  旧语义 = **保底 (下限)**:
      DELETE ... WHERE created_utc < 窗 AND NOT EXISTS (每 sub 最新 N 条)
  → 只要桶够大, 窗口就被完全架空。实测 34,929 个非 deep sub 的 7 天帖量**中位数只有 5 条**,
  N=3000 时 max(7d, 3000) 恒等于 3000 → 保留规则事实上不删 (只删 1,214 行 / 6.31M = 0.019%)。
  新语义 = **上限**:
      DELETE ... WHERE (created_utc < 窗 OR 排名 > N) AND <交付保护>
  并把 SHALLOW_WINDOW_DAYS 7 → **30** (≥ 候选寿命 NEW_RETENTION_DAYS=30 —— 未领候选不存正文,
  领取时才从语料附着, 窗口短于 30 天会让候选失去正文)。
  **N 不是常数**(2026-09-16 owner 决策"方案 A": 保留上限 = 该 sub 的取货帽, 硬约束①;
  随后 owner 追加: **帖与评论必须同一套机制**, 不许"帖一套、评一套"):
    · 非 deep (帖 + 评论**共用**): 按 sub_catalog.subscribers 分档 300 / 1500(≥20k) / 800(≥100k)
    · deep (帖 + 评论共用): 30000
    · 查不到 sub_catalog 的 sub → COALESCE 兜到 300 (与 _target() 的 else 分支同口径)
    · 同一套帽在四处生效: 帖目标 (_target) / 帖保留 (cleanup_expired) /
      评论目标 (_comment_target) / 评论保留 (cleanup_comments)

本测试跑**真 SQL**(不是替身): 在**独立测试库 vibedollar_test** 里建表 → 灌最小样例 →
调 cleanup_expired / cleanup_comments → 逐 id 断言 → 收尾删表。**不碰生产库 vibedollar**。
安全闸: 目标库名**必须**以 `_test` 结尾, 否则直接 REFUSE (本脚本会 DROP 表)。

逆测 (反向证据 —— 下列用例在**旧代码上必然失败**):
  T3  非 deep: 超 30 天窗、但排名 ≤300  → 必须**删** (旧: 保底留)
  T4  非 deep: 在 30 天窗内、但排名 >300 (无 sub_catalog 行 → 兜底档) → 必须**删**
  T12/T13 帖档位帽: 20k–100k 留到 1500 / ≥100k 留到 800 —— "一律 300" 的版本必然失败
  C10/C11 评论档位帽: 同 1500/800 (旧"评论平铺 3000"版必然失败)
  T0g 评论目标 == 帖保留上限 (同一个函数, 防两套机制复活)
  T6  deep   : 在 90 天窗内、但排名 >30000 → 必须**删** (旧: 无此上限)
  C2/C3 评论侧同上; C10 评论上限**平铺** 3000 (不随订户分档)
       (且评论仍**无**交付保护 = P0-2 未做, 见 C6)

运行 (业务机; 会自建/自删 scratch schema):
    set -a; . /opt/vibedollar/.env; set +a
    /opt/vibedollar/venv/bin/python tests/test_retention_ceiling.py
可用 VIBEDOLLAR_TEST_DSN 显式指定测试库 (默认把 DSN 里的库名换成 vibedollar_test)。
"""
import os
import re
import sys
import time
import urllib.parse

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

# 本测试会 DROP 这些表 (只在 *_test 库里)
TEST_TABLES = ("post_store", "comment_store", "sub_reserve", "delivered_log",
               "sub_catalog", "sub_catalog_band_state")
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


def _read_env_dsn():
    try:
        with open("/opt/vibedollar/.env", encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if ln.startswith("VIBEDOLLAR_PG_DSN="):
                    return ln.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:  # noqa: BLE001
        pass
    return ""


def _test_dsn():
    base = os.environ.get("VIBEDOLLAR_TEST_DSN") or os.environ.get("VIBEDOLLAR_PG_DSN")         or _read_env_dsn()
    if not base:
        print("SKIP: 拿不到 DSN (VIBEDOLLAR_TEST_DSN / VIBEDOLLAR_PG_DSN / "
              "/opt/vibedollar/.env 都没有) —— 未执行")
        sys.exit(2)
    p = urllib.parse.urlsplit(base)
    if p.scheme.startswith("postgres") and p.netloc:
        # 库名换成 vibedollar_test; 其余连接参数 (sslmode 等) 原样保留
        dsn = urllib.parse.urlunsplit(
            (p.scheme, p.netloc, "/vibedollar_test", p.query, ""))
        db = "vibedollar_test"
    else:
        dsn = base
        m = re.search(r"(?:^|\s)dbname=(\S+)", dsn)
        db = m.group(1) if m else ""
    # ⛔ 安全闸: 本测试会 DROP 表 —— 目标库名不是 *_test 就拒绝跑 (防误指生产 vibedollar)
    if not db.endswith("_test"):
        print("REFUSE: 目标库 %r 不以 _test 结尾 —— 本测试会 DROP 表, 拒绝执行" % db)
        sys.exit(2)
    return dsn, db


DSN, DBNAME = _test_dsn()
import psycopg2  # noqa: E402

# 干净起点: init_tables 的存在性检查是**跨 schema** 的 (information_schema/pg_indexes
# 都不带 schema 过滤), 所以只要库里残留同名表, 它就会跳过建表 → 后续 DML 打不中。
# 直接 DROP 掉本测试会用的表, 让 init_tables 从零建齐 (库是测试库, 无生产数据)。
_admin = psycopg2.connect(DSN)
_admin.autocommit = True
with _admin.cursor() as _cur:
    for _t in TEST_TABLES:
        _cur.execute("DROP TABLE IF EXISTS %s CASCADE" % _t)
print("[test] 目标库 = %s (已清 %s 张表)" % (DBNAME, len(TEST_TABLES)))

os.environ["VIBEDOLLAR_PG_DSN"] = DSN
from vibedollar_v2.pipeline import post_store as P  # noqa: E402

NOW = int(time.time())
C30 = NOW - 30 * 86400
C90 = NOW - 90 * 86400


def fmt(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


c = P._conn()
print("[test] 常量: SHALLOW_WINDOW_DAYS=%s SHALLOW_KEEP_TOP=%s DEEP_KEEP_TOP=%s"
      % (P.SHALLOW_WINDOW_DAYS, P.SHALLOW_KEEP_TOP, getattr(P, "DEEP_KEEP_TOP", None)))
c.execute("""CREATE TABLE IF NOT EXISTS delivered_log (
    id BIGSERIAL PRIMARY KEY, api_key TEXT, url TEXT, ts TEXT, title TEXT DEFAULT '',
    subreddit TEXT DEFAULT '', outcome TEXT DEFAULT '', marked_at TEXT DEFAULT '',
    revisit_count INT DEFAULT 0, last_revisit TEXT DEFAULT '', post_id TEXT)""")
c.execute("INSERT INTO sub_reserve (sub, tier) VALUES ('deep_sub','deep')")
c.execute("INSERT INTO sub_reserve (sub, tier) VALUES ('deep_big','deep')")
c.execute("INSERT INTO sub_reserve (sub, tier) VALUES ('shallow_sub','shallow')")
# 订户分档 (决定保留上限 = 取货帽): 20k–100k → 1500 / >=100k → 800。
# big_sub / bigc_sub **故意不建 sub_catalog 行** → 走 COALESCE 兜底 = 小档 300。
for _dn, _subs in (('cap20k_sub', 50000), ('cap100k_sub', 200000)):
    c.execute("INSERT INTO sub_catalog (display_name, subscribers, listed_at, updated_at) "
              "VALUES (?,?,?,?)", (_dn, _subs, fmt(NOW), fmt(NOW)))


def ins_post(pid, sub, created):
    c.execute("INSERT INTO post_store (post_id, sub, title, body, url, created_utc, fetched_at) "
              "VALUES (?,?,?,?,?,?,?)", (pid, sub, "t", "b", "u", created, fmt(created)))


def ins_comment(cid, sub, fetched, post_id=""):
    c.execute("INSERT INTO comment_store (comment_id, post_id, sub, body, url, fetched_at, "
              "created_utc) VALUES (?,?,?,?,?,?,?)",
              (cid, post_id, sub, "b", "u", fmt(fetched), fetched))


# ── 帖: 非 deep 样例 ────────────────────────────────────────────────
ins_post("p_keep_in30", "shallow_sub", NOW - 3600)          # T1 窗内, 排名≤300 → 留
ins_post("p_del_over30", "shallow_sub", NOW - 31 * 86400)   # T3 逆测核心 → 删
ins_post("p_at_boundary", "shallow_sub", C30)               # T2 恰在边界 (严格 < 才删) → 留
ins_post("p_del_delivered", "shallow_sub", NOW - 31 * 86400)  # T5 交付保护 → 留
c.execute("INSERT INTO delivered_log (api_key, url, post_id) VALUES ('k','u','p_del_delivered')")
ins_post("p_none_tier_over30", "norecord_sub", NOW - 31 * 86400)  # T7 无 reserve 记录 → 默认浅 → 删
# ── 帖: deep 样例 ──────────────────────────────────────────────────
ins_post("p_deep_old", "deep_sub", NOW - 91 * 86400)        # T4d 深窗 → 删
ins_post("p_deep_in90", "deep_sub", NOW - 89 * 86400)       # T4d 深窗内 → 留
ins_post("p_camel_deep", "DEEP_SUB", NOW - 91 * 86400)      # T8 大小写归一 (驼峰 deep) → 删
# ── 帖: 上限生效 (排名 > N) ────────────────────────────────────────
c.execute("INSERT INTO post_store (post_id, sub, title, body, url, created_utc, fetched_at) "
          "SELECT 'big-'||g, 'big_sub', 't', 'b', 'u', ?, ? FROM generate_series(1,305) g",
          (NOW - 20 * 86400, fmt(NOW - 20 * 86400)))
c.execute("INSERT INTO post_store (post_id, sub, title, body, url, created_utc, fetched_at) "
          "SELECT 'dbb-'||g, 'deep_big', 't', 'b', 'u', ?, ? FROM generate_series(1,30005) g",
          (NOW - 40 * 86400, fmt(NOW - 40 * 86400)))
# ── 帖: 档位帽 (保留上限 = 该 sub 的取货帽 800/1500) ────────────────
c.execute("INSERT INTO post_store (post_id, sub, title, body, url, created_utc, fetched_at) "
          "SELECT 'b20k-'||g, 'cap20k_sub', 't', 'b', 'u', ?, ? FROM generate_series(1,1605) g",
          (NOW - 20 * 86400, fmt(NOW - 20 * 86400)))
c.execute("INSERT INTO post_store (post_id, sub, title, body, url, created_utc, fetched_at) "
          "SELECT 'b100k-'||g, 'cap100k_sub', 't', 'b', 'u', ?, ? FROM generate_series(1,805) g",
          (NOW - 20 * 86400, fmt(NOW - 20 * 86400)))
# 让排名确定 (created_utc 严格递增): 上面 generate_series 缺了偏移 → 补上
for _pre, _sub in (('big-', 'big_sub'), ('dbb-', 'deep_big'),
                   ('b20k-', 'cap20k_sub'), ('b100k-', 'cap100k_sub')):
    c.execute("UPDATE post_store SET created_utc = created_utc + "
              "CAST(replace(post_id,?, '') AS INTEGER) WHERE sub=?", (_pre, _sub))
# ── 评论样例 ───────────────────────────────────────────────────────
ins_comment("c_keep_in30", "shallow_sub", NOW - 3600)
ins_comment("c_del_over30", "shallow_sub", NOW - 31 * 86400)
ins_comment("c_in30_margin", "shallow_sub", C30 + 3600)   # 窗内 1h (评论清理用自带 now, 故留 1h 余量)
ins_comment("c_delivered_comment", "shallow_sub", NOW - 31 * 86400, post_id="p_del_delivered")
ins_comment("c_deep_old", "deep_sub", NOW - 91 * 86400)
ins_comment("c_deep_in90", "deep_sub", NOW - 89 * 86400)
ins_comment("c_camel_deep", "DEEP_SUB", NOW - 91 * 86400)
# 评论**与帖同一套分档帽** (2026-09-16 owner 定调, 不许两套机制):
#   bigc_sub   无 sub_catalog 行 → 兜底小档 300  (3005 条 → 删 2705)
#   cap20k_sub 50000 订户       → 1500         (1605 条 → 删 105)
#   cap100k_sub 200000 订户     → 800          (805 条  → 删 5)
for _pre, _sub, _n in (('bigc-', 'bigc_sub', 3005),
                       ('c20k-', 'cap20k_sub', 1605),
                       ('c100k-', 'cap100k_sub', 805)):
    c.execute("INSERT INTO comment_store (comment_id, post_id, sub, body, url, fetched_at, "
              "created_utc) SELECT ?||g, '', ?, 'b', 'u', ?, ? FROM generate_series(1,?) g",
              (_pre, _sub, fmt(NOW - 20 * 86400), NOW - 20 * 86400, _n))
    c.execute("UPDATE comment_store SET fetched_at = to_char(to_timestamp("
              "extract(epoch from fetched_at::timestamp) + CAST(replace(comment_id,?, '') AS INTEGER)"
              "), 'YYYY-MM-DD HH24:MI:SS') WHERE sub=?", (_pre, _sub))
c.commit()


def n_posts():
    return P._one(c.execute("SELECT COUNT(*) FROM post_store").fetchone())


def n_comments():
    return P._one(c.execute("SELECT COUNT(*) FROM comment_store").fetchone())


def post_exists(pid):
    return P._one(c.execute("SELECT 1 FROM post_store WHERE post_id=?", (pid,)).fetchone()) is not None


def comment_exists(cid):
    return P._one(c.execute("SELECT 1 FROM comment_store WHERE comment_id=?",
                            (cid,)).fetchone()) is not None


POSTS0 = 305 + 30005 + 1605 + 805 + 8      # big/deep_big/档位两组/显式 8 条
COMMENTS0 = 3005 + 1605 + 805 + 7

print("== 0. 常量口径 (P0-4) ==")
check("T0a SHALLOW_WINDOW_DAYS == 30", P.SHALLOW_WINDOW_DAYS == 30, str(P.SHALLOW_WINDOW_DAYS))
check("T0b SHALLOW_KEEP_TOP == 300", P.SHALLOW_KEEP_TOP == 300, str(P.SHALLOW_KEEP_TOP))
check("T0c DEEP_KEEP_TOP == 30000", getattr(P, "DEEP_KEEP_TOP", None) == 30000,
      str(getattr(P, "DEEP_KEEP_TOP", None)))
check("T0d 样例行数就绪", n_posts() == POSTS0 and n_comments() == COMMENTS0,
      "posts=%s/%s comments=%s/%s" % (n_posts(), POSTS0, n_comments(), COMMENTS0))
# ★ 单一真源: 保留上限 与 取货帽 (_target) 必须**逐点一致**, 否则要么白烧额度要么误删
try:
    from scripts import shallow_pool_sweep as _S
    _grid = (0, 1, 19_999, 20_000, 50_000, 99_999, 100_000, 5_000_000)
    _bad = [(n, P.keep_cap_for_subscribers(n), _S._target(n, 10 ** 9, P.SHALLOW_KEEP_TOP))
            for n in _grid
            if P.keep_cap_for_subscribers(n) != _S._target(n, 10 ** 9, P.SHALLOW_KEEP_TOP)]
    check("T0e ★保留上限 == 取货帽 (keep_cap_for_subscribers vs _target, 8 点网格)",
          not _bad, str(_bad[:3]))
    _cbad = [(n, _S._comment_target(n, P.SHALLOW_KEEP_TOP), P.keep_cap_for_subscribers(n))
             for n in _grid
             if _S._comment_target(n, P.SHALLOW_KEEP_TOP) != P.keep_cap_for_subscribers(n)]
    check("T0g ★评论目标 == 帖同一套分档帽 (_comment_target vs keep_cap_for_subscribers)",
          not _cbad, str(_cbad[:3]))
    check("T0h 评论 --comment-cap 一次性覆盖仍可用 (>0 时覆盖档位帽)",
          _S._comment_target(5_000_000, P.SHALLOW_KEEP_TOP, 3000) == 3000
          and _S._comment_target(5_000_000, P.SHALLOW_KEEP_TOP, 0) == 800)
    check("T0f 档位值 300/1500/800",
          (P.keep_cap_for_subscribers(0), P.keep_cap_for_subscribers(20_000),
           P.keep_cap_for_subscribers(100_000)) == (300, 1500, 800))
except Exception as _e:  # noqa: BLE001
    check("T0e 交叉断言可跑", False, repr(_e))

# ★ 第二套帽的"钉子" (不依赖 _build_parser 是否存在 → 能直接跑在旧版脚本上给出反证)
import inspect as _inspect  # noqa: E402
try:
    from scripts import shallow_pool_sweep as _S2
    import ast as _ast
    _src = _inspect.getsource(_S2)
    # 扫 **AST** 而不是源码文本 —— 注释/文档里提到 "--cap-hot 已删" 不算命中
    _opts, _names = set(), set()
    for _n in _ast.walk(_ast.parse(_src)):
        if isinstance(_n, _ast.Constant) and isinstance(_n.value, str) \
                and _n.value.startswith("--"):
            _opts.add(_n.value)
        elif isinstance(_n, _ast.Name):
            _names.add(_n.id)
        elif isinstance(_n, _ast.Attribute):
            _names.add(_n.attr)
    check("T0i ★CLI 不再注册 --cap-hot, 也不再引用 DEFAULT_HOT_CAP (hot 档无独立目标帽)",
          "--cap-hot" not in _opts and "DEFAULT_HOT_CAP" not in _names,
          "opts=%s bad_names=%s" % (sorted(_opts), sorted(_names & {"DEFAULT_HOT_CAP"})))
    check("T0j ★plan() 不再有 override_cap 参数 (目标帽只有 _band_cap 一处)",
          "override_cap" not in _inspect.signature(_S2.plan).parameters,
          str(sorted(_inspect.signature(_S2.plan).parameters)))
except Exception as _e2:  # noqa: BLE001
    check("T0i 第二套帽钉子可跑", False, repr(_e2))

print("== 1. cleanup_expired (帖) ==")
deleted = P.cleanup_expired(now_ts=NOW)
# 预期删: p_del_over30 / p_none_tier_over30 / p_deep_old / p_camel_deep = 4
#        + big-1..5 (无 sub_catalog 行 → 兜底 300)        = 5
#        + dbb-1..5 (deep 30000)                          = 5
#        + b20k-1..105 (50000 订阅 → 上限 1500, 1605-1500) = 105
#        + b100k-1..5 (200000 订阅 → 上限 800, 805-800)    = 5
check("T1 删除行数 == 124", deleted == 124, "deleted=%s" % deleted)
check("T2 窗内且排名≤300 → 留 (不是无脑删)", post_exists("p_keep_in30"))
check("T3 ★逆测: 超 30 天窗但排名≤300 → 删 (旧「保底」会留)",
      not post_exists("p_del_over30"))
check("T4 ★逆测: 窗内但排名>300 → 删 (旧「窗内即留」)",
      not post_exists("big-1") and not post_exists("big-5") and post_exists("big-6"))
check("T4b 非 deep 上限 300 真生效 (big_sub 只剩 300)",
      P._one(c.execute("SELECT COUNT(*) FROM post_store WHERE sub='big_sub'").fetchone()) == 300)
check("T5 已交付帖 → 保 (交付保护仍在 AND 侧, 未被 OR 短路)",
      post_exists("p_del_delivered"))
check("T6 ★逆测: deep 90 天窗内但排名>30000 → 删 (旧无此上限)",
      not post_exists("dbb-1") and not post_exists("dbb-5")
      and P._one(c.execute("SELECT COUNT(*) FROM post_store WHERE sub='deep_big'").fetchone()) == 30000)
check("T7 无 sub_reserve 记录 → 默认浅 (超 30 天即删)", not post_exists("p_none_tier_over30"))
check("T8 严格小于窗: 恰在 30 天边界 → 留 (created_utc == cutoff)",
      post_exists("p_at_boundary"))
check("T9 大小写归一: 驼峰 deep 行按 90 天判 (91 天 → 删)", not post_exists("p_camel_deep"))
check("T10 deep 深窗内 → 留", post_exists("p_deep_in90"))
check("T12 ★逆测: 20k-100k 订阅 → 上限 1500 (不再一律 300)",
      not post_exists("b20k-1") and post_exists("b20k-106")
      and P._one(c.execute("SELECT COUNT(*) FROM post_store WHERE sub='cap20k_sub'").fetchone()) == 1500)
check("T13 ★逆测: >=100k 订阅 → 上限 800",
      not post_exists("b100k-1") and post_exists("b100k-6")
      and P._one(c.execute("SELECT COUNT(*) FROM post_store WHERE sub='cap100k_sub'").fetchone()) == 800)
_deleted2 = P.cleanup_expired(now_ts=NOW)
check("T11 幂等: 再跑一次删 0 行", _deleted2 == 0, "deleted=%s" % _deleted2)

print("== 2. cleanup_comments (评论) ==")
delc = P.cleanup_comments(days=90)
# 预期删: c_del_over30 / c_delivered_comment / c_deep_old / c_camel_deep = 4
#        + bigc 超 300 档   = 2705
#        + c20k 超 1500 档  = 105
#        + c100k 超 800 档  = 5
check("C1 删除行数 == 2819", delc == 2819, "deleted=%s" % delc)
check("C2 ★逆测: 超 30 天窗但排名≤3000 → 删", not comment_exists("c_del_over30"))
check("C3 ★逆测: 窗内但排名>300 → 删 (无 sub_catalog 行 → 兜底小档 300)",
      not comment_exists("bigc-1") and not comment_exists("bigc-2705")
      and comment_exists("bigc-2706")
      and P._one(c.execute("SELECT COUNT(*) FROM comment_store WHERE sub='bigc_sub'").fetchone()) == 300)
check("C10 ★逆测: 评论与帖**同一套分档帽** — 20k-100k 订阅 → 留 1500 (旧'平铺 3000'会一条不删)",
      not comment_exists("c20k-105") and comment_exists("c20k-106")
      and P._one(c.execute("SELECT COUNT(*) FROM comment_store WHERE sub='cap20k_sub'").fetchone()) == 1500)
check("C11 ★逆测: 评论 >=100k 订阅 → 留 800 (与帖同档)",
      not comment_exists("c100k-1") and comment_exists("c100k-6")
      and P._one(c.execute("SELECT COUNT(*) FROM comment_store WHERE sub='cap100k_sub'").fetchone()) == 800)
check("C4 窗内 (30 天 - 1h) → 留", comment_exists("c_in30_margin"))
check("C5 deep 深窗内 → 留 / 深窗外 → 删",
      comment_exists("c_deep_in90") and not comment_exists("c_deep_old"))
check("C6 评论侧**仍无**交付保护 (P0-2 未做) → 超窗即删 "
      "(P0-2 落地后本断言要反转)", not comment_exists("c_delivered_comment"))
check("C7 大小写归一: 驼峰 deep 评论 91 天 → 删", not comment_exists("c_camel_deep"))
check("C8 空表/无待删 → 不报错且返回 0", P.cleanup_comments(days=90) == 0)

c.execute("DELETE FROM post_store")
c.execute("DELETE FROM comment_store")
c.execute("DELETE FROM delivered_log")
c.commit()
_deleted3 = P.cleanup_expired(now_ts=NOW)
_delc3 = P.cleanup_comments(days=90)
check("C9 反证: 空表 → 两个清理都 0 行且无异常 (不能把「没有」当成「删了」)",
      _deleted3 == 0 and _delc3 == 0, "posts=%s comments=%s" % (_deleted3, _delc3))
# 收尾: **不** DROP 表 —— scripts/run_tests.sh 里本测试之后还有别的测试要跑,
# 留一个"表结构在、数据已空"的干净状态 (C9 已把两张表清空)。
print("[test] 收尾: 表结构保留 / 数据已清空 (库 %s)" % DBNAME)

print("\n=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
sys.exit(1 if FAILED else 0)
