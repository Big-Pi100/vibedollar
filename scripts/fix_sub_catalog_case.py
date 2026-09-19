#!/usr/bin/env python3
"""sub 名**归一** (DQ3, 2026-09-19) —— 真源 = sub_catalog.display_name。

两步, 缺一不可:
  ① **catalog 自身归一**: 把 display_name 归一到真实大小写 (去 r/ 前缀 + 真实 case)。
     真源 = lead_pool.subreddit (Reddit 返回的真实名), 按同键出现次数投票;
     只改**归一化键完全相同**的行, 目标名若已作为另一行存在则跳过并报出。
  ② **传播归一** (2026-09-19 大小写漂移修复): 把**其它以 sub 名做键的表**
     (sub_scope_llm / sub_rule_llm / sub_monitor / ... 见 check_sub_key_case.SYNC_KEYS)
     的键统一到 catalog 的大小写。两类走法:
       · **改名**: 规范名在该表还没有行 -> 直接 UPDATE (实测 820 行);
       · **分叉合并**: 同名两行**本来就都在** (实测 sub_pull_state/sub_monitor/
         sub_feedback/sub_reserve 被漂移拆成了两行, PK 含 sub 名) -> 规范行**赢**,
         漂移行只**补空**, 然后删掉漂移行; 被删行**整行留档** (--backup-dir) 可回滚。
     --dry 走**同一段代码** (SAVEPOINT 试改 + 回滚) -> 清单与实际落库逐行一致。

⚠️ **破坏性操作默认关闭 (2026-09-19 owner 批"改")**: 分叉合并会**删行**, 所以它
   **只在显式传 --merge-forks 时执行**。不带该开关时 (含 --apply): **一行都不删** ——
   只把"哪些表有几处分叉 / 涉及几行 / 样例"列出来, 并提示需要 --merge-forks。
   (上次 --apply 顺手删了 162 行状态行, 而这批分叉本可以先留给人看。)
   改名 (非撞键的漂移) 不受影响 —— 它不删行, 仍照旧执行。

为什么必须做第 ② 步 (实测事故):
  DQ3 只同步了 sub_catalog + product_sub_list, **漏了** sub_scope_llm / sub_rule_llm。
  留下的精确大小写判据 (scripts/ops/ops_check.py 的脏值判定 / scripts/merge_sub_rules.py
  的闸门查表) 于是把**同一条复核记录**读成"不存在":
    · 22 行"脏值"全部是同文本 keep 行的大小写变体 (lower()=lower() 反事实 -> 0);
    · 只要先跑一次 merge_sub_rules --scope, 这批已落的 scope 就会被判"未复核" -> **清空**
      (上次只靠"先 review 后 merge"的执行顺序侥幸躲过)。

不变量 (本脚本与 tests/test_sub_key_case.py 共同守):
  **任何以 sub 名做键的表都必须在 check_sub_key_case 的键清单里在册**
  (同步或显式豁免) —— 新表若遗漏, --check 红、测试红。这正是"漏同步"根因的结构性防线。

用法:
    python scripts/fix_sub_catalog_case.py --dry              # 只看要改什么 (默认)
    python scripts/fix_sub_catalog_case.py --apply            # 落库 (catalog + 传播 + 索引)
                                                             #  分叉**只报告**, 不删行
    python scripts/fix_sub_catalog_case.py --apply --merge-forks
                                                             #  ↑ 显式开关才合并分叉
                                                             #    (删漂移行; 先整行留档)
    python scripts/fix_sub_catalog_case.py --check            # 验收: 键清单不变量 + 各表漂移=0
    python scripts/fix_sub_catalog_case.py --ensure-indexes   # 只建表达式索引 (可单独跑)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

sys.path.insert(0, ".")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from vibedollar_v2.pipeline.db import db_conn  # noqa: E402
from check_sub_key_case import (SYNC_KEYS, EXEMPT_KEYS, declared_keys,  # noqa: E402
                                discover_live, undeclared)

# 与 post_store._NORM 同款的归一化表达式 —— 归一化键的唯一口径
NORM = "lower(btrim(regexp_replace({c},'^/?r/','','i')))"

# 键表传播时要用的表达式索引 (幂等; 只有**判据真用到**的才建, 不铺无用索引):
#   sub_scope_llm(lower(sub), scope_text) —— ops_check.SCOPE_DIRTY_SQL 的 NOT EXISTS
#   按 (lower(sub), scope_text) 精确查找; 缺这条索引会逐行退回 Seq Scan。
# (sub_rule_llm 不需要: 合并腿是**一次全表读进内存**按 sub 分组, 不走索引查。)
KEY_INDEXES = (
    ("idx_sub_scope_llm_lower_sub",
     "CREATE INDEX IF NOT EXISTS idx_sub_scope_llm_lower_sub "
     "ON sub_scope_llm (lower(sub), scope_text)"),
)


def strip_r(s: str) -> str:
    """去掉一个前导 r/ 与首尾斜杠 (与 subname.norm_sub 同语义, 不 import 免得带依赖)。"""
    t = str(s or "").strip().strip("/")
    if t[:2].lower() == "r/":
        t = t[2:]
    return t


def _pairs(c) -> list:
    """[(catalog 原值, 目标名, 票数)] —— 归一化键相同但写法不同的那些。

    ⚠️ 两个坑 (第一版都踩过, 所以写在这里):
      ① WHERE 必须用 **catalog 原值** 匹配 —— 用小写化后的键会让混合大小写的行
         (FortNiteBR) 静默 0 行;
      ② 目标名必须 **先剥掉 r/ 前缀** —— lead_pool 里同时存在 ChatGPTCoding 与
         r/ChatGPTCoding 两种污染写法, 不剥前缀就会把 r/... 当"真源"投出来。
    """
    rows = c.execute(
        "SELECT sc.display_name, lp.subreddit, COUNT(*) AS n "
        "FROM sub_catalog sc "
        "JOIN lead_pool lp ON " + NORM.format(c="lp.subreddit") + " = "
        + NORM.format(c="sc.display_name") + " "
        "GROUP BY 1, 2 ORDER BY n DESC").fetchall()
    best: dict = {}
    for cat, real, n in rows:
        want = strip_r(real)
        if not want or want == str(cat):
            continue
        cur = best.get(str(cat))
        if cur is None or int(n) > cur[1]:
            best[str(cat)] = (want, int(n))
    # 纯"多了 r/ 前缀"的行也可能没有 lead_pool 行对上 (死 sub) —— 一并处理:
    #   只剥前缀、不改 case (没有真源可投票), 交给人工或下一轮。
    for (nm,) in c.execute(
            "SELECT display_name FROM sub_catalog "
            "WHERE display_name LIKE 'r/%' OR display_name LIKE 'R/%'").fetchall():
        if str(nm) not in best:
            want = strip_r(nm)
            if want and want != str(nm):
                best[str(nm)] = (want, 0)
    return [(cat, want, n) for cat, (want, n) in best.items()]


# ── ② 传播: 各 sub 名键表的大小写漂移 ───────────────────────────────────────
def key_drift(c) -> dict:
    """{表: [(旧值, catalog 真值, 行数)]} —— 与 catalog **只差大小写**的行。

    判据 = lower(键) = lower(display_name) 且 键 <> display_name。
    走 lower(键) 的表达式索引 (post_store / comment_store 本就有; 其余表都很小)。
    """
    out: dict = {}
    for table, col, _why in SYNC_KEYS:
        rows = c.execute(
            "SELECT t.{c}, s.display_name, count(1) "
            "FROM {t} t JOIN sub_catalog s ON lower(t.{c}) = lower(s.display_name) "
            "WHERE t.{c} <> s.display_name "
            "GROUP BY 1, 2 ORDER BY 3 DESC".format(t=table, c=col)).fetchall()
        out[table] = [(str(r[0]), str(r[1]), int(r[2])) for r in rows]
    return out


def key_rows(c, table: str, col: str) -> int:
    """该键表的**总行数** (报 before/after 用)。"""
    return int(c.execute('SELECT count(1) FROM "%s"' % table).fetchone()[0] or 0)


def key_orphans(c, table: str, col: str) -> int:
    """键值在 catalog 里**完全没有** (连大小写都不同) 的行 —— 不能改, 只报。

    这类是"目录里真没有这个 sub"(例: 营销侧造的名字 / 已删的 sub), 与
    "大小写漂移"是两回事 —— 擅自改会**凭空造键**, 所以必须分开计数。
    """
    return int(c.execute(
        "SELECT count(1) FROM {t} t WHERE NOT EXISTS "
        "(SELECT 1 FROM sub_catalog s WHERE lower(s.display_name)=lower(t.{c}))"
        .format(t=table, c=col)).fetchone()[0] or 0)


def _pk_cols(c, table: str) -> list:
    """该表的**主键列** (复合键要按顺序拿全 —— 判"撞键"就靠它)。"""
    rows = c.execute(
        "SELECT kcu.column_name FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu "
        "  ON tc.constraint_name = kcu.constraint_name "
        "WHERE tc.table_name=? AND tc.constraint_type='PRIMARY KEY' "
        "ORDER BY kcu.ordinal_position", (table,)).fetchall()
    return [str(r[0]) for r in rows]


def _fill_cols(c, table: str, key_cols: list) -> list:
    """可"补空"的非键列 —— **只取字符类型** (NULLIF(x,'') 套在数值列上会报错)。"""
    rows = c.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name=? ORDER BY ordinal_position",
        (table,)).fetchall()
    out = []
    for name, dt in rows:
        if str(name) in key_cols:
            continue
        if "char" in str(dt):
            out.append(str(name))
    return out


def _merge_fork(c, table: str, col: str, old: str, new: str, fill: list | None = None) -> int:
    """撞键的**分叉行**合并: 规范名那行**赢**, 漂移行只**补空**, 然后删掉漂移行。

    为什么不能直接 UPDATE: 表的主键含 sub 名 (sub_pull_state / sub_monitor / ... 的 PK 就是
      sub), 而**同名两行本来就已存在** —— 直接改名 = 撞 PK (UniqueViolation)。
    为什么不整行覆盖: 漂移行常常是**陈旧**的 (实测 sub_feedback 的计数器停在 08/17,
      规范行是 09-19 的活数据), 覆盖会把活数据写死。
    为什么只补空: 漂移行也可能带着规范行缺的值 (实测 sub_monitor.status 两边不同) ——
      COALESCE(NULLIF(规范,''), 漂移) 既不动活数据, 又不丢字段。
    fill=None → 现算可补空的列 (_fill_cols 去掉 PK 列); 显式传入便于测试注入。
    ⚠️ 删之前必须**先整行留档** (apply_forks 里先 _write_backup 再调本函数, 且只在
      --merge-forks 显式开关下才走到这里), 可回滚。
    """
    if fill is None:
        fill = _fill_cols(c, table, _pk_cols(c, table))
    if fill:
        sets = ", ".join(
            '"{f}" = COALESCE(NULLIF(b."{f}", \'\'), a."{f}")'.format(f=f) for f in fill)
        c.execute('UPDATE "{t}" b SET {s} FROM "{t}" a WHERE b."{c}"=? AND a."{c}"=?'
                  .format(t=table, c=col, s=sets), (new, old))
    cur = c.execute('DELETE FROM "{t}" WHERE "{c}"=?'.format(t=table, c=col), (old,))
    return int(getattr(cur, "rowcount", 0) or 0)


def _write_backup(c, backup_dir: str, forks: list) -> str:
    """分叉合并的**整行留档** —— 必须在**删之前**落盘 (删了就靠它回滚)。"""
    os.makedirs(backup_dir, exist_ok=True)
    path = os.path.join(backup_dir, "case_drift_merge_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
    recs = []
    for t, col, o, n in forks:
        row = c.execute('SELECT * FROM "{t}" WHERE "{c}"=?'.format(t=t, c=col),
                        (o,)).fetchone()
        cols = [str(x[1]) for x in c.execute("PRAGMA table_info(%s)" % t).fetchall()]
        recs.append({"table": t, "col": col, "from": o, "to": n,
                     "row": (None if row is None else
                             {k: (None if v is None else str(v))
                              for k, v in zip(cols, tuple(row))})})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(recs, f, ensure_ascii=False, indent=1)
    return path


def apply_forks(c, forks: list, merge_forks: bool, backup_dir: str, dry: bool) -> tuple:
    """分叉行的**显式开关**处理 (2026-09-19 owner 批"改") —— 默认**一行都不删**。

    返回 (删除行数, 留档文件路径或 None)。
      · merge_forks=False (默认) → (0, None): **零 SQL、零删除**, 调用方只负责列表明细;
      · merge_forks=True → 先 _write_backup 整行留档 (**删之前**), 再逐个 _merge_fork
        (规范行只补空 + 删漂移行)。
    dry=True 与落库走**同一段**代码 (由 propagate 统一 rollback) —— 所以"试改清单"与
    实际落库逐行一致; 唯一差别是 dry **不落**留档文件 (事务回滚了, 没有"已删"要回滚)。
    """
    if not forks or not merge_forks:
        return 0, None
    backup_path = None
    if not dry:
        backup_path = _write_backup(c, backup_dir, forks)
    n_deleted = 0
    for table, col, old, new in forks:
        n_deleted += _merge_fork(c, table, col, old, new)
    return n_deleted, backup_path


def fork_rows(drift: dict, forks: list, table: str | None = None) -> int:
    """分叉涉及的**行数** (按 (表, 旧值) 从 drift 取) —— 默认不合并也要报数。"""
    n = 0
    for t, _c, old, _new in forks:
        if table is not None and t != table:
            continue
        for o, _new2, k in (drift.get(t) or []):
            if o == old:
                n += int(k)
    return n


def _print_forks(forks: list, drift: dict, limit: int, merged: bool = False) -> None:
    """分叉清单: 按表聚合 (处数/行数) + 逐条样例。默认策略下这是**唯一**的处理动作。"""
    if not forks:
        print("   分叉: 0 处 (没有撞主键的行)")
        return
    by_tab: dict = {}
    for t, _c, _o, _n in forks:
        by_tab[t] = by_tab.get(t, 0) + 1
    print("   === 分叉 (撞主键: 同名两行本来就都在) ===")
    for t in sorted(by_tab):
        print("      %-18s 分叉 %2d 处 / 涉 %d 行"
              % (t, by_tab[t], fork_rows(drift, forks, table=t)))
    for t, col, o, n in forks[:limit]:
        print("   [fork] %-16s %-26s -> %-26s%s"
              % (t, o, n, " (已合并)" if merged else " (未合并)"))
    if len(forks) > limit:
        print("   ... 另有 %d 个分叉写法" % (len(forks) - limit))


def propagate(c, drift: dict, dry: bool, backup_dir: str = "backup",
              merge_forks: bool = False) -> tuple:
    """把 drift 里的旧值改成 catalog 真值。两类走法 (幂等):

      ① **改名** (绝大多数): 规范名在该表**没有**行 -> 直接 UPDATE;
      ② **分叉** (撞 PK): 同名两行本来就都在 -> **仅当 merge_forks=True** 才合并
         (规范行赢 + 漂移行补空 + 删漂移行, 整行留档到 backup_dir; 见 _merge_fork);
         默认 False = 只把分叉**报出来**, 一行不删。

    dry=True 时照样跑 (用 SAVEPOINT 试改再回滚) —— 这样 --dry 的清单与实际落库
    **逐行一致**, 而不是两套判据。
    返回 (改名行数, 分叉处数, 分叉删除行数, 分叉明细, 备份文件路径或 None)。
    """
    n_renamed = 0
    forks: list = []          # 撞 PK 的 (table, col, old, new)
    for table, col, _why in SYNC_KEYS:
        for old, new, _n in (drift.get(table) or []):
            c.execute("SAVEPOINT sp_case")
            try:
                cur = c.execute(
                    'UPDATE "{t}" SET "{c}"=? WHERE "{c}"=?'.format(t=table, c=col),
                    (new, old))
                c.execute("RELEASE SAVEPOINT sp_case")
                n_renamed += int(getattr(cur, "rowcount", 0) or 0)
            except Exception as e:  # noqa: BLE001
                c.execute("ROLLBACK TO SAVEPOINT sp_case")
                if not (getattr(e, "pgcode", "") == "23505"
                        or "UniqueViolation" in type(e).__name__):
                    raise
                c.execute("RELEASE SAVEPOINT sp_case")   # 事务继续可用 (仅这一句回滚)
                forks.append((table, col, old, new))
    # ⚠️ 分叉**只在显式开关下**合并 (默认零删除); 合并时顺序: 先留档, 再删。
    n_deleted, backup_path = apply_forks(c, forks, merge_forks, backup_dir, dry)
    if dry:
        c.rollback()          # 试改全部丢弃 -> dry-run 零副作用
    else:
        c.commit()
    return n_renamed, len(forks), n_deleted, forks, backup_path


def ensure_indexes(c, dry: bool) -> list:
    """幂等建/确认表达式索引 (判据真用到的那几条)。"""
    done = []
    for name, ddl in KEY_INDEXES:
        have = c.execute(
            "SELECT 1 FROM pg_indexes WHERE schemaname='public' AND indexname=?",
            (name,)).fetchone()
        if have:
            done.append((name, "已存在"))
            continue
        if dry:
            done.append((name, "待建"))
            continue
        c.execute(ddl)
        c.commit()
        done.append((name, "已建"))
    return done


def _check_keys(c) -> int:
    """不变量: **活库**里的 sub 名键表必须全部在册 (新表漏登记 = 红)。"""
    live = discover_live(c)
    miss = undeclared(live)
    print("活库 sub 名键 %d 个 / 在册 %d 个" % (len(live), len(declared_keys())))
    if miss:
        print("❌ 未登记 (新表漏同步!): %s" % ", ".join("%s.%s" % k for k in miss))
        print("   → 请在 scripts/check_sub_key_case.py 的 SYNC_KEYS/EXEMPT_KEYS 里登记")
        return 1
    print("✅ 活库的 sub 名键**全部在册** (%d 同步 + %d 豁免)"
          % (len(SYNC_KEYS), len(EXEMPT_KEYS)))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="sub 名归一 (DQ3 + 传播)")
    ap.add_argument("--apply", action="store_true", help="真的落库 (默认只 dry-run)")
    ap.add_argument("--dry", action="store_true", help="只出清单 (默认行为, 显式写更清楚)")
    ap.add_argument("--check", action="store_true",
                    help="验收: 键清单不变量 + 各键表漂移必须为 0 (任一不满足退出码 1)")
    ap.add_argument("--ensure-indexes", action="store_true",
                    help="只建/确认表达式索引, 不动数据")
    ap.add_argument("--limit", type=int, default=45, help="清单最多打印多少行/表")
    ap.add_argument("--backup-dir", default="backup",
                    help="分叉合并前把被删行**整行留档**的目录 (可回滚)")
    ap.add_argument("--merge-forks", action="store_true",
                    help="★显式开关: 合并撞主键的分叉行 (规范行只补空 + 删漂移行; "
                         "删前整行留档到 --backup-dir)。**默认关 = 一行不删, 只报告**")
    a = ap.parse_args()
    dry = not a.apply
    c = db_conn()
    rc = 0
    try:
        if a.check:
            return _check_mode(c, a.limit)
        if a.ensure_indexes:
            print("=== 表达式索引 ===")
            for name, st in ensure_indexes(c, dry):
                print("   %-38s %s" % (name, st))
            if dry:
                print("(dry-run —— 加 --apply 落库)")
            return 0

        # ── 不变量: 键清单必须覆盖活库 ──
        print("=== 键清单不变量 (新表若遗漏 = 红) ===")
        rc |= _check_keys(c)

        # ── ① catalog 自身 ──
        pairs = _pairs(c)
        print("")
        print("=== ① sub_catalog.display_name 待归一: %d 行 ===" % len(pairs))
        for cat, want, n in pairs[:a.limit]:
            print("   %-28s -> %-24s (票 %d)" % (cat, want, n))
        if len(pairs) > a.limit:
            print("   ... 另有 %d 行" % (len(pairs) - a.limit))

        # ── ② 各键表传播 ──
        print("")
        print("=== ② 各 sub 名键表的大小写漂移 (before) ===")
        drift = key_drift(c)
        for table, col, why in SYNC_KEYS:
            rows = drift.get(table) or []
            tot = key_rows(c, table, col)
            orph = key_orphans(c, table, col)
            print("   %-18s %-11s 漂移 %4d 行 / 共 %8d 行 / 孤儿 %d"
                  % (table, col, sum(x[2] for x in rows), tot, orph))
            for old, new, n in rows[:a.limit]:
                print("        %-28s -> %-24s (%d)" % (old, new, n))
            if len(rows) > a.limit:
                print("        ... 另有 %d 个写法" % (len(rows) - a.limit))
        print("   (豁免表: %s)"
              % ", ".join("%s.%s" % (t, col) for t, col, _w in EXEMPT_KEYS))

        if not a.apply:
            # dry-run **照样试改** (SAVEPOINT 里跑完再回滚) —— 这样清单与实际落库
            #   逐行一致, 而不是"清单一套判据、落库另一套"。
            n_r, n_f, n_del, forks, _bp = propagate(c, drift, True, a.backup_dir,
                                                    a.merge_forks)
            print("")
            print("=== 试改清单 (已回滚, 零副作用) ===")
            print("   将**改名** %d 行 / 分叉 %d 处 (%d 行)"
                  % (n_r, n_f, fork_rows(drift, forks)))
            _print_forks(forks, drift, a.limit, merged=a.merge_forks)
            if a.merge_forks:
                print("   将**合并删除**分叉行 %d 行 (落库时先整行留档到 %s/)"
                      % (n_del, a.backup_dir))
            else:
                print("   ⚠️ 分叉**默认不合并、不删除** —— 要执行合并请**显式**加 --merge-forks")
            print("(dry-run —— 加 --apply 落库)")
            return rc

        # ── 落库: 先建索引 (传播的 join 与 ops_check 判据都吃它), 再改 catalog, 再传播 ──
        print("")
        print("=== 建/确认表达式索引 ===")
        for name, st in ensure_indexes(c, False):
            print("   %-38s %s" % (name, st))

        n_sc = n_skip = 0
        for cat, want, _n in pairs:
            try:
                dup = c.execute(
                    "SELECT 1 FROM sub_catalog WHERE display_name=? AND display_name<>?",
                    (want, cat)).fetchone()
            except Exception:  # noqa: BLE001
                c.rollback()
                dup = None
            if dup:
                print("   [skip] 目标名已是另一行: %s -> %s (需人工并库)" % (cat, want))
                n_skip += 1
                continue
            cur = c.execute(
                "UPDATE sub_catalog SET display_name=? WHERE display_name=?",
                (want, cat))
            n_sc += int(getattr(cur, "rowcount", 0) or 0)
        c.commit()
        print("")
        print("=== ② 传播 (catalog 改完后按真值重算) ===")
        drift2 = key_drift(c)
        n_r, n_f, n_del, forks, _bp = propagate(c, drift2, False, a.backup_dir,
                                                a.merge_forks)
        print("   已改 sub_catalog %d 行 / 跳过 %d 行 / 键表**改名** %d 行"
              % (n_sc, n_skip, n_r))
        _print_forks(forks, drift2, a.limit, merged=a.merge_forks)
        if n_f and a.merge_forks:
            print("   分叉**合并**: 删 %d 行 (规范行只补空) —— 整行留档 (可回滚): %s"
                  % (n_del, _bp))
        elif n_f:
            print("   ⚠️ 分叉 %d 处 / %d 行 **按默认策略未合并、未删除**"
                  % (n_f, fork_rows(drift2, forks)))
            print("      破坏性合并 (删漂移行) 需**显式**开关: --merge-forks"
                  "  (执行前把被删行整行留档到 %s/)" % a.backup_dir)

        # ── 复核 ──
        print("")
        print("=== 复核 (after) ===")
        left_cat = _pairs(c)
        left = key_drift(c)
        # 默认策略下**分叉本来就该留在库里** (只报告) —— 它们不计入失败, 单独计数。
        fork_ids = {(t, o) for t, _c, o, _n in forks}
        bad = bad_defer = 0
        for table, col, _why in SYNC_KEYS:
            rows = left.get(table) or []
            n = sum(x[2] for x in rows)
            nd = (sum(x[2] for x in rows if (table, x[0]) in fork_ids)
                  if not a.merge_forks else 0)
            bad += n
            bad_defer += nd
            print("   %-18s %-11s 漂移 %d 行%s"
                  % (table, col, n,
                     ("  (其中 %d 行待 --merge-forks)" % nd) if nd else ""))
        print("   sub_catalog 残留 %d 行 / 键表残留 %d 行" % (len(left_cat), bad))
        if a.merge_forks:
            return 1 if (left_cat or bad) else 0
        if bad_defer:
            print("   (其中 %d 行是**按设计未合并**的分叉 —— 需显式 --merge-forks; 不计入失败)"
                  % bad_defer)
        return 1 if (left_cat or (bad - bad_defer)) else 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def _check_mode(c, limit: int = 45) -> int:
    """--check: 只看不写。不变量 + 各表漂移必须为 0。"""
    rc = _check_keys(c)
    drift = key_drift(c)
    print("")
    print("=== 各 sub 名键表的大小写漂移 (要求 0) ===")
    bad = 0
    for table, col, _why in SYNC_KEYS:
        rows = drift.get(table) or []
        n = sum(x[2] for x in rows)
        bad += n
        print("   %-18s %-11s 漂移 %4d 行" % (table, col, n))
        for old, new, k in rows[:limit]:
            print("        %-28s -> %-24s (%d)" % (old, new, k))
    cat_left = len(_pairs(c))
    print("   sub_catalog 待归一 %d 行" % cat_left)
    if bad or cat_left:
        print("❌ 仍有大小写漂移 (catalog %d / 键表 %d)" % (cat_left, bad))
        return 1
    print("✅ 大小写漂移 = 0 (catalog 0 / 键表 0)")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
