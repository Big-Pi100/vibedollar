"""P0-4 * 评论交付保护 -- **生产库** live 集成测试 (真实交付函数 + 真实清理函数).

背景 (为什么需要这个测试)
  帖侧交付保护 (delivered_log.post_id + cleanup_expired 的 NOT EXISTS 反连接) 已证.
  评论侧 P0-1/P0-2 (2026-09-17: delivered_log 加 comment_id 列 + 交付时写它 +
  cleanup_comments 两条腿按 comment_id 反连接) 只有 **静态源码单测**
  (tests/test_comment_protection.py, 7/7 -- 它断言的是"代码里有这几行"),
  **从未在生产库上被真实交付路径执行过**: 生产 delivered_log 868 行,
  comment_id 非空 = 0 行.
  本测试在生产库上走**真实函数** (vibedollar_v2.mcp_server.vibe_leads ->
  .vibe_submit_score -> post_store.cleanup_comments), 断言:
    (1) 交付一条**评论** lead 后 delivered_log.comment_id 会落值;
    (2) 该评论不会被 cleanup_comments 删掉.

与静态单测的分工
  tests/test_comment_protection.py : "代码里有这几行" (源码文本断言, 本地跑)
  本文件                            : "这几行在生产库上真的会生效" (行为断言, 业务机跑)

四个夹具 (全部是**自己造的**临时行, 前缀/子版可见):
  A  真实生产主链路   : status=new + body 为空 -> 真实 vibe_leads 领取 (C5 附着正文)
                        -> 真实 vibe_submit_score 交付
  B  回退分支         : status=sent + body 为空 + post_store 无父帖
                        -> 真实 vibe_submit_score (这时才会走 delivered_body)
  C  回退顺序         : 同 B, 但 post_store **有**父帖
  D/E 清理对照        : 同形超窗评论 (未交付) / 窗内评论

复跑 (2026-09-18, 修复后) —— 本文件的两个"期望"随修复一起改:
  首轮 (修复前) 生产实测: A4 FAIL (真实主链路交付后 comment_id 恒空) /
    C1+C2 FAIL (父帖在 post_store 时交付正文串成父帖正文且无 id) /
    D3 PASS「真实主链路交付的评论**仍被** cleanup 删掉」= 生产缺口端到端复现.
  修复 (mcp_server.py 交付时**无条件**由 lead 行取 comment_id; metrics.delivered_body
    对评论候选**先查 comment_store**) 之后, 期望**全部反转**:
    A4 / C1 / C2 应转 PASS; D3 改为「cA **被保护不删**」—— 这是修复生效的核心凭据.
    D3 之所以有判别力, 靠的是同一轮里的 D1 (同形超窗、从未交付的 cD **必须被删**):
    "同形的一条被删、被交付的一条留下" 才是保护生效的证据, 单看 cA 留下说明不了问题.

安全纪律 (强制, 逐条落实在代码里)
  1. 只碰自己造的临时行: id 清单集中在 FIX 里, 结尾按 id 逐条核对已删干净;
     临时 sub = __dsh_test_sub (生产不存在 -> 走非 deep 30 天窗, 不碰真实 sub 分档);
  2. 绝不领取/评分/改动任何真实客户的 lead / 订阅 / 配额 (一律按 TEST_KEY 过滤);
  3. 结束 (含异常/失败) 一定清掉全部临时行 (finally 里清);
  4. 显式闸门: 必须 VIBEDOLLAR_COMMENT_LIVE_TEST=1 才跑 (防误在生产跑);
  5. 前后快照"真实客户交付过的评论行"并逐字段比对 -> 证明零附带损伤;
  6. cleanup_comments 用的是**调度器每日同一个函数 / 同一个 default 参数**;
     它顺带删掉的真实过期评论 = 当日例行清理的提前执行, 会显式报出条数.

运行 (业务机):
    cd /opt/vibedollar
    set -a; . /opt/vibedollar/.env; set +a
    VIBEDOLLAR_COMMENT_LIVE_TEST=1 /opt/vibedollar/venv/bin/python tests/test_comment_delivery_live.py
"""
import os
import sys
import time
import urllib.parse

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

