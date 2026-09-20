#!/usr/bin/env python3
"""未判定超时释放 + 未判定闸门 —— 守卫测试 (2026-09-19, owner §b3)。

**纯 sqlite 装置, 零 PG / 零网络 / 零外部依赖** —— 跑的是**线上同一份**代码:
  · 释放语句: pipeline/lead_release.py::release_stale (vibe_leads 懒释放、
    v3_scheduler 10min 兜底、scripts/release_unjudged_leads 三处共用);
  · 领取语句: pipeline/lead_order.py::claim_sql (线上 vibe_leads 的唯一真源) ——
    用它做"释放后再次领取**不计费**"的**端到端**证明 (不是读注释)。

覆盖 owner 点名的三条:
  ① 到期自动释放的时间边界 + 逆测 (差分对照, 防"永远绿");
  ② 上限触发与文案 (unjudged_gate 纯函数 + mcp_server 的接线静态断言);
  ③ pending 计数与名额判定一致 (同一入参 / 同一真源 / 无"计数 0 却仍被卡")。

运行: python tests/test_lead_release.py    (本地/CI 均可, 无需任何服务)
"""
from __future__ import annotations

import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline import lead_order as lo          # noqa: E402
from vibedollar_v2.pipeline import lead_release as lr        # noqa: E402

TS_FMT = "%Y-%m-%d %H:%M:%S"
NOW = time.time()

_R: list[tuple[bool, str, str]] = []


def check(name: str, cond, detail: str = "") -> bool:
    ok = bool(cond)
    _R.append((ok, name, str(detail)))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    return ok


def ts(hours_ago: float) -> str:
    return time.strftime(TS_FMT, time.localtime(NOW - hours_ago * 3600))


# ───────────────────────── sqlite 装置 ─────────────────────────
COLS = ("rowid INTEGER PRIMARY KEY, id INTEGER, sub_id INTEGER, api_key TEXT, "
        "url TEXT, title TEXT, body TEXT, subreddit TEXT, score INTEGER, "
        "reason TEXT, intent TEXT, status TEXT, claimed_by TEXT, sent_at TEXT, "
        "first_claimed_at TEXT, created_at TEXT, kw TEXT, comment_id TEXT, "
        "kw_type TEXT, nondeliverable_reason TEXT, url_hash TEXT, "
        "delivered_at TEXT DEFAULT ''")


def mkdb() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.create_function("btrim", 1, lambda s: None if s is None else s.strip())
    c.execute("CREATE TABLE lead_pool (" + COLS + ")")
    return c


def add(c, lid, *, status, claimed_by="", sent_h=1.0, fca_h=None, sub=1,
        key="k", nd="", created_h=None):
    fca = "" if fca_h is None else ts(fca_h)
    sent = ts(sent_h) if status in ("sent",) else ""
    cre = ts(created_h if created_h is not None else 100.0)
    c.execute("INSERT INTO lead_pool (rowid,id,sub_id,api_key,url,title,body,"
              "subreddit,score,reason,intent,status,claimed_by,sent_at,"
              "first_claimed_at,created_at,kw,comment_id,kw_type,"
              "nondeliverable_reason,url_hash) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (lid, lid, sub, key, f"u{lid}", f"t{lid}", "", "r/test", 0, "",
               "unknown", status, claimed_by, sent, fca, cre, "kw", "", "tail",
               nd, f"h{lid}"))


def row(c, lid) -> tuple:
    """(status, claimed_by, sent_at, first_claimed_at, delivered_at)"""
    return c.execute("SELECT status, claimed_by, sent_at, first_claimed_at, "
                     "COALESCE(delivered_at,'') FROM lead_pool WHERE id=?",
                     (lid,)).fetchone()


# 线上 vibe_leads 的 pending 计数口径 (逐字复制; G8d + NONDELIVERABLE_FILTER)。
PENDING_SQL = ("SELECT COALESCE(claimed_by,'agent'), COUNT(*) FROM lead_pool "
               "WHERE sub_id=? AND api_key=? AND status='sent' "
               "AND COALESCE(nondeliverable_reason,'')='' GROUP BY 1")


