"""P6 vibe_sub_health 同一响应内 gap 自相矛盾 —— 守卫测试 (2026-09-19)。

背景 (证据: docs/e2e-product-flow-report-20260918.md §2.6 / P6):
  顶层 gap=false / gap_reason="ok" 与 assessment.status="shortfall" / gap=-15840
  **同时**返回 —— 前端读顶层认为"没缺口", 读 assessment 认为"缺 15840 条",
  同一工具两种结论。根因: 两个结论**语义不同却同名**:
    · 顶层 gap = 当前候选池够不够支撑今天的交付 (库存/日线口径);
    · assessment = 按当前供给速率, 本月还能不能交满承诺 (月承诺口径)。

owner 口径: 二者语义不同 —— 要么口径一致, 要么**显式命名两个作用域**
(例如 pool_gap / commitment_assessment) 并写清区别; **不允许同一响应给出
互相打脸的两个结论**。本实现走第二条 (两个问题都真实存在, 强行合一反而丢信号)。

覆盖:
  S1-S7  结构: pool_gap* 权威字段 + gap* 兼容别名 + gap_scope + commitment_assessment
         (含 scope) + scope_notes 写清区别 (含**逆测**: 任何顶层 gap-ish 结论都必须是
         pool 口径 —— 不许出现第三个没名字的结论)
  C1-C4  ★短交场景 (e2e 实测形态): 池够(pool_gap=False) + 承诺短交
         -> 两个结论**各自命名**, 不再互相打脸
  D1-D3  ★正常场景: 池够 + 承诺达标 -> 两者一致 (都无问题)

运行: export VIBEDOLLAR_PG_DSN="<临时库 DSN — 库名须含 test>"; python tests/test_sub_health_scopes.py
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DSN = os.environ.get("VIBEDOLLAR_PG_DSN", "")
KEY = "vibedollar_t_p6gap_01"
SUB = 990704
PID = 990804
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
PROD = "test-p6-gap"
STOCK_N = 205          # pro: line = 2*(3000//30) = 200 → 205 条今日入池 = 池够

# 顶层允许出现的 gap-ish 结论键 —— **全部是 pool 口径** (权威名 + 兼容别名)。
# 任何其它 gap-ish 顶层键 = 又冒出第三个没写作用域的结论 → 本测试红。
_POOL_SCOPE_KEYS = {
    "pool_gap", "pool_gap_reason", "pool_gap_missing", "pool_gap_detail",
    "gap", "gap_reason", "gap_missing", "gap_detail", "gap_scope",
}

_RESULTS: list = []


def check(name: str, cond: bool, detail: str = "") -> None:
    _RESULTS.append((bool(cond), name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def unnamed_gap_keys(data: dict) -> list:
    """顶层 gap-ish 键里**不在 pool 口径白名单**的 —— 可判伪的自相矛盾探测器。"""
    return sorted(k for k in data
                  if k.lower().startswith("gap") and k not in _POOL_SCOPE_KEYS)


def main() -> int:  # noqa: C901
    if not DSN:
        print("SKIP: VIBEDOLLAR_PG_DSN 未设置 (本地无 PG / 不误连生产)")
        return 0
    if "test" not in DSN.rsplit("/", 1)[-1]:
        print(f"REFUSE: 目标库名不含 'test' → 拒绝在非临时库上跑 ({DSN.rsplit('/',1)[-1]})")
        return 2
    os.environ["VIBEDOLLAR_PG_DSN"] = DSN
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

    import hashlib
    import vibedollar_v2.mcp_server as S

    def uh(u: str) -> str:
        return hashlib.md5(u.encode("utf-8")).hexdigest()

    conn = S._init_db()
    HDR = {"authorization": "Bearer " + KEY}
    S._RATE_TIER_CACHE.clear()
    S._RATE_HIST.clear()

    def cleanup():
        # product_keywords / product_sub_list 也要清 —— 它们的主键跨轮次残留会让
        # 夹具 INSERT 撞唯一键 (批量跑时暴露: 单跑 OK, 连跑 rc=1)。
        conn.execute("DELETE FROM product_keywords WHERE product_id=?", (PID,))
        conn.execute("DELETE FROM product_sub_list WHERE sub_id=?", (SUB,))
        conn.execute("DELETE FROM lead_pool WHERE api_key=? OR sub_id=?", (KEY, SUB))
        conn.execute("DELETE FROM product_subs WHERE api_key=? OR id=?", (KEY, SUB))
        conn.execute("DELETE FROM products WHERE product_id=? OR name=?", (PID, PROD))
        conn.execute("DELETE FROM usage_log WHERE api_key=?", (KEY,))
        conn.execute("DELETE FROM api_keys WHERE api_key=?", (KEY,))
        conn.commit()

    cleanup()
    conn.execute(
        "INSERT INTO api_keys (api_key, email, credit_usd, credit_cny, billing_currency, "
        "created_at, status, tier, account_kind, is_marketing) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (KEY, "t_p6gap@test.local", 0.0, 0.0, "usd", NOW, "active", "pro", "test", 0))
    conn.execute("INSERT INTO products (product_id, name, created_at) VALUES (?,?,?)",
                 (PID, PROD, NOW))
    conn.execute(
        "INSERT INTO product_subs (id, api_key, product, status, created_at, track_type, "
        "enable_competitor_kw, signal_min_weight, domain, product_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (SUB, KEY, PROD, "active", NOW, "outreach", 1, 25, "", PID))
    # 配置必须**齐全** —— 否则 setup_state 判 config_missing, 顶层 gap 恒 True/config_empty
    # 就盖住了"池够不够"这个口径, 测不到 P6 真正要断言的东西。
    conn.execute(
        "INSERT INTO product_keywords (product_id, kw, status, created_at, removed_at, kw_type) "
        "VALUES (?,?,?,?,?,?)", (PID, "market research", "active", NOW, "", "tail"))
    conn.execute(
        "INSERT INTO product_sub_list (sub_id, sub, added_at, source) VALUES (?,?,?,?)",
        (SUB, "testp6sub", NOW, "agent"))
    rows = []
    for i in range(STOCK_N):
        u = f"https://www.reddit.com/r/testp6sub/comments/p6q{i}/x/"
        rows.append((SUB, KEY, u, uh(u), f"p6 title {i}", f"p6 body {i}", "testp6sub", 0,
                     "候选（未预评分）", "unknown", "new", NOW, "market research",
                     "", "tail", "", ""))
    conn.executemany(
        "INSERT INTO lead_pool (sub_id, api_key, url, url_hash, title, body, subreddit, "
        "score, reason, intent, status, created_at, kw, comment_id, kw_type, "
        "delivered_at, sent_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()

    # ── C. ★短交场景 (e2e 实测形态: 池够 + 承诺短交) ───────────────────────
    print("== C ★短交场景 (池够, 承诺交不满) ==")
    S._RATE_HIST.clear()
    _h = S.vibe_sub_health(subscription_id=SUB, headers=HDR)
    _d = _h.get("data") or {}
    check("C1 响应成功", _h.get("ok") is True, str(_h)[:120])
    check("C2 ★池口径: pool_gap=False 且原因 ok (库存够领)",
          _d.get("pool_gap") is False and _d.get("pool_gap_reason") == "ok",
          f"pool_gap={_d.get('pool_gap')} reason={_d.get('pool_gap_reason')} "
          f"stock={_d.get('stock')} line={_d.get('line')} pooled_today={_d.get('pooled_today')}")
    _ca = _d.get("commitment_assessment") or {}
    check("C3 ★承诺口径: commitment_assessment 报短交 (与池口径不同问题)",
          _ca.get("status") == "shortfall" and int(_ca.get("gap") or 0) < 0,
          f"status={_ca.get('status')} gap={_ca.get('gap')}")
    check("C4 ★同一响应里两个结论**各自命名**, 不再互相打脸",
          _d.get("gap_scope") == "pool" and _ca.get("scope") == "commitment"
          and not unnamed_gap_keys(_d),
          f"gap_scope={_d.get('gap_scope')} ca.scope={_ca.get('scope')} "
          f"unnamed={unnamed_gap_keys(_d)}")
    _sn = str(_d.get("scope_notes") or "")
    check("C5 scope_notes 写清两者区别 (两个名字都出现)",
          "pool_gap" in _sn and "commitment_assessment" in _sn
          and "不是矛盾" in _sn, _sn[:120])

    # ── S. 结构/兼容 (同一响应上断言) ─────────────────────────────────────
    print("== S 结构: 权威名 + 兼容别名 ==")
    check("S1 pool_gap 是 gap 的权威名 (值相同)",
          _d.get("gap") == _d.get("pool_gap")
          and _d.get("gap_reason") == _d.get("pool_gap_reason"))
    check("S2 pool_gap_missing / pool_gap_detail 与旧名同值",
          _d.get("gap_missing") == _d.get("pool_gap_missing")
          and _d.get("gap_detail") == _d.get("pool_gap_detail"))
    check("S3 commitment_assessment 是 assessment 的权威名 (同一对象/同值)",
          _d.get("assessment") == _d.get("commitment_assessment"))
    check("S4 commitment_assessment 自带中文作用域标签",
          bool(_ca.get("scope_label_zh")), str(_ca.get("scope_label_zh"))[:80])
    check("S5 ★逆测: 顶层没有任何**没写作用域**的 gap-ish 结论",
          not unnamed_gap_keys(_d), str(unnamed_gap_keys(_d)))
    check("S6 P2 附带: lead_quality 随响应回传",
          "lead_quality" in _d, str(list(_d.keys())))

    # ── D. ★正常场景: 池够 + 承诺达标 ────────────────────────────────────
    print("== D ★正常场景 (池够 + 承诺已交满) ==")
    conn.execute(
        "INSERT INTO usage_log (api_key, tool, cost_usd, ts, leads_used) VALUES (?,?,?,?,?)",
        (KEY, "vibe_leads", 0.0, NOW, 30000))   # 本月已领 = 档位月含额度 → 剩余承诺 0
    conn.commit()
    S._RATE_HIST.clear()
    _h2 = (S.vibe_sub_health(subscription_id=SUB, headers=HDR).get("data") or {})
    _ca2 = _h2.get("commitment_assessment") or {}
    check("D1 池口径仍为无缺口", _h2.get("pool_gap") is False,
          str(_h2.get("pool_gap")))
    check("D2 ★承诺口径转为达标 (两个口径可以各自变化, 不是同一件事)",
          _ca2.get("status") == "committed_ok" and int(_ca2.get("gap") or -1) >= 0,
          f"status={_ca2.get('status')} gap={_ca2.get('gap')}")
    check("D3 正常场景同样不出现未命名结论", not unnamed_gap_keys(_h2),
          str(unnamed_gap_keys(_h2)))

    cleanup()
    conn.close()
    fails = [r for r in _RESULTS if not r[0]]
    print(f"\n=== {len(_RESULTS) - len(fails)}/{len(_RESULTS)} PASS ===")
    for _, name, detail in fails:
        print(f"FAILED: {name} {detail}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
