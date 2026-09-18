"""P2 评论候选质量闸 —— bot/样板**不入池** + 仅按完全相同正文去重 (2026-09-19)。

背景 (证据: docs/e2e-product-flow-report-20260918.md P2):
  一次领取 10 条里 **5 条正文完全相同** (r/smallbusiness 的 AutoModerator 置顶样板);
  有界抽样 3000 条评论候选: **AutoModerator=241 (8.0%)**, 第二名仅 18。
  owner 口径: ① author=AutoModerator ② 正文命中 bot 签名指纹 ③ 完全相同正文
  (归一化**仅去首尾空白**, 只保留最早一条) —— 三条都在**采集入库前**生效。

本测试把三条口径钉成可执行契约 (含**逆测**):
  A. 纯判定: comment_guard.drop_reason 三个分支 + **逆测**(真人用户名带 bot 字样
     / 正文含 robot 之类的词**不得**被误杀)。
  B. 入库侧: 一批评论里 bot 作者 / 签名正文 / 重复正文**都不进 lead_pool**,
     且出参 stats 按原因分桶可观测; 跨轮次(已有库内候选)同样去重。
  C. 读侧(计费): 已标记不可交付的存量行**领不出来**、first_claimed_at 保持空
     (= 不产生计费), 且不占 agent 未评分闸门 / 不计入库存。
  D. 巡检口径: comment_lead_bot_level 的 5% 线 + ops_check 的指纹谓词与
     comment_guard **同源**(不手写第二份)。

运行 (必须在临时库上跑 —— 库名不含 "test" 会拒绝执行):
    export VIBEDOLLAR_PG_DSN="<临时库 DSN — 库名须含 test>"
    python tests/test_comment_quality_filter.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DSN = __import__("os").environ.get("VIBEDOLLAR_PG_DSN", "")
KEY = "vibedollar_t_p2qual_01"
SUB = 990701
PID = 990801
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
PROD = "test-p2-quality"

BOT_BODY = ("**Friendly Reminder**\n\nr/smallbusiness is a question and answer subreddit. "
            "Please do not conduct market research on our community.\n\n"
            "*I am a bot, and this action was performed automatically. Please "
            "[contact the moderators of this subreddit](/message/compose/?to=/r/smallbusiness) "
            "if you have any questions or concerns.*")
OK_BODY = "we cut our churn by measuring activation weekly market research helped a lot"
OK_BODY_2 = "anyone else comparing pricing tiers for market research tools here"

_RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    _RESULTS.append((bool(cond), name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def _comment(cid: str, body: str, author: str, sub: str = "testp2sub") -> dict:
    return {"comment_id": cid, "body": body, "author": author, "subreddit": sub,
            "link_id": "t3_p2q1", "score": 1, "created_utc": 1789000000,
            "permalink": f"/r/{sub}/comments/p2q1/x/{cid}/"}


def _load_ops_check():
    """按文件路径加载 ops_check (仓库 scripts/ops/ 或业务机 ops/ 两种布局)。

    它是个**脚本**(模块级就跑一轮巡检) —— 导入会真连库, 与
    tests/test_pool_phase_flags.py 的做法一致 (那条腿同样是"真跑纯函数")。
    """
    import importlib.util
    for rel in ("scripts/ops/ops_check.py", "ops/ops_check.py"):
        p = ROOT / rel
        if p.exists():
            spec = importlib.util.spec_from_file_location("_ops_check_p2", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise RuntimeError("找不到 ops_check.py (scripts/ops/ 或 ops/)")


def _cleanup(conn) -> None:
    conn.execute("DELETE FROM comment_store WHERE sub LIKE 'testp2%'")
    conn.execute("DELETE FROM lead_pool WHERE api_key=? OR sub_id=?", (KEY, SUB))
    conn.execute("DELETE FROM product_keywords WHERE product_id=?", (PID,))
    conn.execute("DELETE FROM product_sub_list WHERE sub_id=?", (SUB,))
    conn.execute("DELETE FROM product_subs WHERE api_key=? OR id=?", (KEY, SUB))
    conn.execute("DELETE FROM products WHERE product_id=? OR name=?", (PID, PROD))
    conn.execute("DELETE FROM usage_log WHERE api_key=?", (KEY,))
    conn.execute("DELETE FROM api_keys WHERE api_key=?", (KEY,))
    conn.execute("DELETE FROM pd_cursor WHERE key LIKE ?", (f"comment_since:{PID}:%",))
    conn.commit()


def main() -> int:  # noqa: C901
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
    from vibedollar_v2.pipeline import comment_guard as CG
    from vibedollar_v2.pipeline import post_store as PS
    from vibedollar_v2.pipeline import product_match as PM

    conn = S._init_db()
    HDR = {"authorization": "Bearer " + KEY}
    S._RATE_TIER_CACHE.clear()
    S._RATE_HIST.clear()
    _cleanup(conn)

    # ── A. 纯判定 (含逆测) ────────────────────────────────────────────────
    print("== A 纯判定: drop_reason (含逆测) ==")
    check("A1 AutoModerator → bot_author",
          CG.drop_reason("AutoModerator", "hello") == CG.NONDELIVERABLE_BOT_AUTHOR)
    check("A2 大小写不敏感 (automoderator)",
          CG.drop_reason("automoderator", "hello") == CG.NONDELIVERABLE_BOT_AUTHOR)
    check("A3 签名正文 (真人作者) → bot_signature",
          CG.drop_reason("some_user", BOT_BODY) == CG.NONDELIVERABLE_BOT_SIGNATURE)
    check("A4 两个签名都命中时取第一条 (可判伪)",
          CG.matched_bot_signature(BOT_BODY) == CG.BOT_BODY_SIGNATURES[0])
    check("A5 正常评论 → 不丢", CG.drop_reason("real_user", OK_BODY) == "")
    check("A6 ★逆测: 真人用户名带 bot 字样**不得**被误杀 (实测有 Codrobotai 这类真人)",
          CG.drop_reason("Codrobotai", OK_BODY) == ""
          and CG.drop_reason("InvisibleBlueRobot", OK_BODY) == "")
    check("A7 ★逆测: 正文里出现 robot 之类词**不得**被误杀",
          CG.drop_reason("real_user", "our robot vacuum broke, any market research tips?") == "")
    check("A8 归一化只去首尾空白 (不做折叠)",
          CG.body_hash("  abc  ") == CG.body_hash("abc")
          and CG.body_hash("a b") != CG.body_hash("a  b"))
    check("A9 body_hash 与 PG md5(btrim()) 同口径",
          CG.body_hash("abc") == __import__("hashlib").md5(b"abc").hexdigest())

    # ── B. 入库侧 ─────────────────────────────────────────────────────────
    print("== B 入库侧: bot/样板/重复正文不入池 ==")
    conn.execute(
        "INSERT INTO api_keys (api_key, email, credit_usd, credit_cny, billing_currency, "
        "created_at, status, tier, account_kind, is_marketing) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (KEY, "t_p2qual@test.local", 0.0, 0.0, "usd", NOW, "active", "pro", "test", 0))
    conn.execute("INSERT INTO products (product_id, name, created_at) VALUES (?,?,?)",
                 (PID, PROD, NOW))
    conn.execute(
        "INSERT INTO product_subs (id, api_key, product, status, created_at, track_type, "
        "enable_competitor_kw, signal_min_weight, domain, product_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (SUB, KEY, PROD, "active", NOW, "outreach", 1, 25, "", PID))
    conn.commit()

    PS.upsert_comments([
        _comment("p2c1", BOT_BODY, "AutoModerator"),          # ① bot 作者
        _comment("p2c2", "market research disclaimer: " + BOT_BODY, "real_a"),  # ② 签名
        _comment("p2c3", OK_BODY, "real_b"),                  # 正常
        _comment("p2c4", "   " + OK_BODY + "   ", "real_c"),  # ③ 完全相同正文 (仅空白差)
        _comment("p2c5", OK_BODY_2, "real_d"),                # 正常
    ])
    _st: dict = {}
    n1 = PM._match_comments(PID, ["market"], {"api_key": KEY}, SUB, ["market"],
                            subs=["testp2sub"], stats=_st)
    got = conn.execute(
        "SELECT comment_id, COALESCE(body_hash,'') FROM lead_pool WHERE sub_id=?",
        (SUB,)).fetchall()
    ids = sorted(str(r[0]) for r in got)
    check("B1 一批 5 条只有 2 条入池 (bot 作者 + 签名 + 重复各挡掉)",
          n1 == 2 and ids == ["p2c3", "p2c5"], f"n={n1} ids={ids}")
    check("B2 bot 作者那条**不在** lead_pool 里",
          "p2c1" not in ids)
    check("B3 签名正文那条**不在** lead_pool 里", "p2c2" not in ids)
    check("B4 重复正文只保留最早一条 (p2c4 被挡)", "p2c4" not in ids)
    _dd = _st.get("comments_dropped") or {}
    check("B5 出参按原因分桶可观测",
          _dd.get(CG.NONDELIVERABLE_BOT_AUTHOR) == 1
          and _dd.get(CG.NONDELIVERABLE_BOT_SIGNATURE) == 1
          and _dd.get(CG.NONDELIVERABLE_DUP_BODY) == 1, str(_dd))
    check("B6 入池行带 body_hash (去重键非空)",
          all(str(r[1] or "") for r in got), str([r[1][:8] for r in got]))

    # 跨轮次去重: 新评论正文与已在池的 p2c3 完全相同 → 仍不进池
    PS.upsert_comments([_comment("p2c6", OK_BODY, "real_e")])
    _st2: dict = {}
    n2 = PM._match_comments(PID, ["market"], {"api_key": KEY}, SUB, ["market"],
                            subs=["testp2sub"], stats=_st2)
    _ids2 = [str(r[0]) for r in conn.execute(
        "SELECT comment_id FROM lead_pool WHERE sub_id=?", (SUB,)).fetchall()]
    check("B7 ★跨轮次去重: 与库内已有候选同正文 → 不入池",
          n2 == 0 and "p2c6" not in _ids2,
          f"n2={n2} ids={sorted(_ids2)}")
    # 第二轮会把**这一批 5 条**都再命中一次 (水位 = 上轮开始时刻, fetched_at 都 >= 它)
    # —— 已被挡掉的三条 + 库内已有的两条, 除 bot 作者/签名外全落 dup_body 桶。
    check("B8 跨轮次命中记 dup_body 桶 (>=1, 且 id 内容重复的都被挡)",
          int((_st2.get("comments_dropped") or {}).get(CG.NONDELIVERABLE_DUP_BODY, 0)) >= 1,
          str(_st2.get("comments_dropped")))

    # ── C. 读侧: 不可交付标记行领不出来 (因此不计费) ────────────────────────
    print("== C 读侧: 标记行不参与候选选择/计费 ==")
    # p2c4 本来不在池里 (B4 挡掉了) → 这里手工补一条, 模拟**存量**已被标记的行
    _legacy_id = int(conn.execute(
        "INSERT INTO lead_pool (sub_id, api_key, url, url_hash, title, body, subreddit, "
        "score, reason, intent, status, created_at, kw, comment_id, kw_type, "
        "delivered_at, sent_at, body_hash, nondeliverable_reason) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id",
        (SUB, KEY, "https://www.reddit.com/r/testp2sub/comments/p2q1/x/p2legacy/",
         __import__("hashlib").md5(
             b"https://www.reddit.com/r/testp2sub/comments/p2q1/x/p2legacy/"
         ).hexdigest(), "legacy dup body", "legacy dup body", "testp2sub", 0,
         "评论线索 (词: market)", "unknown", "new", NOW, "market", "p2legacy",
         "comment", "", "", CG.body_hash(BOT_BODY), CG.NONDELIVERABLE_DUP_BODY)
    ).fetchone()[0])
    # 再放一条**可交付**的, 保证本批确实有货可发 (否则只会拿到"池已空")
    conn.execute(
        "INSERT INTO lead_pool (sub_id, api_key, url, url_hash, title, body, subreddit, "
        "score, reason, intent, status, created_at, kw, comment_id, kw_type, "
        "delivered_at, sent_at, body_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (SUB, KEY, "https://www.reddit.com/r/testp2sub/comments/p2q1/x/p2ok/",
         __import__("hashlib").md5(
             b"https://www.reddit.com/r/testp2sub/comments/p2q1/x/p2ok/"
         ).hexdigest(), "ok body", "ok body", "testp2sub", 0,
         "评论线索 (词: market)", "unknown", "new", NOW, "market", "p2ok",
         "comment", "", "", CG.body_hash("ok body")))
    conn.commit()
    S._RATE_TIER_CACHE.clear()
    S._RATE_HIST.clear()
    _rl = S.vibe_leads(subscription_id=SUB, limit=10, source="agent", headers=HDR)
    _rd = _rl.get("data") or {}
    _out_ids = [p.get("id") for p in (_rd.get("posts") or [])]
    # 池里可交付的 = B 段入池的 2 条 (p2c3/p2c5) + 手工放的 p2ok = 3 条;
    # **标记行 p2legacy 必须一条都拿不到** (这才是本段的判据)。
    check("C1 领取成功, 且**标记行一条都没发出**", _rl.get("ok") is True
          and len(_out_ids) == 3 and _legacy_id not in _out_ids, str(_out_ids))
    _flag = conn.execute(
        "SELECT COALESCE(first_claimed_at,'') FROM lead_pool WHERE sub_id=? "
        "AND comment_id='p2legacy'", (SUB,)).fetchone()
    check("C2 ★标记行 first_claimed_at 仍为空 (= 不产生计费)",
          str(_flag[0] or "") == "", str(_flag))
    _ul = conn.execute(
        "SELECT COALESCE(SUM(leads_used),0) FROM usage_log WHERE api_key=? AND tool='vibe_leads'",
        (KEY,)).fetchone()
    check("C3 本批计费条数 = 3 (标记行没被算进去)", int(_ul[0] or 0) == 3, str(_ul[0]))
    _stt = S.sub_pool_stats(conn, KEY).get(SUB) or {}
    check("C4 库存统计不含标记行 (new 计数 = 0, 那条已领走)",
          int(_stt.get("new", -1)) == 0, str(_stt))
    _peek = S.vibe_leads(subscription_id=SUB, limit=10, source="agent", peek=True,
                         headers=HDR)
    _pd = _peek.get("data") or {}
    check("C5 peek 清单也不含标记行",
          all(p.get("comment_id") != "p2legacy" for p in (_pd.get("pending") or [])),
          str([p.get("comment_id") for p in (_pd.get("pending") or [])]))

    # ── D. lead_quality (vibe_sub_health 附带的评论质量概览) ────────────────
    print("== D vibe_sub_health.lead_quality ==")
    S._RATE_HIST.clear()
    _h = (S.vibe_sub_health(subscription_id=SUB, headers=HDR).get("data") or {})
    _lq = _h.get("lead_quality") or {}
    check("D1 报出被标记的条数与原因分布",
          int(_lq.get("flagged") or 0) == 1
          and (CG.NONDELIVERABLE_DUP_BODY in (_lq.get("by_reason") or {})), str(_lq))
    check("D2 标签可读 (中文说明)", bool((_lq.get("labels_zh") or {}).get(
        CG.NONDELIVERABLE_DUP_BODY)), str(_lq.get("labels_zh")))

    # ── E. 巡检口径 (纯函数 + 同源谓词) ────────────────────────────────────
    print("== E 巡检: bot/样板占比 5% 线 ==")
    # 业务机上它部署为 ops/ops_check.py (仓库里是 scripts/ops/ops_check.py) ——
    # 两棵树都要能跑, 所以按**文件路径**加载而不是按包名 import。
    _oc = _load_ops_check()
    _lvl, _pred = _oc.comment_lead_bot_level, _oc.comment_lead_bot_predicate
    _lv1, _m1 = _lvl(652, 7947)
    check("E1 修前实测值 (652/7947 = 8.2%) → 🟡", _lv1 == "🟡", _m1)
    _lv2, _m2 = _lvl(1, 1000)
    check("E2 0.1% → 不报 (稳态应趋近 0)", _lv2 == "", _m2)
    _lv3, _m3 = _lvl(51, 1000)
    check("E3 5.1% → 🟡 (>5%)", _lv3 == "🟡", _m3)
    _lv4, _m4 = _lvl(50, 1000)
    check("E4 5.0% 不报 (严格大于才报)", _lv4 == "", _m4)
    _lv5, _m5 = _lvl(0, 0)
    check("E5 无数据不判级", _lv5 == "", _m5)
    _p, _a = _pred()
    check("E6 巡检谓词与 comment_guard **同源** (不手写第二份指纹)",
          all(s in _p for s in ("%s",)) and len(_a) == len(CG.BOT_AUTHORS)
          + len(CG.BOT_BODY_SIGNATURES) and all(a in _a for a in CG.BOT_AUTHORS),
          f"{_p[:60]}… args={_a}")

    _cleanup(conn)
    conn.close()
    fails = [r for r in _RESULTS if not r[0]]
    print(f"\n=== {len(_RESULTS) - len(fails)}/{len(_RESULTS)} PASS ===")
    for _, name, detail in fails:
        print(f"FAILED: {name} {detail}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
