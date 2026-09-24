#!/usr/bin/env python3
"""把历史上「作者被站方抹掉」的触达行**归属回**当前用户名 (§3.39)。

背景 (owner: "Desperate_Suit_7624 这个号没被禁吧"): 站方移除评论后档案里 author 变成 [deleted],
旧代码就把它**原样**写进了 outreach_author —— 而熔断（7 天 ≥2 条被移除 → 停 48h）与冷号节流
都按这一列计数, 于是**最该拦的那一类**（站方动手）永远数不到。实测该账号 7 天内 2 条被移除,
removed_7d 仍是 0。代码侧已改成写「查询的用户名」+ outreach_author_src='query'
（见 pipeline/outreach_monitor.author_for_store）, 这个脚本把**存量行**补上。

为什么可以这样归属: 发现/认领路径只按**当前用户名**取数（fetch_author_comments(username)）,
所以 [deleted] 行的归属是确定的。唯一风险是「7 天内换过用户名」的账号会被旧号的移除牵连 ——
方向偏保守（多停一次 48h 比漏掉一次封号前兆便宜）, 且脚本**默认只预演**, 会先把受影响的账号
和「改完会不会触发熔断」逐条打出来。

用法:
  python scripts/fix_scrubbed_author_attribution.py            # 预演 (只打印)
  python scripts/fix_scrubbed_author_attribution.py --apply    # 真写 (幂等: 只动这些脏行)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline import outreach_monitor as om  # noqa: E402

BAD = "('" + "', '".join([a for a in om.UNKNOWN_AUTHORS if a]) + "')"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真写 (默认只预演)")
    args = ap.parse_args()
    c = om._conn()
    try:
        rows = c.execute(
            "SELECT d.api_key, COUNT(1) AS n, "
            "  (SELECT COALESCE(k.reddit_username, '') FROM api_keys k WHERE k.api_key = d.api_key) AS uname "
            "FROM delivered_log d "
            "WHERE COALESCE(d.outreach_comment_id, '') <> '' "
            "  AND lower(COALESCE(d.outreach_author, '')) IN " + BAD +
            " GROUP BY d.api_key ORDER BY n DESC").fetchall()
        if not rows:
            print("没有需要回填的行 (作者可用的都已是真名)")
            return 0
        total = 0
        for r in rows:
            d = dict(r)
            key, n, uname = str(d.get("api_key")), int(d.get("n") or 0), str(d.get("uname") or "")
            before = om.outreach_pause(key)
            print("账号 %s…  用户名=%s  待回填 %d 行" % (key[:14], uname or "(未设用户名)", n))
            print("   改前: paused=%s removed_7d=%s scrubbed=%s"
                  % (before.get("paused"), before.get("removed_7d"), before.get("removed_scrubbed")))
            if not uname:
                print("   ⚠️ 该账号没设 reddit_username —— 跳过 (无从归属)")
                continue
            if args.apply:
                c.execute(
                    "UPDATE delivered_log SET outreach_author=?, outreach_author_src=? "
                    "WHERE api_key=? AND COALESCE(outreach_comment_id, '') <> '' "
                    "  AND lower(COALESCE(outreach_author, '')) IN " + BAD,
                    (uname, om.SRC_QUERY, key))
                c.commit()
                after = om.outreach_pause(key)
                print("   改后: paused=%s removed_7d=%s scrubbed=%s%s"
                      % (after.get("paused"), after.get("removed_7d"), after.get("removed_scrubbed"),
                         "  ← 触发熔断" if after.get("paused") else ""))
            total += n
        if not args.apply:
            print("预演结束: 共 %d 行待回填 (加 --apply 真写)" % total)
        else:
            print("已回填 %d 行" % total)
        return 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