def pending_agent(c, sub=1, key="k") -> int:
    """与 mcp_server.pending_counts 同口径的 agent 未判定数。"""
    n = 0
    for who, cnt in c.execute(PENDING_SQL, (sub, key)).fetchall():
        if str(who or "agent") != "web":
            n += int(cnt or 0)
    return n


# 线上 vibe_leads (source='agent', 额度充足) 的领取谓词 —— 与 lead_order 同源。
CLAIM_SCOPE = ("sub_id=? AND api_key=? AND " + lo.RANK_BASIS_SQL +
               " AND COALESCE(nondeliverable_reason,'')=''")
CLAIMABLE = "(status='new' OR (status='sent' AND claimed_by='web'))"
CLAIMABLE_P = ("(lead_pool.status='new' OR "
               "(lead_pool.status='sent' AND lead_pool.claimed_by='web'))")
CLAIM_SQL = lo.claim_sql(CLAIM_SCOPE, CLAIMABLE, CLAIMABLE_P)


def claim(c, n=10, sub=1, key="k", src="agent", now_ts=None):
    """跑线上同一份领取 SQL; 返回 (行, n_bill)。n_bill 口径 = fca0 为空的行数。"""
    nt = now_ts or time.strftime(TS_FMT, time.localtime(NOW))
    rows = c.execute(CLAIM_SQL, (sub, key, n, nt, src, nt)).fetchall()
    rows = lo.order_rows(list(rows))
    n_bill = sum(1 for r in rows if not r[12])   # 第 12 列 = first_claimed_at 旧值
    return rows, n_bill


# ───────────────────────────── 用例 ─────────────────────────────
def t1_boundary() -> None:
    print("T1 到期自动释放: 时间边界 (24h)")
    c = mkdb()
    add(c, 1, status="sent", claimed_by="agent", sent_h=25.0, fca_h=25.0)   # 超期
    add(c, 2, status="sent", claimed_by="agent", sent_h=23.0, fca_h=23.0)   # 未超期
    r = lr.release_stale(c, hours=24, now=ts(0), audit=False)
    check("T1.1 只释放超期那 1 条", r["released"] == 1, f"released={r['released']}")
    check("T1.2 25h 行 → new", row(c, 1)[0] == "new")
    check("T1.3 23h 行仍 sent", row(c, 2)[0] == "sent")
    check("T1.4 释放只扫 1 条 (scanned)", r["scanned"] == 1, f"scanned={r['scanned']}")
    check("T1.5 边界时间戳 = now-24h", r["cutoff"] == ts(24), r["cutoff"])
    # 逆测 (差分对照): 阈值挪到 26h → 25h 那条**不该**被释放 (证明断言真的在测边界)
    c2 = mkdb()
    add(c2, 1, status="sent", claimed_by="agent", sent_h=25.0, fca_h=25.0)
    r2 = lr.release_stale(c2, hours=26, now=ts(0), audit=False)
    check("T1.6 逆测: 阈值 26h → 25h 行不动", r2["released"] == 0 and row(c2, 1)[0] == "sent",
          f"released={r2['released']}")
    check("T1.7 逆测: 阈值 0 = 不限年龄 (全放)",
          lr.release_stale(c2, hours=0, now=ts(0), audit=False)["released"] == 1)
    c.close(); c2.close()


