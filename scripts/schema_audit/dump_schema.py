#!/usr/bin/env python3
"""拉取 PG 全库 schema (只读) → JSON。字段/约束/索引/行数/体积/注释。

用法 (业务机): /opt/vibedollar/venv/bin/python /tmp/dump_schema.py > /tmp/schema_dump.json
"""
import json
import os
import sys

sys.path.insert(0, "/opt/vibedollar")
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
from vibedollar_v2.pipeline.metrics import _conn  # noqa: E402

conn = _conn()
out: dict = {"tables": {}}

tables = [r[0] for r in conn.execute("""
SELECT table_name FROM information_schema.tables
WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name
""").fetchall()]

for t in tables:
    cols = []
    for r in conn.execute("""
    SELECT column_name, data_type,
           COALESCE(character_maximum_length, 0), is_nullable,
           COALESCE(column_default, '')
    FROM information_schema.columns
    WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position
    """, (t,)).fetchall():
        cols.append({"name": r[0], "type": r[1], "len": r[2],
                     "nullable": r[3], "default": r[4][:60]})
    cons = []
    for r in conn.execute("""
    SELECT c.conname, c.contype, pg_get_constraintdef(c.oid)
    FROM pg_constraint c JOIN pg_class cl ON cl.oid=c.conrelid
    WHERE cl.relname=%s AND c.contype IN ('p','u','f') ORDER BY c.contype, c.conname
    """, (t,)).fetchall():
        cons.append({"name": r[0], "kind": r[1], "def": r[2][:160]})
    idx = [r[0] for r in conn.execute(
        "SELECT indexdef FROM pg_indexes WHERE tablename=%s ORDER BY indexname",
        (t,)).fetchall()]
    try:
        est, size = conn.execute("""
        SELECT reltuples::bigint, pg_size_pretty(pg_total_relation_size(oid))
        FROM pg_class WHERE relname=%s
        """, (t,)).fetchone()
    except Exception:  # noqa: BLE001
        est, size = -1, "?"
    out["tables"][t] = {"cols": cols, "cons": cons, "idx": idx,
                        "rows_est": est, "size": size}

sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=1))
