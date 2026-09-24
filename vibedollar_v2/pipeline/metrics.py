#!/usr/bin/env python3
"""v2 指标采集 (北极星数据源, 方案 #7/#A1)。

- vibe_mark_leads: 用户标记线索 有效/无效/已触达 → 有效线索率数据源
- vibe_get_delivered: 单条已交付详情 → 回访率埋点 (仅详情级调用记回访, 防翻页虚高)

表扩展 (v2, 迁移):
  delivered_log 加列: outcome TEXT (valid/invalid/contacted), marked_at TEXT,
                       revisit_count INT DEFAULT 0, last_revisit TEXT
"""
import os
import re
from vibedollar_v2.pipeline.db import db_conn, url_hash as _url_hash
import sqlite3
import time
from pathlib import Path

# 生产: VIBEDOLLAR_DB env 覆盖 (v2 部署在 /opt/vibedollar/vibedollar_v2/,
# parent³ 恰好 = /opt/vibedollar → data/mcp_store.db 生产库; 本地隔离测试库由 env 显式指)


def _conn():
    conn = db_conn()
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection):
    """迁移: delivered_log 加反馈/回访列 + 交付正文快照列 (幂等)。"""
    _cols = {r[1] for r in conn.execute("PRAGMA table_info(delivered_log)").fetchall()}
    if "outcome" not in _cols:
        conn.execute("ALTER TABLE delivered_log ADD COLUMN outcome TEXT DEFAULT ''")
        conn.execute("ALTER TABLE delivered_log ADD COLUMN marked_at TEXT DEFAULT ''")
    if "revisit_count" not in _cols:
        conn.execute("ALTER TABLE delivered_log ADD COLUMN revisit_count INT DEFAULT 0")
        conn.execute("ALTER TABLE delivered_log ADD COLUMN last_revisit TEXT DEFAULT ''")
    # 2026-09-12 (owner 定调 A→B→C): 交付物正文快照 + 帖子 id —— 交付那一刻
    # 的唯一可靠副本 (lead_pool 是临时副本 / post_store 是按 sub 分档过期的语料)
    if "body" not in _cols:
        conn.execute("ALTER TABLE delivered_log ADD COLUMN body TEXT DEFAULT ''")
    if "post_id" not in _cols:
        conn.execute("ALTER TABLE delivered_log ADD COLUMN post_id TEXT DEFAULT ''")
    conn.commit()


def store_metrics_exact(conn=None) -> dict:
    """**库存/覆盖/时间基准的精确值** (§3.42 后续, 2026-09-24) —— 每天算一次, 供巡检读缓存。

    为什么不当场在巡检里算: 这几个都是**全表聚合**, 1,265 万行 / 8.3 GB 实测 ——
    COUNT(*) 13.2s + COUNT(DISTINCT lower(sub)) 32.3s + created_utc=0 FILTER 26.2s +
    post_store COUNT(*) 33.1s ≈ **105s**, 而巡检有 240s 总预算 (实测已因此整段变红)。
    所以: 每日腿算精确值 → 落 run_log(event='store_metrics'); 巡检读缓存值 + 标注计算时刻,
    过旧就标 🟡 (报告里保留估算/抽样值), **绝不拿估算冒充精确**。

    返回 {comment_rows, comment_subs, post_rows, created_zero, created_total,
          created_zero_pct, duration_s}。
    """
    own = conn is None
    c = conn or _conn()
    t0 = time.time()
    try:
        comment_rows = int(c.execute("SELECT COUNT(*) FROM comment_store").fetchone()[0] or 0)
        comment_subs = int(c.execute(
            "SELECT COUNT(DISTINCT lower(sub)) FROM comment_store").fetchone()[0] or 0)
        cz = c.execute("SELECT COUNT(*) FILTER (WHERE COALESCE(created_utc,0)=0), COUNT(*) "
                       "FROM comment_store").fetchone()
        created_zero, created_total = int(cz[0] or 0), int(cz[1] or 0)
        post_rows = int(c.execute("SELECT COUNT(*) FROM post_store").fetchone()[0] or 0)
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
    return {"comment_rows": comment_rows, "comment_subs": comment_subs, "post_rows": post_rows,
            "created_zero": created_zero, "created_total": created_total,
            "created_zero_pct": (round(created_zero * 100.0 / created_total, 2)
                                 if created_total else None),
            "duration_s": round(time.time() - t0, 1)}


