#!/usr/bin/env python3
"""缺口#1 守卫测试 (2026-09-19) —— `vibe_leads` 领取排序: 确定性 + 跨 sub 公平。

背景: 原排序 `ORDER BY score DESC`, new 候选 score 恒 0 → 无 tiebreak →
某些 subreddit 被整体沉底 (`docs/e2e-product-flow-report-20260918.md` §P9), 实测
够到 `r/Entrepreneur` 风格场景要多花 ~100 条领取。

本测试三层:
- **静态**: 响应带 `order_by`/`order_note`; 领取语句来自
  `lead_order.claim_sql` 单一真源; 轮转层的**基集含 status='sent'** (跨批稳定的
  关键, 见模块 docstring); 末键 = 主键 id; 旧裸排序已删。
- **动态**: 在内存 sqlite 上跑**与线上逐字节同源**的 `claim_sql` (只把 `btrim`
  注册成 UDF), 反复领取, 断言:
  · 6 sub × 8 条, limit=2 → 每个 sub 都在 3 批内领到 (旧排序第 21 批);
  · 目标 sub 被故意塞在最后 (物理序/字母序最末) → 仍第 3 批到 (逆测);
  · 插入物理序倒置 → 领取序列逐字节相同 (id 末键 = 全序, 可判伪);
  · `order_rows()` (响应复排) == SQL 顺序。
- **逆测**: 旧排序 / 任务书回退写法 `score DESC, sub, id` / 以及"只对可领行算
  轮转号"的幼稚写法 (积分每次领取前移) —— 三种都让目标 sub 在有限小批数内领不到,
  证明为什么最终选的是"在飞池轮转 + 公平领衔"。

真库 PG 端到端 (真实 `vibe_leads` + 事务回滚) 见远程脚本, 不在本文件。

跑法: `PYTHONIOENCODING=utf-8 python tests/test_lead_order_fairness.py`
"""
from __future__ import annotations

import pathlib
import sqlite3
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline import lead_order as lo  # noqa: E402

FAILS: list[str] = []
MCP = "vibedollar_v2/mcp_server.py"


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


# ───────────────────────── 便携 sqlite 装置 (跑线上同一份 SQL) ─────────────────────────
SCOPE = ("sub_id=? AND api_key=? AND " + lo.RANK_BASIS_SQL
         + " AND COALESCE(nondeliverable_reason,'')=''")
CLAIMABLE = "(status='new' OR (status='sent' AND claimed_by='web'))"
CLAIMABLE_P = ("(lead_pool.status='new' OR "
               "(lead_pool.status='sent' AND lead_pool.claimed_by='web'))")
CLAIM_SQL = lo.claim_sql(SCOPE, CLAIMABLE, CLAIMABLE_P)

# 逆测用: 只对"当前可领行"算轮转号 (名次随领取前移) + 任务书回退写法 + 修复前
NAIVE_SQL = (lo.RANK_COL_SQL + " ASC, score DESC, " + lo.SUB_KEY_SQL + " ASC, id ASC")
FALLBACK_SQL = "score DESC, " + lo.SUB_KEY_SQL + " ASC, id ASC"
OLD_SQL = "score DESC"

COLS = ("rowid INTEGER PRIMARY KEY, id INTEGER, sub_id INTEGER, api_key TEXT, "
        "subreddit TEXT, score INTEGER, status TEXT, claimed_by TEXT, sent_at TEXT, "
        "first_claimed_at TEXT, kw_type TEXT, nondeliverable_reason TEXT, url TEXT, "
        "title TEXT, body TEXT, reason TEXT, intent TEXT, created_at TEXT, kw TEXT, "
        "comment_id TEXT, post_utc INTEGER DEFAULT 0, "
        "track_type TEXT DEFAULT 'outreach'")
INS = ("INSERT INTO lead_pool (rowid,id,sub_id,api_key,subreddit,score,status,"
       "claimed_by,sent_at,first_claimed_at,kw_type,nondeliverable_reason,url,title,"
       "body,reason,intent,created_at,kw,comment_id) "
       "VALUES (?,?,?,?,?,?,'new','','','','tail','',?,?,'','','unknown','','','')")