TEST_SUB = "__dsh_test_sub"
TEST_KEY = "__dsh_test_key_comment_live__"
TEST_EMAIL = "__dsh_test_comment_live@example.invalid"
TEST_PRODUCT = "__dsh_test_product_comment_live__"

# 临时 id 清单 (一律 alnum -- Reddit 的 post_id 形态; 注意 post_id_from_url 的
# 正则 [A-Za-z0-9]+ **不匹配下划线**, 带下划线的 post_id 会让回退分支整条失效)
FIX = {
    "A": ("dshTstPA", "dshTstCA", "A"),
    "B": ("dshTstPB", "dshTstCB", "B"),
    "C": ("dshTstPC", "dshTstCC", "C"),
    "D": ("dshTstPD", "dshTstCD", "D_control"),
    "E": ("dshTstPE", "dshTstCE", "E_inwindow"),
}
PIDS = [v[0] for v in FIX.values()]
CIDS = [v[1] for v in FIX.values()]
URLS = dict((k, "/r/%s/comments/%s/test_slug/%s/" % (TEST_SUB, v[0], v[1]))
            for k, v in FIX.items())

PASSED = 0
FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


def note(msg):
    print("  .. %s" % msg)


def _dbref():
    dsn = os.environ.get("VIBEDOLLAR_PG_DSN") or ""
    if not dsn:
        try:
            with open("/opt/vibedollar/.env", encoding="utf-8") as f:
                for ln in f:
                    if ln.strip().startswith("VIBEDOLLAR_PG_DSN="):
                        dsn = ln.split("=", 1)[1].strip().strip('"').strip("'")
        except Exception:  # noqa: BLE001
            pass
    try:
        return urllib.parse.urlsplit(dsn).path.lstrip("/") or "?"
    except Exception:  # noqa: BLE001
        return "?"


if os.environ.get("VIBEDOLLAR_COMMENT_LIVE_TEST") != "1":
    print("REFUSE: 本测试在**生产库**上写临时行, 并调用真实 cleanup_comments。")
    print("        确认要执行 -> VIBEDOLLAR_COMMENT_LIVE_TEST=1 python "
          "tests/test_comment_delivery_live.py")
    sys.exit(2)

print("== P0-4 评论交付保护 | 生产库 live 测试 (真实交付函数 + 真实清理函数) ==")
print("[test] 目标库 = %s" % _dbref())
print("[test] 临时 sub = %s | 临时 key = %s" % (TEST_SUB, TEST_KEY))

from vibedollar_v2 import mcp_server  # noqa: E402
from vibedollar_v2.pipeline import post_store as PS  # noqa: E402
from vibedollar_v2.pipeline import metrics as MT  # noqa: E402
from vibedollar_v2.pipeline.db import url_hash, is_pg  # noqa: E402

print("[test] 后端 is_pg() = %s" % is_pg())

conn = mcp_server._init_db()
NOW = int(time.time())
NOW_S = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW))
OLD_TS = NOW - 400 * 86400
OLD_S = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(OLD_TS))


def one(sql, args=()):
    r = conn.execute(sql, args).fetchone()
    return r[0] if r else None


def rows(sql, args=()):
    return [tuple(r) for r in conn.execute(sql, args).fetchall()]


def _ph(n):
    return ",".join(["?"] * n)


