"""V2 复兴阶段 2 逻辑测试 —— ⚠️ 已失效, 默认拒绝执行 (2026-09-16)。

验证 (设计意图):
1. _sub_commitment_map: 日线缺口等级判定 (0/1/2)
2. tick_once 排序: 承诺 sub 优先 (不绕过到期)
3. capacity_evict: 承诺保护 + 最不活跃优先挤出

⚠️ 为什么拒绝执行 (2026-09-16 审计发现):
  本测试自建 SQLite 库并把 VIBEDOLLAR_DB_MODE/VIBEDOLLAR_DB 指过去, 但
  **2026-09-06 "移除 SQLite 双后端" 起 db_conn() 恒 PG** (见 pipeline/db.py 头部)
  —— 那两个环境变量已不再被读取。于是本测试:
    · 把 fixture 写进**自己的 sqlite 文件**;
    · 断言却读**生产 PG** (变量缺失时 db.py 会去读 /opt/vibedollar/.env 的权威 DSN)
  → 结果恒为"subA/subB/subC 不存在 → gap 全 0"→ **永远失败, 且静默查询生产库**。
  实测: 在业务机跑本文件, 输出的 order 是生产 sub_monitor 的清单。

  处置 (不删除): 加硬门禁拒绝执行, 免得日后有人把它当"绿测试"或让它继续读生产。
  要恢复这个测试的价值, 必须把它改写成**真 PG 临时库**版本 (参照
  scripts/run_tests.sh 的 vibedollar_test 口径), 且注意与其它测试共用
  sub_monitor 会互相污染 (capacity_evict 断言"恰好挤 6 个"在共享库上必然脆)。
  大小写安全的新回归在 tests/test_sub_case_lookup.py (纯 sqlite 连接, 不碰 PG:
  它自己 sqlite3.connect 后直接调函数, 不从 db_conn 取连接)。
"""
import os
import sys
import time
import sqlite3

print("REFUSE: 本测试基于**已移除的 SQLite 后端** (db_conn() 自 2026-09-06 起恒 PG),")
print("        继续跑会用生产 PG 做断言 —— 见文件头 2026-09-16 说明。")
print("        大小写安全回归请跑: python tests/test_sub_case_lookup.py")
sys.exit(2)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # vibedollar_v2/
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # 工作区根
os.environ["VIBEDOLLAR_DB_MODE"] = "sqlite"

# 指向临时文件库 (db.py 的 sqlite 分支需要路径; 内存库用 :memory: 亦可但
# 跨连接不共享 — 用临时文件更贴近真实)
_TMP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_test.db")
if os.path.exists(_TMP):
    os.remove(_TMP)
os.environ["VIBEDOLLAR_DB"] = _TMP

from vibedollar_v2.pipeline import sub_pull, sub_system

today = time.strftime("%Y-%m-%d")
now = time.strftime("%Y-%m-%d %H:%M:%S")
passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ✅ {name}")
    else:
        failed += 1
        print(f"  ❌ {name} {detail}")


# ── 造数据 ──────────────────────────────────────────────
c = sqlite3.connect(_TMP)
c.executescript("""
CREATE TABLE api_keys (api_key TEXT PRIMARY KEY, tier TEXT, status TEXT DEFAULT 'active', last_active_at TEXT DEFAULT '');
CREATE TABLE product_subs (id INTEGER PRIMARY KEY, api_key TEXT, product TEXT DEFAULT '', product_id INTEGER DEFAULT 0, status TEXT DEFAULT 'active', created_at TEXT DEFAULT '');
CREATE TABLE lead_pool (id INTEGER PRIMARY KEY, sub_id INTEGER, api_key TEXT, subreddit TEXT DEFAULT '', url TEXT DEFAULT '', created_at TEXT DEFAULT '', status TEXT DEFAULT 'new');
CREATE TABLE sub_monitor (sub TEXT PRIMARY KEY, status TEXT DEFAULT 'active', created_at TEXT DEFAULT '');
CREATE TABLE sub_pull_state (sub TEXT PRIMARY KEY, current_interval INTEGER DEFAULT 3600, last_pull_at TEXT DEFAULT '', last_post_ids TEXT DEFAULT '{}', empty_streak INTEGER DEFAULT 0, last_max_utc INTEGER DEFAULT 0);
CREATE TABLE sub_feedback (sub TEXT PRIMARY KEY, query_count INTEGER DEFAULT 0, hit_count INTEGER DEFAULT 0, avg_score REAL DEFAULT 0, last_observed TEXT DEFAULT '', status TEXT DEFAULT 'active');
CREATE TABLE post_store (pid INTEGER PRIMARY KEY, sub TEXT DEFAULT '', title TEXT DEFAULT '', url TEXT DEFAULT '', created_utc INTEGER DEFAULT 0);
""")
# 1 starter 订阅 (日线 = 800/30 = 27), 1 pro 订阅 (日线 = 100)
c.execute("INSERT INTO api_keys VALUES ('k_starter','starter','active',?)", (now,))
c.execute("INSERT INTO api_keys VALUES ('k_pro','pro','active',?)", (now,))
c.execute("INSERT INTO product_subs VALUES (1,'k_starter','Test S',1,'active',?)", (now,))
c.execute("INSERT INTO product_subs VALUES (2,'k_pro','Test P',2,'active',?)", (now,))
# lead_pool: subA 关联订阅1 当日 5 条 (<27, >0 → gap=1); subB 关联订阅2 当日 0 条 (gap=2)
for i in range(5):
    c.execute("INSERT INTO lead_pool VALUES (?,1,'k_starter','subA','u%d',?, 'new')", (i, now))
