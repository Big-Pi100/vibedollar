"""兼容桥边界测试 (2026-08-25 C1/C3 核实): 生产 PG 模式跑。

覆盖:
  C1 — UPDATE 无结果集: fetchone=None / fetchall=[] / 迭代安全
  C3 — PRAGMA table_info 全表列数一致 (vs SQLite) + 列名抽查
  ON CONFLICT — INSERT OR IGNORE 重复语义 (不报错不重复)
  LIKE — 字面量 % 查询 (NOT LIKE 'vibedollar%')

用法 (生产): /opt/vibedollar/venv/bin/python scripts/tests/test_compat_bridge.py
"""
import os, sys, sqlite3

sys.path.insert(0, "/opt/vibedollar")
os.environ["VIBEDOLLAR_DB_MODE"] = "postgres"
from vibedollar_v2.pipeline.db import db_conn

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond:
        ok += 1
        print(f"  ✅ {name}")
    else:
        fail += 1
        print(f"  ❌ {name}")

c = db_conn()

# === C1: UPDATE 无结果集 ===
c.execute("UPDATE lead_pool SET score=score WHERE id=-99999")
r1 = c.execute("SELECT COUNT(*) FROM lead_pool WHERE id=-99999").fetchone()
check("C1 UPDATE 后 fetchone", r1 is not None and r1[0] == 0)
check("C1 UPDATE cursor.fetchone=None", c.execute("UPDATE lead_pool SET score=score WHERE id=-99999").fetchone() is None)
check("C1 UPDATE cursor.fetchall=[]", c.execute("UPDATE lead_pool SET score=score WHERE id=-99999").fetchall() == [])
try:
    n = len([x for x in c.execute("UPDATE lead_pool SET score=score WHERE id=-99999")])
    check("C1 UPDATE cursor 迭代安全", n == 0)
except Exception:
    check("C1 UPDATE cursor 迭代安全", False)

# === C3: PRAGMA 全表列数 ===
src = sqlite3.connect("/opt/vibedollar/data/mcp_store.db")
tables = [r[0] for r in src.execute(
    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
    "AND name NOT LIKE '%_fts%' AND name NOT IN ('mcp_usage','post_store_fts')").fetchall()]
bad = []
for t in tables:
    try:
        src_cols = [x[1] for x in src.execute(f"PRAGMA table_info({t})").fetchall()]
        pg_cols = [x[1] for x in c.execute(f"PRAGMA table_info('{t}')").fetchall()]
        # PG 可多列 (帖驱动扩展 pid/tsv) — 缺 SQLite 列才算差异
        missing = set(src_cols) - set(pg_cols)
        if missing:
            bad.append((t, src_cols, pg_cols, sorted(missing)))
    except Exception as e:
        # 2026-09-12: 遗留 SQLite 文件里可能还有 PG 已清理的表 (job_queue/
        # keyword_monitor/sub_optimize_log 等, 见 docs/pg-schema-producers-
        # consumers-20260912.md §4) —— 这类"PG 侧不存在"跳过, 不算差异;
        # 只有"两边都有但列不一致"才是问题。
        msg = str(e)[:40]
        if "does not exist" in str(e) or "不存在" in str(e):
            continue
        bad.append((t, "ERR", msg))
check(f"C3 PRAGMA 全表列数一致 ({len(tables)} 表)", not bad)
if bad:
    print(f"   差异: {bad[:8]}")
cols = c.execute("PRAGMA table_info('product_subs')").fetchall()
names = [x[1] for x in cols]
check("C3 PRAGMA 列名 (product_subs)", "product_id" in names and "api_key" in names and "status" in names)
src.close()

# === ON CONFLICT: OR IGNORE 重复 ===
c.execute("""CREATE TABLE IF NOT EXISTS mcp_usage (
    ts_hour TEXT NOT NULL, tool TEXT NOT NULL, req_count INTEGER DEFAULT 0,
    PRIMARY KEY (ts_hour, tool))""")
c.commit()
c.execute("INSERT OR IGNORE INTO mcp_usage (ts_hour, tool, req_count) VALUES ('2026-08-25 14:00','_test',1)")
c.execute("INSERT OR IGNORE INTO mcp_usage (ts_hour, tool, req_count) VALUES ('2026-08-25 14:00','_test',1)")
n = c.execute("SELECT COUNT(*) FROM mcp_usage WHERE ts_hour='2026-08-25 14:00' AND tool='_test'").fetchone()[0]
check("INSERT OR IGNORE 重复不报错且不重复", n == 1)
c.rollback()

# === LIKE % 字面量 ===
n2 = c.execute("SELECT COUNT(*) FROM product_subs WHERE api_key NOT LIKE 'vibedollar%'").fetchone()[0]
check("LIKE 字面量 % 查询正常", n2 >= 0)

c.execute("DELETE FROM mcp_usage WHERE tool='_test'")
c.commit()
c.close()
print(f"\n结果: {ok} 通过 / {fail} 失败")
sys.exit(1 if fail else 0)
