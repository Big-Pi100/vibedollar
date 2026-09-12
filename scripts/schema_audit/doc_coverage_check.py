#!/usr/bin/env python3
"""自查: schema_dump 里每张表是否都在文档中至少出现一次 (防漏表)。"""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
tables = sorted(json.loads((ROOT / "_tools" / "schema_dump.json").read_text(
    encoding="utf-8"))["tables"].keys())
doc = (ROOT / "docs" / "pg-schema-producers-consumers-20260912.md").read_text(encoding="utf-8")
missing = [t for t in tables if t not in doc]
print(f"表总数={len(tables)} 文档缺失={len(missing)}")
for t in missing:
    print("  缺:", t)
# 反向: 文档里提到但库里没有的表名 (笔误检查) —— 排掉列名/索引名等合法 token,
# 以及**本次清理删掉的表** (它们在 §3.7/§4 里作为历史被引用, 见 schema_dump_before.json)
dump = json.loads((ROOT / "_tools" / "schema_dump.json").read_text(encoding="utf-8"))["tables"]
# 支持多批清理: before / before2 ... 任一快照里有、当前快照里没有的表 = 已清理(历史提及正常)
dropped = set()
for _bp in sorted((ROOT / "_tools").glob("schema_dump_before*.json")):
    dropped |= set(json.loads(_bp.read_text(encoding="utf-8"))["tables"]) - set(dump)
colnames = {c["name"] for v in dump.values() for c in v["cols"]}
idxnames = {i.split(" ON ")[0].replace("CREATE UNIQUE INDEX ", "")
            .replace("CREATE INDEX ", "").strip() for v in dump.values() for i in v["idx"]}
import re  # noqa: E402
mentioned = set(re.findall(r"`([a-z_][a-z0-9_]{2,})`", doc))
# 模块/文件名也算合法 token (如 word_pool / words_to_pool 是 .py 不是表)
modnames = {p.stem for p in ROOT.rglob("*.py")
            if not any(x in p.parts for x in ("_tools", ".git", "__pycache__"))}
ghost = sorted(m for m in mentioned
               if m not in dump and m not in colnames and m not in idxnames
               and m not in dropped                      # 已清理的历史表, 正常提及
               and m not in modnames                     # 模块名, 不是表
               and not m.startswith("vibe_")          # MCP 工具名, 不是表
               and "_" in m and m.endswith(("_log", "_store", "_pool", "_subs", "_queue",
                                            "_catalog", "_state", "_feedback", "_keys",
                                            "_list", "_health", "_rules", "_cache")))
print(f"已清理的历史表 (文档提及属正常): {len(dropped)} 张")
print("文档提到但库里没有的疑似表名:", ghost or "(无)")