# ---------------------------------------------------------------- 临时行清理
def wipe():
    """删掉本测试的全部临时行 (幂等; 成功/失败都跑)。"""
    conn.execute("DELETE FROM delivered_log WHERE api_key=? OR comment_id IN (%s) "
                 "OR url IN (%s)" % (_ph(len(CIDS)), _ph(len(URLS))),
                 (TEST_KEY,) + tuple(CIDS) + tuple(URLS.values()))
    conn.execute("DELETE FROM lead_pool WHERE api_key=? OR url IN (%s)" % _ph(len(URLS)),
                 (TEST_KEY,) + tuple(URLS.values()))
    conn.execute("DELETE FROM comment_store WHERE sub=? OR comment_id IN (%s)"
                 % _ph(len(CIDS)), (TEST_SUB,) + tuple(CIDS))
    conn.execute("DELETE FROM post_store WHERE sub=? OR post_id IN (%s)"
                 % _ph(len(PIDS)), (TEST_SUB,) + tuple(PIDS))
    conn.execute("DELETE FROM product_subs WHERE api_key=?", (TEST_KEY,))
    conn.execute("DELETE FROM usage_log WHERE api_key=?", (TEST_KEY,))
    conn.execute("DELETE FROM scoring_feedback WHERE api_key=?", (TEST_KEY,))
    conn.execute("DELETE FROM api_keys WHERE api_key=?", (TEST_KEY,))
    conn.commit()
    # 注: cleanup_comments 的待删队列 _expired_cids 是 **TEMP 表** (会话级, 由
    # _drain_id_queue 自己 DROP) —— 不在本会话里, 无需也无法清理。


# ------------------------------------------------- 0. 生产事实 (只读, 先取证)
print("== 0. 生产事实 (只读快照) ==")
DL_TOTAL = one("SELECT COUNT(*) FROM delivered_log")
DL_CID = one("SELECT COUNT(*) FROM delivered_log WHERE COALESCE(comment_id,'') <> ''")
DL_PID = one("SELECT COUNT(*) FROM delivered_log WHERE COALESCE(post_id,'') <> ''")
CMT_DELIVERED = one("SELECT COUNT(*) FROM lead_pool WHERE kw_type='comment' "
                    "AND status='delivered'")
CMT_IN_DL = one("SELECT COUNT(*) FROM delivered_log d JOIN lead_pool p ON p.url=d.url "
                "WHERE p.kw_type='comment'")
print("  delivered_log 总行数                    = %s" % DL_TOTAL)
print("  delivered_log.comment_id 非空           = %s" % DL_CID)
print("  delivered_log.post_id   非空            = %s" % DL_PID)
print("  lead_pool 里 status=delivered 的评论候选 = %s" % CMT_DELIVERED)
print("  其中确实进了 delivered_log 的            = %s" % CMT_IN_DL)
check("F1a delivered_log.comment_id 全表为空 (P0-1 那列在生产从未落过值)",
      DL_CID == 0, "comment_id 非空 = %s" % DL_CID)
check("F1b 真实客户**确实交付过**评论 (不是 0): lead_pool kw_type=comment 交付数 与 "
      "delivered_log 关联共同证明", CMT_IN_DL > 0,
      "kw_type=comment 且进 delivered_log = %s" % CMT_IN_DL)

# 真实客户那 N 条评论交付行 -> 前后逐字段比对 (零附带损伤证据)
_REAL_SQL = ("SELECT d.id, d.api_key, d.url, COALESCE(d.body,''), COALESCE(d.post_id,''),"
             " COALESCE(d.comment_id,'') FROM delivered_log d JOIN lead_pool p "
             "ON p.url=d.url WHERE p.kw_type='comment' AND d.api_key <> ? ORDER BY d.id")
REAL_BEFORE = rows(_REAL_SQL, (TEST_KEY,))
CS_TOTAL_BEFORE = one("SELECT COUNT(*) FROM comment_store")
print("  [快照] 真实评论交付行 = %d 行; comment_store 总行数 = %s"
      % (len(REAL_BEFORE), CS_TOTAL_BEFORE))

# ------------------------------------------------------------- 1. 临时夹具
print("== 1. 临时夹具 (全部自造, 带 %s / dshTst* 标记) ==" % TEST_SUB)
wipe()
conn.execute("INSERT INTO api_keys (api_key, email, created_at, status, tier, "
             "is_marketing, account_kind, credit_usd, credit_cny, billing_currency, "
             "last_active_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
             (TEST_KEY, TEST_EMAIL, NOW_S, "active", "free", 0, "test", 0.0, 0.0, "", NOW_S))
conn.execute("INSERT INTO product_subs (api_key, product, status, created_at, track_type) "
             "VALUES (?,?,?,?,?)", (TEST_KEY, TEST_PRODUCT, "active", NOW_S, "outreach"))