def post_id_from_url(url: str) -> str:
    """从 Reddit 链接抽帖子 id (base36) —— post_store/comment_store 的稳定键。

    2026-09-12: `post_store` 没有 url_hash, 而按整串 url 匹配会因尾斜杠/slug/
    域名前缀差异大量漏掉 (实测 sub 8 的 212 条交付: 按 url 只命中 5 条, 按 post
    id 命中 34 条) —— 所以多源回退必须按 post id 匹配, 不能按 url。
    """
    m = re.search(r"/comments/([A-Za-z0-9]+)", url or "")
    return m.group(1) if m else ""


def delivered_body(conn, api_key: str, sub_id: int, url: str, url_hash: str,
                   snapshot: str = "", want_id: bool = False):
    """按可靠性顺序取交付物正文, 返回 (body, 来源)。

    顺序: 交付快照 (delivered_log.body) → lead_pool → post_store → comment_store。

    为什么需要回退 (2026-09-12 事故 "弹窗正文都是空"): `lead_pool.body` 是**建候选
    时的临时副本**, 会随候选清理/重建消失; `post_store` 是**按 sub 分档过期的语料**
    (deep 90 天 / 其他 7 天 + 每 sub 最新 3000 条)。详情原来只查 lead_pool ——
    全库 868 条交付只命中 221 条, 多源并集 403 条, 也就是说**大部分"正文空"其实
    只是"没去别的表取"**, 而不是数据不存在。
    """
    # want_id (2026-09-17, P0-1): 正文来自**评论**时把 comment_id 一并带出 ——
    #   交付行要记它, cleanup_comments 才能像帖一样保护"已交付的正文"。
    #   默认 False → 仍是老的 2 元组 (调用方零改动)。
    _id = ""
    if snapshot:
        return (snapshot, "snapshot", _id) if want_id else (snapshot, "snapshot")
    # 2026-09-18 (P0-4 修复第二轮; 生产实测 Case C FAIL 的证据):
    #   旧顺序 post_store → comment_store 在"父帖也在语料里"时**先命中父帖正文**
    #   并返回 _id="" → 交付快照串成父帖正文、comment_id 又落空。评论候选必须**先查评论**。
    row = conn.execute(
        "SELECT COALESCE(body,''), COALESCE(comment_id,''), COALESCE(kw_type,'') "
        "FROM lead_pool WHERE api_key=? AND sub_id=? AND url_hash=? LIMIT 1",
        (api_key, sub_id, url_hash)).fetchone()
    _lcid = ""
    _is_comment = False
    if row:
        _lcid = str(row[1] or "")
        _is_comment = (row[2] or "") == "comment"
        if row[0]:
            # 评论候选: 即使正文来自 lead_pool, 也要把 comment_id 带出去 (P0-1 的初衷)
            return ((row[0], "lead_pool", _lcid) if want_id
                    else (row[0], "lead_pool"))
    pid = post_id_from_url(url)
    if pid and _is_comment:
        _cid = _lcid
        if not _cid:
            r = conn.execute("SELECT comment_id FROM comment_store "
                             "WHERE post_id=? AND url=? LIMIT 1", (pid, url)).fetchone()
            _cid = str(r[0] or "") if r else ""
        if _cid:
            r = conn.execute("SELECT body FROM comment_store WHERE comment_id=? LIMIT 1",
                             (_cid,)).fetchone()
            if r and (r[0] or ""):
                return (r[0], "comment_store", _cid) if want_id else (r[0], "comment_store")
        row = conn.execute(
            "SELECT comment_id, body FROM comment_store WHERE post_id=? AND url=? LIMIT 1",
            (pid, url)).fetchone()
        if row and (row[1] or ""):
            _id = str(row[0] or "")
            return (row[1], "comment_store", _id) if want_id else (row[1], "comment_store")
    if pid:
        row = conn.execute(
            "SELECT body FROM post_store WHERE post_id=? LIMIT 1", (pid,)).fetchone()
        if row and (row[0] or ""):
            return (row[0], "post_store", _id) if want_id else (row[0], "post_store")
        row = conn.execute(
            "SELECT comment_id, body FROM comment_store WHERE post_id=? AND url=? LIMIT 1",
            (pid, url)).fetchone()
        if row and (row[1] or ""):
            _id = str(row[0] or "")      # P0-1: 评论交付保护要用它
            return (row[1], "comment_store", _id) if want_id else (row[1], "comment_store")
    return ("", "", _id) if want_id else ("", "")


