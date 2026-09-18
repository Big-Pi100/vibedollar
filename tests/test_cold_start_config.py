"""P1 冷启动静默空转 + 文案误导 —— 守卫测试 (2026-09-18, PG 集成)。

背景 (证据: e2e-product-flow-report-20260918.md §4 / P1):
  新订阅在集齐"关键词词表 + sub 清单"之前**永远不会**产生候选 ——
  `pipeline/product_match.run_product_pipeline` 的两道闸门 (sub 清单空 /
  词表空) 直接跳过本轮, 而三个面向用户的入口 (vibe_subscribe 文案 /
  vibe_leads source_status=waiting / vibe_sub_health gap_reason=stock_low)
  全都在说"正在搜索" → 客户等一个永不到来的结果。

本测试把"三种状态必须分得开"钉成可执行契约 (含**逆测**):
  A. 【纯判定】config_missing_message 区分缺什么、给出两个工具名、
     **绝不出现"正在搜索"** (逆测: 空配置不得渲染成搜索中)。
  B. 【管线侧】空清单 / 空词表各自落一条可见 pipeline_blocked 告警行,
     两条 detail **必须不同** (旧代码里它们逐字相同, 运维无从区分真因),
     且同状态短期内不重复刷日志 (频控)。
  C. 【入口侧】vibe_leads 空池 + 缺配置 → source_status="config_missing"
     (不是 "waiting"); vibe_sub_health → gap_reason="config_empty" 且带
     gap_missing; vibe_subscribe → message 含下一步工具名、不含"30 分钟"承诺。
  D. 【正控】补齐词表 + sub 清单后, 同一批入口必须回到正常语义
     (waiting / 非 config_empty / 管线不再 blocked) —— 否则"缺配置" 就成了一
     个永远摘不掉的标签。

运行 (必须在临时库上跑 — 库名不含 "test" 会拒绝执行):
    export VIBEDOLLAR_PG_DSN="<临时库 DSN — 库名须含 test>"
    python tests/test_cold_start_config.py

未设 VIBEDOLLAR_PG_DSN → 跳过 (本地无 PG 时不会误连生产)。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DSN = __import__("os").environ.get("VIBEDOLLAR_PG_DSN", "")
KEY = "vibedollar_t_cold_0001"
SUB_A = 990301          # 冷启动: 先缺全部配置, 后补齐
PID_A = 990401
SUB_B = 990302          # 词表在、sub 清单空的对照体
PID_B = 990402
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
PROD_A = "test-cold-a"
PROD_B = "test-cold-b"
SUBSCRIBE_PRODUCT = ("test coldstart product for guard checks that describes a "
                     "feedback and roadmap tool for small SaaS teams which "
                     "collects feature requests and groups duplicate ideas")

_RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    _RESULTS.append((bool(cond), name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def main() -> int:  # noqa: C901 — 线性脚本式守卫, 与 test_pending_model 同风格
    if not DSN:
        print("SKIP: VIBEDOLLAR_PG_DSN 未设置 (本地无 PG / 不误连生产)")
        return 0
    if "test" not in DSN.rsplit("/", 1)[-1]:
        print(f"REFUSE: 目标库名不含 'test' → 拒绝在非临时库上跑 ({DSN.rsplit('/',1)[-1]})")
        return 2
    import os
    os.environ["VIBEDOLLAR_PG_DSN"] = DSN
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

    import vibedollar_v2.mcp_server as S
    from vibedollar_v2.pipeline import product_match as PM
    from vibedollar_v2.pipeline import run_log as RL

    conn = S._init_db()
    HDR = {"authorization": "Bearer " + KEY}
    S._RATE_TIER_CACHE.clear()
    S._RATE_HIST.clear()

    def q1(sql, args=()):
        r = conn.execute(sql, args).fetchone()
        return r[0] if r else None

    def alerts(sub):
        return conn.execute(
            "SELECT ok, detail FROM run_log WHERE event='pipeline_blocked' "
            "AND product=? ORDER BY id", (f"sub{sub}",)).fetchall()

    # ── 清场 (只动本测试的账号 / 测试体) ───────────────────────────────
    conn.execute("DELETE FROM product_sub_list WHERE sub_id IN (?,?) OR sub LIKE 'test-cold%'",
                 (SUB_A, SUB_B))
    conn.execute("DELETE FROM product_keywords WHERE product_id IN (?,?)", (PID_A, PID_B))
    conn.execute("DELETE FROM lead_pool WHERE api_key=? OR sub_id IN (?,?)", (KEY, SUB_A, SUB_B))
    conn.execute("DELETE FROM scored_posts WHERE sub_id IN (?,?)", (SUB_A, SUB_B))
    conn.execute("DELETE FROM product_subs WHERE api_key=? OR id IN (?,?)", (KEY, SUB_A, SUB_B))
    conn.execute("DELETE FROM usage_log WHERE api_key=?", (KEY,))
    conn.execute("DELETE FROM api_keys WHERE api_key=?", (KEY,))
    conn.execute("DELETE FROM products WHERE product_id IN (?,?) OR name LIKE 'test-cold%'",
                 (PID_A, PID_B))
    conn.execute("DELETE FROM run_log WHERE product IN ('sub990301','sub990302')")
    conn.commit()
    conn.execute(
        "INSERT INTO api_keys (api_key, email, credit_usd, credit_cny, billing_currency, "
        "created_at, status, tier, account_kind, is_marketing) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (KEY, "t_cold@test.local", 0.0, 0.0, "usd", NOW, "active", "pro", "test", 0))
    for pid, name in ((PID_A, PROD_A), (PID_B, PROD_B)):
        conn.execute("INSERT INTO products (product_id, name, created_at) VALUES (?,?,?)",
                     (pid, name, NOW))
    for sid, pid, pname in ((SUB_A, PID_A, PROD_A), (SUB_B, PID_B, PROD_B)):
        conn.execute(
            "INSERT INTO product_subs (id, api_key, product, status, created_at, track_type, "
            "enable_competitor_kw, signal_min_weight, domain, product_id) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (sid, KEY, pname, "active", NOW, "outreach", 1, 25, "", pid))
    conn.commit()

    # ── A. 纯文案判定 (不需要库) ───────────────────────────────────────
    print("== A 缺配置文案 (纯判定, 含逆测) ==")
    check("A1 配置齐全 → 无缺配置文案", PM.config_missing_message(
        {"config_missing": False, "missing": [], "missing_labels": [], "next_steps": []}) == "")
    _both = PM.setup_state.__doc__ and PM.config_missing_message({
        "config_missing": True,
        "missing": [PM.CONFIG_MISSING_KEYWORDS, PM.CONFIG_MISSING_SUB_LIST],
        "missing_labels": ["关键词词表为空", "sub 清单为空"],
        "next_steps": [PM.TOOL_STEPS[PM.CONFIG_MISSING_KEYWORDS],
                       PM.TOOL_STEPS[PM.CONFIG_MISSING_SUB_LIST]]})
    check("A2 两者都缺 → 两个工具名都在", "vibe_keyword_add" in _both
          and "vibe_sub_list_update" in _both, _both[:80])
    check("A3 两者都缺 → 明说永不出候选", "永远不会产生任何候选" in _both, _both[:80])
    check("A4 逆测: 缺配置文案**不得**出现'正在搜索'", "正在搜索" not in _both, _both[:80])
    _kw_only = PM.config_missing_message({
        "config_missing": True, "missing": [PM.CONFIG_MISSING_KEYWORDS],
        "missing_labels": ["关键词词表为空"],
        "next_steps": [PM.TOOL_STEPS[PM.CONFIG_MISSING_KEYWORDS]]})
    check("A5 只缺词表 → 只说 vibe_keyword_add", "vibe_keyword_add" in _kw_only
          and "vibe_sub_list_update" not in _kw_only, _kw_only[:80])
    _sl_only = PM.config_missing_message({
        "config_missing": True, "missing": [PM.CONFIG_MISSING_SUB_LIST],
        "missing_labels": ["sub 清单为空"],
        "next_steps": [PM.TOOL_STEPS[PM.CONFIG_MISSING_SUB_LIST]]})
    check("A6 只缺清单 → 只说 vibe_sub_list_update", "vibe_sub_list_update" in _sl_only
          and "vibe_keyword_add" not in _sl_only, _sl_only[:80])

    # ── B. 判定源: setup_state ────────────────────────────────────────
    print("== B setup_state 冷启动判定 ==")
    st0 = PM.setup_state(SUB_A, conn)
    check("B1 空配置 → config_missing=True", st0["config_missing"] is True, str(st0))
    check("B2 空配置 → missing 两项都在",
          set(st0["missing"]) == {PM.CONFIG_MISSING_KEYWORDS, PM.CONFIG_MISSING_SUB_LIST},
          str(st0["missing"]))
    check("B3 计数为 0 (词表/sub 清单)", st0["kw_count"] == 0
          and st0["sub_list_count"] == 0, str(st0))

    # ── C. 管线侧: 闸门 1 (sub 清单空) ─────────────────────────────────
    print("== C 管线闸门: sub 清单空 (不再静默) ==")
    r1 = PM.run_product_pipeline(SUB_A, None)
    check("C1 返回值带 blocked/block_reason", r1.get("blocked") is True
          and r1.get("block_reason") == PM.CONFIG_MISSING_SUB_LIST, str(r1)[:160])
    a1 = alerts(SUB_A)
    check("C2 落一条可见 blocker 告警 (event=pipeline_blocked, ok=0)",
          len(a1) == 1 and int(a1[0][0]) == 0, str(a1)[:160])
    check("C3 告警 detail 带 gate 与两项计数",
          "gate=no_keywords,no_sub_list" in str(a1[0][1])
          and "kw_count=0" in str(a1[0][1]) and "sub_list_count=0" in str(a1[0][1]),
          str(a1[0][1])[:160])
    PM.run_product_pipeline(SUB_A, None)
    check("C4 同状态重复跑 → 不刷日志 (频控)",
          len(alerts(SUB_A)) == 1, f"rows={len(alerts(SUB_A))}")

    # ── D. 入口侧: vibe_leads / vibe_sub_health (空池 + 缺配置) ────────
    print("== D 空配置入口: 必须报缺配置, 不得说'搜索中' ==")
    S._RATE_HIST.clear()
    _rl = S.vibe_leads(subscription_id=SUB_A, limit=5, source="agent", headers=HDR)
    _rd = _rl.get("data") or {}
    _rm = str(_rd.get("message") or "")
    check("D1 vibe_leads → source_status='config_missing'",
          _rd.get("source_status") == "config_missing", str(_rd.get("source_status")))
    check("D2 逆测: message **不得**说'正在搜索'", "正在搜索" not in _rm, _rm[:120])
    check("D3 message 含下一步两个工具名", "vibe_keyword_add" in _rm
          and "vibe_sub_list_update" in _rm, _rm[:120])
    check("D4 响应带 setup 与 next_steps",
          (_rd.get("setup") or {}).get("config_missing") is True
          and len(_rd.get("next_steps") or []) == 2, str(_rd.get("next_steps")))

    S._RATE_HIST.clear()
    _h = S.vibe_sub_health(subscription_id=SUB_A, headers=HDR)
    _hd = _h.get("data") or {}
    check("D5 vibe_sub_health → gap_reason='config_empty'",
          _hd.get("gap_reason") == "config_empty", str(_hd.get("gap_reason")))
    check("D6 旧值 stock_low 不得再用于空配置", _hd.get("gap_reason") != "stock_low",
          str(_hd.get("gap_reason")))
    check("D7 gap_missing 说清缺什么 (词表 + 清单)",
          set(_hd.get("gap_missing") or []) == {PM.CONFIG_MISSING_KEYWORDS,
                                               PM.CONFIG_MISSING_SUB_LIST},
          str(_hd.get("gap_missing")))
    check("D8 gap_detail 带引导 (工具名)", "vibe_keyword_add" in str(_hd.get("gap_detail"))
          and "vibe_sub_list_update" in str(_hd.get("gap_detail")),
          str(_hd.get("gap_detail"))[:120])
    check("D9 setup 计数随响应回传",
          (_hd.get("setup") or {}).get("sub_list_count") == 0
          and (_hd.get("setup") or {}).get("kw_count") == 0, str(_hd.get("setup")))

    # ── E. 补 sub 清单 → 闸门 2 (词表空), 两条告警必须**可区分** ────────
    print("== E 管线闸门: 词表空 (与空清单可区分) ==")
    conn.execute("INSERT INTO product_sub_list (sub_id, sub, added_at, source) VALUES (?,?,?,?)",
                 (SUB_A, "testcold", NOW, "agent"))
    conn.commit()
    r2 = PM.run_product_pipeline(SUB_A, None)
    check("E1 补清单后转为词表空闸门", r2.get("blocked") is True
          and r2.get("block_reason") == PM.CONFIG_MISSING_KEYWORDS, str(r2)[:160])
    a2 = alerts(SUB_A)
    check("E2 第二条告警已落 (状态变化 → 不受频控影响)", len(a2) == 2, f"rows={len(a2)}")
    check("E3 两条 detail **不同** (旧代码里逐字相同 → 运维无法辨因)",
          str(a1[0][1]) != str(a2[-1][1]),
          f"1={str(a1[0][1])[:60]} | 2={str(a2[-1][1])[:60]}")
    check("E4 第二条 gate 只剩 no_keywords",
          "gate=no_keywords " in str(a2[-1][1]), str(a2[-1][1])[:120])

    # ── F. 正控: 补齐词表 + 清单 → 一切回到正常语义 ────────────────────
    print("== F 补齐词表 + 清单 → 状态必须转正 ==")
    conn.execute(
        "INSERT INTO product_keywords (product_id, kw, status, created_at, removed_at, kw_type) "
        "VALUES (?,?,?,?,?,?)", (PID_A, "cold guard kw", "active", NOW, "", "tail"))
    conn.commit()
    st1 = PM.setup_state(SUB_A, conn)
    check("F1 setup_state → config_missing=False", st1["config_missing"] is False, str(st1))
    check("F2 计数非 0", st1["kw_count"] == 1 and st1["sub_list_count"] == 1, str(st1))
    r3 = PM.run_product_pipeline(SUB_A, None)
    check("F3 管线不再 blocked", not r3.get("blocked") and "block_reason" not in r3,
          str(r3)[:160])
    S._RATE_HIST.clear()
    _rl2 = (S.vibe_leads(subscription_id=SUB_A, limit=5, source="agent",
                         headers=HDR).get("data") or {})
    check("F4 vibe_leads → source_status='waiting' (不再是 config_missing)",
          _rl2.get("source_status") == "waiting", str(_rl2.get("source_status")))
    check("F5 正控: 配置齐全的空池**可以**说'正在搜索'",
          "正在搜索" in str(_rl2.get("message") or ""), str(_rl2.get("message"))[:100])
    S._RATE_HIST.clear()
    _h2 = (S.vibe_sub_health(subscription_id=SUB_A, headers=HDR).get("data") or {})
    check("F6 gap_reason 不再是 config_empty (标签可摘)",
          _h2.get("gap_reason") != "config_empty", str(_h2.get("gap_reason")))
    check("F7 F6 只能是 stock_low/under_line/ok 之一",
          _h2.get("gap_reason") in ("stock_low", "under_line", "ok"),
          str(_h2.get("gap_reason")))

    # ── G. 只缺 sub 清单 (词表在) 的对照体 ─────────────────────────────
    print("== G 对照体: 词表在、清单空 ==")
    conn.execute(
        "INSERT INTO product_keywords (product_id, kw, status, created_at, removed_at, kw_type) "
        "VALUES (?,?,?,?,?,?)", (PID_B, "cold guard kw b", "active", NOW, "", "tail"))
    conn.commit()
    stb = PM.setup_state(SUB_B, conn)
    check("G1 只缺清单 → missing 只有 no_sub_list",
          stb["missing"] == [PM.CONFIG_MISSING_SUB_LIST], str(stb["missing"]))
    S._RATE_HIST.clear()
    _hb = (S.vibe_sub_health(subscription_id=SUB_B, headers=HDR).get("data") or {})
    check("G2 只缺清单 → 仍报 config_empty 且 gap_missing 只有清单",
          _hb.get("gap_reason") == "config_empty"
          and _hb.get("gap_missing") == [PM.CONFIG_MISSING_SUB_LIST],
          f"{_hb.get('gap_reason')} {_hb.get('gap_missing')}")

    # ── H. vibe_subscribe 文案 ────────────────────────────────────────
    print("== H vibe_subscribe 返回必须给出下一步 ==")
    S._RATE_HIST.clear()
    _sub = S.vibe_subscribe(product=SUBSCRIBE_PRODUCT, headers=HDR)
    _sm = str(_sub.get("message") or "")
    _sid = _sub.get("subscription_id")
    check("H1 订阅成功", _sub.get("ok") is True and bool(_sid), str(_sub)[:120])
    check("H2 setup 标出缺配置", (_sub.get("setup") or {}).get("config_missing") is True,
          str(_sub.get("setup")))
    check("H3 message 含两个工具名", "vibe_keyword_add" in _sm
          and "vibe_sub_list_update" in _sm, _sm[:140])
    check("H4 明说缺任一步 = 永不出候选", "永不出候选" in _sm or "永远不会产生任何候选" in _sm,
          _sm[:140])
    check("H5 逆测: 不得再承诺'30 分钟~数小时'", "30 分钟" not in _sm, _sm[:140])
    check("H6 next_steps 两条", len(_sub.get("next_steps") or []) == 2,
          str(_sub.get("next_steps")))

    # ── 清场 ─────────────────────────────────────────────────────────
    if _sid:
        conn.execute("DELETE FROM product_sub_list WHERE sub_id=?", (_sid,))
        conn.execute("DELETE FROM lead_pool WHERE sub_id=?", (_sid,))
        conn.execute("DELETE FROM scored_posts WHERE sub_id=?", (_sid,))
        conn.execute("DELETE FROM product_subs WHERE id=?", (_sid,))
        conn.execute("DELETE FROM products WHERE name=?", (SUBSCRIBE_PRODUCT,))
    conn.execute("DELETE FROM product_sub_list WHERE sub_id IN (?,?)", (SUB_A, SUB_B))
    conn.execute("DELETE FROM product_keywords WHERE product_id IN (?,?)", (PID_A, PID_B))
    conn.execute("DELETE FROM lead_pool WHERE api_key=? OR sub_id IN (?,?)", (KEY, SUB_A, SUB_B))
    conn.execute("DELETE FROM scored_posts WHERE sub_id IN (?,?)", (SUB_A, SUB_B))
    conn.execute("DELETE FROM product_subs WHERE api_key=? OR id IN (?,?)", (KEY, SUB_A, SUB_B))
    conn.execute("DELETE FROM usage_log WHERE api_key=?", (KEY,))
    conn.execute("DELETE FROM api_keys WHERE api_key=?", (KEY,))
    conn.execute("DELETE FROM products WHERE product_id IN (?,?) OR name LIKE 'test-cold%'",
                 (PID_A, PID_B))
    conn.execute("DELETE FROM run_log WHERE product IN ('sub990301','sub990302')")
    conn.commit()
    _ = RL  # 保持 import (告警模块被断言间接依赖)

    conn.close()
    fails = [r for r in _RESULTS if not r[0]]
    print(f"\n=== {len(_RESULTS) - len(fails)}/{len(_RESULTS)} PASS ===")
    for _, name, detail in fails:
        print(f"FAILED: {name} {detail}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
