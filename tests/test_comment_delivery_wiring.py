"""P0-4 评论交付保护 —— 接线守卫 (2026-09-18)。

背景 (生产实测, tests/test_comment_delivery_live.py 的结论):
  ① 真实主链路交付评论后 delivered_log.comment_id = '' —— 旧代码把"记 comment_id"
     放在 if not _snap.strip(): 分支里, 而 C5 在**领取时**已把评论正文写进 lead_pool.body
     → 该分支永不进入 → comment_id 恒空 → 清理侧反连接失效, 已交付评论照样被删 (实测 D3);
  ② metrics.delivered_body 旧顺序 post_store 先于 comment_store → 父帖在语料里时
     交付正文串成父帖正文且 _id='' (实测 Case C FAIL)。

运行: python tests/test_comment_delivery_wiring.py
"""
import os
import sqlite3
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

PASSED = FAILED = SKIPPED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


with open(os.path.join(_ROOT, "vibedollar_v2", "mcp_server.py"), encoding="utf-8") as f:
    _MCP = f.read()
with open(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "metrics.py"), encoding="utf-8") as f:
    _MET = f.read()

print("== S. 交付侧接线 (静态) ==")
check("S1 交付查询带上 lead_pool.comment_id / kw_type",
      "COALESCE(comment_id,''), COALESCE(kw_type,'')" in _MCP)
check("S2 ★comment_id 在**空正文分支之外**赋值 (旧 bug: 只在 if not _snap.strip() 里)",
      '_is_comment = (lead[8] or "") == "comment"' in _MCP
      and '_cid = (lead[7] or "") if _is_comment else ""' in _MCP)
check("S3 空正文分支仍保留多源回退, 且**不覆盖**已确定的 _cid",
      "if not _cid:" in _MCP and "want_id=True" in _MCP)
check("S4 ★metrics: 评论候选**先查评论**再回退父帖 (Case C: 父帖正文串味)",
      "if pid and _is_comment:" in _MET and "_is_comment = (row[2] or \"\") == \"comment\"" in _MET)
check("S5 metrics 仍带 comment_id 出参 (want_id 三元组)",
      'return (row[1], "comment_store", _id) if want_id else (row[1], "comment_store")' in _MET)

print("== D. delivered_body 真跑 (sqlite, 5 例) ==")


def _db():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE lead_pool(api_key TEXT, sub_id TEXT, url_hash TEXT, body TEXT, "
              "comment_id TEXT, kw_type TEXT)")
    c.execute("CREATE TABLE post_store(post_id TEXT, body TEXT)")
    c.execute("CREATE TABLE comment_store(comment_id TEXT, post_id TEXT, url TEXT, body TEXT)")
    return c


try:
    from vibedollar_v2.pipeline.metrics import delivered_body as _db_fn
except Exception as e:  # noqa: BLE001
    _db_fn = None
    print("  [dbg] import 失败: %s" % str(e)[:120])

URL = "https://reddit.com/r/x/comments/PID/cslug/"

if _db_fn is None:
    print("  SKIP D1-D5 (本机 import 不了 metrics: 缺 psycopg2 等)")
    SKIPPED += 5
else:
    # 1) 评论候选: lead.body 空 + 评论在库 → 评论正文 + 评论 id
    c = _db()
    c.execute("INSERT INTO lead_pool VALUES(?,?,?,?,?,?)", ("k", "s1", "h1", "", "CID1", "comment"))
    c.execute("INSERT INTO comment_store VALUES(?,?,?,?)", ("CID1", "PID", URL, "COMMENT BODY"))
    check("D1 评论候选 + lead 无正文 → comment_store + 评论 id",
          _db_fn(c, "k", "s1", URL, "h1", want_id=True) == ("COMMENT BODY", "comment_store", "CID1"))
    # 2) ★核心回归: 评论候选 + lead.body 非空(领取时已附着) → 仍要带出评论 id
    c = _db()
    c.execute("INSERT INTO lead_pool VALUES(?,?,?,?,?,?)", ("k", "s2", "h2", "LEAD BODY", "CID2", "comment"))
    c.execute("INSERT INTO comment_store VALUES(?,?,?,?)", ("CID2", "PID", URL, "COMMENT BODY"))
    check("D2 ★评论候选 + lead 有正文 → (正文, lead_pool, **评论 id**) —— 旧代码这里是空",
          _db_fn(c, "k", "s2", URL, "h2", want_id=True) == ("LEAD BODY", "lead_pool", "CID2"))
    # 3) ★Case C 回归: 父帖也在 post_store 里 → 仍取评论, 不串父帖正文
    c = _db()
    c.execute("INSERT INTO lead_pool VALUES(?,?,?,?,?,?)", ("k", "s3", "h3", "", "CID3", "comment"))
    c.execute("INSERT INTO comment_store VALUES(?,?,?,?)", ("CID3", "PID", URL, "COMMENT BODY"))
    c.execute("INSERT INTO post_store VALUES(?,?)", ("PID", "PARENT POST BODY"))
    check("D3 ★父帖在 post_store 时仍取评论正文 + 评论 id (Case C 回归)",
          _db_fn(c, "k", "s3", URL, "h3", want_id=True) == ("COMMENT BODY", "comment_store", "CID3"))
    # 4) 帖候选: 行为不变 (父帖正文, 无 id)
    c = _db()
    c.execute("INSERT INTO lead_pool VALUES(?,?,?,?,?,?)", ("k", "s4", "h4", "", "", "post"))
    c.execute("INSERT INTO post_store VALUES(?,?)", ("PID", "PARENT POST BODY"))
    check("D4 帖候选行为不变 → (父帖正文, post_store, '')",
          _db_fn(c, "k", "s4", URL, "h4", want_id=True) == ("PARENT POST BODY", "post_store", ""))
    # 5) 评论候选 + 评论正文取自 lead_pool 但库里没评论行 → 仍然带 id (定位字段)
    c = _db()
    c.execute("INSERT INTO lead_pool VALUES(?,?,?,?,?,?)", ("k", "s5", "h5", "LEAD BODY", "CID5", "comment"))
    check("D5 评论行不在语料池时也带 comment_id (交付行定位不丢)",
          _db_fn(c, "k", "s5", URL, "h5", want_id=True) == ("LEAD BODY", "lead_pool", "CID5"))

print()
print("PASSED=%d FAILED=%d SKIPPED=%d" % (PASSED, FAILED, SKIPPED))
sys.exit(1 if FAILED else 0)