# MAX_MARK_LEADS (2026-08-26): lead_ids 上限 — 超大列表生成超长
# IN (...) 语句 (单用户自伤/资源滥用 — PG 参数上限 65535 附近 500)
MAX_MARK_LEADS = 500


# F1 (2026-09-06 管线级误判反馈闭环 ①): 交付后被标 invalid → 回灌源词降权。
# 根因: scoring_feedback 只收"领取时判不相关"的反馈 — 交付后被标无效的线索
# 永不进回灌链 → 源词 avg_score 恒 0 (344 aso tools 证据) → 误判词无惩罚。
# 修复: invalid 标记按 lead_pool 溯源 (url/api_key/sub_id) 找源词 kw, 以
# "等效 irrelevant 反馈"写入 scoring_feedback (consumed=0) — 由既有
# consume_feedback (每日) 统一降权 (-3/条, 可信度护栏/行业衰减全复用)。
# 幂等: 仅首次从非 invalid → invalid 才回灌 (prev!='invalid'); 重复标同 id 不双罚。
def _enqueue_invalid_penalty(conn, api_key: str, lead_ids: list[int], now: str) -> int:
    """invalid 交付线索 → 源词等效 irrelevant 反馈 (F1)。

    返回回灌条数。无源词 (kw 空/溯源失败) 的线索跳过 — 不伪造反馈。
    """
    if not lead_ids:
        return 0
    n = 0
    ph = ",".join("?" * len(lead_ids))
    rows = conn.execute(
        "SELECT dl.id, dl.url, dl.sub_id FROM delivered_log dl "
        "WHERE dl.api_key=? AND dl.id IN (%s)" % ph,
        [api_key] + lead_ids).fetchall()
    for lid, url, sub_id in rows:
        if not sub_id or not url:
            continue
        kw_row = conn.execute(
            # C5 (§2.4.2): lead_pool 唯一/查找索引改成 (sub_id, url_hash) ——
            # 按 url 原文查会退化成全表扫描, 这里改用同一 md5
            "SELECT kw, id FROM lead_pool WHERE sub_id=? AND api_key=? AND url_hash=? "
            "AND kw IS NOT NULL AND kw!='' LIMIT 1",
            (sub_id, api_key, _url_hash(url))).fetchone()
        if not kw_row:
            continue  # 池行已清 (仅 rejected 30 天清理会删) 或 kw 缺失 — 溯源失败
        conn.execute(
            "INSERT INTO scoring_feedback (api_key, sub_id, lead_id, url, "
            "user_verdict, user_score, user_reason, kw, scored_at, consumed, "
            "sys_verdict, replied_at, reply) "
            "VALUES (?,?,?,?,?,?,?,?,?,0,?,?,?)",
            (api_key, sub_id, kw_row[1], url, "irrelevant", 0,
             "delivered-invalid", kw_row[0], now,
             # 2026-09-14 (§13.12 第 3 步): 这三列原先省略 → 吃到被多重转义污染的
             # 默认值 (实测 sys_verdict 22,776 行 / replied_at 22,779 / reply 22,779
             # 写成 2 字节的 ''), 导致"系统已评分且与用户不一致"被误判。
             "", "", ""))
        n += 1
    return n


