"""P3 评论线索 URL 归一为绝对路径 —— 守卫测试 (2026-09-19)。

背景 (证据: docs/e2e-product-flow-report-20260918.md P3):
  评论线索 url 是**相对路径** ('/r/smallbusiness/comments/1wj9i89/.../paguk5n/'),
  客户复制打不开。实测: comment_store.url **1,442,910/1,442,910 = 100% 相对**,
  lead_pool 评论候选 7,941 条相对, delivered_log 评论交付行 16 条相对。

口径 (owner 已拍板): "源头 (comment_store 写入) 与读取两侧都查一遍, **选一处**
做单一真源归一并写守卫"。本实现选**读取侧** (= comment_store -> 候选/交付 的
唯一漏斗 post_store.fts_match_comments), 理由写在 post_store.abs_reddit_url 上方:
  ① 写入侧只能修新行 —— 存量 144 万行全相对, 全表 UPDATE 要重写 ~877MB heap;
  ② 更关键: 水位是 per-(product_id, sub_id), 新订阅 since="" 会把**老评论**整批
     重新匹配 -> 只修写入侧, 相对 URL 仍会源源不断流进 lead_pool。
  读取侧归一一次覆盖全部历史 + 新增。

覆盖:
  G1-G4  静态守卫: 归一函数**只定义一处**、只有**一个**归一出口, 且没有别处
         手写 "https://www.reddit.com" 拼接 (白名单式, 可判伪)
  E1-E7  纯函数 abs_reddit_url: 相对/绝对/协议相对/裸域/空/幂等 (逆测: 重复拼接)
  I1-I3  PG 集成: comment_store 存相对 -> fts_match_comments 出口是绝对
         -> lead_pool 落库也是绝对 (单一真源真的贯穿到了候选)

运行: export VIBEDOLLAR_PG_DSN="<临时库 DSN — 库名须含 test>"; python tests/test_comment_url_absolute.py
"""
from __future__ import annotations

import ast
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DSN = os.environ.get("VIBEDOLLAR_PG_DSN", "")
KEY = "vibedollar_t_p3url_01"
SUB = 990702
PID = 990802
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
PROD = "test-p3-url"
ABS = "https://www.reddit.com"
REL = "/r/testp3sub/comments/p3q1/x/p3rel/"

_RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    _RESULTS.append((bool(cond), name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


# ── G. 静态守卫 ────────────────────────────────────────────────────────────
# "归一"这件事在仓库里只允许有一个定义 (post_store.abs_reddit_url) 与一个
# 调用出口 (_norm_urls, 被 fts_match_comments 使用)。其余出现 "https://www.reddit.com"
# 的地方必须是**上游构造**(provider 的兜底 permalink), 逐条写清理由 —— 名单可判伪。
# 条目形态 (rel, 行内特征串, 为什么)。rel 以 "/" 结尾 = 整个包的**前缀规则**。
_ALLOWED_REDDIT_PREFIX = (
    ("vibedollar_v2/pipeline/providers/", "https://www.reddit.com",
     "providers 是**上游边界** (把档案回包里的 permalink 拼成我们的记录, 帖侧一直如此); "
     "它们拼得对不对由读取侧 abs_reddit_url 幂等兜底 —— 此处不重复归一"),
    ("vibedollar_v2/pipeline/post_store.py", "_REDDIT_ABS_PREFIX =",
     "**单一真源定义**的前缀常量 (只有 abs_reddit_url 用它拼接)"),
    ("vibedollar_v2/pipeline/outreach_monitor.py", '"permalink": f"https://www.reddit.com/r/',
     "触达监控: 用帖 id + 评论 id **现拼**『你自己那条评论』的链接 (与评论线索归一无关)"),
    ("vibedollar_v2/pipeline/providers/arctic_shift_provider.py",
     "https://www.reddit.com{permalink}",
     "帖侧上游构造 (provider 把相对 permalink 拼成绝对, 早于本 P3 就存在)"),
    ("vibedollar_v2/pipeline/providers/arctic_shift_provider.py",
     "permalink = (f\"https://www.reddit.com/r/",
     "评论侧**兜底**构造 (仅在回包没带 permalink 时就地拼绝对, 3 处同款 —— "
     "属上游构造非归一; 带 permalink 时原样透传, 由读取侧单点归一)"),
    ("vibedollar_v2/pipeline/sub_safety.py",
     "\"rules_url\": f\"https://www.reddit.com/r/{name}/about/rules/\"",
     "版规页链接 (不是线索 URL, 与评论归一无关)"),
)


def _scan_prefix() -> list:
    hits = []
    for dp, dn, fn in os.walk(ROOT / "vibedollar_v2"):
        dn[:] = [d for d in dn if d != "__pycache__"]
        for f in sorted(fn):
            if not f.endswith(".py"):
                continue
            p = Path(dp) / f
            rel = str(p.relative_to(ROOT)).replace(os.sep, "/")
            src = p.read_text(encoding="utf-8", errors="replace")
            if "reddit.com" not in src:
                continue
            for i, ln in enumerate(src.splitlines(), 1):
                s = ln.strip()
                if ABS not in ln:
                    continue
                # 注释/文档里的举例 (markdown 列表项) 不算"实现"
                if s.startswith(("-", "*", "#")):
                    continue
                hits.append((rel, i, s[:100]))
    return hits


print("== G. 静态守卫: 归一只有一处定义 + 一个出口 ==")
_SRC_PS = (ROOT / "vibedollar_v2" / "pipeline" / "post_store.py").read_text(encoding="utf-8")
_SRC_PM = (ROOT / "vibedollar_v2" / "pipeline" / "product_match.py").read_text(encoding="utf-8")
check("G1 ★归一函数只在 post_store 定义一次 (def abs_reddit_url 计数 = 1)",
      _SRC_PS.count("def abs_reddit_url(") == 1
      and sum(1 for p in (ROOT / "vibedollar_v2").rglob("*.py")
              if "def abs_reddit_url(" in p.read_text(encoding="utf-8")) == 1)
check("G2 ★评论->候选的唯一漏斗 (fts_match_comments) 两个返回分支都过 _norm_urls",
      _SRC_PS.count("_norm_urls(") == 3,  # 1 定义 + 2 调用 (PG / sqlite)
      f"count={_SRC_PS.count('_norm_urls(')}")
check("G3 ★候选侧不再自己拼 URL (product_match 里没有 https://www.reddit.com)",
      ABS not in _SRC_PM)
_hits = _scan_prefix()
_unlisted = []
for rel, ln, txt in _hits:
    _ok = False
    for a_rel, a_sub, _why in _ALLOWED_REDDIT_PREFIX:
        if a_rel.endswith("/"):                      # 包前缀规则
            _ok = rel.startswith(a_rel) and a_sub in txt
        else:
            _ok = rel == a_rel and a_sub in txt
        if _ok:
            break
    if not _ok:
        _unlisted.append((rel, ln, txt))
check("G4 ★没有别处手写 reddit 绝对拼接 (名单外 0 命中)", not _unlisted, str(_unlisted[:4]))
check("G5 白名单每条都带**为什么** (可审计)",
      all(len(t) == 3 and len(t[2]) > 8 for t in _ALLOWED_REDDIT_PREFIX))

if not DSN:
    print("\n(未设 VIBEDOLLAR_PG_DSN — 跳过 E/I 段)")
else:
    if "test" not in DSN.rsplit("/", 1)[-1]:
        print(f"REFUSE: 目标库名不含 'test' → 拒绝在非临时库上跑 ({DSN.rsplit('/',1)[-1]})")
        sys.exit(2)
    os.environ["VIBEDOLLAR_PG_DSN"] = DSN
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
    from vibedollar_v2.pipeline import post_store as PS

    print("== E. 纯函数 abs_reddit_url ==")
    check("E1 相对路径 -> 绝对", PS.abs_reddit_url(REL) == ABS + REL)
    check("E2 ★已是绝对 -> 原样 (不重复拼接)",
          PS.abs_reddit_url(ABS + REL) == ABS + REL)
    check("E3 协议相对 // -> https:", PS.abs_reddit_url("//www.reddit.com/x") == "https://www.reddit.com/x")
    check("E4 裸域 -> 补 https://www.reddit.com",
          PS.abs_reddit_url("reddit.com/r/x") == ABS + "/r/x")
    check("E5 空值 -> 空串 (不炸)", PS.abs_reddit_url("") == "" and PS.abs_reddit_url(None) == "")
    check("E6 其它协议原样", PS.abs_reddit_url("https://redd.it/abc") == "https://redd.it/abc")
    check("E7 ★幂等 (逆测: 调用两次 == 调用一次)",
          PS.abs_reddit_url(PS.abs_reddit_url(REL)) == PS.abs_reddit_url(REL)
          and PS.abs_reddit_url(REL).count(ABS) == 1)

    print("== I. PG 集成: 相对入库 -> 出口与候选都是绝对 ==")
    import vibedollar_v2.mcp_server as S
    from vibedollar_v2.pipeline import product_match as PM

    conn = S._init_db()
    conn.execute("DELETE FROM comment_store WHERE sub LIKE 'testp3%'")
    conn.execute("DELETE FROM lead_pool WHERE api_key=? OR sub_id=?", (KEY, SUB))
    conn.execute("DELETE FROM product_keywords WHERE product_id=?", (PID,))
    conn.execute("DELETE FROM product_sub_list WHERE sub_id=?", (SUB,))
    conn.execute("DELETE FROM product_subs WHERE api_key=? OR id=?", (KEY, SUB))
    conn.execute("DELETE FROM products WHERE product_id=? OR name=?", (PID, PROD))
    conn.execute("DELETE FROM api_keys WHERE api_key=?", (KEY,))
    conn.execute("DELETE FROM pd_cursor WHERE key LIKE ?", (f"comment_since:{PID}:%",))
    conn.commit()
    conn.execute(
        "INSERT INTO api_keys (api_key, email, credit_usd, credit_cny, billing_currency, "
        "created_at, status, tier, account_kind, is_marketing) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (KEY, "t_p3url@test.local", 0.0, 0.0, "usd", NOW, "active", "pro", "test", 0))
    conn.execute("INSERT INTO products (product_id, name, created_at) VALUES (?,?,?)",
                 (PID, PROD, NOW))
    conn.execute(
        "INSERT INTO product_subs (id, api_key, product, status, created_at, track_type, "
        "enable_competitor_kw, signal_min_weight, domain, product_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (SUB, KEY, PROD, "active", NOW, "outreach", 1, 25, "", PID))
    conn.commit()

    PS.upsert_comments([{
        "comment_id": "p3rel", "body": "market research url guard body",
        "author": "real_user", "subreddit": "testp3sub", "link_id": "t3_p3q1",
        "score": 1, "created_utc": 1789000000, "permalink": REL}])
    _stored = conn.execute("SELECT url FROM comment_store WHERE comment_id='p3rel'").fetchone()
    check("I1 comment_store 写入侧保持原样 (相对) —— 归一在读取侧单点",
          str(_stored[0]) == REL, str(_stored[0]))
    _hits = PS.fts_match_comments("market", subs=["testp3sub"], limit=None,
                                  since="")
    _u = [h.get("url") for h in _hits if h.get("comment_id") == "p3rel"]
    check("I2 ★fts_match_comments 出口就是绝对路径 (历史相对行同样被覆盖)",
          _u == [ABS + REL], str(_u))
    PM._match_comments(PID, ["market"], {"api_key": KEY}, SUB, ["market"],
                       subs=["testp3sub"])
    _lp = conn.execute("SELECT url FROM lead_pool WHERE sub_id=? AND comment_id='p3rel'",
                       (SUB,)).fetchone()
    check("I3 ★候选落库是绝对路径 (客户复制即可打开)",
          _lp is not None and str(_lp[0]) == ABS + REL,
          str(_lp[0]) if _lp else "缺行")

    conn.execute("DELETE FROM comment_store WHERE sub LIKE 'testp3%'")
    conn.execute("DELETE FROM lead_pool WHERE api_key=? OR sub_id=?", (KEY, SUB))
    conn.execute("DELETE FROM product_keywords WHERE product_id=?", (PID,))
    conn.execute("DELETE FROM product_sub_list WHERE sub_id=?", (SUB,))
    conn.execute("DELETE FROM product_subs WHERE api_key=? OR id=?", (KEY, SUB))
    conn.execute("DELETE FROM products WHERE product_id=? OR name=?", (PID, PROD))
    conn.execute("DELETE FROM api_keys WHERE api_key=?", (KEY,))
    conn.execute("DELETE FROM pd_cursor WHERE key LIKE ?", (f"comment_since:{PID}:%",))
    conn.commit()
    conn.close()

fails = [r for r in _RESULTS if not r[0]]
print(f"\n=== {len(_RESULTS) - len(fails)}/{len(_RESULTS)} PASS ===")
for _, name, detail in fails:
    print(f"FAILED: {name} {detail}")
sys.exit(1 if fails else 0)
