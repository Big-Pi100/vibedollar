"""SQLite → PG 迁移脚本 (2026-08-24 P1)。

用法: python migrate_sqlite_to_pg.py [--dry-run]
- 读 SQLite 表结构 → PG schema 转换 (AUTOINCREMENT→BIGSERIAL 等)
- 逐表数据复制 (INSERT)
- 验证: 行数对比
"""
import os
import re
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vibedollar_v2.pipeline.db import placeholder
import psycopg2

def _pg_conn():
    """迁移用原生 psycopg2 (不经兼容桥 — SQL 已 PG 化)。"""
    return psycopg2.connect("postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar")

# 跳过的表 (会话/临时)
SKIP_TABLES = {"verification_codes", "run_log"}


def pg_type(t):
    """SQLite 类型 → PG 类型。"""
    t = t.upper()
    if "INT" in t or "BOOL" in t:
        return "BIGINT" if "BIG" in t else "INTEGER"
    if "REAL" in t or "FLOA" in t or "DOUB" in t:
        return "DOUBLE PRECISION"
    if "BLOB" in t:
        return "BYTEA"
    return "TEXT"


def build_pg_schema(c_sqlite, table):
    """从 SQLite PRAGMA table_info 生成 PG CREATE TABLE。"""
    cols = c_sqlite.execute(f"PRAGMA table_info({table})").fetchall()
    if not cols:
        return None, []
    defs = []
    pk_cols = []
    for cid, name, ctype, notnull, dflt, pk in cols:
        ptype = pg_type(ctype)
        parts = [name, ptype]
        if notnull:
            parts.append("NOT NULL")
        if dflt is not None:
            # scorer-context-fix (2026-09-03): 修复默认值双重转义 — 原
            # str(dflt).replace("'","''") 把 SQLite 字面量 '' 再转义一层 →
            # PG 列默认值变成字面 "''" (迁移事故 f34470b: 新 INSERT 不写列
            # 就继承污染默认)。正确做法: 先剥外层引号还原内容, 再按 PG 规则
            # 单层转义 (SQLite 与 PG 字面量规则相同: '' 表示空串/转义引号)。
            _raw = str(dflt)
            if len(_raw) >= 2 and _raw.startswith("'") and _raw.endswith("'"):
                _inner = _raw[1:-1].replace("''", "'")
            else:
                _inner = _raw
            _d = _inner.replace("'", "''")
            if dflt == "CURRENT_TIMESTAMP":
                parts.append("DEFAULT now()")
            elif "strftime" in str(dflt).lower():
                parts.append("DEFAULT ''")
            else:
                parts.append(f"DEFAULT '{_d}'")
        if pk:
            pk_cols.append(name)
        defs.append(" ".join(parts))
    # 2026-08-25 Review 10 延伸修复: SQLite INTEGER PRIMARY KEY 无论有无
    # AUTOINCREMENT 都是 rowid 别名自动自增 → 统一转 BIGSERIAL (不提前
    # return — UNIQUE 解析需在 defs 完整后统一追加)
    _pk_done = False
    if pk_cols and pk_cols == [cols[0][1]]:
        _pk_type = dict((c[1], c[2]) for c in cols).get(pk_cols[0], "")
        if "INTEGER" in str(_pk_type).upper():
            defs[0] = f"{pk_cols[0]} BIGSERIAL PRIMARY KEY"
            _pk_done = True
    if not _pk_done and pk_cols:
        defs.append(f"PRIMARY KEY ({', '.join(pk_cols)})")
    # R12 (2026-08-25): 迁移 UNIQUE 约束 — PRAGMA table_info 只有列级,
    # 非 PK 唯一约束全丢 (lead_pool 15万重复/credit_logs 幂等缺失) →
    # 从 sqlite_master.sql 解析 UNIQUE (表级 UNIQUE(...) + 列级 X TYPE
    # UNIQUE 均转表级 CONSTRAINT; 去重防同列重复)
    try:
        _ddl = str(c_sqlite.execute(
            f"SELECT sql FROM sqlite_master WHERE name='{table}'").fetchone() or "")
        _uq: set[tuple] = set()
        for _m in re.finditer(r"UNIQUE\s*\(([^)]+)\)", _ddl, re.IGNORECASE):
            _uq.add(tuple(x.strip().strip('"') for x in _m.group(1).split(",")))
        for _m in re.finditer(
                r"\b(\w+)\s+(?:TEXT|INTEGER|REAL|NUMERIC)\s+UNIQUE\b",
                _ddl, re.IGNORECASE):
            _uq.add((_m.group(1),))
        for _cols in _uq:
            _cname = f"uq_{table}_{'_'.join(_cols)}"
            defs.append(f"CONSTRAINT {_cname} UNIQUE ({', '.join(_cols)})")
    except Exception:
        pass
    return f"CREATE TABLE IF NOT EXISTS {table} ({', '.join(defs)})", cols


def migrate(dry_run=True):
    sqlite_path = os.environ.get("VIBEDOLLAR_DB", "/opt/vibedollar/data/mcp_store.db")
    c = sqlite3.connect(sqlite_path)
    tables = [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    tables = [t for t in tables if not t.startswith("sqlite_") and t not in SKIP_TABLES]
    pg = _pg_conn()
    pg.autocommit = True
    cur = pg.cursor()
    print(f"迁移表: {len(tables)} 个 (跳过: {list(SKIP_TABLES)})")
    for t in tables:
        schema, cols = build_pg_schema(c, t)
        if not schema:
            continue
        n_sqlite = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        if dry_run:
            print(f"  [dry] {t}: {n_sqlite} 行 | {schema[:70]}...")
            continue
        try:
            cur.execute(f"DROP TABLE IF EXISTS {t}")
            cur.execute(schema)
            if n_sqlite > 0 and cols:
                names = ", ".join(col[1] for col in cols)
                ph = ", ".join(placeholder() for _ in cols)
                rows = c.execute(f"SELECT * FROM {t}").fetchall()
                # 分批插入 (1000/批)
                for i in range(0, len(rows), 1000):
                    batch = rows[i:i + 1000]
                    args = [tuple(r) for r in batch]
                    cur.executemany(
                        f"INSERT INTO {t} ({names}) VALUES ({ph})", args)
            cur.execute(f"SELECT COUNT(*) FROM {t}")
            n_pg = cur.fetchone()[0]
            flag = "✅" if n_pg == n_sqlite else f"⚠️ {n_sqlite}→{n_pg}"
            print(f"  {t}: {n_pg} 行 {flag}")
        except Exception as e:
            print(f"  ❌ {t}: {str(e)[:80]}")
    pg.commit()
    pg.close()
    c.close()


if __name__ == "__main__":
    migrate(dry_run="--dry-run" in sys.argv)
