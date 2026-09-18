#!/usr/bin/env python3
"""存量回填 `sub_catalog.analyzed_raw_hash` (2026-09-18 P0) —— **保守、可解释、可判伪**。

**为什么需要**: 指纹列是本次新加的, 存量 15.8 万行全是空。若**不回填**, 下一次
`sub_rules --missing` 会把全表重新分析一遍 (白烧一次全表写 + 一次全表扫描);
若**无脑回填**, 会把"structured 其实对应的是**旧** raw"的行也标成"已对齐" ——
那就等于用脚本把本次要修的静默漏**固化**进库里。

**回填判据 (三条同时成立, 全部可判伪)**:
  1. `rules_json IS NOT NULL` 且 `jsonb_exists(rules_json,'structured')` —— 有 raw 且已被结构化;
  2. `(rules_json->'structured'->>'merged_at')::timestamp >= rules_fetched_at` ——
     structured 是在**这份** raw 之后建的 ⇒ 两者**可以证明**对应
     (merged_at 与 fetched_at 都由同一台业务机、同一时区写出, PG 时区实测 Asia/Shanghai);
  3. `COALESCE(rules_analysis_source,'') <> ''` —— **分析腿确实在这行落过值**。
     少了这条会踩线上实测的坑: 有 **3,804 行** `rules_analyzed_at` 非空而
     `rule_flags/rule_evidence` 全空 —— 那是**合并腿**写的假"已分析"(旧代码
     `rules_analyzed_at=now()`), 分析腿从没跑过。给它们是回填指纹 = 把假状态合法化。

**留 NULL 的行 = 自愈入口**: 不满足上面任一条的行一律留空 → 下一次
`python -m vibedollar_v2.pipeline.sub_rules --missing` 会把它们重新分析
(判据见 sub_rules.missing_reason 的 hash_null/text_stale 分支)。

**纪律**:
  · **绝不改 `rules_analyzed_at`** —— 它归分析腿独占 (合并腿写它就是本次的根因);
  · 只走脚本入口 (禁手工批量 UPDATE); 回填走 `WHERE id=?` (Index Scan);
  · 写者身份 → 先取互斥锁 (fail-closed; 与阶段6/其他手工入口互斥);
  · 默认 **dry-run**, 加 `--apply` 才写。

用法 (业务机):
    /opt/vibedollar/venv/bin/python -m scripts.backfill_rules_raw_hash            # 只看判据与行数
    /opt/vibedollar/venv/bin/python -m scripts.backfill_rules_raw_hash --apply    # 真回填
"""
from __future__ import annotations

import argparse
import sys

sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline import sub_rules_map as RM          # noqa: E402

# 判据 (单一真源 = 本常量; 上面注释逐条解释)。**不含 analyzed_raw_hash 的过滤** ——
#   "已经有指纹的行"另行统计, 免得把"已回填"和"该回填"混成一个数。
PROVABLE_SQL = (
    "rules_json IS NOT NULL AND jsonb_exists(rules_json, 'structured') "
    "AND (rules_json->'structured'->>'merged_at')::timestamp >= rules_fetched_at "
    "AND COALESCE(rules_analysis_source,'') <> ''")

# 分页 (每页带 raw 原文): 一次拉 15 万行 raw = 88MB JSON 全进内存, 分页把峰值压到 1/30。
PAGE = 5000