def t2_web_exempt() -> None:
    print("T2 web 人工待判: 永不自动释放 (§13)")
    c = mkdb()
    add(c, 1, status="sent", claimed_by="web", sent_h=500.0, fca_h=500.0)
    add(c, 2, status="sent", claimed_by="agent", sent_h=500.0, fca_h=500.0)
    r = lr.release_stale(c, hours=24, now=ts(0), audit=False)
    check("T2.1 web 行未被释放", row(c, 1)[0] == "sent")
    check("T2.2 agent 行被释放", row(c, 2)[0] == "new")
    check("T2.3 计数 = 1 (只 agent)", r["released"] == 1)
    # 显式打开 include-web 才动它 (危险开关)
    r2 = lr.release_stale(c, hours=24, now=ts(0), audit=False, only_agent=False)
    check("T2.4 --include-web 时才释放 web 行", row(c, 1)[0] == "new" and r2["released"] == 1)
    c.close()


def t3_no_double_billing() -> None:
    print("T3 ★ 不重复计费: 释放 → 再领取 → n_bill 必须为 0")
    c = mkdb()
    add(c, 1, status="sent", claimed_by="agent", sent_h=30.0, fca_h=30.0)
    add(c, 2, status="sent", claimed_by="agent", sent_h=30.0, fca_h=30.0)
    _rows0, nb0 = claim(c, n=10)          # 首次首领 (此处 fca 已置, 模拟"曾计费")
    check("T3.0 前置: 已计费行 fca 非空", bool(row(c, 1)[3]))
    lr.release_stale(c, hours=24, now=ts(0), audit=False)
    check("T3.1 释放保留 first_claimed_at (计费点)", bool(row(c, 1)[3]), row(c, 1)[3])
    check("T3.2 释放清掉 sent_at/claimed_by", row(c, 1)[1] == "" and row(c, 1)[2] == "")
    rows, nb = claim(c, n=10)
    check("T3.3 回池后能被重新领取", len(rows) == 2, f"rows={len(rows)}")
    check("T3.4 ★ 重领不计费 (n_bill=0)", nb == 0, f"n_bill={nb}")
    check("T3.5 重领行的 fca0 非空 (计费判定用的旧值)", all(r[12] for r in rows))
    # 逆测: 一条**从未计费**的新候选必须照常计费 (证明 n_bill 口径没被写死成 0)
    add(c, 3, status="new", created_h=1.0)
    rows2, nb2 = claim(c, n=10)
    check("T3.6 逆测: 全新候选仍计费 (n_bill=1)", nb2 == 1, f"n_bill={nb2}")
    c.close()


def t4_expired_target() -> None:
    print("T4 target=expired (终态兜底, 既有 7d 语义)")
    c = mkdb()
    add(c, 1, status="sent", claimed_by="agent", sent_h=30.0, fca_h=30.0)
    r = lr.release_stale(c, hours=24, now=ts(0), target="expired", audit=False)
    st = row(c, 1)
    check("T4.1 → expired", st[0] == "expired")
    check("T4.2 delivered_at 写入过期时刻", st[4] == ts(0), str(st[4]))
    check("T4.3 first_claimed_at 仍保留", bool(st[3]))
    check("T4.4 released=1", r["released"] == 1)
    c.close()


def t5_scope_and_dry_run() -> None:
    print("T5 作用域 (sub_id/api_key) + dry-run 不写")
    c = mkdb()
    add(c, 1, status="sent", claimed_by="agent", sent_h=30.0, fca_h=30.0, sub=1, key="a")
    add(c, 2, status="sent", claimed_by="agent", sent_h=30.0, fca_h=30.0, sub=2, key="a")
    add(c, 3, status="sent", claimed_by="agent", sent_h=30.0, fca_h=30.0, sub=1, key="b")
    d = lr.release_stale(c, hours=24, now=ts(0), sub_id=1, api_key="a",
                         dry_run=True, audit=False)
    check("T5.1 dry-run 报告可释放 1 条", d["scanned"] == 1 and d["released"] == 0)
    check("T5.2 dry-run 不写库", row(c, 1)[0] == "sent")
    r = lr.release_stale(c, hours=24, now=ts(0), sub_id=1, api_key="a", audit=False)
    check("T5.3 作用域精确 (只动 sub1/key a)", r["released"] == 1 and row(c, 1)[0] == "new"
          and row(c, 2)[0] == "sent" and row(c, 3)[0] == "sent")
    r2 = lr.release_stale(c, hours=24, now=ts(0), audit=False)
    check("T5.4 无作用域 = 全库剩余 2 条", r2["released"] == 2, f"released={r2['released']}")
    c.close()