def mkdb(rows, insert_order=None):
    """rows: [(id, subreddit, score)]。`rowid` = 物理插入序 (可独立于业务 id 倒置)。"""
    c = sqlite3.connect(":memory:")
    # PG 内置、sqlite 没有 → 注册同语义 UDF (row_number() OVER 原生支持)
    c.create_function("btrim", 1, lambda s: None if s is None else s.strip())
    c.execute("CREATE TABLE lead_pool (" + COLS + ")")
    by_id = {r[0]: r for r in rows}
    order = insert_order if insert_order is not None else [r[0] for r in rows]
    for phys, lid in enumerate(order, 1):
        r = by_id[lid]
        c.execute(INS, (phys, r[0], 1, "k", r[1], r[2], "u%d" % r[0], "t%d" % r[0]))
    return c


def claim_batches(db, limit, max_batches):
    """走线上同一份 claim_sql (含 UPDATE 标记 + RETURNING rr)。"""
    out = []
    for _ in range(max_batches):
        raw = db.execute(CLAIM_SQL, (1, "k", limit, "now", "agent", "now")).fetchall()
        if not raw:
            break
        # 与线上一致: RETURNING 不保证序 → 响应数组按同一口径复排
        out.append(lo.order_rows(list(raw)))
    return out


def sel_batches(db, order_sql, limit, max_batches):
    """对照装置: 只做"选可领行 → 标 sent", 用于跑旧/回退/幼稚排序。"""
    out = []
    for _ in range(max_batches):
        rows = db.execute(
            "SELECT id, subreddit, score FROM lead_pool "
            "WHERE sub_id=1 AND api_key='k' AND status='new' "
            "ORDER BY " + order_sql + " LIMIT ?", (limit,)).fetchall()
        if not rows:
            break
        db.executemany("UPDATE lead_pool SET status='sent' WHERE id=?",
                       [(r[0],) for r in rows])
        out.append(rows)
    return out


def first_batch_with(batches, sub, si):
    for i, b in enumerate(batches, 1):
        if any(r[si] == sub for r in b):
            return i
    return -1


def fixture(n_subs=6, per=8, target="z_target", scores=None):
    """n_subs 个 sub 各 per 条; 目标 sub 名排字母序最末 (id 也最大)。"""
    subs = [chr(ord("a") + i) + "_sub" for i in range(n_subs - 1)] + [target]
    rows, lid = [], 1
    for s in subs:
        for _ in range(per):
            sc = scores[s].pop(0) if (scores and scores.get(s)) else 0
            rows.append((lid, s, sc))
            lid += 1
    return rows


# ───────────────────────── 1. 静态 ─────────────────────────
def t_static():
    print("== 静态: 单一真源 + 响应口径 + 关键不变量 ==")
    s = src(MCP)
    ck("from vibedollar_v2.pipeline import lead_order as _lo" in s,
       "S1 vibe_leads 引用 lead_order 单一真源")
    ck("_lo.claim_sql(" in s, "S2 领取语句来自 claim_sql()")
    ck("ORDER BY score DESC LIMIT" not in s,
       "S3 逆测: 旧的无 tiebreak 裸排序已删")
    ck('"order_by"' in s and '"order_note"' in s,
       "S4 响应暴露 order_by / order_note")
    ck("row_number() OVER (PARTITION BY" in lo.RANK_COL_SQL,
       "S5 轮转层用窗口函数 (跨 sub 公平)")
    ck(lo.LEAD_ORDER_SQL.rstrip().endswith("id ASC"),
       "S6 排序末键 = id ASC (全序, 可判伪)")
    ck(lo.ORDER_KEYS and lo.ORDER_KEYS[-1]["key"] == "id",
       "S7 order_by_keys 末键 = id")
    ck(all(k.get("why") for k in lo.ORDER_KEYS), "S8 每一层都有 why (可解释)")
    ck("'sent'" in lo.RANK_BASIS_SQL,
       "S9 轮转基集含 sent (跨批稳定的关键不变量; 去掉它会退化)"
       )
    ck("status IN ('new','sent')" in CLAIM_SQL and "row_number() OVER" in CLAIM_SQL,
       "S10 claim_sql 文本确实含在飞池基集 + 轮转")


