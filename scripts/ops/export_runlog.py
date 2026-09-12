#!/usr/bin/env python3
"""导出 run_log 近 N 小时为 TSV（运维机 backup.sh 每小时调用；2026-09-12 改为 PG）。

为什么需要它（原实现的两个问题，实测确认）：
  1. 旧实现内嵌 `python -c` **直连 SQLite** `/opt/vibedollar/data/mcp_store.db`，
     而生产 2026-08-24 起已切 PG → 该文件只剩 4 KB 空壳 → 导出**恒为空**；
  2. 调用处 `> /dev/null 2>&1` 把报错也吞掉 → 运维机
     `backup/logs/<date>/runlog_export.tsv` 自 2026-09-06 18:10 起一直是 0 字节，
     而巡检看不到任何异常。
  改法：独立脚本 + PG 查询 + **非零退出码**（调用方据此报错，不再静默）。

用法（业务机）：
    /opt/vibedollar/venv/bin/python scripts/ops/export_runlog.py /tmp/runlog_export.tsv [hours]

退出码：0 = 成功（哪怕 0 行）；非 0 = 取数或写文件失败。
"""
from __future__ import annotations

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")


def main() -> int:
    out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/runlog_export.tsv")
    hours = int(sys.argv[2]) if len(sys.argv) > 2 else 25
    try:
        from vibedollar_v2.pipeline.db import db_conn
        conn = db_conn()
        rows = conn.execute(
            "SELECT ts, event, ok, detail FROM run_log "
            "WHERE ts >= to_char(now() - make_interval(hours => ?), "
            "                    'YYYY-MM-DD HH24:MI:SS') "
            "ORDER BY ts",
            (hours,)).fetchall()
        conn.close()
    except Exception as e:  # noqa: BLE001
        print(f"ERROR: run_log 取数失败: {type(e).__name__}: {e}", file=sys.stderr)
        return 2

    # TSV 一行一条：把字段里的制表/换行压成空格（否则会破坏 TSV 行结构）
    def clean(v) -> str:
        return str("" if v is None else v).replace("\t", " ").replace("\r", " ") \
                                          .replace("\n", " ")

    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write("\t".join(clean(x) for x in r) + "\n")
    except Exception as e:  # noqa: BLE001
        print(f"ERROR: 写 {out} 失败: {type(e).__name__}: {e}", file=sys.stderr)
        return 3

    print(f"exported {len(rows)} rows (近 {hours}h) → {out} "
          f"({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
