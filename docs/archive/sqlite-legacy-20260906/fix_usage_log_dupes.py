#!/usr/bin/env python3
"""P0-1 一次性修复脚本: 清理 usage_log 超量双写产生的重复行。

背景 (已核实根因, 生产实证同秒两条 $1.5):
  _charge() 曾内嵌 INSERT INTO usage_log (cost_usd, ts, leads_used 默认 0),
  调用方随后 _log_usage() 再写一行 (含 cost_usd + leads_used),
  导致同一超量调用在 usage_log 出现两条记录:
    - vibe_reddit 超量: _charge 行 (cost, leads_used=0) + _log_usage 行 (cost, leads_used=N)
    - vibe_knowledge 超量: 两条完全相同的 (cost=COST_AUX_CALL=0.05, leads_used=0)
  后果: SUM(cost_usd) 恒为实扣 2 倍 (财务对账失真); knowledge/cases 配额 COUNT(*) 每次超量 +2。

识别规则 (按 api_key+tool+ts+cost 分组, cost 用 6 位小数归一):
  1. 组内含 leads_used>0 的行 (reddit 超量模式):
     _charge 写的行 leads_used=0 是冗余 → 删除组内所有 leads_used=0 行,
     保留 leads_used>0 行 (保留正确线索计量)。多调用同秒也安全 (每调用删 1 留 1)。
  2. 组内全部 leads_used=0 且 (cost>0 或 tool==vibe_reddit):
     knowledge/cases 超量双写 (cost=0.05 两行全 0), 或 reddit 超量 0 线索边缘
     (cost=0 两行全 0) → 保留 id 最小的一条, 删除其余 (等量去重)。
  3. 组内全部 leads_used=0 且 cost==0 且 tool!=vibe_reddit:
     额度内单行记账 (knowledge/cases 配额内 cost=0) → 不处理, 防误删同秒真实调用。
  4. 组内全部 leads_used>0 且 ≥2 行: 不是 _charge/_log_usage 双写模式
     (可能是同秒同成本的真实调用, 如历史 reddit 配额内 0.002) → 不处理 (跳过并统计)。
  5. 组内仅 1 行: 额度内单行 → 不动。

安全: 默认 dry-run 只统计不删除, 需显式 --commit 才真正 DELETE。
建议执行前先备份: cp data/mcp_store.db data/mcp_store.db.bak-$(date +%Y%m%d)

用法:
  python scripts/fix_usage_log_dupes.py                 # dry-run 统计 (默认 data/mcp_store.db)
  python scripts/fix_usage_log_dupes.py --commit        # 真正删除
  python scripts/fix_usage_log_dupes.py --db xxx.db     # 指定库 (如测试库)
  python scripts/fix_usage_log_dupes.py --same-second   # 按秒合并分组 (默认精确 ts)
"""

import argparse
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
DEFAULT_DB = PROJECT_ROOT / "data" / "mcp_store.db"


def _round_cost(cost_usd: float) -> float:
    """成本按 6 位小数归一 (计费金额都是 round(...,6) 产出)"""
    return round(float(cost_usd or 0.0), 6)


