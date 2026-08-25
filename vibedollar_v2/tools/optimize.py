#!/usr/bin/env python3
"""v2 阶段 2: 扩词优化决策工具 (跑几次查询后调用, 看词/sub 沉淀/淘汰/汇总)。

用法: python tools/optimize.py            → 显示决策 + 汇总
      python tools/optimize.py --apply    → 应用决策 (更新状态) + 显示
"""
import os
import sys as _sys
import os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from vibedollar_v2.pipeline.db import db_conn  # 2026-08-25 PG 适配 (VIBEDOLLAR_DB_MODE)
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    apply = "--apply" in sys.argv
    from vibedollar_v2.pipeline.feedback import decide_kw, decide_sub, summary
    from vibedollar_v2.pipeline.monitor import sync_pool, evict_low_value, pool_state

    print("=== 词反馈决策 ===")
    r_kw = decide_kw()
    print(f"  沉淀 monitor ({len(r_kw['monitor'])}): {r_kw['monitor'][:10]}")
    print(f"  淘汰 retire  ({len(r_kw['retire'])}): {r_kw['retire'][:10]}")
    print(f"  保留 keep    ({len(r_kw['keep'])}): {r_kw['keep'][:10]}")

    print("\n=== sub 反馈决策 ===")
    r_sub = decide_sub()
    print(f"  沉淀 monitor ({len(r_sub['monitor'])}): {r_sub['monitor'][:10]}")
    print(f"  淘汰 retire  ({len(r_sub['retire'])}): {r_sub['retire'][:10]}")
    print(f"  保留 keep    ({len(r_sub['keep'])}): {r_sub['keep'][:10]}")

    print("\n=== keyword monitor 池 (阶段 2 核心) ===")
    pool = pool_state()
    print(f"  active {pool['active']} 词 | 均返回率 {pool['avg_hit']} (池上限 20)")
    for t in pool["top"][:10]:
        print(f"    {t['kw'][:35]:37} hit={t['avg_hit']:5} 来源={t['sources'][:30]}")

    if apply:
        # 手动同步: 决策词入池 + 挤出低价值
        sync = sync_pool(r_kw["monitor"], "manual")
        evicted = evict_low_value()
        print(f"\n[--apply] 同步入池 +{len(sync['added'])} 更新{len(sync['updated'])} 挤出{len(evicted)}")
    else:
        print("\n(加 --apply 同步 monitor 池)")

    print("\n=== 汇总 (北极星) ===")
    s = summary()
    for k, v in s.items():
        print(f"  {k}: {v}")

    print("\n=== M3 提示词 A/B 对比 (阶段 2.4) ===")
    try:
        conn = db_conn()
        rows = conn.execute(
            "SELECT angle, COUNT(*), SUM(avg_score), AVG(avg_score) FROM kw_feedback "
            "WHERE angle LIKE 'A:%' OR angle LIKE 'B:%' GROUP BY angle").fetchall()
        if rows:
            for angle, cnt, hits, avg in rows:
                ver = angle[:1]
                print(f"  版本 {ver}: 词 {cnt} | 累计返回 {hits:.0f} | 均返回率 {avg:.2f}")
        else:
            print("  (暂无版本标记数据 — 等后台管线跑几次)")
        conn.close()
    except Exception as e:
        print(f"  (A/B 统计失败: {e})")


if __name__ == "__main__":
    main()
