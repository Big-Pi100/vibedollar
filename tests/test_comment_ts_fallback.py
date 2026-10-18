"""P2 评论时间基准: 统一兜底 + 被动回填 (2026-09-18 owner 已同意) —— 静态守卫 + 逆测。

背景:
  `comment_store.created_utc = 0` 占 **33,270/504,501 = 6.6%** (该列 2026-09-13 才进
  upsert; 之前的行时间**从未写过**)。凡按"评论时间"做**窗口/分档/覆盖**判定的读路径,
  0 都会把判定算错 —— 最典型是 shallow_pool_sweep.plan 的 oldest_utc (旧:
  `MIN(created_utc) ... WHERE created_utc > 0`): 时间列全 0 的 sub 被判"从未覆盖"
  → 每轮重翻 DEEP_COMMENT_PAGES=40 页深挖 (白烧上游请求)。

两件事 (P2):
  ① **读路径统一兜底**: COALESCE(NULLIF(created_utc,0), epoch(fetched_at)) ——
     表达式**只有一处** (post_store.comment_ts_expr), 本文件用 AST 静态守着;
  ② **被动回填**: 命中的已存行若库内 created_utc=0 → 写回本次回包的真实值,
     **绝不覆盖非 0** (零额外上游请求: 用的就是 P2 轮转本来就在做的那次抓取)。

覆盖:
  G1-G6  静态守卫 (AST 扫 vibedollar_v2/** + scripts/**: 任何 comment_store+created_utc
         的 SQL 都必须走共享兜底, 或落在**显式白名单**里 —— 新增一处没走兜底即红)
  E1-E4  comment_ts_expr: 两方言形态 / 别名前缀 / sqlite 真跑 (epoch 兜底可算出真值)
  B1-B8  回填 sqlite 端到端: 新行 / ★只填 0 / ★非 0 不变 / 不写脏值 / 幂等 / parent_id 回归
  R1-R2  逆测 (旧实现上必然失败): 不加 WHERE 的覆盖式 UPDATE 会改掉非 0 行;
         新实现下断言对改动敏感

运行: python tests/test_comment_ts_fallback.py
"""
import ast
import calendar
import os
import re
import sqlite3
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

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


# ── 静态守卫: 任何读 comment_store.created_utc 的 SQL 都必须用共享兜底 ──────────
# 判定单位 = 一条 SQL 表达式 (AST 里一个 Call/Assign 子树, 且**不跨调用**合并 ——
#   否则同一个 try 块里两条无关 SQL 会被拼成一条, 误报)。
# 只审"像 SQL 的"单元 (含 select/update/insert/where/from/create table/alter table):
#   列存在性检查这类 `_pg_column_exists(c,"comment_store","created_utc")` 不是读路径。
# %s 是 printf 占位 (表达式是格式化拼出来的) → 正则要容忍它
_CANON = re.compile(r"coalesce\s*\(\s*nullif\s*\(\s*[\w.%]*created_utc\s*,\s*0\s*\)")
_SQLISH = ("select ", "update ", "insert ", "delete ", "where ", " from ",
           "create table", "alter table")

# **显式白名单** (不是读路径, 或刻意读原始列)。每条都要写清为什么 ——
#   新增一处 comment_store+created_utc 的 SQL 若既没走兜底又不在这里, G 段立刻红。
_ALLOWED = (
    ("vibedollar_v2/pipeline/post_store.py", "CREATE TABLE IF NOT EXISTS comment_store",
     "建表 DDL (列定义, 不是读)"),
    ("vibedollar_v2/pipeline/post_store.py", "ADD COLUMN IF NOT EXISTS created_utc",
     "补列 DDL (2026-09-13 加列)"),
    ("vibedollar_v2/pipeline/post_store.py", "INSERT OR IGNORE INTO comment_store",
     "写入路径 (新行落 created_utc)"),
    ("vibedollar_v2/pipeline/post_store.py", "UPDATE comment_store SET created_utc=?",
     "P2 回填写入 (WHERE COALESCE(created_utc,0)=0 —— 只填 0)"),
    ("scripts/ops/ops_check.py", "COUNT(*) FILTER (WHERE COALESCE(created_utc,0)=0)",
     "P3-b 指标: **刻意读原始列**统计 0 的占比 (兜底后就不存在 0 了, 指标要的就是它)"),
)