def mark_leads(api_key: str, lead_ids: list[int], outcome: str) -> dict:
    """标记线索结果 (vibe_mark_leads 实现)。

    outcome: valid | invalid | contacted
    F1 (2026-09-06): outcome='invalid' 时溯源源词回灌降权信号 (等效 irrelevant)。
    """
    if outcome not in ("valid", "invalid", "contacted"):
        return {"ok": False, "error": f"outcome 必须是 valid/invalid/contacted, 收到: {outcome}"}
    # 2026-08-21 Review I1 修复: 空列表早返回 (原: IN () SQL 语法错误 → 500)
    if not lead_ids:
        return {"ok": True, "updated": 0}
    if len(lead_ids) > MAX_MARK_LEADS:
        return {"ok": False, "error": f"lead_ids 超过上限 {MAX_MARK_LEADS} 条, 请分批处理"}
    conn = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        # F1: 标记前快照 prev outcome — 幂等判定 (仅首次进 invalid 才回灌)
        prev: dict[int, str] = {}
        ph = ",".join("?" * len(lead_ids))
        for rid, oc in conn.execute(
            "SELECT id, outcome FROM delivered_log WHERE api_key=? AND id IN (%s)" % ph,
            [api_key] + lead_ids).fetchall():
            prev[rid] = oc or ""
        cur = conn.execute(
            "UPDATE delivered_log SET outcome=?, marked_at=? "
            "WHERE api_key=? AND id IN (%s)" % ",".join("?" * len(lead_ids)),
            [outcome, now, api_key] + lead_ids,
        )
        conn.commit()
        # F1: invalid → 等效 irrelevant 回灌 (prev!='invalid' 才罚 — 防连点双罚)
        penalized = 0
        if outcome == "invalid":
            fresh = [rid for rid in lead_ids if prev.get(rid) not in (None, "invalid")]
            penalized = _enqueue_invalid_penalty(conn, api_key, fresh, now)
            conn.commit()
        return {"ok": True, "updated": cur.rowcount, "outcome": outcome,
                "feedback_queued": penalized}
    finally:
        conn.close()


def resolve_delivered_id(api_key: str, any_id: int) -> int:
    """把 **交付行 id** 或 **候选 id (lead_pool.id)** 统一解析成交付行 id (0 = 找不到)。

    2026-09-2x (干净 agent 实测 B4): vibe_get_delivered 的参数名叫 lead_id, 实际却按
      delivered_log.id 匹配 —— 喂候选 id 直接 lead not found, 而回执里两个 id 同时出现
      (候选 7 位 / 交付行 4 位), 极易喂错。现在两种都认: 先按交付行 id 找, 找不到再用
      (api_key, url_hash) 把候选 id 映射到它的最新交付行。
    """
    conn = _conn()
    try:
        r = conn.execute("SELECT id FROM delivered_log WHERE api_key=? AND id=?",
                         (api_key, int(any_id or 0))).fetchone()
        if r:
            return int(r[0])
        lr = conn.execute(
            "SELECT COALESCE(url_hash, ''), COALESCE(sub_id, 0) FROM lead_pool "
            "WHERE api_key=? AND id=?", (api_key, int(any_id or 0))).fetchone()
        if not lr or not lr[0]:
            return 0
        # 2026-09-2x (订阅级隔离): 交付行按**候选所属订阅**找 —— 否则同账号另一个订阅
        #   的交付行会被错认 (delivered_id 串号)。
        d = conn.execute(
            "SELECT id FROM delivered_log WHERE api_key=? AND sub_id=? AND url_hash=? "
            "ORDER BY id DESC LIMIT 1", (api_key, int(lr[1] or 0), lr[0])).fetchone()
        return int(d[0]) if d else 0
    finally:
        conn.close()


