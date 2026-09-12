#!/usr/bin/env python3
"""算"可清理表"的体积/行数合计 (依据 schema_dump.json)。"""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
d = json.loads((ROOT / "_tools" / "schema_dump.json").read_text(encoding="utf-8"))["tables"]
bak = [t for t in d if t.startswith("bak_") or "_bak_" in t or "snapshot_" in t]
fts = [t for t in d if "_fts" in t]
dead_extra = ["job_queue", "keyword_monitor", "search_cache", "supply_demand_cache",
              "distilled_rules", "expansion_feedback", "recall_trace",
              "sub_optimize_log", "_tmp_runlog_export", "delivered_log_bak_20260903"]
groups = {"备份/快照表": bak, "FTS 影子表": fts,
          "废弃/只写不读": [t for t in dead_extra if t in d]}
for label, ts in groups.items():
    ts = sorted(set(ts))
    print(f"=== {label}: {len(ts)} 表 ===")
    for t in ts:
        v = d[t]
        print(f"  {t:52s} 约 {str(v['rows_est']):>8} 行  {v['size']}")
    print()


def bytesize(s: str) -> float:
    n, unit = s.split()
    n = float(n)
    return n * {"bytes": 1, "kB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3}[unit]


total = sum(bytesize(d[t]["size"]) for ts in groups.values() for t in set(ts))
print(f"三组合计: {total / 1024 ** 2:.1f} MB")
db = 0
for t in d:
    db += bytesize(d[t]["size"])
print(f"全库 {len(d)} 表合计(含索引): {db / 1024 ** 2:.0f} MB")
print(f"可清理占比: {total / db * 100:.1f}%")