def t6_gate() -> None:
    print("T6 未判定闸门: 上限触发 + 文案 (纯函数)")
    g0 = lr.unjudged_gate(0, limit=50, warn_ratio_v=0.8, release_h=24)
    check("T6.1 0 条 → ok", g0["level"] == "ok" and not g0["blocked"])
    g39 = lr.unjudged_gate(39, limit=50, warn_ratio_v=0.8, release_h=24)
    check("T6.2 39/50 → ok (未到 80%)", g39["level"] == "ok", g39["level"])
    g40 = lr.unjudged_gate(40, limit=50, warn_ratio_v=0.8, release_h=24)
    check("T6.3 40/50 → warn (恰好 80%)", g40["level"] == "warn")
    check("T6.4 warn 文案含计数与上限", "40" in g40["warning"] and "50" in g40["warning"],
          g40["warning"][:60])
    check("T6.5 warn 文案给自动释放出路", "自动" in g40["warning"])
    g49 = lr.unjudged_gate(49, limit=50, warn_ratio_v=0.8, release_h=24)
    check("T6.6 49/50 → 剩 1 条额度", g49["remaining"] == 1 and not g49["blocked"])
    g50 = lr.unjudged_gate(50, limit=50, warn_ratio_v=0.8, release_h=24)
    check("T6.7 50/50 → blocked (边界含等号)", g50["blocked"] and g50["level"] == "blocked")
    check("T6.8 blocked 带结构化 code", g50["code"] == "unjudged_limit", g50["code"])
    check("T6.9 blocked 给 how_to_unlock 指引", len(g50["how_to_unlock"]) >= 3,
          f"{len(g50['how_to_unlock'])} 条")
    check("T6.10 how_to_unlock 提到判定与自动释放",
          any("vibe_submit_score" in x for x in g50["how_to_unlock"]) and
          any("自动" in x for x in g50["how_to_unlock"]))
    check("T6.11 逆测: 51 条仍 blocked (不因超一格漏判)", lr.unjudged_gate(51, limit=50)["blocked"])
    check("T6.12 逆测: 阈值可配置 (limit=5, 5 条即 blocked)",
          lr.unjudged_gate(5, limit=5)["blocked"] and
          not lr.unjudged_gate(4, limit=5)["blocked"])
    # 关闭自动释放时文案必须变 (不能承诺一个不会发生的兜底)
    g_off = lr.unjudged_gate(50, limit=50, release_h=0)
    check("T6.13 release_h=0 → 文案不再承诺自动释放",
          "关闭" in g_off["release_note"], g_off["release_note"][:50])