# ───────────────────────── 2. 动态: 公平 + 确定性 ─────────────────────────
def t_fairness():
    print("== 动态: 小 limit 连续领取, 每个 sub 有限批内领到 ==")
    rows = fixture(6, 8)
    b_new = claim_batches(mkdb(rows), 2, 40)
    ck(len(b_new) == 24, "F1 全池可领尽 (6×8/limit2=24 批)", len(b_new))
    firsts = {r[1]: first_batch_with(b_new, r[1], 4) for r in rows}
    ck(all(v > 0 for v in firsts.values()), "F2 每个 sub 都能领到 (无饿死)", firsts)
    ck(max(firsts.values()) <= 3,
       "F3 每个 sub 的首个候选都落在前 ceil(6/2)=3 批内", max(firsts.values()))
    ck(firsts["z_target"] == 3, "F4 末位 sub 第 3 批即到 (旧排序第 21 批)",
       firsts["z_target"])
    # 领尽后不重复 (每 id 至多领一次)
    ids = [r[0] for b in b_new for r in b]
    ck(len(ids) == len(set(ids)) == 48, "F5 48 条不重不漏", (len(ids), len(set(ids))))


def t_starvation_counter():
    print("== 逆测: 三种错误写法都让目标 sub 饿死 ==")
    rows = fixture(6, 8)   # score 全 0 = 线上真实状态
    got = {}
    got["old(score DESC)"] = first_batch_with(sel_batches(mkdb(rows), OLD_SQL, 2, 40),
                                              "z_target", 1)
    got["fallback(score DESC,sub,id)"] = first_batch_with(
        sel_batches(mkdb(rows), FALLBACK_SQL, 2, 40), "z_target", 1)
    got["naive(rank over claimable only)"] = first_batch_with(
        sel_batches(mkdb(rows), NAIVE_SQL, 2, 40), "z_target", 1)
    new = first_batch_with(claim_batches(mkdb(rows), 2, 40), "z_target", 4)
    for k, v in got.items():
        ck(v > 10, "R1 %s: z_target 第 %d 批才到 (>10 = 饿死)" % (k, v), v)
    ck(new == 3, "R2 本排序: z_target 第 3 批即到", new)
    ck(all(v > new for v in got.values()), "R3 三种错误写法都严格差于本排序", got)


def t_high_score_no_starve():
    print("== 逆测: 独占高分的 sub 不能饿死别人 ==")
    # a_sub 8 条高分 (90..83), z_target 4 条 0 分且 id 最大
    rows = fixture(2, 8, scores={"a_sub": list(range(90, 82, -1))})
    rows = [r for r in rows if r[1] != "z_target" or r[0] <= 44] or rows
    b_new = claim_batches(mkdb(rows), 2, 20)
    ck(first_batch_with(b_new, "z_target", 4) == 1,
       "R4 本排序: 高分 sub 存在时 z_target 第 1 批就出现",
       first_batch_with(b_new, "z_target", 4))
    for name, o in (("score DESC", OLD_SQL), ("score DESC,sub,id", FALLBACK_SQL)):
        v = first_batch_with(sel_batches(mkdb(rows), o, 2, 20), "z_target", 1)
        ck(v > 3, "R5 逆测 %s: z_target 被高分挤到第 %d 批 (>3)" % (name, v), v)


def t_determinism():
    print("== 动态: 物理序无关 + 同参数顺序一致 ==")
    rows = fixture(5, 6)
    ids = [r[0] for r in rows]
    a = claim_batches(mkdb(rows, insert_order=ids), 5, 20)
    b = claim_batches(mkdb(rows, insert_order=list(reversed(ids))), 5, 20)
    ck([[r[0] for r in x] for x in a] == [[r[0] for r in x] for x in b],
       "D1 插入物理序倒置 → 领取序列逐字节相同")
    c = claim_batches(mkdb(rows), 5, 20)
    ck(a == c, "D2 同参数两次调用顺序一致 (逐行相等, 可判伪)")
    # D4: RETURNING 的**原始**序随物理序变 (PG/sqlite 都不保证) → 响应必须复排
    _p = (1, "k", 5, "now", "agent", "now")
    raw_a = [r[0] for r in mkdb(rows, insert_order=ids).execute(CLAIM_SQL, _p).fetchall()]
    raw_b = [r[0] for r in mkdb(rows, insert_order=list(reversed(ids))).execute(CLAIM_SQL, _p).fetchall()]
    ck(raw_a != raw_b, "D4 RETURNING 原始序随物理序变 (故 order_rows 复排是必须的)")
    # 逆测: 旧排序随物理序变化 → 无法判伪
    a2 = sel_batches(mkdb(rows, insert_order=ids), OLD_SQL, 5, 20)
    b2 = sel_batches(mkdb(rows, insert_order=list(reversed(ids))), OLD_SQL, 5, 20)
    ck(a2 != b2, "D3 逆测: 旧排序随物理序变化 (证明它确实无确定 tiebreak)")