def analyze(db_path: Path, same_second: bool) -> dict:
    """扫描 usage_log, 返回 {to_delete: set[int], stats: {...}}。不修改数据库。"""
    conn = sqlite3.connect(str(db_path))
    rows = conn.execute(
        "SELECT id, api_key, tool, cost_usd, leads_used, ts FROM usage_log "
        "ORDER BY api_key, tool, ts, id"
    ).fetchall()
    conn.close()

    groups: dict[tuple, list[tuple]] = defaultdict(list)
    for row in rows:
        rid, api_key, tool, cost_usd, leads_used, ts = row
        key_ts = ts[:19] if same_second else ts
        groups[(api_key, tool, _round_cost(cost_usd), key_ts)].append(
            (rid, cost_usd, leads_used, ts)
        )

    to_delete: set[int] = set()
    stats = {
        "total_rows": len(rows),
        "groups_analyzed": 0,
        "groups_skipped_ambiguous": 0,
        "per_key": defaultdict(lambda: {"deleted": 0, "kept": 0, "tools": defaultdict(int)}),
    }
    for group_key, group in groups.items():
        api_key, tool, cost, _ = group_key
        if len(group) < 2:
            continue  # 单行: 额度内记账, 不动
        stats["groups_analyzed"] += 1

        leads_values = [int(r[2]) for r in group]
        has_leads_gt0 = any(v > 0 for v in leads_values)
        has_leads_eq0 = any(v == 0 for v in leads_values)

        if has_leads_gt0 and has_leads_eq0:
            # reddit 超量模式: 组内既有 _charge 行 (leads=0) 又有 _log_usage 行 (leads>0)
            # → 删所有 leads_used=0 行, 保留 >0 行 (保留正确线索计量)
            for rid, _c, leads, _ts in group:
                if int(leads) == 0:
                    to_delete.add(rid)
            kept = sum(1 for r in group if int(r[2]) > 0)
            stats["per_key"][api_key]["deleted"] += len(group) - kept
            stats["per_key"][api_key]["kept"] += kept
            stats["per_key"][api_key]["tools"][tool] += 1
            continue

        if not has_leads_gt0:
            # 全部 leads_used=0
            if cost > 0 or tool == "vibe_reddit":
                # knowledge/cases 超量双写 (cost=0.05 两行全 0), 或 reddit 0 线索边缘
                # (cost=0 两行全 0) → 保留 id 最小一条, 删其余 (等量去重)
                group_sorted = sorted(group, key=lambda r: r[0])  # by id
                for rid, _c, _l, _ts in group_sorted[1:]:
                    to_delete.add(rid)
                stats["per_key"][api_key]["deleted"] += len(group_sorted) - 1
                stats["per_key"][api_key]["kept"] += 1
                stats["per_key"][api_key]["tools"][tool] += 1
                continue
            # cost==0 且 tool!=vibe_reddit: 额度内单行 (knowledge/cases 配额内 cost=0)
            # 同秒多条真实调用也不删 (防误删) → 跳过
            stats["groups_skipped_ambiguous"] += 1
            continue

        # 全部 leads_used>0 且 ≥2 行: 非 _charge/_log_usage 双写模式
        # (可能是同秒同成本的真实调用, 如历史 reddit 配额内 0.002) → 跳过
        stats["groups_skipped_ambiguous"] += 1

    stats["to_delete_count"] = len(to_delete)
    return {"to_delete": to_delete, "stats": stats}


def print_report(stats: dict, db_path: Path, dry_run: bool) -> None:
    """打印统计报告"""
    print(f"=== P0-1 usage_log 双写清理报告: {db_path} ===")
    print(f"模式: {'DRY-RUN (不删除)' if dry_run else 'COMMIT (真正删除)'}")
    print(f"扫描 usage_log 总行数: {stats['total_rows']}")
    print(f"分析重复组数: {stats['groups_analyzed']}")
    print(f"跳过歧义组数 (非双写模式): {stats['groups_skipped_ambiguous']}")
    print(f"待删除行数: {stats['to_delete_count']}")
    print()
    if stats["per_key"]:
        print("按 key 影响:")
        for api_key, info in sorted(stats["per_key"].items()):
            tools = ", ".join(f"{t}x{n}" for t, n in sorted(info["tools"].items()))
            print(f"  {api_key}: 删 {info['deleted']} 行, 留 {info['kept']} 行 ({tools})")
    print("=" * 50)


def main() -> int:
    parser = argparse.ArgumentParser(description="P0-1: 清理 usage_log 超量双写重复行 (默认 dry-run)")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 库路径 (默认 data/mcp_store.db)")
    parser.add_argument("--commit", action="store_true", help="真正执行 DELETE (默认只统计)")
    parser.add_argument("--same-second", action="store_true", help="按秒 (ts[:19]) 合并分组, 默认精确 ts")
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"错误: 数据库不存在: {db_path}", file=sys.stderr)
        return 2

    result = analyze(db_path, same_second=args.same_second)
    to_delete = result["to_delete"]
    stats = result["stats"]

    if not to_delete:
        print(f"=== 无重复行需清理: {db_path} ===")
        print_report(stats, db_path, dry_run=True)
        return 0

    print_report(stats, db_path, dry_run=not args.commit)

    if not args.commit:
        print("未执行删除 (dry-run)。确认无误后加 --commit 执行。")
        return 0

    conn = sqlite3.connect(str(db_path))
    try:
        placeholders = ",".join("?" * len(to_delete))
        cur = conn.execute(
            f"DELETE FROM usage_log WHERE id IN ({placeholders})",
            sorted(to_delete),
        )
        conn.commit()
        print(f"已删除 {cur.rowcount} 行重复 usage_log")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
