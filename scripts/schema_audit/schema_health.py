#!/usr/bin/env python3
"""从 schema_map.md + schema_dump.json 汇总: 死表 (无生产者/无消费者) 与只写不读/只读不写。"""
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
dump = json.loads((ROOT / "_tools" / "schema_dump.json").read_text(encoding="utf-8"))["tables"]
txt = (ROOT / "_tools" / "schema_map.md").read_text(encoding="utf-8")

blocks = re.split(r"^## ", txt, flags=re.M)[1:]
info = {}
for b in blocks:
    name = b.splitlines()[0].strip()
    prod = "未扫到" not in b.split("生产者:")[1].splitlines()[0]
    cons = "未扫到" not in b.split("消费者:")[1].splitlines()[0]
    info[name] = (prod, cons)

dead = [t for t, (p, c) in info.items() if not p and not c]
write_only = [t for t, (p, c) in info.items() if p and not c]
read_only = [t for t, (p, c) in info.items() if c and not p]

print(f"=== 死表 (无生产者也无消费者): {len(dead)} ===")
for t in sorted(dead):
    d = dump[t]
    print(f"  {t:48s} 约 {d['rows_est']:>9} 行 {d['size']}")
print(f"\n=== 只写不读: {len(write_only)} ===")
for t in sorted(write_only):
    print(f"  {t:48s} 约 {dump[t]['rows_est']:>9} 行 {dump[t]['size']}")
print(f"\n=== 只读不写 (代码不写, 可能靠外部导入): {len(read_only)} ===")
for t in sorted(read_only):
    print(f"  {t:48s} 约 {dump[t]['rows_est']:>9} 行 {dump[t]['size']}")
print(f"\n总计 {len(info)} 表; 有生产者 {sum(1 for p, c in info.values() if p)}; "
      f"有消费者 {sum(1 for p, c in info.values() if c)}")