def get_delivered_detail(api_key: str, lead_id: int) -> dict | None:
    """单条已交付详情 (vibe_get_delivered 实现)。

    lead_id 这里是**交付行 id** (delivered_log.id) —— 参数名是历史遗留; 调用方
    (mcp_server.vibe_get_delivered) 会先用 resolve_delivered_id() 兼容两种 id。

    详情级调用记回访 (revisit_count+1) — 防翻页虚高 (方案 v1.6)。
    2026-09-2x (干净 agent B4): 回执补草稿字段 —— 否则详情页也无法核验草稿是否落库。
    """
    conn = _conn()
    try:
        # 2026-09-12 (A: 多源回退): body 不再只看 lead_pool —— 交付快照优先,
        # 然后 lead_pool → post_store → comment_store (delivered_body 注释里有
        # 覆盖数字与原因)。关联仍走 (sub_id, url_hash) (C5: url 索引已换 hash)。
        row = conn.execute(
            "SELECT dl.id, dl.url, dl.title, dl.subreddit, dl.ts, dl.outcome, "
            "dl.marked_at, dl.revisit_count, "
            "COALESCE(dl.body, ''), COALESCE(dl.sub_id, 0), COALESCE(dl.url_hash, ''), "
            "length(COALESCE(dl.outreach_draft, '')), COALESCE(dl.draft_skip, ''), "
            "COALESCE(dl.outreach_state, ''), COALESCE(dl.outreach_replies_n, 0) "
            "FROM delivered_log dl WHERE dl.api_key=? AND dl.id=?",
            (api_key, lead_id)
        ).fetchone()
        if not row:
            return None
        body, body_src = delivered_body(
            conn, api_key, row[9], row[1] or "", row[10], snapshot=row[8])
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "UPDATE delivered_log SET revisit_count=revisit_count+1, last_revisit=? "
            "WHERE id=?", (now, lead_id))
        conn.commit()
        return {
            "id": row[0], "url": row[1], "title": row[2],
            "subreddit": row[3], "delivered_at": row[4],
            "outcome": row[5] or None, "marked_at": row[6] or None,
            # 2026-08-21 Review G1 修复: 返回更新后值 (+1)
            # (原: 返回旧值 → 回访计数永远滞后 1, 北极星指标偏差)
            "revisit_count": row[7] + 1,
            # 2026-08-28: 详情返回完整 body; 2026-09-12 起为多源回退结果
            "body": body or "",
            "body_src": body_src,
            # 2026-09-2x: 详情也要能核验草稿/触达 (干净 agent B4)
            "has_draft": bool(int(row[11] or 0)),
            "draft_len": int(row[11] or 0),
            "draft_skip": row[12] or None,
            "outreach_state": row[13] or None,
            "outreach_replies_n": int(row[14] or 0),
            "id_note": ("本工具的 id 参数两种都认: 交付行 id (delivered_log.id, 回执里的 "
                        "delivered_id) 或候选 id (lead_pool.id); 已自动解析。"),
        }
    finally:
        conn.close()