# ───────────────────────── 3. 动态: 响应数组顺序复排 ─────────────────────────
def t_order_rows_parity():
    print("== 动态: order_rows() 复排 == SQL 顺序 (RETURNING 不保证序) ==")
    rows = fixture(4, 6)
    for limit in (1, 5, 7, 24, 30):
        db = mkdb(rows)
        sql_order = [r[0] for r in db.execute(
            "SELECT id, subreddit, score, " + lo.RANK_COL_SQL + " AS rr FROM lead_pool "
            "WHERE sub_id=1 AND api_key='k' AND status='new' "
            "ORDER BY " + lo.LEAD_ORDER_SQL + " LIMIT ?", (limit,)).fetchall()]
        batch = claim_batches(db, limit, 1)
        got = [r[0] for r in lo.order_rows(list(reversed(batch[0])))] if batch else []
        ck(got == sql_order, "O1 limit=%d 复排 == SQL 序" % limit, (got, sql_order))
    ck(lo.order_rows([]) == [], "O2 空列表安全")
    ck(lo.RANK_IDX == 13 and len(lo.RETURNING_COLUMNS.split(",")) >= 14,
       "O3 RETURNING 带 rr (第 14 列), 复排用全局轮转号")


# ───────────────── 4. 新鲜层 (2026-09-24 owner: "10 分钟抢占新鲜创口") ─────────────────
# 背景: 交付的线索 p50 帖龄 14.6 天 (≤10 分钟 0 条), 而数据源只要 0.3 分钟就到手 ——
#   真凶是"轮转号按 id 升序 = sub 内 FIFO", 池子里历史回填帖把新帖埋在几千条后面。
# 修法: 轮转号 = sub 内"新鲜优先 + id 稳定序"; 跨 sub 公平不变 (每轮每 sub 仍各取一条)。
FRESH_CUT = 1700000000            # 固定 cutoff (可判伪)
FRESH_SQL = lo.claim_sql(SCOPE, CLAIMABLE, CLAIMABLE_P, fresh_cutoff=FRESH_CUT)


def _mk_fresh(rows, fresh_ids):
    db = mkdb(rows)
    for i in fresh_ids:
        db.execute("UPDATE lead_pool SET post_utc=? WHERE id=?", (FRESH_CUT + 60, i))
    return db


def _claim1(db, sql, limit=1):
    raw = db.execute(sql, (1, "k", limit, "now", "agent", "now")).fetchall()
    return [r[0] for r in lo.order_rows(list(raw))]


