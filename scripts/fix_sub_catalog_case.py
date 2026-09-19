#!/usr/bin/env python3
"""sub_catalog.display_name **归一化** (DQ3, 2026-09-19)。

现象 (实测 2026-09-19):
    sub_catalog.display_name = dogwalking   (小写; 类似还有 r/cursor 这种带 r/ 前缀的)
    lead_pool.subreddit      = Dogwalking   (真实 Reddit 名, 有货)
  -> 同名不同 case / 多一个 r/ 前缀 = 两个键。绝大多数消费方已用归一化表达式
     查询 (post_store._NORM / outreach_advice.read_sub_rules), 所以没炸;
     但**精确大小写/前缀**的路径会静默丢行, 实测仍在用的有:
       . vibedollar_v2/pipeline/sub_rules.py:447   WHERE display_name=?
       . vibedollar_v2/pipeline/post_store.py:1309 UPDATE ... WHERE display_name=?
       . sub_catalog 的裸列唯一索引与归一化唯一索引不是同一个键
  -> 一旦有人按真实名写回, 归一索引挡住 (静默 no-op), 精确匹配的那条 UPDATE 打空。

口径:
  真源 = **lead_pool.subreddit** (Reddit 返回的真实名), 按同键出现次数投票。
  目标名 = 去掉 r/ 前缀后的真实名 (**catalog 里不该有 r/ 前缀**)。
  只改**归一化键完全相同**的行; 目标名若已作为另一行存在则**跳过并报出**
  (那需要人工并库, 不是脚本能替人决定的)。
  product_sub_list.sub 同步改名 (否则清单侧又分叉)。

用法:
    python scripts/fix_sub_catalog_case.py --dry      # 只看要改什么 (默认)
    python scripts/fix_sub_catalog_case.py --apply    # 落库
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

# 与 post_store._NORM 同款的归一化表达式 —— 归一化键的唯一口径
NORM = "lower(btrim(regexp_replace({c},'^/?r/','','i')))"


def strip_r(s: str) -> str:
    """去掉一个前导 r/ 与首尾斜杠 (与 subname.norm_sub 同语义, 不 import 免得带依赖)。"""
    t = str(s or "").strip().strip("/")
    if t[:2].lower() == "r/":
        t = t[2:]
    return t


def _pairs(c) -> list[tuple[str, str, int]]:
    """[(catalog 原值, 目标名, 票数)] —— 归一化键相同但写法不同的那些。

    ⚠️ 两个坑 (第一版都踩过, 所以写在这里):
      ① WHERE 必须用 **catalog 原值** 匹配 —— 用小写化后的键会让混合大小写的行
         (FortNiteBR) 静默 0 行;
      ② 目标名必须 **先剥掉 r/ 前缀** —— lead_pool 里同时存在 `ChatGPTCoding` 与
         `r/ChatGPTCoding` 两种污染写法, 不剥前缀就会把 `r/...` 当"真源"投出来。
    """
    rows = c.execute(
        "SELECT sc.display_name, lp.subreddit, COUNT(*) AS n "
        "FROM sub_catalog sc "
        "JOIN lead_pool lp ON " + NORM.format(c="lp.subreddit") + " = "
        + NORM.format(c="sc.display_name") + " "
        "GROUP BY 1, 2 ORDER BY n DESC").fetchall()
    best: dict[str, tuple[str, int]] = {}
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


def main() -> int:
    ap = argparse.ArgumentParser(description="sub_catalog 名归一化 (DQ3)")
    ap.add_argument("--apply", action="store_true", help="真的落库 (默认只 dry-run)")
    a = ap.parse_args()
    c = db_conn()
    try:
        pairs = _pairs(c)
        print("待归一 %d 行 (仅大小写 / r/ 前缀不同, 归一化键相同):" % len(pairs))
        for cat, want, n in pairs[:45]:
            print("   %-28s -> %-24s (票 %d)" % (cat, want, n))
        if len(pairs) > 45:
            print("   ... 另有 %d 行" % (len(pairs) - 45))
        if not a.apply:
            print("\n(dry-run —— 加 --apply 落库)")
            return 0
        n_sc = n_psl = n_skip = 0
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
            n_sc += getattr(cur, "rowcount", 0) or 0
            try:
                cur2 = c.execute(
                    "UPDATE product_sub_list SET sub=? WHERE sub=?", (want, cat))
                n_psl += getattr(cur2, "rowcount", 0) or 0
            except Exception as e:  # noqa: BLE001 — 老库无该表/列时不影响主体
                print("   [warn] product_sub_list 未更新: %s" % (str(e)[:80],))
        c.commit()
        print("\n已改 sub_catalog %d 行 / product_sub_list %d 行 / 跳过 %d 行"
              % (n_sc, n_psl, n_skip))
        left = _pairs(c)
        print("复核: 残留 %d 行" % len(left))
        for cat, want, _n in left[:10]:
            print("   剩: %s -> %s" % (cat, want))
        return 0 if not left else 1
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())