def list_delivered(api_key: str, limit: int = 50, offset: int = 0,
                   sub_id: int | None = None, order: str = "new") -> dict:
    """列表 (vibe_delivered 保留) — 列表级不记回访 (防虚高)。

    2026-09-03 (用户: 工作台已交付区显示无关订阅记录): 加 sub_id 过滤 —
    前端按当前订阅展示; 兼容旧调用 (sub_id=None → 全量, 营销内部用)。
    """
    _ord = "ASC" if str(order or "new").strip().lower() in ("old", "asc", "time_asc") else "DESC"
    conn = _conn()
    try:
        cond = "WHERE api_key=?"
        params: list = [api_key]
        if sub_id is not None and sub_id > 0:
            cond += " AND sub_id=?"
            params.append(sub_id)
        rows = conn.execute(
            # 2026-09-23 (§3.20, owner 的号被封之后): 每行带上**该版块的评论移除率** ——
            #   数据早就有 (sub_safety.c_removal_rate), 但从来没摆到用户做决定的地方。
            #   前端据此在卡片上标风险, 冷号 + 高移除率时要求显式确认。
            "SELECT d.id, d.url, d.title, d.subreddit, d.ts, d.outcome, "
            "d.outreach_comment_id, d.outreach_state, d.outreach_checked_at, "
            "d.outreach_posted_at, d.outreach_replies_n, d.outreach_score, "
            "d.outreach_removal_reason, d.draft_skip, "
            "length(COALESCE(d.outreach_draft,'')), d.outreach_declared_at, "
            "s.c_removal_rate, s.c_sample_n "
            # 2026-09-22 (owner: "Related tab 只显示 100 条... 加上按时间升序降序排列"):
            #   分页 (limit/offset) 早就有, 但**只有新→旧一种顺序**, 客户端翻到后面也
            #   无法按时间倒着看。这里加 order: new(默认)=新→旧 / old=旧→新。
            #   排序键用 ts 再按 id 兜底 (ts 是 TEXT, 同秒多行时靠 id 保证确定性/可分页)。
            "FROM delivered_log d LEFT JOIN sub_safety s ON s.sub = d.subreddit "
            + cond + " ORDER BY d.ts " + _ord + ", d.id " + _ord + " LIMIT ? OFFSET ?",
            params + [limit, offset]).fetchall()
        # 2026-09-06 (前端徽章 96→44 闪现根因): total 原不带 sub_id 过滤 —
        # sub 过滤时 total=全账号(96) 而 rows=本订阅(44) → 前端徽章校正用了
        # 全账号数, 开订阅后又被 list_subs 校准打回 44 (闪现)。total 复用 cond
        # (含 sub_id) — 口径与 rows 一致。
        total = conn.execute(
            "SELECT COUNT(*) FROM delivered_log " + cond, params).fetchone()[0]
        # 2026-09-22 (owner: chip 计数是"页内计数", 翻页后会变 → 要全量口径):
        #   一次投影查询把**整个过滤集**的状态算出来 (与前端 ocv/建议结论同一套口径):
        #     un=未处理 · draft=有草稿待发 · skip=判定不该回 · all=总数
        #     + outcome 三态 (valid/invalid/contacted)
        #   ⚠️ 大库护栏: 只在该订阅行数 ≤ 5000 时算 (超过则 counts=None, 前端回落页内计数);
        #      这是纯展示口径, 宁缺勿慢 (vibe_delivered 是读桶热路径)。
        counts = None
        if total <= 5000:
            try:
                _rows = conn.execute(
                    "SELECT COALESCE(outcome,''), length(COALESCE(outreach_draft,'')), "
                    "COALESCE(draft_skip,''), outreach_posted_at, "
                    "COALESCE(outreach_replies_n, 0), "
                    # 2026-09-23 (§3.14): sent 口径统一到**证据** (comment_id), 另给 declared。
                    "COALESCE(outreach_comment_id, ''), outreach_declared_at "
                    "FROM delivered_log " + cond,
                    params).fetchall()
                # 2026-09-22 (Related tab 重设计 §8): 只补两个**纯计数** sent/replied ——
                #   阶段由前端从行内事实派生, 服务端不加语义字段。
                _c = {"all": len(_rows), "un": 0, "draft": 0, "skip": 0,
                      "valid": 0, "invalid": 0, "contacted": 0,
                      "sent": 0, "declared": 0, "replied": 0}
                # 2026-09-23 (§3.18): chip 计数必须与**前端阶段派生**同序同集 ——
                #   阶段优先级 done > skip > replied > sent > declared > pending。原先 sent/
                #   declared/replied 不看 outcome, 于是"已发出 chip=2 但 tab 一张卡没有"
                #   (那两行注册时被自动标了 outcome → 前端判成 done)。现在两侧同口径。
                for _oc, _dl, _sk, _posted, _rep, _cid, _dec in _rows:
                    _ev = bool(str(_cid or "").strip())   # 已发出 = 评论证据 (不是 posted_at)
                    _o = str(_oc or "").strip()
                    if _o in ("''", "null", "undefined"):
                        _o = ""
                    _c[_o] = _c.get(_o, 0) + 1
                    if _o:                                  # 已结束优先
                        continue
                    if str(_sk or "").strip():
                        _c["skip"] += 1
                        continue
                    if int(_rep or 0) > 0:
                        _c["replied"] += 1
                        continue
                    if _ev:
                        _c["sent"] += 1
                        continue
                    if _dec:
                        _c["declared"] += 1
                        continue
                    _c["un"] += 1
                    if int(_dl or 0) > 0:
                        _c["draft"] += 1
                counts = _c
            except Exception:  # noqa: BLE001 — 计数失败不影响列表
                counts = None
        return {"delivered": [
            {"id": r[0], "url": r[1], "title": r[2], "subreddit": r[3],
             "delivered_at": r[4], "outcome": r[5] or None,
             # P2b 2026-09-14: 触达状态给前端渲染「待触达 / 已回复(存活·被删·自删)」,
             # 以及统计"还有几条没触达" —— 不再需要用户点「我已发送」。
             "outreach_comment_id": r[6] or None,
             "outreach_state": r[7] or None,
             "outreach_checked_at": (str(r[8]) if r[8] else None),
             "outreach_posted_at": (str(r[9]) if r[9] else None),
             # 2026-09-2x (owner: 结果回填/价值证据要给 agent 与客户看)
             # 2026-09-2x (严格盲测): 行里只有 id, 而别的回执都叫 delivered_id —— 补别名
             "delivered_id": r[0],
             "outreach_replies_n": int(r[10] or 0),
             "outreach_score": (int(r[11]) if r[11] is not None else None),
             "outreach_removal_reason": r[12] or None,
             "draft_skip": r[13] or None,
             # 2026-09-2x (干净 agent 实测): 列表端点没有草稿字段 -> 想知道"哪条没草稿"要
             #   对 48 个 delivered_id 扇出 advice。现在每行直接给 has_draft + 长度。
             "has_draft": bool(int(r[14] or 0)),
             "draft_len": int(r[14] or 0),
             # 2026-09-23 (owner: 复制草稿 = 声明已发 §3.14): 声明时间 (待确认从哪天算起);
             #   "已发出"仍只看 outreach_comment_id —— 声明不算证据。
             "outreach_declared_at": (str(r[15]) if r[15] else None),
             # 2026-09-23 (§3.20): 该版块的**评论移除率** —— 用户做决定前必须看到它。
             "sub_removal_rate": (float(r[16]) if r[16] is not None else None),
             "sub_removal_n": (int(r[17]) if r[17] is not None else None)}
            for r in rows], "total": total,
            # 全量口径的 chip 计数 (页内计数会随翻页变化 —— owner 2026-09-22)
            "counts": counts,
            # 价值证据: 已发 N -> 存活 M -> 有人回 K (reply_rate)。有人回 = 强有效信号;
            # 是否 valid/成交仍由人/agent 判 (vibe_mark_leads)。
            "outreach_stats": _outreach_stats(conn, cond, params, api_key)}
    finally:
        conn.close()