def t7_count_gate_consistency() -> None:
    print("T7 pending 计数 与 名额判定 一致 (owner §b3-③)")
    c = mkdb()
    add(c, 1, status="sent", claimed_by="agent", sent_h=30.0, fca_h=30.0)
    add(c, 2, status="sent", claimed_by="agent", sent_h=30.0, fca_h=30.0)
    add(c, 3, status="sent", claimed_by="web", sent_h=30.0, fca_h=30.0)
    add(c, 4, status="sent", claimed_by="agent", sent_h=30.0, fca_h=30.0,
        nd="nondeliverable_bot_author")   # 读侧排除 → 不该计数
    n = pending_agent(c)
    check("T7.1 计数=2 (web 不计, 不可交付不计)", n == 2, f"n={n}")
    g = lr.unjudged_gate(n, limit=2, warn_ratio_v=0.8)
    check("T7.2 计数达到上限 → 闸门 blocked (同入参)", g["blocked"])
    f = lr.gate_fields(g, agent=n, web=1)
    check("T7.3 unjudged_count == 闸门入参", f["unjudged_count"] == g["used"] == n)
    check("T7.4 unjudged_limit == 判定阈值", f["unjudged_limit"] == g["limit"])
    check("T7.5 blocked ⇔ count >= limit (无中间态)",
          g["blocked"] == (f["unjudged_count"] >= f["unjudged_limit"]))
    # 释放后计数必须同步归零 —— 不允许"计数说 0 却仍被卡"
    lr.release_stale(c, hours=24, now=ts(0), audit=False)
    n2 = pending_agent(c)
    check("T7.6 释放后计数归零", n2 == 0, f"n={n2}")
    check("T7.7 释放后闸门同步解锁", not lr.unjudged_gate(n2, limit=2)["blocked"])
    # 释放后仅剩 web 那一条 sent (不可交付标记行也一并移出 sent —— 它本就不计入
    # 闸门, 但留在 sent 会污染"已领取未判定"库存口径)。
    sent_left = c.execute("SELECT id, claimed_by FROM lead_pool "
                          "WHERE status='sent'").fetchall()
    check("T7.8 释放后仅剩 web 行仍 sent (未被误放)",
          pending_agent(c) == 0 and sent_left == [(3, "web")], str(sent_left))
    check("T7.9 不可交付标记行也移出 sent (不阻塞库存口径)",
          row(c, 4)[0] == "new")
    c.close()


def t8_static_wiring() -> None:
    print("T8 静态接线断言 (mcp_server 必须用同一真源, 不许回退成硬编码)")
    src = (ROOT / "vibedollar_v2" / "mcp_server.py").read_text(encoding="utf-8")
    check("T8.1 闸门入参 = pending_counts 的 agent 口径",
          "_gate = _lr.unjudged_gate(pending_n)" in src)
    check("T8.2 锁分支由闸门驱动", "elif _gate[\"blocked\"]:" in src)
    check("T8.3 本批预算 = 闸门剩余",
          "fetch_n = min(fetch_n, _gate[\"remaining\"])" in src)
    check("T8.4 领取路径的未判定清单也用闸门上限", "_gate[\"limit\"])).fetchall()" in src)
    check("T8.5 不再存在 `>= PENDING_LOCK` 的硬编码比较",
          ">= PENDING_LOCK" not in src and "PENDING_LOCK - pending_n" not in src)
    check("T8.6 领取路径先释放再计数 (杜绝 计数0却卡)",
          src.index("_lr.release_stale(") < src.index("_pc = pending_counts(conn, subscription_id, key)"))
    check("T8.7 超限响应带结构化 code/error/hint",
          '"code": _gate["code"] or "unjudged_limit"' in src and
          '"hint": (' in src)
    # 2026-09-2x: 判据从字面 "**_gf}" 改成**意图** —— 直展 _gf 的分支 >=3,
    # 且"没货/缺配置"分支仍展开共享的 _pend_keys (它内含 _gf)。
    # (本次在那里追加了 progress 键, 字面断言会误报; 意图没变。)
    check("T8.8 所有分支都展开未判定字段 (_gf/_pend_keys)",
          src.count("**_gf") >= 3 and "**_pend_keys," in src)
    sched = (ROOT / "vibedollar_v2" / "v3_scheduler.py").read_text(encoding="utf-8")
    check("T8.9 调度器有 10min 兜底释放",
          "release_stale_standalone(" in sched and "RELEASE_INTERVAL = 600" in sched)


def main() -> int:
    for fn in (t1_boundary, t2_web_exempt, t3_no_double_billing, t4_expired_target,
               t5_scope_and_dry_run, t6_gate, t7_count_gate_consistency,
               t8_static_wiring):
        fn()
    bad = [r for r in _R if not r[0]]
    print(f"\n{len(_R) - len(bad)}/{len(_R)} PASS" + (f" — {len(bad)} FAIL" if bad else ""))
    for _, n, d in bad:
        print(f"  FAIL: {n} — {d}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