def _expr_strings(node, out):
    """收集 node 子树里的字符串常量 —— **不下钻嵌套 Call/函数定义**。"""
    for ch in ast.iter_child_nodes(node):
        if isinstance(ch, (ast.Call, ast.FunctionDef, ast.AsyncFunctionDef,
                           ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(ch, ast.Constant) and isinstance(ch.value, str):
            out.append((ch.lineno, ch.value))
        else:
            _expr_strings(ch, out)


def _sql_units(path):
    """[(行号, 拼接后的 SQL/字符串)] —— AST 会把隐式相邻拼接合成一个 Constant。"""
    tree = ast.parse(open(path, encoding="utf-8").read())
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign):
            g = []
            _expr_strings(n.value, g)
            if g:
                out.append((min(x[0] for x in g), "".join(x[1] for x in g)))
        elif isinstance(n, ast.Call):
            g = []
            _expr_strings(n, g)
            if g:
                out.append((min(x[0] for x in g), "".join(x[1] for x in g)))
    return out


def _all_consts(path):
    """该文件**所有**字符串常量 (含 Return 里的) —— 用来定位"兜底表达式定义在哪"。"""
    tree = ast.parse(open(path, encoding="utf-8").read())
    return [(n.lineno, n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _scan_scope():
    """扫 vibedollar_v2/** + scripts/** 的 .py (跳过 __pycache__)。

    返回 (raw, canon, skipped):
      raw    = 没走兜底、也不在白名单里的 (相对路径, 行, 片段) —— **必须为空**;
      canon  = 兜底表达式**定义/书写**在哪些地方 (应只有 post_store.comment_ts_expr);
      skipped= 解析不了的文件 (仓库里本就有非 Python 的 .py)。
    """
    raw, canon, skipped, hit = [], [], [], []
    for scope in ("vibedollar_v2", "scripts"):
        for dp, dn, fn in os.walk(os.path.join(_ROOT, scope)):
            dn[:] = [d for d in dn if d != "__pycache__"]
            for f in sorted(fn):
                if not f.endswith(".py"):
                    continue
                p = os.path.join(dp, f)
                rel = os.path.relpath(p, _ROOT).replace(os.sep, "/")
                try:
                    units = _sql_units(p)
                except SyntaxError as e:      # 仓库里本就有非 Python 的 .py (如 mcp_smoke2)
                    skipped.append("%s (%s)" % (rel, str(e)[:40]))
                    continue
                for ln, txt in _all_consts(p):   # 兜底表达式的**定义处**
                    low = txt.lower()
                    if _CANON.search(low) and "fetched_at" in low:
                        canon.append((rel, ln))
                seen = set()
                for ln, txt in units:
                    low = txt.lower()
                    if "comment_store" not in low or "created_utc" not in low:
                        continue
                    if not any(k in low for k in _SQLISH):
                        continue
                    if (ln, txt) in seen:
                        continue
                    seen.add((ln, txt))
                    if _CANON.search(low) and "fetched_at" in low:
                        continue
                    _m = [(a_rel, a_sub) for a_rel, a_sub, _ in _ALLOWED
                          if rel == a_rel and a_sub in txt]
                    if _m:
                        hit.append(_m[0])
                        continue
                    raw.append((rel, ln, txt.replace("\n", " ")[:110]))
    return raw, canon, skipped, hit


print("== G. 静态守卫: 读 comment_store.created_utc 的 SQL 必须走共享兜底 ==")
_raw, _canon, _skipped, _hit = _scan_scope()
check("G1 ★没有一处**漏兜底**的读路径 (人工白名单之外 0 命中): %s" % (_raw[:4],),
      not _raw, "命中: %s" % (_raw,))
check("G2 ★兜底表达式只在 post_store.comment_ts_expr 里定义, 别处不许手写 "
      "(canon 命中: " + str(sorted(set(r for r, _ in _canon))) + ")",
      bool(_canon) and all(r == "vibedollar_v2/pipeline/post_store.py" for r, _ in _canon)
      and len(set(_canon)) >= 2)   # PG + sqlite 两个方言分支
_SW = open(os.path.join(_ROOT, "scripts", "shallow_pool_sweep.py"), encoding="utf-8").read()
check("G3 ★唯一读评论时间的腿 (plan.oldest_utc) 用的是 comment_ts_expr(conn=conn)",
      "post_store.comment_ts_expr(conn=conn)" in _SW
      and "MIN(%s) FROM comment_store" in _SW)
check("G4 白名单每条都带**为什么** (可审计): %d 条" % len(_ALLOWED),
      all(len(t) == 3 and len(t[2]) > 8 for t in _ALLOWED))
# 逆测思路: 白名单**必须**覆盖仓库里现存的那几处 —— 少一条就会在 G1 红。
check("G5 白名单覆盖的是 DDL/写入/指标, **没有**任何'读时间'混进来 (读一律走兜底)",
      all(("SELECT" not in sub.upper() or "FILTER (WHERE" in sub)
          for _, sub, _ in _ALLOWED))
check("G6 ★**可判伪名单**: 命中白名单的恰是这 5 条, 一条不多一条不少 —— "
      "新增一处直接读 comment_store.created_utc 就红 (G1), 少一条也红 (这里): "
      + str(sorted(set(_hit))),
      sorted(set(_hit)) == sorted(set((r, m) for r, m, _ in _ALLOWED)))
# 名单之外**明确排除**的用法 (帖侧 / 用 fetched_at 的时间轴) —— 把"为什么不适用"也变成
# 可判伪断言: 哪天真有人把它们改成读 comment_store.created_utc, 这几条会立刻红。
_SP = open(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "sub_pull.py"),
           encoding="utf-8").read()
_MS = open(os.path.join(_ROOT, "vibedollar_v2", "mcp_server.py"),
           encoding="utf-8").read()
_PS = open(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "post_store.py"),
           encoding="utf-8").read()
_OC = open(os.path.join(_ROOT, "scripts", "ops", "ops_check.py"),
           encoding="utf-8").read()
# (负向断言不在这里写 —— 用文本排除法又脆又弱; "没有读 comment_store.created_utc" 这件事
#  已由 G1+G6 的 AST 名单**穷举**证明: sub_pull / cleanup 里一旦出现同单元用法就会红。)
# 2026-10-18 晚改: 评论水位从 fetched_at(到达序) 换成 comment_pull_state.last_max_utc
# (内容时间 created_utc), 因为旧口径有两个错: ① `after` 传的是我方时钟而上游按
# created_utc 过滤(量纲错位) ② 叠 sort=desc 取最新 + 水位前进 = 中间成片丢失。
# 但**仍不从历史聚合引导** —— 存量 78% 的 created_utc 为 0, 且无 (sub,created_utc) 索引;
# 水位只由新拉到的批次推进。这三条都钉在下面。
check("G7 ★不适用清单①(2026-10-18 改): 评论水位 = comment_pull_state.last_max_utc "
      "(内容时间, 由新批次推进), **不**聚合 comment_store.created_utc — 理由写在代码里",
      "CREATE TABLE IF NOT EXISTS comment_pull_state" in _SP
      and "last_max_utc INTEGER DEFAULT 0" in _SP
      and "存量里 78% 的 created_utc 为 0" in _SP
      and "没有 (sub, created_utc)" in _SP
      and "SELECT lower(sub) AS s, MAX(fetched_at) FROM comment_store" not in _SP)
check("G8 ★不适用清单②: 评论**保留/清理**窗走 fetched_at (我们持有这份数据的钟), 不是评论时间 —— "
      "post_store.cleanup_comments",
      "FROM comment_store cm WHERE cm.fetched_at < ?" in _PS
      and "清理钟**刻意**建在 fetched_at 上而不是 created_utc" in _PS)
check("G9 ★不适用清单③: 帖侧用法 (与评论无关) —— sub_pull 帖水位 / ops_check 帖超窗计数 / "
      "mcp_server created_utc_ts 兼容列",
      "该 sub 已入库最高 created_utc (从 post_store 聚合)" in _SP
      and "FROM post_store p WHERE LOWER(p.sub)=%s AND p.created_utc < %s" in _OC
      and "FROM post_store WHERE created_utc_ts LIKE ?" in _MS)
if _skipped:
    print("    [注] 跳过非 Python 的 .py: %s" % "; ".join(_skipped))
print("    [名单] 同一 SQL 里同时出现 comment_store 与 created_utc 的单元 = %d 处 "
      "(全在显式白名单); 另有 1 处**功能读**走共享兜底 (sweep.plan.oldest_utc, "
      "源码里不出现该列字面量 —— 由 G3/E/B/D 段动态断言)" % len(set(_hit)))

print("== E. comment_ts_expr (唯一表达式) ==")
_e_pg = P.comment_ts_expr()
_e_sq = P.comment_ts_expr(conn=sqlite3.connect(":memory:"))
check("E1 PG 形态: NULLIF(created_utc,0) + fetched_at→epoch 兜底 (%s)" % _e_pg[:74],
      "NULLIF(created_utc,0)" in _e_pg and "fetched_at" in _e_pg
      and "EXTRACT(EPOCH" in _e_pg)
check("E2 sqlite 形态 (测试库): strftime 兜底 (" + _e_sq[:70] + ")",
      "strftime('%s'" in _e_sq and "NULLIF(created_utc,0)" in _e_sq)
check("E3 别名前缀: cm → cm.created_utc / cm.fetched_at",
      "NULLIF(cm.created_utc,0)" in P.comment_ts_expr("cm", conn=sqlite3.connect(":memory:")))
_db = sqlite3.connect(":memory:")
# sqlite 分支只在测试里跑, 用 sqlite 自己的约定 (strftime 把字符串当 **UTC**) ——
#   PG 分支用 `::timestamp` + EXTRACT(EPOCH) = 与全库其它 `fetched_at::timestamp`
#   完全同一套会话时区约定 (生产两条腿同源, 不会互相打架)。
_ts = calendar.timegm(time.strptime("2026-09-01 12:00:00", "%Y-%m-%d %H:%M:%S"))
_ts2 = calendar.timegm(time.strptime("2026-09-20 09:09:09", "%Y-%m-%d %H:%M:%S"))
_db.execute("CREATE TABLE t (created_utc INT, fetched_at TEXT)")
_db.execute("INSERT INTO t VALUES (0, '2026-09-01 12:00:00')")       # 时间未知 → 兜底
_db.execute("INSERT INTO t VALUES (?, '2026-09-20 09:09:09')", (_ts2,))  # 时间已知
_row = _db.execute("SELECT MIN(%s) FROM t" % P.comment_ts_expr(conn=_db)).fetchone()
check("E4 ★sqlite 真跑: MIN(兜底) = 那一行的 fetched_at epoch, 不是 0/None (" + str(_row[0]) + ")",
      int(_row[0]) == _ts and _ts < _ts2)
_row2 = _db.execute("SELECT MIN(%s) FROM t WHERE created_utc > 0"
                    % P.comment_ts_expr(conn=_db)).fetchone()
check("E4b 旧写法口径 (WHERE created_utc>0) 会**把 0 行整条丢掉** → MIN 变成 %s (兜底后是 %s)"
      % (_row2[0], _row[0]), int(_row2[0]) == _ts2 and int(_row2[0]) != int(_row[0]))

print("== B. 被动回填 (upsert_comments, sqlite 注入) ==")
COLS = ("comment_id TEXT PRIMARY KEY, post_id TEXT, sub TEXT, author TEXT, body TEXT, "
        "url TEXT, score INT, created_utc INT, fetched_at TEXT, parent_id TEXT")


def _mk():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE comment_store (%s)" % COLS)
    return db


def _cm(cid, cu, parent=None, body="hello"):
    d = {"comment_id": cid, "body": body, "author": "a", "subreddit": "SaaS",
         "link_id": "t3_p1", "score": 1}
    if cu is not None:
        d["created_utc"] = cu
    if parent:
        d["parent_id"] = parent
    return d


def _val(db, cid, col="created_utc"):
    r = db.execute("SELECT %s FROM comment_store WHERE comment_id=?" % col, (cid,)).fetchone()
    return None if r is None else r[0]


_db = _mk()
_n = P.upsert_comments([_cm("n1", 1789000000)], conn=_db)
check("B1 新行入库带真实 created_utc (返回新增 1)",
      _n == 1 and _val(_db, "n1") == 1789000000)

_db = _mk()
_db.execute("INSERT INTO comment_store (comment_id, sub, body, created_utc, fetched_at) "
            "VALUES ('z1','SaaS','old',0,'2026-09-10 00:00:00')")
_db.commit()
_n = P.upsert_comments([_cm("z1", 1789111111)], conn=_db)
check("B2 ★只填 0: 库内 0 + 回包有真值 → 写回真值 (%s), 且不算新增" % _val(_db, "z1"),
      _val(_db, "z1") == 1789111111 and _n == 0)

_db = _mk()
_db.execute("INSERT INTO comment_store (comment_id, sub, body, created_utc, fetched_at) "
            "VALUES ('k1','SaaS','old',1788000000,'2026-09-10 00:00:00')")
_db.commit()
P.upsert_comments([_cm("k1", 1789999999)], conn=_db)
check("B3 ★逆测: 库内**非 0** → 回包不许覆盖 (仍 %s)" % _val(_db, "k1"),
      _val(_db, "k1") == 1788000000)

_db = _mk()
_db.execute("INSERT INTO comment_store (comment_id, sub, body, created_utc, fetched_at) "
            "VALUES ('nul','SaaS','old',NULL,'2026-09-10 00:00:00')")
_db.commit()
P.upsert_comments([_cm("nul", 1789222222)], conn=_db)
check("B4 NULL 也算缺 → 填 (与 0 同口径)", _val(_db, "nul") == 1789222222)

_db = _mk()
_db.execute("INSERT INTO comment_store (comment_id, sub, body, created_utc, fetched_at) "
            "VALUES ('d1','SaaS','old',0,'2026-09-10 00:00:00')")
_db.commit()
P.upsert_comments([_cm("d1", 0)], conn=_db)
check("B5 回包没带时间 (0) → **一条也不写** (宁缺勿错)", _val(_db, "d1") == 0)
P.upsert_comments([_cm("d1", None)], conn=_db)
check("B5b 回包缺 created_utc 键 → 仍不写", _val(_db, "d1") == 0)

_db = _mk()
_db.execute("INSERT INTO comment_store (comment_id, sub, body, created_utc, fetched_at) "
            "VALUES ('i1','SaaS','old',0,'2026-09-10 00:00:00')")
_db.commit()
P.upsert_comments([_cm("i1", 1789333333)], conn=_db)
P.upsert_comments([_cm("i1", 1789333333)], conn=_db)
P.upsert_comments([_cm("i1", 1789444444)], conn=_db)   # 第二次以后即使值不同也不动
check("B6 幂等: 补过之后不再反复写 (第二次起值冻结在 %s)" % _val(_db, "i1"),
      _val(_db, "i1") == 1789333333)

_db = _mk()
_db.execute("INSERT INTO comment_store (comment_id, sub, body, created_utc, fetched_at, parent_id) "
            "VALUES ('p1','SaaS','old',0,'2026-09-10 00:00:00','')")
_db.execute("INSERT INTO comment_store (comment_id, sub, body, created_utc, fetched_at, parent_id) "
            "VALUES ('p2','SaaS','old',0,'2026-09-10 00:00:00','t1_keepme')")
_db.commit()
P.upsert_comments([_cm("p1", 1789555555, parent="t1_x"),
                   _cm("p2", 1789555555, parent="t1_y")], conn=_db)
check("B7 parent_id 回归: 空 → 补; 非空 → 不覆盖",
      _val(_db, "p1", "parent_id") == "t1_x" and _val(_db, "p2", "parent_id") == "t1_keepme")

print("== R. 逆测: 断言对'覆盖式回填'敏感 ==")
_db = _mk()
_db.execute("INSERT INTO comment_store (comment_id, sub, body, created_utc, fetched_at) "
            "VALUES ('r1','SaaS','old',1788000000,'2026-09-10 00:00:00')")
_db.commit()
_db.execute("UPDATE comment_store SET created_utc=? WHERE comment_id=?", (1789999999, "r1"))
check("R1 ★旧/偷懒写法 (UPDATE 不带 WHERE created_utc=0) 会把**非 0** 改掉 (%s) —— "
      "所以 B3 的守卫是必要的" % _val(_db, "r1"), _val(_db, "r1") == 1789999999)

_db = _mk()
_db.execute("INSERT INTO comment_store (comment_id, sub, body, created_utc, fetched_at) "
            "VALUES ('r2','SaaS','old',1788000000,'2026-09-10 00:00:00')")
_db.commit()
P.upsert_comments([_cm("r2", 1789999999)], conn=_db)
check("R2 ★新实现: 同一场景值**不动** (%s) —— 与 R1 形成对照" % _val(_db, "r2"),
      _val(_db, "r2") == 1788000000)

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)