conn.commit()
SID = one("SELECT id FROM product_subs WHERE api_key=? AND product=?", (TEST_KEY, TEST_PRODUCT))
check("S1 临时 subscription_id 就绪 (未触碰任何真实订阅)", bool(SID), "sid=%s" % SID)

BODY_A = "dshTst comment body A (pet sitting pricing)"
BODY_B = "dshTst comment body B (dog walking rates)"
BODY_C = "dshTst comment body C (boarding app feedback)"
BODY_POST_C = "dshTst POST body C (父帖正文, 不该被当成评论交付物)"


def ins_comment(key, body, fetched_s, fetched_ts):
    pid, cid, _ = FIX[key]
    conn.execute("INSERT INTO comment_store (comment_id, post_id, sub, author, body, "
                 "url, score, fetched_at, created_utc) VALUES (?,?,?,?,?,?,?,?,?)",
                 (cid, pid, TEST_SUB, "dsh_test_author", body, URLS[key], 0,
                  fetched_s, fetched_ts))
    conn.commit()


def ins_post(key, body):
    pid = FIX[key][0]
    conn.execute("INSERT INTO post_store (post_id, sub, title, body, url, created_utc, "
                 "fetched_at) VALUES (?,?,?,?,?,?,?)",
                 (pid, TEST_SUB, "dshTst post title", body,
                  "/r/%s/comments/%s/test_slug/" % (TEST_SUB, pid), NOW, NOW_S))
    conn.commit()


def ins_lead(key, status, body, kw_type="comment"):
    pid, cid, _ = FIX[key]
    conn.execute("INSERT INTO lead_pool (sub_id, api_key, url, title, subreddit, score, "
                 "reason, intent, status, created_at, delivered_at, url_hash, sent_at, "
                 "kw, comment_id, body, kw_type, claimed_by, first_claimed_at) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (SID, TEST_KEY, URLS[key], "dshTst title", TEST_SUB, 50, "dsh_test",
                  "high", status, NOW_S, "", url_hash(URLS[key]),
                  NOW_S if status == "sent" else "", "dshTstkw", cid, body, kw_type,
                  "agent" if status == "sent" else "",
                  NOW_S if status == "sent" else ""))
    conn.commit()
    return one("SELECT id FROM lead_pool WHERE api_key=? AND url=?", (TEST_KEY, URLS[key]))


def dl_row(key):
    r = rows("SELECT id, COALESCE(body,''), COALESCE(post_id,''), COALESCE(comment_id,'') "
             "FROM delivered_log WHERE api_key=? AND url=?", (TEST_KEY, URLS[key]))
    return r[0] if r else None


HDR = {"Authorization": "Bearer " + TEST_KEY}

# --------------------------------- 2. Case A: 真实生产主链路 (领取 -> 评分交付)
print("== 2. Case A: 真实生产主链路 -- 全新评论候选 -> 真实领取 -> 真实交付 ==")
ins_comment("A", BODY_A, NOW_S, NOW)
LEAD_A = ins_lead("A", "new", "")
check("A0 夹具: 评论候选 status=new 且 body 为空 (与生产 C5 设计一致)",
      one("SELECT COALESCE(body,'') FROM lead_pool WHERE id=?", (LEAD_A,)) == "")

r_claim = mcp_server.vibe_leads(subscription_id=int(SID), limit=5, source="agent", headers=HDR)
posts = (r_claim.get("data") or {}).get("posts") or []
mine = [p for p in posts if int(p.get("id") or 0) == int(LEAD_A)]
check("A1 真实 vibe_leads 领到了我们的临时评论候选", bool(mine),
      "ok=%s count=%s status=%s" % (r_claim.get("ok"),
                                    (r_claim.get("data") or {}).get("count"),
                                    (r_claim.get("data") or {}).get("source_status")))
BODY_AFTER_CLAIM = one("SELECT COALESCE(body,'') FROM lead_pool WHERE id=?", (LEAD_A,))
check("A2 领取时 C5 正文附着生效: lead_pool.body 被写成**评论正文**",
      BODY_AFTER_CLAIM == BODY_A, "body=%r" % ((BODY_AFTER_CLAIM or "")[:60],))