def _buckets(c) -> dict:
    """留 NULL 的原因分档 (一条聚合查询, 纯 count, 不传 raw)。"""
    q = ("SELECT "
         " count(*) FILTER (WHERE rules_json IS NULL) AS no_rules_json,"
         " count(*) FILTER (WHERE rules_json IS NOT NULL "
         "   AND NOT jsonb_exists(rules_json,'structured')) AS no_structured,"
         " count(*) FILTER (WHERE rules_json IS NOT NULL "
         "   AND jsonb_exists(rules_json,'structured') "
         "   AND rules_fetched_at IS NOT NULL "
         "   AND COALESCE(rules_analysis_source,'') = '') AS fake_analyzed,"
         " count(*) FILTER (WHERE rules_json IS NOT NULL "
         "   AND jsonb_exists(rules_json,'structured') "
         "   AND COALESCE(rules_analysis_source,'') <> '' "
         "   AND NOT ((rules_json->'structured'->>'merged_at')::timestamp >= rules_fetched_at))"
         "   AS stale_vs_fetch,"
         " count(*) FILTER (WHERE " + PROVABLE_SQL + ") AS provable,"
         " count(*) FILTER (WHERE " + PROVABLE_SQL + " "
         "   AND COALESCE(analyzed_raw_hash,'') = '') AS provable_empty,"
         " count(*) FILTER (WHERE COALESCE(analyzed_raw_hash,'') <> '') AS already_hashed,"
         " count(*) AS total "
         "FROM sub_catalog")
    row = c.execute(q).fetchone()
    keys = ("no_rules_json", "no_structured", "fake_analyzed", "stale_vs_fetch",
            "provable", "provable_empty", "already_hashed", "total")
    return {k: row[i] for i, k in enumerate(keys)}


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description="存量回填 analyzed_raw_hash (保守判据; 默认 dry-run)")
    ap.add_argument("--apply", action="store_true", help="真写入 (默认只报告)")
    ap.add_argument("--limit", type=int, default=0, help="最多回填多少行 (0=不限, 调试用)")
    a = ap.parse_args()

    from vibedollar_v2.pipeline import metrics as M
    from vibedollar_v2.pipeline import post_store as PS
    from vibedollar_v2.pipeline import sub_rules_lock as LK

    # 写者身份 → 先取锁 (fail-closed)。dry-run 也取: 它读全表 raw, 与写者抢 IO,
    #   而且"只看一眼"的人最可能顺手加 --apply —— 让两种模式行为一致更安全。
    try:
        lk = LK.acquire("backfill_rules_raw_hash")
    except LK.LockHeld as e:
        return LK.refuse("backfill_rules_raw_hash", e)
    try:
        c = M._conn()
        try:
            if not PS.ensure_rules_columns(c):
                print("❌ analyzed_raw_hash 列未就绪 (DDL 未成功) —— 退出, 不写半个结果")
                return 2
            b = _buckets(c)
            print("=== 存量回填判据 (analyzed_raw_hash) ===")
            print("  判据       : " + PROVABLE_SQL)
            print("  [可回填]   merged_at >= rules_fetched_at **且** 分析腿落过值"
                  "  : %d 行" % b["provable"])
            print("            其中指纹仍为空 (本次会写)                : %d 行" % b["provable_empty"])
            print("            其中已有指纹 (跳过)                       : %d 行"
                  % (b["provable"] - b["provable_empty"]))
            print("  [已有指纹合计]                                        : %d 行"
                  % b["already_hashed"])
            print("  [留 NULL → 下次分析腿重新分析] 分档:")
            print("            rules_json IS NULL (从没抓过)              : %d 行" % b["no_rules_json"])
            print("            有 raw 但没 structured                      : %d 行" % b["no_structured"])
            print("            **假已分析** (分析腿从没落过值)             : %d 行" % b["fake_analyzed"])
            print("            merged_at < rules_fetched_at (raw 可能更新) : %d 行" % b["stale_vs_fetch"])
            print("  [全表]                                                : %d 行" % b["total"])
            print("")
            if not a.apply:
                print("(dry-run —— 未写库; 加 --apply 才回填 %d 行)" % b["provable_empty"])
                return 0
            # ── 分页回填: 只写 analyzed_raw_hash, **绝不碰 rules_analyzed_at** ──
            done = 0
            last_id = 0
            while True:
                rows = c.execute(
                    "SELECT id, display_name, rules_json->'raw' FROM sub_catalog "
                    "WHERE id > ? AND " + PROVABLE_SQL + " "
                    "AND COALESCE(analyzed_raw_hash,'') = '' "
                    "ORDER BY id LIMIT ?", (last_id, PAGE)).fetchall()
                if not rows:
                    break
                ups = []
                for _id, _nm, _raw in rows:
                    last_id = _id
                    ups.append((RM.raw_fingerprint(_raw), _id))
                c.executemany("UPDATE sub_catalog SET analyzed_raw_hash=? WHERE id=?", ups)
                c.commit()
                done += len(ups)
                print("  ... 已回填 %d 行 (本页 %d, 末 id=%d)" % (done, len(ups), last_id),
                      flush=True)
                if a.limit and done >= a.limit:
                    print("  (达到 --limit %d, 提前结束)" % a.limit)
                    break
            print("回填完成: %d 行 (rules_analyzed_at **一行未动**)" % done)
            return 0
        finally:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
    finally:
        lk.release()


if __name__ == "__main__":
    raise SystemExit(main())
