#!/usr/bin/env python3
"""把"全字段清单(机器生成)"追加/刷新到文档末尾 —— 幂等 (标记之间整段替换)。

数据源: _tools/schema_dump.json (线上 PG information_schema 快照)。
"""
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
DOC = ROOT / "docs" / "pg-schema-producers-consumers-20260912.md"
DUMP = json.loads((ROOT / "_tools" / "schema_dump.json").read_text(encoding="utf-8"))["tables"]

BEGIN = "<!-- BEGIN AUTO FIELD APPENDIX -->"
END = "<!-- END AUTO FIELD APPENDIX -->"

lines = [BEGIN,
         "",
         "## 7. 附录：全字段清单（机器生成，含类型/默认/可空）",
         "",
         "> 本节由 `_tools/append_field_appendix.py` 从线上 PG `information_schema` 快照生成，",
         "> **不做人工解释**（字段含义见 §2 字典与 §3 逐表注释）。类型后的 `?` = 允许 NULL；",
         "> 默认值原样列出（截断 60 字符）。",
         ""]
def _norm_default(d: str) -> str:
    """归一化 PG information_schema 的默认值文本:
    兼容层会把默认值包一层双引号 (如 "''''''::text") → 去引号 / 折叠空串 / 去类型后缀。"""
    if not d:
        return "—"
    d = d.strip()
    if len(d) >= 2 and d.startswith('"') and d.endswith('"'):
        d = d[1:-1]
    d = re.sub(r"''+", "''", d)                 # '' 或 ''''… → ''
    d = re.sub(r"::[a-z ]+$", "", d)            # 去 ::text / ::integer …
    return d or "—"


for t in sorted(DUMP):
    v = DUMP[t]
    lines.append(f"### `{t}` — {len(v['cols'])} 列，约 {v['rows_est']} 行，{v['size']}")
    lines.append("")
    lines.append("| 字段 | 类型 | 默认 | 可空 |")
    lines.append("|---|---|---|---|")
    for c in v["cols"]:
        tp = c["type"] + (f"({c['len']})" if c["len"] else "")
        lines.append(f"| `{c['name']}` | {tp} | {_norm_default(c['default'])} | "
                     f"{'YES' if c['nullable'] == 'YES' else 'NO'} |")
    if v["cons"]:
        lines.append("")
        lines.append("约束：" + "；".join(f"`{c['name']}` {c['def']}" for c in v["cons"]))
    if v["idx"]:
        lines.append("")
        lines.append("索引：" + "；".join(f"`{i.split(' ON ')[0].replace('CREATE ', '')}`"
                                        for i in v["idx"]))
    lines.append("")
lines.append(END)

doc = DOC.read_text(encoding="utf-8")
block = "\n".join(lines)
if BEGIN in doc and END in doc:
    head = doc.split(BEGIN)[0].rstrip("\n")
    tail = doc.split(END, 1)[1].lstrip("\n")
    doc = head + "\n\n" + block + ("\n\n" + tail if tail.strip() else "\n")
else:
    doc = doc.rstrip("\n") + "\n\n" + block + "\n"
DOC.write_text(doc, encoding="utf-8")
print(f"已写入全字段清单: {len(DUMP)} 表, 文档 {len(doc.splitlines())} 行")