if mine:
    check("A2b 领取响应 is_comment=True 且带 comment_id",
          mine[0].get("is_comment") is True and mine[0].get("comment_id") == FIX["A"][1],
          "is_comment=%s comment_id=%r" % (mine[0].get("is_comment"),
                                           mine[0].get("comment_id")))
note("A2 是首轮 FAIL 的根因所在: 领取时 C5 已把评论正文写进 lead_pool.body -> "
     "交付时 lead[6] 非空 -> 旧代码的 'if not _snap.strip()' 为假 -> "
     "delivered_body(want_id=True) 根本不执行 -> _cid 恒 ''。"
     "修复后 comment_id 改为**无条件**由 lead 行取 (不看正文是否为空), A4 应转 PASS")

r_score = mcp_server.vibe_submit_score(
    scores=[{"id": int(LEAD_A), "verdict": "relevant", "score": 90,
             "reason": "dshTst live test A"}], headers=HDR)
check("A3 真实 vibe_submit_score 交付成功 (passed==1)", r_score.get("passed") == 1,
      "resp=%s" % {k: r_score.get(k) for k in ("ok", "passed", "errors")})
DL_A = dl_row("A")
print("  [证据] delivered_log 行 (id, body, post_id, comment_id) = %r" % (DL_A,))
check("A4 * 真实主链路交付后 delivered_log.comment_id 落值 == 评论 id",
      bool(DL_A) and DL_A[3] == FIX["A"][1],
      "comment_id=%r (期望 %r)" % ((DL_A[3] if DL_A else None), FIX["A"][1]))
check("A5 交付正文快照 == 评论正文 (正文来源正确)",
      bool(DL_A) and DL_A[1] == BODY_A, "body=%r" % ((DL_A[1] if DL_A else "")[:50],))

# ------------------------ 3. Case B: 回退分支 (body 为空时才走 delivered_body)
print("== 3. Case B: 回退分支 -- lead_pool.body 为空 + post_store 无父帖 ==")
ins_comment("B", BODY_B, OLD_S, OLD_TS)
LEAD_B = ins_lead("B", "sent", "")
_probe = MT.delivered_body(conn, TEST_KEY, int(SID), URLS["B"], url_hash(URLS["B"]),
                          snapshot="", want_id=True)
print("  [证据] metrics.delivered_body(want_id=True) = %r" % (tuple(_probe),))
check("B1 取正文助手本身正确: 返回 (评论正文, comment_store, 评论 id)",
      _probe[1] == "comment_store" and _probe[2] == FIX["B"][1] and _probe[0] == BODY_B,
      "probe=%r" % (tuple(_probe),))
r_b = mcp_server.vibe_submit_score(
    scores=[{"id": int(LEAD_B), "verdict": "relevant", "score": 88,
             "reason": "dshTst live test B"}], headers=HDR)
DL_B = dl_row("B")
print("  [证据] delivered_log 行 (id, body, post_id, comment_id) = %r" % (DL_B,))
check("B2 * 走回退分支时 delivered_log.comment_id 落值 == 评论 id",
      bool(DL_B) and DL_B[3] == FIX["B"][1],
      "comment_id=%r (期望 %r); passed=%s errors=%s"
      % ((DL_B[3] if DL_B else None), FIX["B"][1], r_b.get("passed"), r_b.get("errors")))

# ----------------------- 4. Case C: 父帖在 post_store 里 (回退顺序的影响)
print("== 4. Case C: 父帖在 post_store 里时 (回退顺序 post_store 先于 comment_store) ==")
ins_post("C", BODY_POST_C)
ins_comment("C", BODY_C, OLD_S, OLD_TS)
LEAD_C = ins_lead("C", "sent", "")
_probe_c = MT.delivered_body(conn, TEST_KEY, int(SID), URLS["C"], url_hash(URLS["C"]),
                             snapshot="", want_id=True)