# subB: 只插昨日记录 (当日 0 条 → gap=2)
c.execute("INSERT INTO lead_pool VALUES (100,2,'k_pro','subB','ub1',?, 'new')",
          (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 86400)),))
# 无关联 subC (gap=0)
# sub 池: subA/subB/subC 全 active
for s in ["subA", "subB", "subC"]:
    c.execute("INSERT INTO sub_monitor VALUES (?, 'active', ?)", (s, now))
    c.execute("INSERT INTO sub_pull_state VALUES (?, 3600, ?, '{}', 0, 0)", (s, now))
# post_store: subA 有新帖 (14 天内), subB 有新帖, subC 无
c.execute("INSERT INTO post_store VALUES (1,'subA','t','u1',?)", (int(time.time()) - 86400,))
c.execute("INSERT INTO post_store VALUES (2,'subB','t','u2',?)", (int(time.time()) - 86400,))
c.commit()
c.close()

print("== 1. _sub_commitment_map 缺口判定 ==")
conn = sub_pull._conn()
try:
    gap = sub_pull._sub_commitment_map(conn, ["subA", "subB", "subC"], now)
finally:
    conn.close()
check("subA → gap=1 (当日5 < 日线27, >0)", gap.get("subA") == 1, str(gap))
check("subB → gap=2 (当日0)", gap.get("subB") == 2, str(gap))
check("subC → gap=0 (无关联)", gap.get("subC") == 0, str(gap))

print("== 2. tick_once 排序 (承诺优先) ==")
# 不真调 ArcticShift — 验证排序逻辑: 构造到期 rows 后走排序分支
conn = sub_pull._conn()
try:
    rows = conn.execute(
        "SELECT s.sub, s.current_interval, s.last_pull_at, s.last_post_ids, "
        "       s.empty_streak, s.last_max_utc "
        "FROM sub_pull_state s JOIN sub_monitor m ON m.sub = s.sub AND m.status='active' "
        "WHERE s.last_pull_at = '' OR s.last_pull_at <= ?", (now,)).fetchall()
    gap2 = sub_pull._sub_commitment_map(conn, [r[0] for r in rows], now)
    rows = sorted(rows, key=lambda r: (-gap2.get(r[0], 0), r[2] or ""))
finally:
    conn.close()
order = [r[0] for r in rows]
check("subB 排最前 (gap=2)", order[0] == "subB", str(order))
check("subA 先于 subC (gap=1 vs 0)", order.index("subA") < order.index("subC"), str(order))

print("== 3. capacity_evict 承诺保护 ==")
# 造 103 个 idle sub (subA/subB/subC + 103 = 106 active → 挤 6 个),
# 断言挤出的是无关 (非 subA/subB) 且无观察的
c = sqlite3.connect(_TMP)
for i in range(103):
    s = f"idle{i}"
    c.execute("INSERT INTO sub_monitor VALUES (?, 'active', ?)", (s, now))
    c.execute("INSERT INTO sub_pull_state VALUES (?, 3600, ?, '{}', 0, 0)", (s, now))
    # 一半有 feedback 观察 (活跃), 一半无 (最不活跃)
    if i % 2 == 0:
        c.execute("INSERT INTO sub_feedback VALUES (?, 10, 2, 0.2, ?, 'active')", (s, now))
c.commit()
c.close()
evicted = sub_system.capacity_evict()
check("挤出 6 个 (106-100)", len(evicted) == 6, str(len(evicted)))
check("subA 未被挤出 (承诺保护)", "subA" not in evicted, str(evicted))
check("subB 未被挤出 (承诺保护)", "subB" not in evicted, str(evicted))
check("挤出的全为无观察 (subC/idle 奇数)", all(
    e == "subC" or (e.startswith("idle") and int(e[4:]) % 2 == 1) for e in evicted),
    str(evicted))

print("== 4. run_pipelines 执行顺序 (R35 P1 修复防回归) ==")
# 词驱动循环必须位于帖驱动 backfill 之前 (Plan C 打分优先入池,
# 帖驱动只补漏 — ON CONFLICT 不覆盖已打分候选)
import ast
_base = os.path.dirname(os.path.abspath(__file__))
# 兼容两种布局: tests/ 同层 v3_scheduler.py (vibedollar_v2/tests) 或
# ../vibedollar_v2/v3_scheduler.py (主仓库 tests/)
_sched = None
for _cand in (os.path.join(_base, "..", "v3_scheduler.py"),
              os.path.join(_base, "..", "vibedollar_v2", "v3_scheduler.py")):
    if os.path.exists(_cand):
        _sched = _cand
        break
assert _sched, "v3_scheduler.py 未找到"
_tree = ast.parse(open(_sched, encoding="utf-8").read())
_wd_ln = _pd_ln = None
for _n in ast.walk(_tree):
    if isinstance(_n, ast.FunctionDef) and _n.name == "run_pipelines":
        for _c in ast.walk(_n):
            if isinstance(_c, ast.Call) and isinstance(_c.func, ast.Attribute):
                if _c.func.attr == "run_product_pipeline" and _wd_ln is None:
                    _wd_ln = _c.lineno
                if _c.func.attr == "backfill" and _pd_ln is None:
                    _pd_ln = _c.lineno
check("词驱动循环 (行 %s) 在帖驱动 backfill (行 %s) 之前" % (_wd_ln, _pd_ln),
      _wd_ln is not None and _pd_ln is not None and _wd_ln < _pd_ln,
      f"wd={_wd_ln} pd={_pd_ln}")

print(f"\n结果: {passed} 通过 / {failed} 失败")
sys.exit(1 if failed else 0)
