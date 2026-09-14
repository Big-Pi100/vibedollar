#!/usr/bin/env python3
"""§13.12 第 3 步回归测试: INSERT 显式写 + 全库默认值自愈守卫 + 线上不变量。

用法: python _tools/test_explicit_columns.py [--live]

背景 (§13.10/§13.11): 历史某条 DDL 执行路径把 SQL 引号统一加倍 ——
`DEFAULT ''` 变成 2 字节的 `''`、`DEFAULT 'active'` 变成带引号的 `'active'`,
波及 20 张表 74 列。凡**省略该列**的 INSERT 就会被写脏
(实测 lead_pool.delivered_at 81,287 行 / scoring_feedback.sys_verdict 22,776 行)。

本测试钉三件事:
  1. 那几个已知的"省略列"INSERT 现在**显式写**了 (源码断言, 防回退);
  2. `_init_db` 里有**全库自愈守卫** (扫 information_schema + 用应然值还原);
  3. (--live) 当前库里**没有任何列**仍处于污染形态 (不变量)。
"""

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PASS = 0
FAIL = 0


def ck(cond, label):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [OK] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label}")


def src(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_inserts_explicit():
    print("== INSERT 显式写 (不再依赖列默认值) ==")
    pm = src("vibedollar_v2/pipeline/product_match.py")
    pdm = src("vibedollar_v2/pipeline/post_driven_match.py")
    mcp = src("vibedollar_v2/mcp_server.py")
    met = src("vibedollar_v2/pipeline/metrics.py")
    ck("comment_id, delivered_at, sent_at" in pm,
       "product_match 帖级 INSERT 写了 delivered_at/sent_at")
    ck("kw_type, delivered_at, sent_at" in pm,
       "product_match 评论级 INSERT 写了 delivered_at/sent_at")
    ck("created_at, delivered_at, sent_at" in pdm,
       "post_driven_match INSERT 写了 delivered_at/sent_at")
    ck("body, post_id, outcome, marked_at, last_revisit" in mcp,
       "delivered_log INSERT 写了 outcome/marked_at/last_revisit")
    ck(mcp.count("sys_verdict, replied_at, reply") >= 1,
       "scoring_feedback INSERT (submitscore) 写了 sys_verdict/replied_at/reply")
    ck(met.count("sys_verdict, replied_at, reply") >= 1,
       "scoring_feedback INSERT (metrics 回灌) 写了同样三列")


def test_guard():
    print("== 全库默认值自愈守卫 ==")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("列默认值污染自愈" in mcp, "守卫存在 (启动时自愈)")
    ck("column_default LIKE '%''''%'" in mcp, "守卫用 information_schema 扫污染形态")
    ck("SET DEFAULT %s" in mcp, "守卫按应然值还原 (不是一律置空)")
    ck("_want = _inner[1:-1]" in mcp, "守卫的还原逻辑 = 剥掉被误加的那层引号")


def derivate(lit: str) -> str | None:
    """与守卫同款推导: 返回被污染的应然值; 正常默认值返回 None。"""
    if not lit:
        return None
    s = lit[:-6] if lit.endswith("::text") else lit
    inner = (s[1:-1].replace("''", "'")
             if s.startswith("'") and s.endswith("'") and len(s) >= 2 else s)
    if inner.startswith("'") and inner.endswith("'") and len(inner) >= 2:
        return inner[1:-1]
    return None


def test_derivation():
    print("== 推导逻辑 (单测) ==")
    ck(derivate("''::text") is None, "正确的空串默认 → 不动")
    ck(derivate("'active'::text") is None, "正常的 'active' 默认 → 不动")
    # ⚠️ 引号算术 (实测锚定, 极易写错): 污染的空默认值存的是 **6 个引号**的字面量
    #    `''''''::text` —— 它代表的**值**是 2 字节的 `''` (与生产数据 octet_length=2 吻合)。
    #    而 4 个引号 `''''::text` 是**合法的 1 字符值 `'`**, 不该被当成污染。
    ck(derivate("''''''::text") == "", "污染的 2 字节值 '' → 还原成空串")
    ck(derivate("''''::text") is None, "4 引号(合法 1 字符值) → 不动")
    ck(derivate("'''active'''::text") == "active", "污染的 'active' → 还原成 active")
    ck(derivate("'{}'::text") is None, "正常的 '{}' 默认 → 不动")


def live():
    print("== LIVE: 不变量 —— 库里不应再有污染列 ==")
    from vibedollar_v2.pipeline.db import db_conn
    c = db_conn()
    try:
        rows = c.execute(
            "SELECT table_name, column_name, column_default FROM information_schema.columns "
            "WHERE table_schema='public' AND column_default LIKE '%''''%'").fetchall()
        bad = []
        for r in rows:
            t, cn, cd = str(r[0]), str(r[1]), str(r[2] or "")
            if derivate(cd) is not None:
                bad.append(f"{t}.{cn}={cd}")
        ck(not bad, f"污染默认值列数 = {len(bad)} (须为 0){' ' + str(bad[:5]) if bad else ''}")
    finally:
        c.close()


def main():
    for t in (test_inserts_explicit, test_guard, test_derivation):
        t()
    if "--live" in sys.argv:
        live()
    print(f"\n{'=' * 46}\n  通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
