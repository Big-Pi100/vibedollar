"""P4 两套 id 空间同名 —— 守卫测试 (2026-09-19)。

背景 (证据: docs/e2e-product-flow-report-20260918.md P4):
  vibe_export_leads 返回的 id 是 **lead_pool.id**, vibe_delivered 返回的 id 是
  **delivered_log.id**, 而 vibe_outreach_advice 要的是后者 —— 把 export 的 id 传进去
  只会得到 {"ok":false,"error":"lead not found for this account"} (客户无从知道该传哪个)。

owner 口径: **明确区分并同时暴露** (export 里 lead_id 与 delivered_id 都带, 值可空但
语义明确); outreach_advice 接受哪一种要**显式**, 报错信息里说清该传哪个,
**不再出现"传了 id 却报 lead not found"**。

覆盖 (两种 id 各传一次, 断言行为**与报错文案**):
  A. 纯判定: 未知 id / 候选 id(已交付) 两种错法的文案
  B. export: lead_id / delivered_id / id(兼容别名) / comment_id(P3) 同时正确
  C. advice: 传 delivered_id -> 成功, 回执里两个 id 都在, 且不再把 delivered_id 叫 lead_id
  D. advice: 传 lead_pool.id -> 失败但**说清该传哪个**, 并直接给出正确的 delivered_id
  E. advice: 老参数名 lead_id 传正确值仍可用 (兼容); 两个都传且不同 -> 显式报错

运行: export VIBEDOLLAR_PG_DSN="<临时库 DSN — 库名须含 test>"; python tests/test_lead_id_spaces.py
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
KEY = "vibedollar_t_p4id_001"
SUB = 990703
PID = 990803
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
PROD = "test-p4-id"
CURL = "/r/testp4sub/comments/p4q1/x/p4cid/"
AURL = "https://www.reddit.com" + CURL
CID = "p4cid"

_RESULTS: list = []


def check(name: str, cond: bool, detail: str = "") -> None:
    _RESULTS.append((bool(cond), name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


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
    from vibedollar_v2.pipeline import outreach_advice as OA

    def uh(u: str) -> str:
        return hashlib.md5(u.encode("utf-8")).hexdigest()

    conn = S._init_db()
    HDR = {"authorization": "Bearer " + KEY}
    S._RATE_TIER_CACHE.clear()
    S._RATE_HIST.clear()

    def cleanup():
        conn.execute("DELETE FROM delivered_log WHERE api_key=?", (KEY,))
        conn.execute("DELETE FROM lead_pool WHERE api_key=? OR sub_id=?", (KEY, SUB))
        conn.execute("DELETE FROM product_subs WHERE api_key=? OR id=?", (KEY, SUB))
        conn.execute("DELETE FROM products WHERE product_id=? OR name=?", (PID, PROD))
        conn.execute("DELETE FROM api_keys WHERE api_key=?", (KEY,))
        conn.commit()

    cleanup()
    conn.execute(
        "INSERT INTO api_keys (api_key, email, credit_usd, credit_cny, billing_currency, "
        "created_at, status, tier, account_kind, is_marketing) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (KEY, "t_p4id@test.local", 0.0, 0.0, "usd", NOW, "active", "pro", "test", 0))
    conn.execute("INSERT INTO products (product_id, name, created_at) VALUES (?,?,?)",
                 (PID, PROD, NOW))
    conn.execute(
        "INSERT INTO product_subs (id, api_key, product, status, created_at, track_type, "
        "enable_competitor_kw, signal_min_weight, domain, product_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (SUB, KEY, PROD, "active", NOW, "outreach", 1, 25, "", PID))
    _cur = conn.execute(
        "INSERT INTO lead_pool (sub_id, api_key, url, url_hash, title, body, subreddit, "
        "score, reason, intent, status, created_at, kw, comment_id, kw_type, "
        "delivered_at, sent_at, body_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "RETURNING id",
        (SUB, KEY, AURL, uh(AURL), "p4 title", "p4 body snapshot", "testp4sub", 88,
         "评论线索 (词: market research)", "unknown", "delivered", NOW, "market research",
         CID, "comment", NOW, NOW, "deadbeef"))
    _lead_id = int(_cur.fetchone()[0])
    _cur = conn.execute(
        "INSERT INTO delivered_log (api_key, url, url_hash, title, subreddit, ts, sub_id, "
        "body, post_id, comment_id, outcome, marked_at, last_revisit) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id",
        (KEY, AURL, uh(AURL), "p4 title", "testp4sub", NOW, SUB,
         "p4 body snapshot", "p4q1", CID, "", "", ""))
    _dl_id = int(_cur.fetchone()[0])
    conn.commit()

    # ── A. 纯判定: 错法的文案 ──────────────────────────────────────────────
    print("== A 报错文案 (id_space_error) ==")
    _e_unknown = OA.id_space_error(KEY, 987654321)
    check("A1 未知 id: 明说本工具要 delivered_id",
          _e_unknown.get("ok") is False
          and _e_unknown.get("id_kind_expected") == "delivered_id"
          and "delivered_id" in _e_unknown.get("error", ""),
          _e_unknown.get("error", "")[:120])
    _e_lead = OA.id_space_error(KEY, _lead_id)
    check("A2 ★候选 id (已交付): 报错里**直接给出**该传的 delivered_id",
          _e_lead.get("ok") is False and str(_dl_id) in _e_lead.get("error", "")
          and _e_lead.get("delivered_id") == _dl_id
          and "候选 id" in _e_lead.get("error", ""), _e_lead.get("error", "")[:160])
    check("A3 ★不再出现光秃秃的 lead not found (必须带修复指引)",
          "lead not found" not in _e_lead.get("error", "").lower()
          and len(_e_lead.get("hint", "")) > 10, _e_lead.get("hint", "")[:120])

    # ── B. export: 两个 id + comment_id ───────────────────────────────────
    print("== B vibe_export_leads: lead_id / delivered_id / comment_id ==")
    S._RATE_HIST.clear()
    _ex = S.vibe_export_leads(subscription_id=SUB, status="delivered", limit=10,
                              include_body=False, headers=HDR)
    _d = _ex.get("data") or {}
    _rows = _d.get("leads") or []
    check("B1 导出成功且有 1 条", _ex.get("ok") is True and len(_rows) == 1, str(len(_rows)))
    _r0 = _rows[0] if _rows else {}
    check("B2 ★lead_id = lead_pool.id", _r0.get("lead_id") == _lead_id, str(_r0.get("lead_id")))
    check("B3 ★delivered_id = delivered_log.id", _r0.get("delivered_id") == _dl_id,
          str(_r0.get("delivered_id")))
    check("B4 id 保留为 lead_id 的兼容别名", _r0.get("id") == _lead_id, str(_r0.get("id")))
    check("B5 ★comment_id 已补 (P3; 评论线索必须有)", _r0.get("comment_id") == CID,
          str(_r0.get("comment_id")))
    check("B6 is_comment=True (评论线索)", _r0.get("is_comment") is True)
    check("B7 id_note 说清两套 id 各给谁用",
          "lead_id" in (_d.get("id_note") or "")
          and "delivered_id" in (_d.get("id_note") or "")
          and "outreach_advice" in (_d.get("id_note") or ""),
          (_d.get("id_note") or "")[:140])
    S._RATE_HIST.clear()
    _new = S.vibe_export_leads(subscription_id=SUB, status="new", limit=10, headers=HDR)
    _n0 = ((_new.get("data") or {}).get("leads") or [])
    check("B8 status='new' 时 delivered_id 可为 null, 但字段必须在 (语义明确)",
          all("delivered_id" in r for r in _n0), str(len(_n0)))

    # ── C. advice: 传 delivered_id -> 成功 ────────────────────────────────
    print("== C vibe_outreach_advice(delivered_id=...) ==")
    S._RATE_HIST.clear()
    _ok = S.vibe_outreach_advice(delivered_id=_dl_id, include_body=False, headers=HDR)
    check("C1 传 delivered_id -> 成功", _ok.get("ok") is True, str(_ok)[:140])
    check("C2 ★回执同时给 delivered_id 与 lead_id (不再张冠李戴)",
          _ok.get("delivered_id") == _dl_id and _ok.get("lead_id") == _lead_id,
          f"delivered_id={_ok.get('delivered_id')} lead_id={_ok.get('lead_id')}")

    # ── D. advice: 传 lead_pool.id -> 说清该传哪个 ────────────────────────
    print("== D vibe_outreach_advice(lead_id=<候选 id>) ==")
    S._RATE_HIST.clear()
    _bad = S.vibe_outreach_advice(lead_id=_lead_id, include_body=False, headers=HDR)
    check("D1 传候选 id -> 失败 (不张冠李戴)", _bad.get("ok") is False, str(_bad)[:120])
    check("D2 ★报错说清该传哪个 + 给出正确的 delivered_id",
          str(_dl_id) in (_bad.get("error") or "")
          and "候选 id" in (_bad.get("error") or "")
          and _bad.get("id_kind_expected") == "delivered_id",
          (_bad.get("error") or "")[:160])

    # ── E. 兼容与冲突 ─────────────────────────────────────────────────────
    print("== E 兼容: 老参数名 / 冲突参数 ==")
    S._RATE_HIST.clear()
    _legacy = S.vibe_outreach_advice(lead_id=_dl_id, include_body=False, headers=HDR)
    check("E1 老调用方传 lead_id=<delivered_id> 仍可用 (兼容)",
          _legacy.get("ok") is True, str(_legacy)[:120])
    S._RATE_HIST.clear()
    _conf = S.vibe_outreach_advice(delivered_id=_dl_id, lead_id=_lead_id,
                                   include_body=False, headers=HDR)
    check("E2 两个都传且不同 -> 显式报错 (不猜)",
          _conf.get("ok") is False and "同时传入" in (_conf.get("error") or ""),
          (_conf.get("error") or "")[:140])
    S._RATE_HIST.clear()
    _none = S.vibe_outreach_advice(include_body=False, headers=HDR)
    check("E3 一个都不传 -> 明说要 delivered_id",
          _none.get("ok") is False and "delivered_id" in (_none.get("error") or ""),
          (_none.get("error") or "")[:140])

    cleanup()
    conn.close()
    fails = [r for r in _RESULTS if not r[0]]
    print(f"\n=== {len(_RESULTS) - len(fails)}/{len(_RESULTS)} PASS ===")
    for _, name, detail in fails:
        print(f"FAILED: {name} {detail}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