def _outreach_stats(conn, cond: str, params: list, api_key: str = "") -> dict:
    """已发 / 存活 / 被删 / 有人回 / 回复率 + **账号安全熔断状态** —— 价值证据 (零 LLM)。

    2026-09-23 (§3.20): 加 `pause` —— 同一 Reddit 账号 7 天内被移除 ≥2 条触达 → 暂停 48h。
    规则实现只有一处 (`outreach_monitor.pause_state`), 这里只做查询 + 调用 (延迟 import 防环)。
    """
    try:
        r = conn.execute(
            "SELECT COUNT(*), "
            "SUM(CASE WHEN COALESCE(outreach_comment_id,'') <> '' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN outreach_state='alive' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN outreach_state='removed' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN outreach_state='self_deleted' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN COALESCE(outreach_replies_n,0) > 0 THEN 1 ELSE 0 END), "
            "MAX(outreach_checked_at), "
            # 2026-09-23 (§3.14): 声明过但还没确认的条数 —— 只做展示, 不进 sent/分母。
            "SUM(CASE WHEN outreach_declared_at IS NOT NULL "
            "  AND COALESCE(outreach_comment_id,'')='' THEN 1 ELSE 0 END) "
            "FROM delivered_log " + cond, params).fetchone()
        sent = int(r[1] or 0)
        replied = int(r[5] or 0)
        pause = {"paused": False, "removed_7d": 0}
        try:
            from vibedollar_v2.pipeline import outreach_monitor as _om
            pause = _om.outreach_pause(api_key) if api_key else pause
        except Exception:  # noqa: BLE001 — 熔断查询失败不挡列表
            pass
        # 2026-09-24 (owner: "触达侧同款效果仪表盘"): 照养号那张卡的口径补齐三样 ——
        #   ① 累计赞/均赞 (outreach_score); ② 分社区 (赞/条/有人回); ③ **最好的几条**(带永久链接, 点开即看)。
        #   为什么要有: 只看"已发 12 / 存活 10 / 回复率 8%"看不出**哪条真的有人回、哪个社区值**。
        score_sum, by_sub, best = 0, [], []
        try:
            _sr = conn.execute(
                "SELECT COALESCE(SUM(outreach_score),0) FROM delivered_log " + cond, params).fetchone()
            score_sum = int(tuple(_sr)[0] or 0)
        except Exception:  # noqa: BLE001
            score_sum = 0
        try:
            for b in conn.execute(
                    "SELECT COALESCE(subreddit,'') AS sub, COUNT(*) AS n, "
                    "  SUM(CASE WHEN COALESCE(outreach_comment_id,'')<>'' THEN 1 ELSE 0 END) AS sent, "
                    "  SUM(CASE WHEN COALESCE(outreach_replies_n,0)>0 THEN 1 ELSE 0 END) AS replied, "
                    "  SUM(COALESCE(outreach_score,0)) AS score_sum "
                    "FROM delivered_log " + cond +
                    " GROUP BY COALESCE(subreddit,'') "
                    "ORDER BY SUM(COALESCE(outreach_score,0)) DESC, COUNT(*) DESC LIMIT 5", params):
                d = dict(b)
                by_sub.append({"sub": d.get("sub"), "n": int(d.get("n") or 0),
                               "sent": int(d.get("sent") or 0),
                               "replied": int(d.get("replied") or 0),
                               "score_sum": int(d.get("score_sum") or 0)})
        except Exception:  # noqa: BLE001
            by_sub = []
        try:
            for b in conn.execute(
                    "SELECT COALESCE(subreddit,'') AS sub, COALESCE(post_id,'') AS post_id, "
                    "  COALESCE(outreach_comment_id,'') AS cid, COALESCE(outreach_score,0) AS score, "
                    "  COALESCE(outreach_replies_n,0) AS replies_n "
                    "FROM delivered_log " + cond +
                    " AND COALESCE(outreach_comment_id,'')<>'' AND COALESCE(outreach_score,0)>0 "
                    "ORDER BY outreach_score DESC LIMIT 3", params):
                d = dict(b)
                best.append({"sub": d.get("sub"), "score": int(d.get("score") or 0),
                             "replies_n": int(d.get("replies_n") or 0),
                             "permalink": ("https://www.reddit.com/r/%s/comments/%s/comment/%s/"
                                           % (d.get("sub"), d.get("post_id"), d.get("cid"))
                                           if (d.get("sub") and d.get("post_id") and d.get("cid")) else None)})
        except Exception:  # noqa: BLE001
            best = []
        return {"delivered": int(r[0] or 0), "sent": sent, "alive": int(r[2] or 0),
                "removed": int(r[3] or 0), "self_deleted": int(r[4] or 0),
                "replied": replied, "declared": int(r[7] or 0), "pause": pause,
                "reply_rate": (round(replied / sent, 3) if sent else None),
                "score_sum": score_sum,
                "score_avg": (round(score_sum / sent, 2) if sent else None),
                "by_sub": by_sub, "best": best,
                "last_checked_at": (str(r[6]) if r[6] else None),
                "note": ("已发 = 服务端找到了你的评论; 存活/被删/有人回 由监控腿自动复查 "
                         "(T+24h/72h/7d); 有人回 = 强有效信号, 但是否 valid/成交由你判")}
    except Exception:  # noqa: BLE001
        return {}


def stats(api_key: str) -> dict:
    """北极星统计 (有效线索率/回访率 数据源)。"""
    conn = _conn()
    try:
        total = conn.execute("SELECT COUNT(*) FROM delivered_log WHERE api_key=?",
                             (api_key,)).fetchone()[0]
        valid = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND outcome='valid'",
            (api_key,)).fetchone()[0]
        contacted = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND outcome='contacted'",
            (api_key,)).fetchone()[0]
        revisited = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND revisit_count>0",
            (api_key,)).fetchone()[0]
        return {
            "total_delivered": total,
            "marked_valid": valid,
            "marked_contacted": contacted,
            "revisited": revisited,
            "valid_rate": round(valid / total, 3) if total else 0,
            "revisit_rate": round(revisited / total, 3) if total else 0,
        }
    finally:
        conn.close()
