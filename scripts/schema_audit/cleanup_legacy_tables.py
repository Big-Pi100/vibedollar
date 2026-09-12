#!/usr/bin/env python3
"""清理 PG 里的遗留/废弃表（2026-09-12，依据 docs/pg-schema-producers-consumers-20260912.md §4）。

安全设计（三级）：
  1. **默认 dry-run** —— 只列清单/行数/体积，不动库；`--apply` 才执行。
  2. **先备份再删**：`pg_dump` 这 33 张表（结构+数据）到
     `backup/legacy_tables_<ts>.sql`，并**逐表校验 dump 里出现该表名**；
     任一缺失 → 中止，绝不 DROP。
  3. **DROP 不带 CASCADE** —— 若有视图/外键依赖会直接报错中止（宁可失败也不连带删别人）。
     删除后打印 before/after 表清单与关键表行数对照，任何不一致 → 退出码 1。

用法（业务机）：
    cd /opt/vibedollar && set -a && . ./.env && set +a && export VIBEDOLLAR_DB_MODE=postgres
    /opt/vibedollar/venv/bin/python scripts/schema_audit/cleanup_legacy_tables.py            # dry-run
    /opt/vibedollar/venv/bin/python scripts/schema_audit/cleanup_legacy_tables.py --apply    # 执行
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline.db import _PG_DSN, db_conn  # noqa: E402

# 逐表都做过"活代码零引用"核实（详见文档 §4）：
#   · 备份/快照 10 张：改造前备份，已由后续 1 天+ 运行验证替代
#   · FTS 14 张：PG 侧代码全部在 `if not is_pg()` 分支；PG 用 post_store.tsv 生成列
#     （post_store.py L225/243/750/872/898；scripts/industry/*_fts_hit 亦已 is_pg 分支）
#   · 废弃 8 张：job_queue(V2 后台停用) / keyword_monitor(被 product_keywords+word_queue 取代)
#     / search_cache / supply_demand_cache / distilled_rules / expansion_feedback
#     / recall_trace / sub_optimize_log(写入代码已注释)
#   · 临时导出 1 张：scripts/ops/backup.sh 每次重建
GROUPS: dict[str, list[str]] = {
    "备份/快照表": [
        "bak_20260910_comment_store_reactive", "bak_20260910_comment_wave1",
        "bak_20260910_post_store_reactive", "bak_20260910_product_sub_list",
        "bak_20260910_sub_monitor", "bak_20260910_sub_pull_state",
        "bak_20260910_wet_shavers", "bak_20260910_wet_shavers_pullstate",
        "delivered_log_bak_20260903", "api_keys_wallet_snapshot_20260911_002313",
    ],
    "FTS 影子表 (SQLite FTS5 遗留)": [
        "post_store_fts", "post_store_fts_config", "post_store_fts_content",
        "post_store_fts_data", "post_store_fts_docsize", "post_store_fts_idx",
        "comment_store_fts", "comment_store_fts_config", "comment_store_fts_content",
        "comment_store_fts_data", "comment_store_fts_docsize", "comment_store_fts_idx",
    ],
    "废弃表 (功能已替代/停用)": [
        "job_queue", "keyword_monitor", "search_cache", "supply_demand_cache",
        "distilled_rules", "expansion_feedback", "recall_trace", "sub_optimize_log",
    ],
    "临时导出表": ["_tmp_runlog_export"],
    # ── 第二阶段 (2026-09-12 同日晚, owner 定调「都清理」) ──
    # 代码侧同步改动见同 commit: word_pool 去掉 word_queue 建表与联动、mcp_server 两处
    # 内联 SQL 去掉、巡检脚本去掉相关项、行业脚本标注退役。**顺序: 先部署代码再删表**。
    "词搜队列 (排期腿 2026-09-09 退役, 无决策读取者)": ["word_queue"],
    "行业词链 (唯一消费方帖驱动 2026-08-28 if False)": [
        "industries", "industry_keywords", "product_industries"],
}
TARGETS = [t for ts in GROUPS.values() for t in ts]
# 关键表校验: 配置/台账类必须**完全不变**; 采集类表正在被接力实时写入 →
#   只要求"不减少"(2026-09-12 实测 post_store 两次读数间 +100 行 = 正常入库)。
KEY_TABLES = ["lead_pool", "delivered_log", "post_store", "comment_store",
              "product_subs", "api_keys", "sub_catalog", "scoring_feedback"]
GROWING = {"post_store", "comment_store", "lead_pool", "scoring_feedback"}


def q1(conn, sql, args=()):
    r = conn.execute(sql, args).fetchone()
    return r[0] if r else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正执行 (缺省 dry-run)")
    a = ap.parse_args()

    try:
        conn = db_conn()
        conn.execute("SELECT 1")
    except Exception as e:  # noqa: BLE001
        print(f"❌ 连不上 PG ({e}) —— 本脚本要在业务机跑:\n"
              f"   cd /opt/vibedollar && set -a && . ./.env && set +a && "
              f"export VIBEDOLLAR_DB_MODE=postgres\n"
              f"   /opt/vibedollar/venv/bin/python "
              f"scripts/schema_audit/cleanup_legacy_tables.py [--apply]")
        return 4
    existing = {r[0] for r in conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='public' AND table_type='BASE TABLE'").fetchall()}
    print(f"库内表数: {len(existing)}；清单表数: {len(TARGETS)}"
          f"  {'[APPLY]' if a.apply else '[DRY-RUN]'}")
    missing = [t for t in TARGETS if t not in existing]
    if missing:
        print(f"  (清单里 {len(missing)} 张已不存在，将跳过: {', '.join(missing[:6])}"
              f"{' …' if len(missing) > 6 else ''})")
    print()
    for g, ts in GROUPS.items():
        print(f"=== {g} ===")
        for t in ts:
            if t not in existing:
                print(f"  - {t:52s} (已不存在)")
                continue
            n = q1(conn, f"SELECT reltuples::bigint FROM pg_class WHERE relname='{t}'")
            size = q1(conn, f"SELECT pg_size_pretty(pg_total_relation_size('{t}'))")
            print(f"  - {t:52s} 约 {n} 行  {size}")
        print()

    todo = [t for t in TARGETS if t in existing]
    before_commons = {t: q1(conn, f"SELECT COUNT(1) FROM {t}") for t in KEY_TABLES}

    if not a.apply:
        print(f"dry-run 结束：将删除 {len(todo)} 张表；加 --apply 才执行"
              f"（执行前会先 pg_dump 到 backup/）")
        conn.close()
        return 0

    if not todo:
        # 清单里一张都不在了 → 只做体检, **不要**跑无 -t 的 pg_dump (那会 dump 整个库)
        print("清单表都已不存在 —— 无需清理。当前体检:")
        for t in KEY_TABLES:
            print(f"  {t}: {q1(conn, f'SELECT COUNT(1) FROM {t}')} 行")
        print(f"  表数: {len(existing)}")
        conn.close()
        return 0

    # ── 1. 备份 ──
    bakdir = ROOT / "backup"
    bakdir.mkdir(exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    dump = bakdir / f"legacy_tables_{ts}.sql"
    cmd = ["pg_dump", _PG_DSN, "--no-owner", "--no-privileges",
           "-f", str(dump)] + [x for t in todo for x in ("-t", t)]
    print("=== 1. 备份 (pg_dump) ===")
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"  ❌ pg_dump 失败: {(r.stderr or '')[:300]}")
        conn.close()
        return 2
    text = dump.read_text(encoding="utf-8", errors="replace")
    absent = [t for t in todo if f" {t} " not in text and f".{t} " not in text]
    print(f"  dump: {dump}  {dump.stat().st_size / 1024:.0f} kB")
    if absent:
        print(f"  ❌ dump 校验失败，缺表: {absent} → 中止 (未执行 DROP)")
        conn.close()
        return 3
    print(f"  ✓ dump 覆盖全部 {len(todo)} 张表")

    # ── 2. DROP (单事务, 不带 CASCADE) ──
    print()
    print("=== 2. DROP (单事务, 无 CASCADE) ===")
    dropped, failed = [], []
    for t in todo:
        try:
            conn.execute(f"DROP TABLE IF EXISTS {t}")
            dropped.append(t)
            print(f"  ✓ {t}")
        except Exception as e:  # noqa: BLE001
            failed.append((t, str(e)[:120]))
            print(f"  ✗ {t} — {str(e)[:120]}")
    conn.commit()

    # ── 3. 校验 ──
    print()
    print("=== 3. 校验 ===")
    after = {r[0] for r in conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='public' AND table_type='BASE TABLE'").fetchall()}
    print(f"  表数: {len(existing)} → {len(after)}")
    still = [t for t in todo if t in after]
    ok = True
    if still:
        print(f"  ❌ 仍存在: {still}")
        ok = False
    if failed:
        print(f"  ❌ 删除失败: {failed}")
        ok = False
    bad_common = []
    for t in KEY_TABLES:
        n = q1(conn, f"SELECT COUNT(1) FROM {t}")
        if t in GROWING:
            good = n >= before_commons[t]
            note = "(实时写入, 只要求不减少)" if n != before_commons[t] else ""
        else:
            good = n == before_commons[t]
            note = ""
        if not good:
            bad_common.append((t, before_commons[t], n))
            ok = False
        print(f"  {'✓' if good else '❌'} {t}: {before_commons[t]} → {n} {note}")
    if bad_common:
        print(f"  ❌ 关键表行数变化: {bad_common}")
    conn.close()
    print()
    print(("✅ 清理完成，可回滚来源: " + str(dump)) if ok else "❌ 有问题，见上（dump 已保存在 backup/）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
