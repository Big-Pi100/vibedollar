#!/usr/bin/env python3
"""扫仓库 SQL 用法 → 每张表的写入者/读取者 (文件 + 所在函数)。

产出: _tools/schema_map.md
只用文本扫描 (不做 AST) —— 够用且可复算: 命中行 + 向上找最近的 def 作为归属函数。
"""
from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
DUMP = json.loads((ROOT / "_tools" / "schema_dump.json").read_text(encoding="utf-8"))
TABLES = sorted(DUMP["tables"].keys())

SKIP_DIRS = {"_tools", "backup", ".git", "docs", "site", "node_modules",
             "__pycache__", ".pytest_cache", "knowledge", "_stg", "templates",
             ".workbuddy", ".claude"}
SCAN_EXT = {".py", ".sh"}

# 表名 → 命中该表的 SQL 行
hits: dict[str, list[tuple[str, str, str]]] = {t: [] for t in TABLES}

WRITE_PAT = re.compile(
    r"\b(INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM|CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?|"
    r"ALTER\s+TABLE|DROP\s+TABLE|TRUNCATE)\s+([A-Za-z_][A-Za-z0-9_]*)", re.I)
READ_PAT = re.compile(r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_]*)", re.I)
ONE_PAT = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\b")

for p in sorted(ROOT.rglob("*")):
    if p.suffix not in SCAN_EXT or not p.is_file():
        continue
    rel = p.relative_to(ROOT)
    if any(part in SKIP_DIRS for part in rel.parts):
        continue
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:  # noqa: BLE001
        continue
    # 先记录每个 def 的行号, 供归属
    defs = [(i + 1, ln.strip()[4:].split("(")[0])
            for i, ln in enumerate(lines) if ln.lstrip().startswith("def ")]

    def owner(lineno: int) -> str:
        best = ""
        for dl, name in defs:
            if dl <= lineno:
                best = name
            else:
                break
        return best or "(模块级)"

    for i, ln in enumerate(lines):
        for m in WRITE_PAT.finditer(ln):
            op, tbl = m.group(1).upper().split()[0], m.group(2)
            if tbl in hits:
                hits[tbl].append((str(rel), f"{owner(i+1)}", op))
        for m in READ_PAT.finditer(ln):
            tbl = m.group(1)
            if tbl in hits:
                hits[tbl].append((str(rel), owner(i + 1), "READ"))
        # 也抓在 SQL 片段里以字符串出现的表名 (无 FROM/JOIN 前缀的更新/子查询)
        if "SELECT" in ln.upper() or "WHERE" in ln.upper() or "SET " in ln.upper():
            for m in ONE_PAT.finditer(ln):
                if m.group(1) in hits and not any(
                        h[0] == str(rel) and h[1] == owner(i + 1)
                        and h[2] in ("READ",) for h in hits[m.group(1)][-2:]):
                    pass

out = ["# 表 → 生产者/消费者 自动映射 (文本扫描, 可复算)", ""]
for t in TABLES:
    ws, rs = {}, {}
    for f, fn, op in hits[t]:
        tgt = ws if op != "READ" else rs
        tgt.setdefault(f, set()).add(f"{op}:{fn}" if op != "READ" else fn)
    out.append(f"## {t}")
    out.append(f"- 生产者: " + ("; ".join(f"`{f}` [{', '.join(sorted(v))}]"
                                        for f, v in sorted(ws.items())) or "(未扫到)"))
    out.append(f"- 消费者: " + ("; ".join(f"`{f}` [{', '.join(sorted(v)[:6])}]"
                                        for f, v in sorted(rs.items())) or "(未扫到)"))
    out.append("")
(ROOT / "_tools" / "schema_map.md").write_text("\n".join(out), encoding="utf-8")
print(f"写出 _tools/schema_map.md ({len(TABLES)} 表)")
for t in ("lead_pool", "delivered_log", "post_store", "product_subs", "api_keys"):
    print(f"\n=== {t} ===")
    for f, fn, op in hits[t][:14]:
        print(f"  {op:8s} {fn:28s} {f}")
