#!/usr/bin/env python3
"""PG 迁移期 **两个单引号字面量** 的读面/数据面清理 (G8b, 2026-09-19)。

背景 (与 2026-09-08 的 lead_pool.body / comment_id 同一类事故):
    PG 迁移把 TEXT 列的默认值写成了**两个字面单引号** —— 实测
    product_keywords.last_observed 的 column_default = (chr(39) || chr(39)),
    且 4641 / 12492 行存的正是这个 2 字符值。读面 (r[8] or "") 对它为真
    -> MCP 响应原样回「两个单引号」(客户端读到一个坏掉的时间戳, 既非空也非 null)。

两件事一起做 (缺任一件都会复发):
    ① 读面归一 —— mcp_server.clean_ts() 把引号字面量/空 -> None (已随代码上线);
    ② 数据面 + 默认值 —— 本脚本: 清掉存量字面量 + **DROP DEFAULT**,
       否则下一次 INSERT 不显式给值就又会写进一个字面量。

纪律: 只清**恰好是引号字面量**的值, 不碰任何真实值, 也不碰空串/NULL
      (它们是合法的"没有值"); 不手工 UPDATE —— 走本脚本 (数据质量修的既定通道)。

用法:
    python scripts/repair_pg_quote_literals.py            # dry-run (默认)
    python scripts/repair_pg_quote_literals.py --apply    # 落库
"""
from __future__ import annotations

import argparse
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

sys.path.insert(0, ".")

from vibedollar_v2.pipeline.db import db_conn  # noqa: E402

# 已确认/高风险 (表, 列) —— 与 lead_pool.body/comment_id 同源的迁移期污染面。
TARGETS = [
    ("product_keywords", "last_observed"),
    ("product_keywords", "created_at"),
    ("product_keywords", "removed_at"),
    ("lead_pool", "comment_id"),
    ("delivered_log", "comment_id"),
    ("delivered_log", "outreach_comment_id"),
    ("sub_catalog", "rule_flags"),
    ("sub_catalog", "rule_evidence"),
]
# 判据: btrim 掉单引号后为空 (内容全是单引号) 且原长 <= 4; 空串/NULL 不算。
_PRED = ("btrim({c}::text, chr(39)) = '' AND length(btrim({c}::text)) <= 4 "
         "AND btrim({c}::text) <> ''")


def main() -> int:
    ap = argparse.ArgumentParser(description="清 PG 引号字面量 + 去列默认值 (G8b)")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    c = db_conn()
    try:
        c.execute("SET statement_timeout='120s'")
        total = 0
        for tbl, col in TARGETS:
            pred = _PRED.format(c=col)
            try:
                n = c.execute(
                    "SELECT COUNT(*) FROM %s WHERE %s" % (tbl, pred)).fetchone()[0]
            except Exception as e:  # noqa: BLE001 — 表/列不存在时跳过
                c.rollback()
                print("  [skip] %s.%s: %s" % (tbl, col, str(e)[:80]))
                continue
            dflt = c.execute(
                "SELECT column_default FROM information_schema.columns "
                "WHERE table_name=? AND column_name=?", (tbl, col)).fetchone()
            dflt = (dflt[0] if dflt else None)
            bad_default = bool(dflt) and "chr(39)" in str(dflt)
            print("  %-18s %-20s 字面量 %6d 行 | 默认值=%r%s"
                  % (tbl, col, int(n), dflt, "  <- 需 DROP" if bad_default else ""))
            total += int(n)
            if not a.apply:
                continue
            if n:
                c.execute("UPDATE %s SET %s=NULL WHERE %s" % (tbl, col, pred))
            if bad_default:
                # 列默认值就是污染源本身 -> 必须去掉, 否则下次 INSERT 复发
                c.execute("ALTER TABLE %s ALTER COLUMN %s DROP DEFAULT" % (tbl, col))
        if a.apply:
            c.commit()
            print("\n已清理 %d 行 + 去掉污染默认值" % total)
            left = 0
            for tbl, col in TARGETS:
                try:
                    left += int(c.execute(
                        "SELECT COUNT(*) FROM %s WHERE %s"
                        % (tbl, _PRED.format(c=col))).fetchone()[0])
                except Exception:  # noqa: BLE001
                    c.rollback()
            print("复核: 残留 %d 行" % left)
            return 0 if left == 0 else 1
        print("\n(dry-run —— 加 --apply 落库; 合计 %d 行)" % total)
        return 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())