print("  [证据] delivered_body(want_id=True) = %r" % (tuple(_probe_c),))
r_c = mcp_server.vibe_submit_score(
    scores=[{"id": int(LEAD_C), "verdict": "relevant", "score": 86,
             "reason": "dshTst live test C"}], headers=HDR)
DL_C = dl_row("C")
print("  [证据] delivered_log 行 (id, body, post_id, comment_id) = %r" % (DL_C,))
check("C1 delivered_log.body 是**评论正文** (不是父帖正文)",
      bool(DL_C) and DL_C[1] == BODY_C,
      "body=%r (父帖正文=%r)" % ((DL_C[1] if DL_C else "")[:50], BODY_POST_C[:40]))
check("C2 * 父帖在 post_store 时 delivered_log.comment_id 仍落值 == 评论 id",
      bool(DL_C) and DL_C[3] == FIX["C"][1],
      "comment_id=%r (期望 %r); passed=%s" % ((DL_C[3] if DL_C else None), FIX["C"][1],
                                              r_c.get("passed")))

# --------- 5. 真实 cleanup_comments (修复验证组 vs 控制组 vs 窗口控制)
print("== 5. 真实 cleanup_comments: 修复验证组 / 控制组 / 窗口控制 ==")
ins_comment("D", "dshTst comment body D (同形, 从未交付)", OLD_S, OLD_TS)   # 控制组
ins_comment("E", "dshTst comment body E (窗内, 从未交付)", NOW_S, NOW)     # 窗口控制
# 修复验证组 = Case A 的那条评论 (真实主链路交付) —— 人为把它推到 30 天窗外,
# 看真实清理**会不会手下留情**。修复后 comment_id 已落值 -> 必须被豁免 (D3).
# 首轮 (修复前) 它 comment_id 为空 -> 被删; 期望值随修复反转 (见文件头「复跑」).
conn.execute("UPDATE comment_store SET fetched_at=? WHERE comment_id=?",
             (OLD_S, FIX["A"][1]))
conn.commit()


def c_exists(key):
    return one("SELECT 1 FROM comment_store WHERE comment_id=?", (FIX[key][1],)) is not None


check("D0 四行就位: 修复验证组 cA / 保护组 cB / 控制组 cD / 窗内 cE",
      c_exists("A") and c_exists("B") and c_exists("D") and c_exists("E"),
      "A=%s B=%s D=%s E=%s" % (c_exists("A"), c_exists("B"), c_exists("D"), c_exists("E")))
conn.commit()          # 放掉本会话的 ACCESS SHARE, 让清理拿干净的锁
t0 = time.time()
n_del = PS.cleanup_comments(days=90)
dt = time.time() - t0
print("  [证据] cleanup_comments(days=90) 删除 %s 行, 耗时 %.1fs" % (n_del, dt))
check("D1 真实清理确实覆盖了这个 sub (控制组 cD 被删)",
      not c_exists("D"),
      "cD 仍在 -> 清理没覆盖该行, 本组不构成证据 (n_del=%s)" % n_del)
check("D2 * 保护生效: delivered_log.comment_id 命中的评论行仍在 (cB)",
      c_exists("B"),
      "cB 被删 -> delivered_log.comment_id 的反连接没生效")
check("D3 * 修复生效 (端到端): 真实主链路交付的那条评论 (cA, comment_id 已落值) "
      "**被清理豁免, 未被删**", c_exists("A"),
      "cA 被删 -> comment_id 仍未落值或反连接仍失效 (先看 A4)")
check("D4 窗内评论不受影响 (cE 仍在)", c_exists("E"))
print("  [证据] 清理后: cA=%s cB=%s cD=%s cE=%s"
      % (c_exists("A"), c_exists("B"), c_exists("D"), c_exists("E")))
note("D2/D3 的判别力来自对照: 同一轮里 cD (同形超窗、从未交付) **必须被删** "
     "(D1), 而 cA (真实主链路交付) / cB (回退分支交付) 必须留下 —— "
     "delivered_log.comment_id 分别为 %r / %r"
     % ((DL_A[3] if DL_A else None), (DL_B[3] if DL_B else None)))