def t_fresh_layer():
    print("== 新鲜层: 同 sub 内新鲜优先, 跨 sub 公平不变 ==")
    rows = [(1, "Alpha", 0), (2, "Alpha", 0), (3, "Alpha", 0)]
    ck(_claim1(mkdb(rows), CLAIM_SQL) == [1],
       "F0 无 cutoff = 旧行为: FIFO 先出最老的 (逆测, 保证兼容)")
    ck(_claim1(_mk_fresh(rows, [3]), FRESH_SQL) == [3],
       "F1 同 sub 内**新鲜帖优先** (id=3 而不是最老的 id=1)")
    # 跨 sub 公平: Alpha 有新鲜帖, 但每轮每个 sub 仍各出 1 条
    rows2 = [(1, "Alpha", 0), (2, "Alpha", 0), (3, "Alpha", 0),
             (4, "Beta", 0), (5, "Beta", 0), (6, "Gamma", 0)]
    got = set(_claim1(_mk_fresh(rows2, [3]), FRESH_SQL, limit=3))
    ck(got == {3, 4, 6}, "F2 新鲜层不破坏跨 sub 公平 (一批 3 条 = Alpha 的新鲜帖 + Beta/Gamma 各 1)", got)
    # 新鲜帖耗尽后回落 FIFO
    db = _mk_fresh(rows2, [3])
    _claim1(db, FRESH_SQL, limit=3)
    got2 = set(_claim1(db, FRESH_SQL, limit=3))
    ck(got2 == {1, 2, 5}, "F3 新鲜帖领完后按原轮转继续 (不因为新鲜层改变老帖顺序)", got2)
    ck(lo.fresh_cutoff(now=FRESH_CUT + lo.FRESH_WINDOW_SEC, window=lo.FRESH_WINDOW_SEC) == FRESH_CUT,
       "F4 fresh_cutoff = now - 窗口 (口径可判伪)")
    ck("post_utc" not in lo.RETURNING_COLUMNS,
       "F5 新鲜层不靠新增 RETURNING 列 —— 新鲜度编码在 rr 里 (2026-09-24 自伤事故的教训)")
    ck(lo.fresh_rank_sql(None) == "1" and "CASE WHEN" in lo.fresh_rank_sql(FRESH_CUT),
       "F6 无 cutoff 时新鲜层退化为常量 1 (纯 id 序)")
    sc = src("vibedollar_v2/v3_scheduler.py")
    ck("def run_fresh_post_subs(" in sc and "FRESH_TRIGGER_WINDOW_SEC" in sc
       and 'run_log.log("fresh_post"' in sc,
       "F7 新帖即时匹配腿在役 (每 60s 检查, 有界 + 冷却)")
    pm = src("vibedollar_v2/pipeline/product_match.py")
    ck("post_utc" in pm and 'int(p.get("created_utc") or 0)' in pm,
       "F8 入池时写发帖时间 (新鲜层的依据)")
    mcp = src(MCP)
    ck('"post_utc" not in cols' in mcp and "fresh_cutoff=_lo.fresh_cutoff()" in mcp,
       "F9 老库补列 + 领取时传新鲜窗口 (单一真源在 lead_order)")


# ───────────── 5. RETURNING 列数 == 消费者解包元数 (2026-09-24 自伤事故) ─────────────
# 事故: lead_order 的 RETURNING 末尾加了一列 (post_utc, 只为调试), 而 mcp_server.vibe_leads 的
#   解包元数是**写死的 14** → 线上每次领取都 ValueError (too many values to unpack), 客户拉不到
#   线索约 1 小时才被发现 (同期"最后一条 leads 记账"停在事故前)。
# 教训: 这两处是一个**跨文件契约**, 只改一边必炸, 而原有的守卫只检查了"源串里有 post_utc"
#   (那正是我写错的那版) —— 所以补一条静态比对元数的守卫。
def _count_cols(sql: str) -> int:
    """数顶层逗号 + 1 —— **括号内的逗号不算** (COALESCE(a, b) 是一个表达式, 不是两列)。

    2026-09-24 踩过: 用朴素的 split(",") 数, 一旦表达式里有函数参数逗号就多数一列, 守卫自己误报。
    """
    depth, n = 0, 1
    for ch in sql:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            n += 1
    return n


def t_returning_contract():
    print("== RETURNING 列数 == vibe_leads 解包元数 ==")
    n_cols = _count_cols(lo.RETURNING_COLUMNS)
    mcp = src(MCP)
    import re as _re
    # 解包形如: for (lid, url, title, body, subreddit, score, reason, intent, created,\n
    #               kw, comment_id, kw_type, _fca0, _rr) in leads:
    m = _re.search(r"for \(([^)]*)\) in leads:", mcp)
    n_unpack = len([x for x in m.group(1).replace("\n", " ").split(",") if x.strip()]) if m else -1
    ck(m is not None, "R1 找到 vibe_leads 的解包元组")
    ck(n_cols == n_unpack,
       "R2 RETURNING 列数 (%d) == vibe_leads 解包元数 (%d) —— 改一边必须同时改另一边"
       % (n_cols, n_unpack))
    ck(n_cols == lo.RANK_IDX + 2 and lo.TRACK_IDX == lo.RANK_IDX + 1
       and "track_type" in lo.RETURNING_COLUMNS,
       "R3 rr 在第 %d 位, track_type 紧随其后 (第 %d 位) —— 追加列必须同步改解包 (R2 拦)"
       % (lo.RANK_IDX, lo.TRACK_IDX))


def main():
    for fn in (t_static, t_fairness, t_starvation_counter, t_high_score_no_starve,
               t_determinism, t_order_rows_parity, t_fresh_layer, t_returning_contract):
        fn()
    print()
    if FAILS:
        print("FAILED %d:" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