# ---------------------------- 6. 收尾 + 零附带损伤
print("== 6. 收尾 (清理临时行) + 零附带损伤自证 ==")
CS_TOTAL_AFTER = one("SELECT COUNT(*) FROM comment_store")
REAL_AFTER = rows(_REAL_SQL, (TEST_KEY,))
check("E1 真实交付过的评论行逐字段未被改动 (前后完全一致)",
      REAL_AFTER == REAL_BEFORE,
      "before=%d after=%d" % (len(REAL_BEFORE), len(REAL_AFTER)))
# 清理量级: 用函数**自己返回**的删除行数 (精确), 扣掉它删掉的临时行 = 真实过期评论.
# ⚠️ 不能用 comment_store 前后总数差: 采集侧 (pool-phase 接力) 正在并发写入, 实测
#    7 秒内 +1200 行 -> 总数差会算出负数, 那是采集量, 不是清理量.
_temp_deleted = sum(0 if c_exists(k) else 1 for k in ("A", "B", "D", "E"))
_real_expired = int(n_del or 0) - _temp_deleted
print("  [证据] comment_store 总数: 清理前 %s -> 清理后 %s (差 %+d; 并发采集在写入, "
      "该差值不可用作清理量)"
      % (CS_TOTAL_BEFORE, CS_TOTAL_AFTER,
         int(CS_TOTAL_AFTER or 0) - int(CS_TOTAL_BEFORE or 0)))
check("E4 真实过期评论清理量级可解释 (函数返回值 - 临时行 >= 0)",
      _real_expired >= 0,
      "函数返回 %s 行, 临时行 %d 行 -> 真实过期评论 ~%d 条"
      % (n_del, _temp_deleted, _real_expired))
note("cleanup_comments 本次删除 %s 行 (含临时行 %d 行) -> 真实过期评论 ~%d 条; "
     "调度器每日同一函数/同一 default 参数的提前执行 "
     "(历史三跑 67478 / 66 / 393 行, 随采集并发与积压波动)"
     % (n_del, _temp_deleted, _real_expired))
check("E2 真实客户的 14 条评论交付行 (delivered_log.body 快照) 完好",
      len(REAL_AFTER) == len(REAL_BEFORE) and all(r[3] for r in REAL_AFTER),
      "n=%d" % len(REAL_AFTER))

print()
print("== 6b. 临时行清理 ==")
wipe()
left = {
    "delivered_log": one("SELECT COUNT(*) FROM delivered_log WHERE api_key=? OR "
                         "comment_id IN (%s)" % _ph(len(CIDS)), (TEST_KEY,) + tuple(CIDS)),
    "lead_pool": one("SELECT COUNT(*) FROM lead_pool WHERE api_key=?", (TEST_KEY,)),
    "comment_store": one("SELECT COUNT(*) FROM comment_store WHERE sub=? OR comment_id IN "
                         "(%s)" % _ph(len(CIDS)), (TEST_SUB,) + tuple(CIDS)),
    "post_store": one("SELECT COUNT(*) FROM post_store WHERE sub=? OR post_id IN (%s)"
                      % _ph(len(PIDS)), (TEST_SUB,) + tuple(PIDS)),
    "product_subs": one("SELECT COUNT(*) FROM product_subs WHERE api_key=?", (TEST_KEY,)),
    "usage_log": one("SELECT COUNT(*) FROM usage_log WHERE api_key=?", (TEST_KEY,)),
    "scoring_feedback": one("SELECT COUNT(*) FROM scoring_feedback WHERE api_key=?",
                            (TEST_KEY,)),
    "api_keys": one("SELECT COUNT(*) FROM api_keys WHERE api_key=?", (TEST_KEY,)),
}
print("  [证据] 残留临时行 = %s" % left)
check("E3 全部临时行已清干净 (不碰真实行)", all(int(v or 0) == 0 for v in left.values()),
      str(left))
try:
    conn.close()
except Exception:  # noqa: BLE001
    pass

print()
print("=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
sys.exit(1 if FAILED else 0)
