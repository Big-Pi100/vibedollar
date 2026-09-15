#!/usr/bin/env python3
"""Bd 市场运营控制台 ops_server — 人工介入统一入口 (P5)。

设计 (主文档 Bd): /ops.html (内部运营页 — 鉴权 — 与公开页分离)
  一、仪表盘: C3 指标实时 (订阅/候选/邮件/内容/告警 — 只读)
  二、工作台: 待审批邮件 / needs_human 人工回复 / 知识库待验证 /
     未处理 inbound — 操作 (approve/reject/verify/process — 队列驱动)

零依赖 (标准库 http.server) — 单文件 (API + 内嵌前端)。
鉴权: X-Ops-Key header — OPS_KEY 环境变量 (VPS .env / systemd Environment)。
部署: systemd unit + nginx 内部路径 (或 Cloudflare 隧道路径)。

用法 (VPS):
  OPS_KEY=xxx python ops_server.py --port 8788
"""
import argparse
import json
import os
import sqlite3
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
if _HERE in sys.path:
    sys.path.remove(_HERE)
    sys.path.append(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

DB = "/opt/vibedollar/marketing/marketing.db" if os.path.isdir(
    "/opt/vibedollar") else os.path.join(ROOT, "data", "marketing",
                                         "marketing.db")
OPS_KEY = os.getenv("OPS_KEY", "")


def _db():
    conn = sqlite3.connect(DB, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _overview() -> dict:
    c = _db()
    try:
        n_sub = c.execute("SELECT COUNT(*) FROM subscriptions").fetchone()[0]
        n_email = c.execute("SELECT COUNT(*) FROM emails").fetchone()[0]
        n_draft = c.execute(
            "SELECT COUNT(*) FROM emails WHERE status='draft'").fetchone()[0]
        n_human = c.execute(
            "SELECT COUNT(*) FROM emails WHERE status='needs_human'").fetchone()[0]
        n_sent = c.execute(
            "SELECT COUNT(*) FROM emails WHERE status='sent'").fetchone()[0]
        n_kb = c.execute("SELECT COUNT(*) FROM objection_kb").fetchone()[0]
        n_kb_v = c.execute(
            "SELECT COUNT(*) FROM objection_kb WHERE verified=0").fetchone()[0]
        n_art = c.execute(
            "SELECT COUNT(*) FROM articles").fetchone()[0]
        n_art_draft = c.execute(
            "SELECT COUNT(*) FROM articles WHERE status='draft'").fetchone()[0]
        # 订阅目录 = PG 营销/竞品 active 订阅数 (2026-08-31 口径修正 —
        # 原统计 marketing.db subscriptions 待订阅登记表 — 用户困惑'订阅 0')
        n_active = -1
        try:
            os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
            from vibedollar_v2.pipeline.db import db_conn
            _pg = db_conn()
            try:
                n_active = _pg.execute(
                    "SELECT COUNT(*) FROM product_subs ps JOIN api_keys a "
                    "ON a.api_key=ps.api_key WHERE ps.status='active' "
                    "AND a.is_marketing=1").fetchone()[0]
            finally:
                _pg.close()
        except Exception:  # noqa: BLE001
            n_active = -1
        m = c.execute(
            "SELECT value FROM metrics WHERE key='flow_daily' AND date=?",
            (time.strftime("%Y-%m-%d"),)).fetchone()
        _mk = c.execute(
            "SELECT value FROM metrics WHERE key='mkt_daily' AND date=?",
            (time.strftime("%Y-%m-%d"),)).fetchone()
        mkt_daily = json.loads(_mk["value"]) if _mk else {}
        # LLM 成本口径修正 (2026-09-03 用户: 'LLM调用 0 对吗?' — 原 mkt_daily 的
        # llm_calls 只计 marketing_flow 补稿子环节 (FLOW_STATS) — 与真实全模块
        # 用量 (PG llm_usage) 严重不符. 改为读 PG llm_usage 当日真实聚合,
        # 成本算法与 ops_check 巡检同源 (deepseek-chat: 输入 1.94/输出 5.81 元
        # 每百万 token; 缓存命中仅 0.04/百万 — 2026-08-28 缓存观察口径).
        llm = {"calls": 0, "yuan": 0.0, "tokens": 0}
        try:
            _pg = _pg_conn()
            try:
                _today0 = time.strftime("%Y-%m-%d 00:00:00")
                _r = _pg.execute(
                    "SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0), "
                    "COALESCE(SUM(completion_tokens),0), "
                    "COALESCE(SUM(cache_hit_tokens),0), "
                    "COALESCE(SUM(cache_miss_tokens),0) "
                    "FROM llm_usage WHERE ts >= ?",
                    (_today0,)).fetchone()
                if _r:
                    _n, _pt, _ct, _hit, _miss = (list(_r) + [0, 0, 0, 0, 0])[:5]
                    llm = {
                        "calls": int(_n or 0),
                        "tokens": int((_pt or 0) + (_ct or 0)),
                        # 名义 (无缓存): 全价; 实付: miss 全价 + hit 0.04/百万
                        "yuan": round((_miss or 0) * 1.94e-6
                                      + (_hit or 0) * 0.04e-6
                                      + (_ct or 0) * 5.81e-6, 2),
                        "cache_hit_rate": round(100.0 * (_hit or 0)
                                                / ((_hit or 0) + (_miss or 0)), 1)
                        if ((_hit or 0) + (_miss or 0)) > 0 else 0.0,
                    }
            finally:
                _pg.close()
        except Exception:  # noqa: BLE001 — PG 不可达时保持 mkt_daily 原值
            pass
        # 覆盖过时口径 (mkt_daily 内 llm_calls/llm_cost_est 仅计补稿环节)
        mkt_daily["llm_calls"] = llm["calls"]
        mkt_daily["llm_cost_est"] = llm["yuan"]
        mkt_daily["llm_tokens"] = llm["tokens"]
        mkt_daily["llm_cache_hit_rate"] = llm["cache_hit_rate"]
        mkt_daily["llm_ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
        return {
            "订阅": n_active, "待订阅": n_sub, "邮件": n_email, "待审批": n_draft,
            "人工回复": n_human, "已发": n_sent,
            "知识库": n_kb, "待验证": n_kb_v,
            "内容": n_art, "待发布": n_art_draft,
            "flow_daily": json.loads(m["value"]) if m else {},
            "mkt_daily": mkt_daily,
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    finally:
        c.close()


def _history() -> dict:
    """运营查询: 内容发布历史 + 邮件发送历史 — 2026-08-31 用户指正
    (运营查询不到任何历史)。"""
    c = _db()
    try:
        arts = [dict(r) for r in c.execute(
            "SELECT id, title, status, created_at, updated_at, decision "
            "FROM articles ORDER BY id DESC LIMIT 30").fetchall()]
        sents = [dict(r) for r in c.execute(
            "SELECT id, to_addr, subject, status, created_at "
            "FROM emails WHERE status IN ('sent','approved','replied','closed') "
            "ORDER BY id DESC LIMIT 30").fetchall()]
        return {"articles": arts, "sent": sents}
    finally:
        c.close()


def _article_detail(aid: int) -> dict | None:
    c = _db()
    try:
        r = c.execute("SELECT * FROM articles WHERE id=?", (aid,)).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def _sitekw() -> list[dict]:
    """B5 官网优化建议 (site-kw-suggestions/*.json — 2026-09-01 控制台接入)。"""
    import glob as _g
    fs = sorted(_g.glob("/opt/vibedollar/marketing/site-kw-suggestions/*.json"))
    if not fs:
        return []
    try:
        return json.load(open(fs[-1], encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


def _sitekw_action(kind: str, idx: int) -> tuple[bool, str]:
    """批准/拒绝官网优化建议 (改 json status — 与内容审批同模式)。"""
    import glob as _g
    fs = sorted(_g.glob("/opt/vibedollar/marketing/site-kw-suggestions/*.json"))
    if not fs:
        return False, "无建议文件 — 先 --gen"
    fname = fs[-1]
    try:
        data = json.load(open(fname, encoding="utf-8"))
        if idx >= len(data):
            return False, f"索引 {idx} 越界"
        if kind == "sitekw_approve":
            data[idx]["status"] = "已批准"
        elif kind == "sitekw_reject":
            data[idx]["status"] = "已拒绝"
            # 2026-09-01 拒绝反馈环: 记录 decisions (被拒建议信息 — 供
            # 下次生成作反例 + 审计)
            _d = data[idx]
            try:
                c.execute(
                    "INSERT INTO decisions (action, entity_id, source, "
                    "verdict, reason, created_at) "
                    "VALUES ('官网建议拒绝',?,?,?,?,?)",
                    (f"{_d.get('file','')} {_d.get('loc','')}",
                     "控制台", "reject",
                     str(_d.get("suggested", ""))[:200],
                     time.strftime("%Y-%m-%d %H:%M:%S")))
            except Exception:  # noqa: BLE001
                pass
        with open(fname, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True, f"#{idx} → {data[idx]['status']}"
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:100]


def _subs() -> list[dict]:
    """营销/竞品订阅目录 (PG product_subs — active) — 2026-08-31 新增。
    轨道判定 (对齐 sub_operator): mkt_01/02→cold / mkt_09/10→hot / comp→comp。
    2026-09-04 (agent 化口径): 主列 added_24h = 近 24h 入池新增 (统计量) —
    原 new_cnt (瞬时可领取) 在营销舰队被 lead_judge_sync agent 每日清空后
    恒 0, 显示误导 (同一时期 ops_check 也踩过这个坑); new_cnt 保留作
    可领取参考 (tooltip)。"""
    import time as _t
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
    from vibedollar_v2.pipeline.db import db_conn
    _cut = _t.strftime("%Y-%m-%d %H:%M:%S", _t.localtime(_t.time() - 86400))
    _pg = db_conn()
    try:
        rows = _pg.execute(
            "SELECT ps.id, ps.product, ps.api_key, ps.status, ps.last_run_at, "
            "(SELECT COUNT(*) FROM lead_pool lp WHERE lp.sub_id=ps.id "
            " AND lp.status='new') AS new_cnt, "
            "(SELECT COUNT(*) FROM lead_pool lp2 WHERE lp2.sub_id=ps.id "
            " AND lp2.created_at >= %s) AS added_24h "
            "FROM product_subs ps JOIN api_keys ak ON ak.api_key=ps.api_key "
            "WHERE ps.status='active' AND ak.is_marketing=1 "
            "ORDER BY ps.id", [_cut]).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            key = str(d.get("api_key") or "")
            if "comp_01" in key:
                d["track"] = "comp"
            elif "mkt_09" in key or "mkt_10" in key:
                d["track"] = "hot"
            elif "b_line" in key:
                d["track"] = "cold"  # 案例库敲门砖 (SchedPilot 154 等 — 2026-08-31)
            else:
                d["track"] = "cold"
            d["api_key"] = key[:22] + "..."
            out.append(d)
        return out
    finally:
        _pg.close()


def _kb_all() -> list[dict]:
    """知识库全览 (含 verified — 工作台只显示待验证 — 2026-08-31 新增)。"""
    c = _db()
    try:
        return [dict(r) for r in c.execute(
            "SELECT id, category, objection, solution, source, source_sub, "
            "verified, usage_count, effective_count, evidence_urls, created_at "
            "FROM objection_kb ORDER BY id DESC").fetchall()]
    finally:
        c.close()


def _social() -> list[dict]:
    """社交触达账号 (social_accounts — 官网社媒 — 2026-09-01 新增)。"""
    c = _db()
    try:
        return [dict(r) for r in c.execute(
            "SELECT id, case_name, platform, handle, url, source_page, via, "
            "created_at FROM social_accounts ORDER BY case_name, platform").fetchall()]
    except Exception:  # noqa: BLE001 — 表未建（旧库）容错
        return []
    finally:
        c.close()


def _pg_conn():
    """PG 连接 (vibedollar_v2.pipeline.db — 主库)。"""
    import os as _os
    _os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
    from vibedollar_v2.pipeline.db import db_conn
    return db_conn()


def _series_day(sqlite_sql: str | None = None, pg_sql: str | None = None,
                limit: int = 45) -> list[dict]:
    """通用按天序列查询 — sqlite 或 pg 二选一, 返回 [{d, ...}] 升序。
    2026-09-03 趋势端点复用 (crawl 由 crawl_daily.py 每日聚合)。"""
    rows: list[dict] = []
    if sqlite_sql:
        c = _db()
        try:
            rows = [dict(r) for r in c.execute(sqlite_sql).fetchall()]
        finally:
            c.close()
    elif pg_sql:
        pg = _pg_conn()
        try:
            rows = [dict(r) for r in pg.execute(pg_sql).fetchall()]
        finally:
            pg.close()
    # 归并同日期行 + 截断
    merged: dict[str, dict] = {}
    for r in rows:
        d = str(r.get("d") or "")[:10]
        if not d:
            continue
        m = merged.setdefault(d, {"d": d})
        for k, v in r.items():
            if k != "d":
                m[k] = m.get(k, 0) + (v or 0)
    return sorted(merged.values(), key=lambda x: x["d"])[-limit:]


def _trends() -> dict:
    """趋势序列集 (控制台概览/各页 — 2026-09-03)。

    crawl   : nginx 请求按天分类 (crawl_daily v3 — 2026-09-03 口径修正:
              SEO google/bing + GEO gpt/claude/perplexity/bytespider/gext/ccbot;
              browser_visitors=剔 /ops/ 后按 IP 去重的浏览器请求 ≈ 官网访客;
              browser_hits=浏览器请求行数; scanner=扫描/工具/攻击; unknown=其余;
              human 列已废弃 — 原把扫描器误计真人)
    supply  : lead_pool 新候选按天 (PG — 候选供给量)
    llm     : llm_usage 按天 (PG — 调用次数 + tokens, 机器活跃度/成本代理)
    funnel  : emails 按天 by status (SQLite — 草稿生成/已发送/已回复)
    content : articles 按天 (SQLite — 内容生产)
    subs    : product_subs 注册按天? — 用 lead_pool 之外 cold/hot 源: subscription 登记表
              (SQLite subscriptions — 待订阅登记)
    kb      : objection_kb 按天新增 (SQLite)
    delivered: 评论投放 delivered_log 按天 (PG — 社媒/评论外联动作)
    """
    out: dict[str, list[dict]] = {}
    # 1. crawl (SQLite crawl_daily — crawl_daily.py 每日 00:10 聚合)
    try:
        out["crawl"] = _series_day(
            sqlite_sql="SELECT date AS d, total, google, bing, gpt, claude, "
                       "perplexity, bytespider, gext, ccbot, other_ai, "
                       "scanner, browser_hits, browser_visitors, unknown "
                       "FROM crawl_daily",
            limit=45)
    except Exception:  # noqa: BLE001
        out["crawl"] = []
    # 2. supply (PG lead_pool — 候选供给)
    try:
        out["supply"] = _series_day(
            pg_sql="SELECT substr(created_at, 1, 10) AS d, COUNT(*) AS n "
                   "FROM lead_pool GROUP BY 1",
            limit=45)
    except Exception:  # noqa: BLE001
        out["supply"] = []
    # 3. llm (PG llm_usage)
    try:
        out["llm"] = _series_day(
            pg_sql="SELECT substr(ts, 1, 10) AS d, COUNT(*) AS calls, "
                   "SUM(COALESCE(prompt_tokens,0)+COALESCE(completion_tokens,0)) AS tokens "
                   "FROM llm_usage GROUP BY 1",
            limit=45)
    except Exception:  # noqa: BLE001
        out["llm"] = []
    # 4. funnel (SQLite emails)
    try:
        out["funnel"] = _series_day(
            sqlite_sql="SELECT substr(created_at, 1, 10) AS d, "
                       "SUM(CASE WHEN status='draft' THEN 1 ELSE 0 END) AS draft, "
                       "SUM(CASE WHEN status='needs_human' THEN 1 ELSE 0 END) AS human, "
                       "SUM(CASE WHEN status='sent' THEN 1 ELSE 0 END) AS sent, "
                       "SUM(CASE WHEN status='replied' THEN 1 ELSE 0 END) AS replied "
                       "FROM emails GROUP BY 1")
    except Exception:  # noqa: BLE001
        out["funnel"] = []
    # 5. content (SQLite articles)
    try:
        out["content"] = _series_day(
            sqlite_sql="SELECT substr(created_at, 1, 10) AS d, "
                       "SUM(CASE WHEN status='draft' THEN 1 ELSE 0 END) AS draft, "
                       "SUM(CASE WHEN status='published' THEN 1 ELSE 0 END) AS pub, "
                       "SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END) AS rej "
                       "FROM articles GROUP BY 1")
    except Exception:  # noqa: BLE001
        out["content"] = []
    # 6. subs (SQLite subscriptions 待订阅登记)
    try:
        out["subs"] = _series_day(
            sqlite_sql="SELECT substr(created_at, 1, 10) AS d, COUNT(*) AS n "
                       "FROM subscriptions GROUP BY 1")
    except Exception:  # noqa: BLE001
        out["subs"] = []
    # 7. kb (SQLite objection_kb)
    try:
        out["kb"] = _series_day(
            sqlite_sql="SELECT substr(created_at, 1, 10) AS d, COUNT(*) AS n "
                       "FROM objection_kb GROUP BY 1")
    except Exception:  # noqa: BLE001
        out["kb"] = []
    # 8. delivered (PG delivered_log — 评论投放)
    try:
        out["delivered"] = _series_day(
            pg_sql="SELECT substr(ts, 1, 10) AS d, COUNT(*) AS n "
                   "FROM delivered_log GROUP BY 1",
            limit=45)
    except Exception:  # noqa: BLE001
        out["delivered"] = []
    return out


def _queue(kind: str) -> list[dict]:
    c = _db()
    try:
        if kind == "articles":
            # 内容待审批 (2026-08-31 内容审批闸 — draft 有正文待批)
            return [dict(r) for r in c.execute(
                "SELECT id, title, status, decision, created_at, updated_at "
                "FROM articles WHERE status='draft' AND body != '' "
                "ORDER BY id DESC LIMIT 20").fetchall()]
        if kind == "emails":
            return [dict(r) for r in c.execute(
                "SELECT id, subject, to_addr, status, decision_log, created_at "
                "FROM emails WHERE status IN ('draft','needs_human') "
                "ORDER BY id DESC LIMIT 50").fetchall()]
        if kind == "kb":
            return [dict(r) for r in c.execute(
                "SELECT id, category, objection, solution, source, verified, "
                "usage_count, effective_count FROM objection_kb "
                "WHERE verified=0 ORDER BY id DESC LIMIT 50").fetchall()]
        if kind == "inbound":
            # inbound_mail 在 PG (fetch_inbound 写主库 — followup_sender 同源)
            import os as _os
            _os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
            from vibedollar_v2.pipeline.db import db_conn
            pg = db_conn()
            try:
                # 2026-08-31 用户指正: 原零筛选 — 22 条全噪音 (退信/系统
                # 验证码/Creem 收款/官方通知)。过滤: 系统/自动/通知发件人 +
                # 退信特征 — 只留真实客户人工回复 (与 B3 同口径 Re:)
                _noise = (
                    "LOWER(sender) NOT LIKE '%noreply%' AND "
                    "LOWER(sender) NOT LIKE '%no-reply%' AND "
                    "LOWER(sender) NOT LIKE '%postmaster%' AND "
                    "LOWER(sender) NOT LIKE '%mailer-daemon%' AND "
                    "LOWER(sender) NOT LIKE '%mr.bigpi100%' AND "
                    "LOWER(sender) NOT LIKE '%10000@qq.com%' AND "
                    "LOWER(sender) NOT LIKE '%weixinmphelper%' AND "
                    "LOWER(sender) NOT LIKE '%creem.io%' AND "
                    "LOWER(sender) NOT LIKE '%reddit.com%' AND "
                    "LOWER(sender) NOT LIKE '%cloudflare%' AND "
                    "LOWER(subject) NOT LIKE '%退信%' AND "
                    "LOWER(subject) NOT LIKE '%verification%' AND "
                    "LOWER(subject) NOT LIKE '%验证码%'")
                return [dict(r) for r in pg.execute(
                    "SELECT id, sender, subject FROM inbound_mail "
                    "WHERE processed=0 AND " + _noise +
                    " ORDER BY id DESC LIMIT 20").fetchall()]
            finally:
                pg.close()
        return []
    finally:
        c.close()


def _email_detail(eid: int) -> dict | None:
    c = _db()
    try:
        r = c.execute("SELECT * FROM emails WHERE id=?", (eid,)).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def _action(kind: str, payload: dict) -> tuple[bool, str]:
    c = _db()
    try:
        if kind == "email_approve":
            # 守卫 (2026-09-02 audit minor): 只允许 draft/needs_human → approved
            # (原无条件 UPDATE — sent/closed 邮件可被改回 approved — 状态机
            # 回跳 — B1 可能重发已发邮件)
            _cur = c.execute("SELECT status FROM emails WHERE id=?",
                             (payload["id"],)).fetchone()
            if not _cur:
                return False, f"邮件 {payload['id']} 不存在"
            if _cur[0] not in ("draft", "needs_human"):
                return False, f"邮件 {payload['id']} 状态 {_cur[0]} — 不可批准 (守卫)"
            c.execute("UPDATE emails SET status='approved', updated_at=? "
                      "WHERE id=? AND status IN ('draft','needs_human')",
                      (time.strftime("%Y-%m-%d %H:%M:%S"),
                       payload["id"]))
            c.execute("INSERT INTO decisions (action, entity_id, source, "
                      "verdict, reason, created_at) "
                      "VALUES ('邮件批准',?,?,?,?,?)",
                      (str(payload["id"]), "控制台", "approve", "",
                       time.strftime("%Y-%m-%d %H:%M:%S")))
        elif kind == "email_reject":
            # 守卫: 只允许 draft/needs_human → closed (sent 已发不可拒)
            _cur = c.execute("SELECT status FROM emails WHERE id=?",
                             (payload["id"],)).fetchone()
            if not _cur:
                return False, f"邮件 {payload['id']} 不存在"
            if _cur[0] not in ("draft", "needs_human"):
                return False, f"邮件 {payload['id']} 状态 {_cur[0]} — 不可拒绝 (守卫)"
            c.execute("UPDATE emails SET status='closed', updated_at=? "
                      "WHERE id=? AND status IN ('draft','needs_human')",
                      (time.strftime("%Y-%m-%d %H:%M:%S"),
                       payload["id"]))
            c.execute("INSERT INTO decisions (action, entity_id, source, "
                      "verdict, reason, created_at) "
                      "VALUES ('邮件拒绝',?,?,?,?,?)",
                      (str(payload["id"]), "控制台", "reject",
                       str(payload.get("reason", ""))[:200],
                       time.strftime("%Y-%m-%d %H:%M:%S")))
            # 2026-08-31: 拒绝 → 知识库无效反馈 (草稿用过 kb 则 usage+1)
            _e = c.execute("SELECT decision_log FROM emails WHERE id=?",
                           (payload["id"],)).fetchone()
            if _e:
                try:
                    import json as _json
                    _log = _json.loads(_e["decision_log"] or "{}")
                    _kb = _log.get("kb_id")
                    if _kb:
                        c.execute("UPDATE objection_kb SET usage_count=usage_count+1 "
                                  "WHERE id=?", (_kb,))
                        c.execute("INSERT INTO decisions (action, entity_id, source, "
                                  "verdict, reason, created_at) "
                                  "VALUES ('知识库反馈',?,?,?,?,?)",
                                  (str(_kb), "控制台", "invalid",
                                   "邮件拒绝 — 该条方案未获认可",
                                   time.strftime("%Y-%m-%d %H:%M:%S")))
                except Exception:  # noqa: BLE001
                    pass
        elif kind == "kb_verify":
            c.execute("UPDATE objection_kb SET verified=1 WHERE id=?",
                      (payload["id"],))
        elif kind == "kb_reject":
            r = c.execute("SELECT objection FROM objection_kb WHERE id=?",
                          (payload["id"],)).fetchone()
            c.execute("DELETE FROM objection_kb WHERE id=?", (payload["id"],))
            c.execute("INSERT INTO decisions (action, entity_id, source, "
                      "verdict, reason, created_at) "
                      "VALUES ('知识库删除',?,?,?,?,?)",
                      (str(payload["id"]), "控制台", "reject",
                       str((r["objection"] if r else "")[:100]),
                       time.strftime("%Y-%m-%d %H:%M:%S")))
        elif kind == "content_approve":
            # 内容审批闸 — 触发发布链 (content_publisher --publish)
            import subprocess as _sp
            import sys as _sys
            r = _sp.run(
                ["/opt/vibedollar/venv/bin/python",
                 "/opt/vibedollar/scripts/content_publisher.py",
                 "--publish", str(payload["id"])],
                capture_output=True, text=True, timeout=300)
            # 2026-08-31 review: 判定改用退出码 (content_publisher sys.exit
            # 0/1) — 原 stdout 字符串匹配脆弱 (编码/截断误判 — 已发布误报失败)
            if r.returncode != 0:
                return False, (r.stdout[-200:] or r.stderr[-200:])
            c.execute("INSERT INTO decisions (action, entity_id, source, "
                      "verdict, reason, created_at) "
                      "VALUES ('内容发布',?,?,?,?,?)",
                      (str(payload["id"]), "控制台", "approve", "",
                       time.strftime("%Y-%m-%d %H:%M:%S")))
        elif kind == "content_reject":
            c.execute("UPDATE articles SET status='rejected', updated_at=? "
                      "WHERE id=?", (time.strftime("%Y-%m-%d %H:%M:%S"),
                                     payload["id"]))
            r = c.execute("SELECT title FROM articles WHERE id=?",
                          (payload["id"],)).fetchone()
            c.execute("INSERT INTO decisions (action, entity_id, source, "
                      "verdict, reason, created_at) "
                      "VALUES ('内容拒绝',?,?,?,?,?)",
                      (str(payload["id"]), "控制台", "reject",
                       str((r["title"] if r else "")[:100]),
                       time.strftime("%Y-%m-%d %H:%M:%S")))
        elif kind == "inbound_process":
            # 2026-08-31 review 修复: inbound_mail 在 PG — 原实现用 SQLite
            # 连接更新 PG 表 (必然失败 — 队列可见但标记动作无效)
            import os as _os
            _os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
            from vibedollar_v2.pipeline.db import db_conn
            pg = db_conn()
            try:
                pg.execute("UPDATE inbound_mail SET processed=1 WHERE id=?",
                           (payload["id"],))
                pg.commit()
            finally:
                pg.close()
            return True, "ok"
        else:
            return False, f"未知动作 {kind}"
        c.commit()
        return True, "ok"
    finally:
        c.close()


HTML = r"""<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>vibedollar 运营控制台</title>
<style>
:root{
  --bg:#0b0f16; --bg2:#090d13;
  --panel:#121826; --panel2:#182136; --panel3:#1e2a3f;
  --border:#223049; --border2:#2d3d5a;
  --text:#e8edf5; --mut:#9aa8c0; --faint:#64748f;
  --acc:#5c9dff; --acc2:#8abaff; --acc-soft:rgba(92,157,255,.13);
  --ok:#43c46b; --warn:#d9a441; --bad:#e5534b; --teal:#3ec9c0; --info:#6cb6ff;
  --r-lg:14px; --r-md:8px; --r-sm:5px;
  --font:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
  --mono:ui-monospace,"SF Mono",SFMono-Regular,"Cascadia Mono",Consolas,"Liberation Mono",monospace;
}
*{box-sizing:border-box;margin:0;padding:0}
html{-webkit-text-size-adjust:100%}
body{font-family:var(--font);background:var(--bg);color:var(--text);font-size:13px;line-height:1.55}
button{font-family:inherit}
a{color:var(--acc);text-decoration:none}
a:hover{text-decoration:underline}

/* ===== shell ===== */
.app{display:flex;min-height:100vh}
.side{width:236px;flex:none;background:var(--bg2);border-right:1px solid var(--border);
  display:flex;flex-direction:column;position:sticky;top:0;height:100vh;overflow-y:auto}
.brand{display:flex;align-items:center;gap:10px;padding:18px 18px 14px}
.mark{width:30px;height:30px;border-radius:9px;background:linear-gradient(135deg,var(--acc),#2f6fce);
  display:flex;align-items:center;justify-content:center;color:#fff;font-weight:800;font-size:15px;flex:none}
.brand h1{font-size:15px;font-weight:700;letter-spacing:.2px;line-height:1.2}
.brand .sub{font-size:11px;color:var(--faint);margin-top:1px}
nav{flex:1;padding:4px 10px}
.nav-sec{font-size:10px;color:var(--faint);letter-spacing:.14em;text-transform:uppercase;
  padding:14px 10px 6px;font-weight:600}
.goal{display:flex;align-items:center;gap:10px;width:100%;padding:8px 10px;border-radius:9px;
  color:var(--mut);cursor:pointer;background:transparent;border:0;text-align:left;font-size:12.5px;
  transition:background .13s ease,color .13s ease}
.goal:hover{background:var(--panel);color:var(--text)}
.goal.on{background:var(--acc-soft);color:var(--acc2)}
.goal svg{flex:none;opacity:.9}
.goal .nm{flex:1;font-weight:600}
.goal .en{font-size:10px;color:var(--faint);display:block;margin-top:0px;font-weight:400}
.goal .bdg{min-width:22px;height:18px;padding:0 6px;border-radius:6px;background:var(--panel3);
  color:var(--text);font:600 11px/18px var(--mono);text-align:center}
.goal .bdg.warn{background:rgba(217,164,65,.16);color:var(--warn)}
.sidefoot{padding:14px 18px 16px;border-top:1px solid var(--border);font-size:11px;color:var(--faint)}
.sidefoot .row{display:flex;justify-content:space-between;margin-top:2px}

/* ===== main ===== */
.main{flex:1;min-width:0;display:flex;flex-direction:column}
.topbar{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;
  padding:18px 26px 12px;border-bottom:1px solid var(--border);position:sticky;top:0;
  background:rgba(11,15,22,.92);backdrop-filter:blur(6px);z-index:20}
.ttl h2{font-size:17px;font-weight:700;letter-spacing:.2px}
.ttl p{font-size:12px;color:var(--faint);margin-top:2px}
.tools{display:flex;align-items:center;gap:8px;flex-wrap:wrap;justify-content:flex-end}
.stamp{font:11px var(--mono);color:var(--faint);margin-right:4px}
.content{padding:20px 26px 60px;max-width:1180px;width:100%;margin:0 auto}

/* ===== block & headings ===== */
.block{margin:22px 0 0}
.block-h{display:flex;align-items:baseline;gap:10px;margin-bottom:10px;flex-wrap:wrap}
.block-h h3{font-size:13.5px;font-weight:700}
.block-h .hint{font-size:11.5px;color:var(--faint)}
.chiprow{display:flex;gap:6px;flex-wrap:wrap;margin:2px 0 10px}
.chip{background:var(--panel);border:1px solid var(--border);color:var(--mut);
  border-radius:8px;padding:3px 11px;font-size:11.5px;cursor:pointer;transition:all .13s ease}
.chip:hover{color:var(--text);border-color:var(--border2)}
.chip.on{background:var(--acc-soft);border-color:rgba(92,157,255,.55);color:var(--acc2)}
.chip .n{font-family:var(--mono);margin-left:5px;opacity:.8}

/* ===== KPI ===== */
.kpis{display:grid;grid-template-columns:repeat(auto-fill,minmax(158px,1fr));gap:10px}
.dual{display:grid;grid-template-columns:1fr 1fr;gap:10px}
@media(max-width:880px){.dual{grid-template-columns:1fr}}
.kpi{background:var(--panel);border:1px solid var(--border);border-radius:var(--r-lg);
  padding:13px 15px;position:relative;overflow:hidden;transition:border-color .13s ease}
.kpi.goto{cursor:pointer}
.kpi.goto:hover{border-color:rgba(92,157,255,.6)}
.kpi .n{font:700 22px/1.2 var(--mono);font-variant-numeric:tabular-nums;letter-spacing:-.3px}
.kpi .k{font-size:11.5px;color:var(--mut);margin-top:4px;display:flex;align-items:center;gap:6px}
.kpi .k .dot{width:6px;height:6px;border-radius:2px;flex:none}
.kpi.warn .n{color:var(--warn)}.kpi.bad .n{color:var(--bad)}.kpi.good .n{color:var(--ok)}
.kpi .go{position:absolute;right:12px;top:12px;color:var(--faint);font-size:15px;opacity:0;transition:opacity .13s}
.kpi.goto:hover .go{opacity:1}
.mini-kpi .n{font-size:17px}

/* ===== trend charts (lieflat 语法 2026-09-03) ===== */
.trend-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px}
.trendcard{background:var(--panel);border:1px solid var(--border);border-radius:var(--r-lg);padding:13px 15px}
.tc-h{display:flex;align-items:baseline;gap:10px;justify-content:space-between;margin-bottom:2px}
.tc-h h4{font-size:12.5px;font-weight:700;color:var(--text)}
.tc-h .span{font-size:10.5px;color:var(--faint);font-family:var(--mono)}
.tc-legend{display:flex;gap:14px;flex-wrap:wrap;margin:6px 0 2px;font-size:11px;color:var(--mut)}
.tc-legend .lg{display:inline-flex;align-items:center;gap:6px}
.tc-legend .lg i{width:9px;height:3px;border-radius:2px;flex:none}
.tc-legend .lg b{font-family:var(--mono);color:var(--text);font-weight:600}
.tc-legend .lg.hero{color:var(--text);font-weight:700}
.tc-legend .lg.hero b{font-weight:800;color:#fff}
.tc-legend .lg.aux{opacity:.65}
.tc-legend .lg.aux b{color:var(--faint)}
.tc-svg{width:100%;overflow:hidden}
.tc-svg svg{display:block;width:100%;height:auto}
.tc-svg .gl{stroke:rgba(120,138,164,.10);stroke-width:1}
.tc-svg .gx{fill:var(--faint);font:9.5px var(--mono);letter-spacing:.02em}
.tc-svg text{fill:var(--faint);font:600 9.5px var(--mono)}
.tc-svg .tt{font:800 11px var(--mono);fill:var(--text);paint-order:stroke;stroke:var(--panel);stroke-width:3px}
.tc-svg .hero-area{fill:#5c9dff;opacity:.07}
.tc-note{font-size:10.5px;color:var(--faint);margin-top:4px;line-height:1.5}

/* ===== table ===== */
.tbl{border:1px solid var(--border);border-radius:12px;overflow:hidden;background:var(--panel)}
.tbl .scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12.5px}
thead th{background:var(--panel2);color:var(--faint);font-size:10.5px;font-weight:600;
  text-align:left;padding:8px 13px;letter-spacing:.04em;white-space:nowrap;border-bottom:1px solid var(--border)}
tbody td{padding:9px 13px;border-bottom:1px solid rgba(34,48,73,.6);vertical-align:top}
tbody tr:last-child td{border-bottom:0}
tbody tr:hover td{background:#16202f}
td.num,td.id{font-family:var(--mono);font-variant-numeric:tabular-nums;white-space:nowrap}
td.time{font-family:var(--mono);font-size:11.5px;color:var(--faint);white-space:nowrap}
td.main{font-weight:600}
td.sub-line{color:var(--mut);font-size:11.5px}
.ops{white-space:nowrap;text-align:right}
.ops .btn{margin-left:6px}

/* ===== buttons ===== */
.btn{display:inline-flex;align-items:center;gap:5px;border-radius:var(--r-md);padding:4px 11px;
  font-size:11.5px;font-weight:600;cursor:pointer;border:1px solid transparent;line-height:1.6;
  transition:filter .12s ease,transform .05s ease,background .12s ease;background:var(--panel3);color:var(--text)}
.btn:active{transform:scale(.97)}
.btn.ghost{background:transparent;border-color:var(--border2);color:var(--mut)}
.btn.ghost:hover{color:var(--text);border-color:var(--faint)}
.btn.ok{background:rgba(67,196,107,.13);color:var(--ok)}
.btn.ok:hover{filter:brightness(1.25)}
.btn.danger{background:rgba(229,83,75,.12);color:#ff8a82}
.btn.danger:hover{filter:brightness(1.2)}
.btn.acc{background:var(--acc);color:#071120}
.btn.acc:hover{filter:brightness(1.12)}
.btn[disabled]{opacity:.45;cursor:not-allowed}
.btn .spin{display:inline-block;width:10px;height:10px;border:2px solid currentColor;border-right-color:transparent;
  border-radius:50%;animation:rot .7s linear infinite}
@keyframes rot{to{transform:rotate(360deg)}}

/* ===== status ===== */
.st{display:inline-flex;align-items:center;gap:6px;white-space:nowrap;font-size:11.5px;color:var(--mut)}
.st::before{content:"";width:7px;height:7px;border-radius:3px;flex:none;background:var(--faint)}
.st.draft{color:var(--mut)}.st.draft::before{background:#8296b3}
.st.needs_human{color:var(--warn)}.st.needs_human::before{background:var(--warn)}
.st.approved{color:var(--info)}.st.approved::before{background:var(--info)}
.st.sent{color:var(--ok)}.st.sent::before{background:var(--ok)}
.st.replied{color:var(--teal)}.st.replied::before{background:var(--teal)}
.st.closed{color:var(--faint)}.st.closed::before{background:var(--faint)}
.st.published{color:var(--ok)}.st.published::before{background:var(--ok)}
.st.rejected{color:var(--bad)}.st.rejected::before{background:var(--bad)}
.sq{display:inline-block;padding:0 8px;border-radius:4px;font-size:11px;font-weight:600;line-height:18px}
.sq.blue{background:rgba(92,157,255,.14);color:var(--acc2)}
.sq.green{background:rgba(67,196,107,.13);color:var(--ok)}
.sq.amber{background:rgba(217,164,65,.15);color:var(--warn)}
.sq.gray{background:var(--panel3);color:var(--mut)}
.sq.comp{background:rgba(62,201,192,.12);color:var(--teal)}
.sq.community{background:rgba(92,157,255,.12);color:var(--acc2)}
.sq.inbound{background:rgba(67,196,107,.12);color:var(--ok)}
.trk{display:inline-flex;align-items:center;gap:6px;font-size:11px;color:var(--faint)}
.trk::before{content:"";width:8px;height:8px;border-radius:2px;flex:none}
.trk.cold::before{background:var(--info)}.trk.hot::before{background:var(--warn)}.trk.comp::before{background:var(--teal)}

/* ===== states ===== */
.empty{border:1px dashed var(--border2);border-radius:12px;padding:18px;color:var(--mut);font-size:12px;
  background:var(--panel);text-align:center}
.empty b{display:block;color:var(--text);font-size:13px;margin-bottom:4px}
.err{border:1px solid rgba(229,83,75,.5);background:rgba(229,83,75,.08);color:#ffb0aa;border-radius:10px;
  padding:10px 14px;font-size:12px;display:flex;justify-content:space-between;align-items:center;gap:10px;margin:14px 0 0}
.skel{background:var(--panel);border-radius:10px;overflow:hidden;border:1px solid var(--border)}
.skel .bar{height:38px;background:linear-gradient(90deg,var(--panel) 25%,#1c2740 50%,var(--panel) 75%);
  background-size:200% 100%;animation:shim 1.2s ease infinite}
.skel .bar:not(:last-child){border-bottom:1px solid rgba(34,48,73,.6)}
@keyframes shim{to{background-position:-200% 0}}

/* ===== drawer & overlay ===== */
.overlay{position:fixed;inset:0;background:rgba(4,7,12,.6);z-index:40;opacity:0;pointer-events:none;
  transition:opacity .16s ease}
.overlay.on{opacity:1;pointer-events:auto}
.drawer{position:fixed;top:0;right:0;bottom:0;width:min(620px,96vw);background:var(--panel);
  border-left:1px solid var(--border2);z-index:45;transform:translateX(102%);transition:transform .2s ease;
  display:flex;flex-direction:column;box-shadow:-18px 0 40px rgba(2,5,10,.4)}
.drawer.on{transform:none}
.dhead{display:flex;align-items:center;gap:10px;padding:14px 18px;border-bottom:1px solid var(--border);
  flex:none;background:var(--panel2)}
.dhead h3{font-size:13.5px;font-weight:700;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dhead .x{background:transparent;border:0;color:var(--faint);font-size:18px;cursor:pointer;padding:2px 6px;border-radius:6px;line-height:1}
.dhead .x:hover{color:var(--text);background:var(--panel3)}
.dbody{flex:1;overflow-y:auto;padding:16px 20px 24px;font-size:12.5px}
.dfoot{flex:none;border-top:1px solid var(--border);padding:12px 18px;display:flex;gap:8px;
  justify-content:flex-end;background:var(--panel2)}
.fld{font-size:10px;color:var(--faint);letter-spacing:.1em;text-transform:uppercase;margin:14px 0 5px;font-weight:600}
.fld:first-child{margin-top:0}
.fv{font-size:12.5px;line-height:1.6}
.fv.mono{font-family:var(--mono);font-size:12px}
pre.body{white-space:pre-wrap;word-break:break-word;font-size:12.5px;line-height:1.75;color:#d6dfee;
  font-family:var(--font)}
.kv{border:1px solid var(--border);border-radius:10px;overflow:hidden;margin-top:6px}
.kv .row{display:flex;gap:12px;padding:7px 12px;border-bottom:1px solid rgba(34,48,73,.6);font-size:12px}
.kv .row:last-child{border-bottom:0}
.kv .row b{flex:none;width:86px;color:var(--faint);font-weight:600;font-family:var(--mono);font-size:11px;padding-top:1px}
.kv .row span{word-break:break-all}
.evid a{display:block;margin-top:4px}

/* ===== toast ===== */
.toasts{position:fixed;right:16px;bottom:16px;z-index:60;display:flex;flex-direction:column;gap:8px}
.toast{background:var(--panel2);border:1px solid var(--border2);border-left:3px solid var(--acc);
  border-radius:10px;padding:9px 14px;font-size:12px;box-shadow:0 10px 26px rgba(3,6,12,.5);
  animation:tin .16s ease-out;max-width:340px}
.toast.ok{border-left-color:var(--ok)}.toast.err{border-left-color:var(--bad)}
@keyframes tin{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}

@media(max-width:880px){
  .app{flex-direction:column}
  .side{width:100%;height:auto;position:static;flex-direction:column}
  .brand{padding:12px 16px 8px}
  nav{display:flex;flex-wrap:wrap;gap:4px;padding:4px 12px 8px}
  .nav-sec{display:none}
  .goal{width:auto;flex:1 1 120px}
  .sidefoot{display:none}
  .topbar{position:static;flex-direction:column;align-items:flex-start;padding:14px 16px}
  .content{padding:14px 16px 40px}
  .kpis{grid-template-columns:repeat(auto-fill,minmax(130px,1fr))}
}
</style></head><body>
<div class="app">
  <aside class="side">
    <div class="brand"><div class="mark">V</div>
      <div><h1>vibedollar</h1><div class="sub">运营控制台 · 人工介入统一入口</div></div>
    </div>
    <nav id="nav"></nav>
    <div class="sidefoot">
      <div class="row"><span>接口</span><span id="envTag">127.0.0.1:8788</span></div>
      <div class="row"><span>Key</span><span id="keyTag" style="color:var(--ok)">已保存</span></div>
      <div class="row"><span>刷新</span><span id="stamp2" style="font-family:var(--mono)">-</span></div>
    </div>
  </aside>
  <div class="main">
    <header class="topbar">
      <div class="ttl"><h2 id="pgTitle"></h2><p id="pgSub"></p></div>
      <div class="tools">
        <input id="key" type="password" placeholder="操作 Key (X-Ops-Key)" autocomplete="off"
          style="background:var(--panel);border:1px solid var(--border);color:var(--text);border-radius:8px;
          padding:5px 10px;font-size:12px;outline:none;width:210px">
        <button class="btn ghost" id="saveKey">保存</button>
        <button class="btn acc" id="reload">刷新数据</button>
      </div>
    </header>
    <div class="content" id="content"></div>
  </div>
</div>
<div class="overlay" id="overlay"></div>
<aside class="drawer" id="drawer">
  <div class="dhead"><h3 id="dTitle"></h3><button class="x" onclick="closeDrawer()">×</button></div>
  <div class="dbody" id="dBody"></div>
  <div class="dfoot" id="dFoot"></div>
</aside>
<div class="toasts" id="toasts"></div>
<script>
/* ---------- state & helpers ---------- */
const TABS=[
 {id:'overview', nm:'概览', en:'Overview', ic:'grid'},
 {id:'outreach', nm:'触达', en:'外联 · 邮件与社媒', ic:'send'},
 {id:'content', nm:'内容生产', en:'审批闸 · 发布历史', ic:'doc'},
 {id:'sitekw', nm:'官网优化', en:'关键词建议 B5', ic:'search'},
 {id:'kb', nm:'客服知识', en:'待验证 · 全览', ic:'book'},
 {id:'comp', nm:'竞争情报', en:'竞品监控 · 弱点', ic:'target'},
 {id:'subs', nm:'订阅与系统', en:'轨道 · 候选供给', ic:'layers'},
];
const ICONS={
 grid:'<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>',
 send:'<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M22 2 11 13"/><path d="M22 2 15 22l-4-9-9-4z"/></svg>',
 doc:'<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M9 13h6M9 17h6"/></svg>',
 search:'<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/></svg>',
 book:'<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>',
 target:'<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.4" fill="currentColor"/></svg>',
 layers:'<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m12 2 10 6-10 6L2 8z"/><path d="m2 14 10 6 10-6"/></svg>',
};
let KEY=localStorage.getItem('ops_key')||'';
let CUR='overview';
let D=null;                 /* cached data */
let Dbusy=false;
let siteF='all', kbF='all', kbQ='';

const $=id=>document.getElementById(id);
function esc(s){return (typeof s==='string'?s:String(s==null?'':s)).replace(/[&<>"]/g,
 c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function fmt(t){return t?String(t).slice(0,16):'-'}
function nz(v){return (v===null||v===undefined||v===-1)?'–':v}
function stCls(st){return 'st '+esc(st)}
function stTxt(st){return ({draft:'待审批',needs_human:'人工回复',approved:'已批准',sent:'已发送',
  replied:'已回复',closed:'已关闭',published:'已发布',rejected:'已拒绝'}[st]||esc(st))}
function toast(msg,kind){const t=document.createElement('div');t.className='toast '+(kind||'');
  t.textContent=msg;$('toasts').appendChild(t);setTimeout(()=>{t.style.opacity='0';
  t.style.transition='opacity .2s';setTimeout(()=>t.remove(),220)},2600)}

async function api(path,opt={}){
  opt.headers=opt.headers||{};opt.headers['X-Ops-Key']=KEY;
  const rel=path.startsWith('/')?path.slice(1):path;
  let r;
  try{r=await fetch(rel,opt)}catch(e){toast('网络错误 — 服务不可达','err');return null}
  let d;try{d=await r.json()}catch(e){toast('响应解析失败','err');return null}
  if(r.status===401){toast('Key 无效 — 请重新输入','err');return null}
  if(d&&d.error){toast(String(d.error),'err');return null}
  return d;
}

/* ---------- navigation ---------- */
function buildNav(){
  const nav=$('nav');
  nav.innerHTML=TABS.map(t=>
    '<button class="goal" data-id="'+t.id+'" onclick="go(\''+t.id+'\')">'+ICONS[t.ic]+
    '<span class="nm">'+t.nm+'<span class="en">'+t.en+'</span></span>'+
    '<span class="bdg" id="bdg-'+t.id+'"></span></button>').join('');
  const k=$('key');k.value=KEY;
  $('saveKey').onclick=()=>{KEY=k.value.trim();localStorage.setItem('ops_key',KEY);
    toast('Key 已保存 — 数据将刷新','ok');refreshAll()};
  k.addEventListener('keydown',e=>{if(e.key==='Enter')$('saveKey').click()});
  $('reload').onclick=()=>refreshAll();
  window.addEventListener('hashchange',()=>{const h=location.hash.replace('#/','');
    if(TABS.find(t=>t.id===h)){CUR=h;render()}});
}
function go(id){location.hash='#/'+id}
function badge(id,n,warn){
  const el=$('bdg-'+id);if(!el)return;
  if(n&&n>0){el.textContent=n;el.className='bdg'+(warn?' warn':'')}
  else{el.textContent='';el.className='bdg'}
}

/* ---------- data ---------- */
async function refreshAll(){
  if(Dbusy)return;Dbusy=true;
  const btn=$('reload');btn.disabled=true;btn.innerHTML='<span class="spin"></span>刷新中';
  const [ov,q,su,sk,kb,so,hi,tr]=await Promise.all([
    api('api/overview'),api('api/queue?all=1'),api('api/subs'),
    api('api/sitekw'),api('api/kb'),api('api/social'),api('api/history'),
    api('api/trends')]);
  D={ov,q,su,sk,kb,so,hi,tr};
  const stamp=ov&&ov.ts?ov.ts.slice(0,16):new Date().toISOString().slice(0,16).replace('T',' ');
  $('stamp2').textContent=stamp.slice(5);
  $('keyTag').textContent=KEY?'已保存':'未设置';
  updateBadges();
  render();
  btn.disabled=false;btn.textContent='刷新数据';Dbusy=false;
}
function updateBadges(){
  if(!D)return;
  const ov=D.ov||{};
  const sk=D.sk||[],su=D.su||[],q=D.q||{};
  badge('outreach',(ov['待审批']||0)+(ov['人工回复']||0)+((q.inbound||[]).length),true);
  badge('content',ov['待发布']||0,true);
  badge('sitekw',sk.filter(x=>x.status==='待审').length,true);
  badge('kb',ov['待验证']||0,true);
  const cn=(su.filter(x=>x.track==='comp').reduce((s,r)=>s+(+r.new_cnt||0),0));
  badge('comp',cn>0?cn:0,true);
  badge('overview');badge('subs');
}

/* ---------- render router ---------- */
function render(){
  if(!D){$('content').innerHTML='<div class="skel"><div class="bar"></div><div class="bar"></div><div class="bar"></div></div>';
    refreshAll();return}
  document.querySelectorAll('.goal').forEach(g=>g.classList.toggle('on',g.dataset.id===CUR));
  const tab=TABS.find(t=>t.id===CUR)||TABS[0];
  $('pgTitle').textContent=tab.nm;$('pgSub').textContent=tab.en;
  ({overview:rvOverview,outreach:rvOutreach,content:rvContent,sitekw:rvSitekw,
    kb:rvKb,comp:rvComp,subs:rvSubs}[CUR]||rvOverview)();
}

/* ---------- shared ui builders ---------- */
function section(html){return '<div class="block">'+html+'</div>'}
function kpi(v,k,cls,goto){
  return '<div class="kpi '+(cls||'')+(goto?' goto':'')+'"'+(goto?' onclick="go(\''+goto+'\')"':'')+'>'+
    '<span class="go">›</span><div class="n">'+esc(v)+'</div><div class="k">'+esc(k)+'</div></div>'}
function kpimini(v,k,cls,tip){
  return '<div class="kpi mini-kpi '+(cls||'')+'"'+(tip?' title="'+esc(tip)+'"':'')+'><div class="n">'+esc(v)+'</div><div class="k">'+esc(k)+'</div></div>'}

/* ---------- trend chart engine (zero-dep SVG · lieflat 语法 2026-09-03) ----------
   视觉纪律 (lieflat-charts 原则, 暗底适配):
   - 明度即数据: main 主角最亮 2.2px + 淡面积; 常规 1.5px 语义色; aux 辅助自动
     灰化 1.1px 虚线 — 不彩虹平铺
   - 一律实心不渐变; 无阴影; 网格发丝 1px
   - 线尾只标主角 (800) — 装不下进 hover, 不缩字号硬塞
   - 可见点只给主角端点; 每日值 hover 由透明热区承接 (title) */
const PAL=['#7db8ff','#3ec9c0','#d9a441','#43c46b','#e5534b','#a78bfa','#9aa8c0'];
const AUXCOL='#5a6a80';
function fmtNum(v){v=Math.round(v||0);
  return v>=100000?(v/10000).toFixed(1)+'w':v>=1000?(v/1000).toFixed(1)+'k':String(v)}
function _tv(r,s){return +(s.get?s.get(r):(r[s.k]||0))||0}
function trendSVG(rows,series){
  if(!rows||rows.length<2||!series.length)return '';
  const W=560,H=172,P={l:36,r:10,t:16,b:22};
  const iw=W-P.l-P.r,ih=H-P.t-P.b,n=rows.length;
  let mx=1;rows.forEach(r=>series.forEach(s=>{const v=_tv(r,s);if(v>mx)mx=v}));
  mx=Math.ceil(mx*1.1);
  const X=i=>P.l+(n===1?iw/2:iw*i/(n-1)),Y=v=>P.t+ih*(1-(+v||0)/mx);
  const dlab=r=>String(r.d||'').slice(5);
  let h='<svg viewBox="0 0 '+W+' '+H+'" role="img" aria-label="trend">';
  /* 发丝网格 (lieflat: 网格极淡, 轴线只到数据区) */
  const gridVals=[0,0.5,1].map(g=>mx*g);
  [0,0.5,1].forEach((g,gi)=>{const y=P.t+ih*(1-g);
    h+='<line class="gl" x1="'+P.l+'" y1="'+y.toFixed(1)+'" x2="'+(W-P.r)+'" y2="'+y.toFixed(1)+'"/>'+
       '<text x="'+(P.l-7)+'" y="'+(y+3).toFixed(1)+'" text-anchor="end">'+fmtNum(gridVals[gi])+'</text>'});
  [0,Math.floor((n-1)/2),n-1].forEach(i=>{
    h+='<text class="gx" x="'+X(i).toFixed(1)+'" y="'+(H-6)+'" text-anchor="middle">'+dlab(rows[i])+'</text>'});
  /* 主角淡面积先画 (垫底 — 仅显式 main 或单序列) */
  let heroIdx=series.findIndex(s=>s.main);
  if(heroIdx<0&&series.length===1)heroIdx=0;
  const heroS=heroIdx>=0?series[heroIdx]:null;
  if(heroS){const pts=rows.map((r,i)=>X(i).toFixed(1)+','+Y(_tv(r,heroS)).toFixed(1)).join(' ');
    h+='<polygon class="hero-area" points="'+P.l+','+(P.t+ih)+' '+pts+' '+(W-P.r)+','+(P.t+ih)+'"/>';}
  /* 序列线 */
  series.forEach((s,si)=>{
    const isHero=si===heroIdx;
    const isAux=s.aux&&!isHero;
    const col=isAux?AUXCOL:(s.color||PAL[si%PAL.length]);
    const w=isHero?2.2:(isAux?1.1:1.5);
    const dash=isAux?'4 3':'';
    const pts=rows.map((r,i)=>X(i).toFixed(1)+','+Y(_tv(r,s)).toFixed(1)).join(' ');
    h+='<polyline fill="none" stroke="'+col+'" stroke-width="'+w+'" stroke-dasharray="'+dash+'"'+
       ' stroke-linejoin="round" stroke-linecap="round" points="'+pts+'"/>';
    rows.forEach((r,i)=>{const v=_tv(r,s);
      const tip=series.map(ss=>esc(ss.label||ss.k)+': '+fmtNum(_tv(r,ss))).join(' · ');
      /* 透明热区 — hover 承接每日值 (可见点只给主角) */
      h+='<circle cx="'+X(i).toFixed(1)+'" cy="'+Y(v).toFixed(1)+'" r="9" fill="transparent">'+
         '<title>'+dlab(r)+' · '+tip+'</title></circle>';
      if(isHero&&i===n-1)
        h+='<circle cx="'+X(i).toFixed(1)+'" cy="'+Y(v).toFixed(1)+'" r="3" fill="'+col+'"/>';
    });
    if(isHero){const lv=_tv(rows[n-1],s);
      h+='<text class="tt" x="'+(W-P.r)+'" y="'+(Y(lv)-8).toFixed(1)+'" text-anchor="end" fill="'+col+'">'+
         fmtNum(lv)+'</text>';}
  });
  return h+'</svg>';
}
function trendCard(rows,series,o){
  o=o||{};
  const last=rows&&rows.length?rows[rows.length-1]:null;
  const heroIdx=series.findIndex(s=>s.main);
  const hi=heroIdx>=0?heroIdx:0;
  const lg=series.map((s,i)=>{const col=s.aux&&i!==hi?AUXCOL:(s.color||PAL[i%PAL.length]);
    const v=last?_tv(last,s):0;
    const hero= i===hi;
    return '<span class="lg'+(hero?' hero':'')+(s.aux?' aux':'')+'"><i style="background:'+col+'"></i>'+
      esc(s.label||s.k)+'<b>'+fmtNum(v)+'</b></span>'}).join('');
  const svg=trendSVG(rows,series);
  return '<div class="trendcard"><div class="tc-h"><h4>'+esc(o.title||'')+'</h4>'+
    '<span class="span">'+(o.span||(rows&&rows.length?String(rows[0].d).slice(5)+' → '+String(rows[rows.length-1].d).slice(5):''))+'</span></div>'+
    (svg?'<div class="tc-legend">'+lg+'</div><div class="tc-svg">'+svg+'</div>':
      '<div class="tc-legend">'+lg+'</div><div class="empty" style="padding:14px;margin-top:6px"><b>数据积累中</b>'+
      esc(o.empty||'该序列需要更多历史数据 — 每日 cron 聚合后自动出现')+'</div>')+
    (o.note?'<div class="tc-note">'+o.note+'</div>':'')+'</div>';
}
function tail(rows,n){return rows&&rows.length?rows.slice(-n):[]}
const DAYS='近15天';
/* trend 序列构造 (从 /api/trends 原始行派生多序列 — 保留 main/aux 视觉标记) */
function trSeries(rows, defs){
  return defs.map(d=>({k:d.k,label:d.label,color:d.color,
    main:d.main?true:false,aux:d.aux?true:false,
    get:d.fn? (r=>d.fn(r)) : (r=>(r[d.k]||0))}));
}
/* ---- 各图数据 ---- */
function tCrawl(){return tail((D.tr&&D.tr.crawl)||[],15)}
function tSupply(){return tail((D.tr&&D.tr.supply)||[],30)}
function tLlm(){return tail((D.tr&&D.tr.llm)||[],15)}
function tFunnel(){return tail((D.tr&&D.tr.funnel)||[],15)}
function tContent(){return tail((D.tr&&D.tr.content)||[],15)}
function tSubs(){return tail((D.tr&&D.tr.subs)||[],15)}
function tKb(){return tail((D.tr&&D.tr.kb)||[],15)}
function tDelivered(){return tail((D.tr&&D.tr.delivered)||[],30)}

/* ================= overview ================= */
function rvOverview(){
  const ov=D.ov||{};
  let html='';
  html+=section('<div class="kpis">'+
    kpi(nz(ov['订阅']),'订阅 (active · 点击查看轨道)',ov['订阅']<0?'':'good','subs')+
    kpi(nz(ov['待订阅']),'待订阅登记',ov['待订阅']>0?'warn':'','subs')+
    kpi(nz(ov['待审批']),'待审批邮件',ov['待审批']>0?'warn':'','outreach')+
    kpi(nz(ov['人工回复']),'人工回复 (needs_human)',ov['人工回复']>0?'warn':'','outreach')+
    kpi(nz(ov['已发']),'已发送 (累计)','good','outreach')+
    kpi(nz(ov['知识库']),'知识库条目','','kb')+
    kpi(nz(ov['待验证']),'待验证 (知识库)',ov['待验证']>0?'warn':'','kb')+
    kpi(nz(ov['待发布']),'待发布内容',ov['待发布']>0?'warn':'','content')+
    kpi(nz(ov['内容']),'内容总数','','content')+
    '</div>');
  /* 营销健康 */
  const mk=ov.mkt_daily||{};
  html+=section('<div class="block-h"><h3>营销健康 (今日 C1)</h3><span class="hint">来自 mkt_check 每日指标 — 成本与草稿积压监控</span></div>'+
    '<div class="kpis">'+
    kpimini(nz(mk.sent_today),'今日发送',mk.sent_today>0?'good':'')+
    kpimini(nz(mk.replied_total),'累计回复','good')+
    kpimini(nz(mk.draft),'草稿积压',mk.draft>0?'warn':'')+
    kpimini(nz(mk.needs_human),'待人工回复',mk.needs_human>0?'warn':'')+
    kpimini(nz(mk.kb_new_week),'知识库本周新增','')+
    kpimini(nz(mk.llm_calls),'LLM 调用',
      mk.llm_calls===0?'warn':'',
      'PG llm_usage 全模块当日真实调用 (非营销补稿子环节) · 缓存命中率 '+(mk.llm_cache_hit_rate||0)+'%')+
    kpimini(esc((mk.llm_cost_est||0)+' 元'),'成本估算',
      (mk.llm_cost_est||0)>2?'warn':'',
      'deepseek-chat 实付 (巡检同源): 输入 1.94/百万 · 输出 5.81/百万 · 缓存命中 0.04/百万 · 当日 tokens '+(mk.llm_tokens||0))+
    '</div>');
  /* 趋势区 */
  html+=section('<div class="block-h"><h3>趋势</h3><span class="hint">抓取 / 候选供给 / LLM 活跃 / 外联漏斗 — 悬停看每日值</span></div>'+
    '<div class="trend-grid">'+
    trendCard(tCrawl(),trSeries(tCrawl(),[
      {k:'seo',label:'SEO (google+bing)',color:PAL[0],fn:r=>(r.google||0)+(r.bing||0)},
      {k:'geo',label:'GEO (AI 爬虫)',color:PAL[1],fn:r=>(r.gpt||0)+(r.claude||0)+(r.perplexity||0)+(r.bytespider||0)},
      {k:'vis',label:'官网访客 (IP去重)',color:PAL[2],fn:r=>(r.browser_visitors||0)},
      {k:'hit',label:'浏览器请求',color:PAL[6],aux:true,fn:r=>(r.browser_hits||0)},
      {k:'scanner',label:'扫描/攻击 (已剔除)',color:PAL[6],aux:true,fn:r=>(r.scanner||0)}]),
      {title:'官网请求 — SEO vs GEO',span:'每日 · nginx 日志',note:'口径 (v3): 官网访客=剔除 /ops/ 控制台后按 IP 去重的浏览器请求 (CF 回源下界 — 缓存命中不计); scanner=curl/扫描器/攻击路径 (.env/.git/wp-) 不计真人; GEO=GPTBot/ClaudeBot/PerplexityBot/Bytespider/Google-Extended/CCBot'})+
    trendCard(tSupply(),trSeries(tSupply(),[{k:'n',label:'新候选',color:PAL[0]}]),
      {title:'候选供给 (lead_pool)',span:'每日新增 · PG'})+
    trendCard(tLlm(),trSeries(tLlm(),[
      {k:'calls',label:'LLM 调用',color:PAL[0],main:true},
      {k:'tokens',label:'tokens (M)',color:PAL[1],aux:true,fn:r=>Math.round((r.tokens||0)/1e6)}]),
      {title:'LLM 活跃 (llm_usage)',span:'每日 · 调用/tokens',note:'tokens 以百万计 — 机器工作量与成本代理 (辅助虚线)'})+
    trendCard(tFunnel(),trSeries(tFunnel(),[
      {k:'draft',label:'草稿',color:PAL[0],main:true},
      {k:'sent',label:'已发送',color:PAL[3]},
      {k:'replied',label:'已回复',color:PAL[1]}]),
      {title:'邮件外联漏斗',span:'每日 · emails',note:'草稿生成 vs 实际发送 — 反映审批闸通过率'})+
    '</div>');
  /* 最近动态 */
  const hi=D.hi||{};
  const arts=(hi.articles||[]).filter(a=>a.status==='published').slice(0,5);
  const mails=(hi.sent||[]).filter(m=>m.status==='sent'||m.status==='replied').slice(0,6);
  html+=section('<div class="block-h"><h3>最近动态</h3><span class="hint">最近发布内容 / 最近发送邮件</span></div>'+
    '<div class="dual">'+
      '<div class="tbl"><div class="scroll"><table><thead><tr><th>标题</th><th>时间</th></tr></thead><tbody>'+
      (arts.length?arts.map(a=>'<tr><td class="main" style="max-width:340px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'+esc(String(a.title||'').slice(0,60))+'</td>'+
        '<td class="time">'+fmt(a.updated_at||a.created_at)+'</td></tr>').join(''):
        '<tr><td colspan="2" class="sub-line">暂无已发布内容</td></tr>')+'</tbody></table></div></div>'+
      '<div class="tbl"><div class="scroll"><table><thead><tr><th>收件人</th><th>主题</th><th>状态</th></tr></thead><tbody>'+
      (mails.length?mails.map(m=>'<tr><td class="main" style="max-width:150px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'+esc(m.to_addr)+'</td>'+
        '<td class="sub-line" style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'+esc(String(m.subject||'').slice(0,40))+'</td>'+
        '<td><span class="'+stCls(m.status)+'">'+stTxt(m.status)+'</span></td></tr>').join(''):
        '<tr><td colspan="3" class="sub-line">暂无发送记录</td></tr>')+'</tbody></table></div></div>'+
    '</div>');
  $('content').innerHTML=html;
}

/* ================= outreach ================= */
function renderEmailTable(rows,actable){
  const q=D.q||{};
  if(!rows.length)return '<div class="empty"><b>队列已清空</b>草稿由营销流程生成 — 有新草稿会出现在这里</div>';
  return '<div class="tbl"><div class="scroll"><table><thead><tr><th>ID</th><th>收件人</th><th>主题</th>'+
    '<th>状态</th><th>创建</th><th style="text-align:right">操作</th></tr></thead><tbody>'+
    rows.map(r=>'<tr><td class="id">#'+r.id+'</td>'+
      '<td class="main">'+esc(r.to_addr)+'</td>'+
      '<td class="sub-line" style="max-width:300px">'+esc(String(r.subject||'').slice(0,80))+'</td>'+
      '<td><span class="'+stCls(r.status)+'">'+stTxt(r.status)+'</span></td>'+
      '<td class="time">'+fmt(r.created_at)+'</td>'+
      '<td class="ops"><button class="btn ghost" onclick="showEmail('+r.id+')">详情</button>'+
      (actable.approve&&r.status==='draft'?'<button class="btn ok" onclick="act(\'email_approve\','+r.id+')">批准</button>':'')+
      (actable.reject&&(r.status==='draft'||r.status==='needs_human')?'<button class="btn danger" onclick="act(\'email_reject\','+r.id+')">拒绝</button>':'')+
      '</td></tr>').join('')+'</tbody></table></div></div>';
}
function renderInbound(rows){
  if(!rows.length)return '<div class="empty"><b>无未处理回复</b>客户人工回复经 fetch_inbound 入队 — 处理后即消失</div>';
  return '<div class="tbl"><div class="scroll"><table><thead><tr><th>ID</th><th>发件人</th><th>主题</th>'+
    '<th style="text-align:right">操作</th></tr></thead><tbody>'+
    rows.map(r=>'<tr><td class="id">#'+r.id+'</td><td class="main">'+esc(r.sender)+'</td>'+
      '<td class="sub-line">'+esc(r.subject)+'</td>'+
      '<td class="ops"><button class="btn ok" onclick="act(\'inbound_process\','+r.id+')">标记处理</button></td></tr>').join('')+
    '</tbody></table></div></div>';
}
function rvOutreach(){
  const q=D.q||{};
  const ems=(q.emails||[]).filter(e=>e.status==='draft');
  const hum=(q.emails||[]).filter(e=>e.status==='needs_human');
  const inb=q.inbound||[];
  const so=D.so||[];
  const hi=D.hi||{};
  let html='';
  html+=section('<div class="block-h"><h3>外联趋势</h3><span class="hint">邮件漏斗 / 评论投放 — 悬停看每日值</span></div>'+
    '<div class="trend-grid">'+
    trendCard(tFunnel(),trSeries(tFunnel(),[
      {k:'draft',label:'草稿',color:PAL[0],main:true},
      {k:'sent',label:'已发送',color:PAL[3]},
      {k:'replied',label:'已回复',color:PAL[1]},
      {k:'human',label:'人工回复',color:PAL[4],aux:true}]),
      {title:'邮件外联漏斗',span:'每日 · emails',note:'草稿(主) → 发送/回复 — needs_human 需人工介入 (辅助虚线)'})+
    trendCard(tDelivered(),trSeries(tDelivered(),[
      {k:'n',label:'评论投放',color:PAL[1],main:true}]),
      {title:'评论投放 (delivered)',span:'每日 · 投放动作',empty:'投放记录集中在 8 月中下旬 — 近期无新投放动作'})+
    '</div>');
  html+=section('<div class="block-h"><h3>待审批邮件 (草稿)</h3><span class="hint">人工定调 — 批准后进入发送队列</span></div>'+
    renderEmailTable(ems,{approve:true,reject:true}));
  html+=section('<div class="block-h"><h3>人工回复 (needs_human)</h3><span class="hint">判定需人工介入 — 查看详情后处理</span></div>'+
    renderEmailTable(hum,{approve:false,reject:true}));
  html+=section('<div class="block-h"><h3>未处理 inbound</h3><span class="hint">真实客户人工回复 (噪音已滤) — 标记处理后确认回复完成</span></div>'+
    renderInbound(inb));
  /* 社媒目录 */
  const byCase={};so.forEach(r=>{(byCase[r.case_name]=byCase[r.case_name]||[]).push(r)});
  const cases=Object.keys(byCase).sort();
  html+=section('<div class="block-h"><h3>社媒目录</h3><span class="hint">官网社媒触达账号 (X / LinkedIn / IH 等) — 冷门产品替代邮箱通道</span></div>'+
    (cases.length?'<div class="tbl"><div class="scroll"><table><thead><tr><th>案例</th><th>账号</th></tr></thead><tbody>'+
      cases.map(cn=>'<tr><td class="main">'+esc(cn)+'</td><td>'+
        byCase[cn].map(s=>'<a href="'+esc(s.url||'#')+'" target="_blank" rel="noopener" style="margin-right:14px">'+
          esc(s.platform)+' @ '+esc(s.handle)+'</a>').join('')+'</td></tr>').join('')+
      '</tbody></table></div></div>':
      '<div class="empty"><b>暂无社交账号</b>运行 <b>email_screen_cases --social</b> 将账号入库</div>'));
  /* 邮件历史 */
  const hist=(hi.sent||[]).slice(0,20);
  html+=section('<div class="block-h"><h3>邮件历史</h3><span class="hint">sent / approved / replied / closed — 最近 20</span></div>'+
    '<div class="tbl"><div class="scroll"><table><thead><tr><th>ID</th><th>收件人</th><th>主题</th><th>状态</th><th>时间</th></tr></thead><tbody>'+
    (hist.length?hist.map(m=>'<tr><td class="id">#'+m.id+'</td><td class="main">'+esc(m.to_addr)+'</td>'+
      '<td class="sub-line" style="max-width:300px">'+esc(String(m.subject||'').slice(0,70))+'</td>'+
      '<td><span class="'+stCls(m.status)+'">'+stTxt(m.status)+'</span></td>'+
      '<td class="time">'+fmt(m.created_at)+'</td></tr>').join(''):
      '<tr><td colspan="5" class="sub-line">暂无记录</td></tr>')+'</tbody></table></div></div>');
  $('content').innerHTML=html;
}

/* ================= content ================= */
function rvContent(){
  const q=D.q||{};
  const arts=q.articles||[];
  const hi=D.hi||{};
  const hist=(hi.articles||[]).slice(0,25);
  let html='';
  html+=section('<div class="block-h"><h3>内容生产趋势</h3><span class="hint">每日生成 / 发布 / 拒绝 — 悬停看每日值</span></div>'+
    '<div class="trend-grid">'+
    trendCard(tContent(),trSeries(tContent(),[
      {k:'draft',label:'生成 (draft)',color:PAL[0],main:true},
      {k:'pub',label:'已发布',color:PAL[3]},
      {k:'rej',label:'已拒绝',color:PAL[4],aux:true}]),
      {title:'内容生产 (articles)',span:'每日 · SQLite',note:'draft=当日生成待审批 (主) — 发布经内容审批闸 (下方队列)'})+
    '</div>');
  html+=section('<div class="block-h"><h3>待审批内容</h3><span class="hint">内容审批闸 — draft 有正文，批准后触发 content_publisher 发布</span></div>'+
    (arts.length?'<div class="tbl"><div class="scroll"><table><thead><tr><th>ID</th><th>标题</th><th>创建</th>'+
      '<th style="text-align:right">操作</th></tr></thead><tbody>'+
      arts.map(r=>'<tr><td class="id">#'+r.id+'</td>'+
        '<td class="main" style="max-width:400px">'+esc(String(r.title||'').slice(0,90))+'</td>'+
        '<td class="time">'+fmt(r.created_at)+'</td>'+
        '<td class="ops"><button class="btn ghost" onclick="showArticle('+r.id+')">预览</button>'+
        '<button class="btn ok" onclick="act(\'content_approve\','+r.id+')">批准发布</button>'+
        '<button class="btn danger" onclick="act(\'content_reject\','+r.id+')">拒绝</button></td></tr>').join('')+
      '</tbody></table></div></div>':
      '<div class="empty"><b>暂无待审批内容</b>由 content_planner 生成 (cron 09:30) — 有草稿会出现在这里</div>'));
  html+=section('<div class="block-h"><h3>内容记录</h3><span class="hint">最近 25 条 — published / rejected / draft (草稿)</span></div>'+
    '<div class="tbl"><div class="scroll"><table><thead><tr><th>ID</th><th>标题</th><th>状态</th><th>时间</th></tr></thead><tbody>'+
    (hist.length?hist.map(r=>'<tr><td class="id">#'+r.id+'</td>'+
      '<td class="main" style="max-width:420px">'+esc(String(r.title||'').slice(0,90))+'</td>'+
      '<td><span class="'+stCls(r.status)+'">'+stTxt(r.status)+'</span></td>'+
      '<td class="time">'+fmt(r.updated_at||r.created_at)+'</td></tr>').join(''):
      '<tr><td colspan="4" class="sub-line">暂无记录</td></tr>')+'</tbody></table></div></div>');
  $('content').innerHTML=html;
}

/* ================= sitekw ================= */
function siteRows(){return (D.sk||[])}
function rvSitekw(){
  const rows=siteRows();
  const fs={all:rows.length,'待审':rows.filter(r=>r.status==='待审').length,
    '已批准':rows.filter(r=>r.status==='已批准').length,'已拒绝':rows.filter(r=>r.status==='已拒绝').length};
  const shown=rows.filter(r=>siteF==='all'||r.status===siteF);
  const nAppr=rows.filter(r=>r.status==='已批准').length;
  const stTxt2={'待审':'待审','已批准':'已批准','已拒绝':'已拒绝'};
  const stCls2={'待审':'amber','已批准':'green','已拒绝':'gray'};
  let html='';
  html+=section('<div class="block-h"><h3>官网抓取效果</h3><span class="hint">优化动作的效果最终体现在爬虫抓取 — 悬停看每日值</span></div>'+
    '<div class="trend-grid">'+
    trendCard(tCrawl(),trSeries(tCrawl(),[
      {k:'seo',label:'SEO (google+bing)',color:PAL[0],fn:r=>(r.google||0)+(r.bing||0)},
      {k:'geo',label:'GEO (AI 爬虫)',color:PAL[1],fn:r=>(r.gpt||0)+(r.claude||0)+(r.perplexity||0)+(r.bytespider||0)},
      {k:'vis',label:'官网访客 (IP去重)',color:PAL[2],aux:true,fn:r=>(r.browser_visitors||0)}]),
      {title:'官网请求 — SEO vs GEO',span:'每日 · nginx 日志',note:'官网访客=剔 /ops/ 后按 IP 去重 (CF 回源下界, 辅助虚线); 9/2 Google 153 次 (GSC DNS 验证后爆发) — 建议应用后观察抓取抬升'})+
    '</div>');
  html+=section('<div class="block-h"><h3>官网优化建议</h3><span class="hint">site_kw_optimizer 生成 (B5) — 批准后一键应用到官网 (备份+替换)</span></div>'+
    '<div class="chiprow">'+['all','待审','已批准','已拒绝'].map(f=>
      '<button class="chip'+(siteF===f?' on':'')+'" onclick="setSiteF(\''+f+'\')">'+
      ({all:'全部',['待审']:'待审',['已批准']:'已批准',['已拒绝']:'已拒绝'}[f])+
      '<span class="n">'+fs[f]+'</span></button>').join('')+'</div>'+
    (rows.length?(shown.length?
      '<div class="tbl"><div class="scroll"><table><thead><tr><th>#</th><th>位置</th><th>当前 → 建议</th>'+
      '<th>状态</th><th style="text-align:right">操作</th></tr></thead><tbody>'+
      shown.map((r,i)=>{const idx=rows.indexOf(r);
        return '<tr><td class="id">'+idx+'</td>'+
        '<td class="main">'+esc(r.file+' : '+r.loc)+'</td>'+
        '<td style="max-width:340px"><span style="color:var(--faint);text-decoration:line-through">'+esc(String(r.current||'').slice(0,50))+'</span>'+
        '<div style="color:var(--acc2);margin-top:3px">'+esc(String(r.suggested||'').slice(0,60))+'</div>'+
        (r.reason?'<div class="sub-line" style="margin-top:4px">'+esc(String(r.reason).slice(0,120))+'</div>':'')+
        ((r.refs||[]).length?'<div style="margin-top:5px">'+r.refs.map(x=>'<span class="sq gray" style="margin-right:5px">'+esc(x.kw)+' ×'+esc(x.hit)+'</span>').join('')+'</div>':'')+
        ((r.issues||[]).length?'<div style="color:var(--warn);margin-top:4px;font-size:11px">'+esc(r.issues.join('; '))+'</div>':'')+
        '</td>'+
        '<td><span class="sq '+stCls2[r.status]+'">'+stTxt2[r.status]+'</span></td>'+
        '<td class="ops">'+(r.status==='待审'?'<button class="btn ok" onclick="sitekwAct(\'sitekw_approve\','+idx+')">批准</button>'+
          '<button class="btn danger" onclick="sitekwAct(\'sitekw_reject\','+idx+')">拒绝</button>':'')+'</td></tr>'}).join('')+
      '</tbody></table></div></div>':
      '<div class="empty"><b>该状态暂无条目</b>切换上方过滤查看其它状态</div>'):
      '<div class="empty"><b>暂无建议</b>运行 <b>site_kw_optimizer --gen</b> 生成官网优化建议</div>'));
  html+=section('<div class="block-h"><h3>应用</h3><span class="hint">将已批准建议一次性应用到官网文件 (自动备份 .bak)</span></div>'+
    '<div style="display:flex;align-items:center;gap:14px;flex-wrap:wrap">'+
    '<button class="btn acc" id="applyBtn"'+(nAppr?'':' disabled')+' onclick="sitekwApply()">应用已批准'+
    (nAppr?' ('+nAppr+')':'')+'</button>'+
    '<span style="font-size:11.5px;color:var(--faint)">'+(nAppr?'已批准 '+nAppr+' 条待应用':'当前无已批准建议 — 先在上方批准')+'</span></div>');
  $('content').innerHTML=html;
}
function setSiteF(f){siteF=f;rvSitekw()}

/* ================= kb ================= */
function kbRows(){return (D.kb||[])}
function rvKb(){
  const rows=kbRows();
  const pend=rows.filter(r=>!r.verified);
  let html='';
  html+=section('<div class="block-h"><h3>知识库增长</h3><span class="hint">每日新增条目 — 悬停看每日值</span></div>'+
    '<div class="trend-grid">'+
    trendCard(tKb(),trSeries(tKb(),[{k:'n',label:'新增',color:PAL[1]}]),
      {title:'知识库新增 (objection_kb)',span:'每日 · SQLite',note:'待验证队列由下方处理 — 验证后进入正式库'})+
    '</div>');
  /* 待验证队列 — 按用途分两组 (2026-09-03 治理: comp=竞品/替代方案素材 — 痛点即素材
     无方案也可验证; community/inbound=客服障碍库 — 无方案=不可用 不给验证按钮) */
  const kbServ = rows.filter(r=>!r.verified && r.source!=='comp');
  const kbComp = rows.filter(r=>!r.verified && r.source==='comp');
  function srcBadge(src){const known={comp:'comp',community:'community',inbound:'inbound'};
    const cls=known[src]||'gray';return '<span class="sq '+cls+'">'+esc(src||'unknown')+'</span>'}
  function kbActions(r,canVerify){
    let b='<button class="btn ghost" onclick="showKb('+r.id+')">详情</button>';
    if(canVerify)b+='<button class="btn ok" title="验证 = 人工确认此障碍真实、方案/论点可用于回复或对比" onclick="act(\'kb_verify\','+r.id+')">验证</button>';
    b+='<button class="btn danger" onclick="act(\'kb_reject\','+r.id+')">删除</button>';
    return b;
  }
  function kbRow(r,canVerify,opt){
    return '<tr><td class="id">#'+r.id+'</td><td>'+esc(r.category)+'</td>'+
      (opt.src?('<td>'+srcBadge(r.source)+'</td>'):'')+
      '<td class="sub-line" style="max-width:230px" title="'+esc(r.objection||'')+'">'+esc(String(r.objection||'').slice(0,55))+'</td>'+
      '<td class="sub-line" style="max-width:220px">'+(r.solution?'<span style="color:var(--ok)" title="'+esc(r.solution)+'">有方案</span>':'<span style="color:var(--warn)">'+(opt.comp?'素材·无方案':'待补方案')+'</span>')+'</td>'+
      '<td class="ops">'+kbActions(r,canVerify)+'</td></tr>';
  }
  html+=section('<div class="block-h"><h3>待验证 — 竞品/替代方案素材</h3><span class="hint">source=comp — 用户对现有方案/竞品的抱怨 (ZoomInfo/Meta/CRM/同类工具…) — 痛点即"为什么选我们"对比弹药 — 无方案也可验证</span></div>'+
    (kbComp.length?'<div class="tbl"><div class="scroll"><table><thead><tr><th>ID</th><th>分类</th><th>来源</th><th>障碍</th><th>方案</th><th style="text-align:right">操作</th></tr></thead><tbody>'+
      kbComp.map(r=>kbRow(r,true,{comp:true,src:true})).join('')+'</tbody></table></div></div>':
      '<div class="empty"><b>无待验证竞品素材</b>comp 轨道入库后出现</div>'));
  html+=section('<div class="block-h"><h3>待验证 — 客服障碍库</h3><span class="hint">source=community/inbound — 用于 B3 回复的障碍→方案 — 无方案=不可用 (红线: 不编造) — 仅给有方案的条目验证</span></div>'+
    (kbServ.length?'<div class="tbl"><div class="scroll"><table><thead><tr><th>ID</th><th>分类</th><th>来源</th><th>障碍</th><th>方案</th><th style="text-align:right">操作</th></tr></thead><tbody>'+
      kbServ.map(r=>kbRow(r,!!r.solution,{src:true})).join('')+'</tbody></table></div></div>':
      '<div class="empty"><b>待验证队列为空</b>新知识由 builder 入库</div>'));
  /* 全览 */
  const srcs=[...new Set(rows.map(r=>r.source).filter(Boolean))].sort();
  let all=rows;
  if(kbF==='verified')all=all.filter(r=>r.verified);
  if(kbF==='pending')all=all.filter(r=>!r.verified);
  if(kbQ)all=all.filter(r=>String(r.objection||'').toLowerCase().includes(kbQ.toLowerCase())||
    String(r.solution||'').toLowerCase().includes(kbQ.toLowerCase()));
  html+=section('<div class="block-h"><h3>知识库全览</h3><span class="hint">'+rows.length+' 条 — 采纳率 = effective / usage (样本 &ge;5 才判)</span></div>'+
    '<div class="chiprow">'+
    '<button class="chip'+(kbF==='all'?' on':'')+'" onclick="setKbF(\'all\')">全部<span class="n">'+rows.length+'</span></button>'+
    '<button class="chip'+(kbF==='pending'?' on':'')+'" onclick="setKbF(\'pending\')">待验证<span class="n">'+rows.filter(r=>!r.verified).length+'</span></button>'+
    '<button class="chip'+(kbF==='verified'?' on':'')+'" onclick="setKbF(\'verified\')">已验证<span class="n">'+rows.filter(r=>r.verified).length+'</span></button>'+
    '</div>'+
    '<div style="margin-bottom:10px"><input id="kbSearch" placeholder="搜索障碍 / 方案文本…" value="'+esc(kbQ)+'" style="background:var(--panel);border:1px solid var(--border);color:var(--text);border-radius:8px;padding:6px 12px;font-size:12px;outline:none;width:280px;max-width:100%"></div>'+
    '<div class="tbl"><div class="scroll"><table><thead><tr><th>ID</th><th>分类</th><th>来源</th>'+
      '<th>障碍</th><th>方案</th><th>采纳</th><th>验证</th><th style="text-align:right">操作</th></tr></thead><tbody>'+
    (all.length?all.map(r=>{const us=+r.usage_count||0,ef=+r.effective_count||0;
      const rate=us>=5?(ef/us>=0.5?'采纳 '+ef+'/'+us:(ef>0?'偏低 '+ef+'/'+us:'低效 '+ef+'/'+us)):(ef>0?ef+'/'+us:'样本不足');
      return '<tr><td class="id">#'+r.id+'</td><td>'+esc(r.category)+'</td>'+
      '<td>'+srcBadge(r.source)+'</td>'+
      '<td class="sub-line" style="max-width:220px" title="'+esc(r.objection||'')+'">'+esc(String(r.objection||'').slice(0,50))+'</td>'+
      '<td class="sub-line" style="max-width:200px" title="'+esc(r.solution||'')+'">'+(r.solution?esc(String(r.solution).slice(0,40)):'<span style="color:var(--warn)">'+(r.source==='comp'?'素材·无方案':'待补方案')+'</span>')+'</td>'+
      '<td class="num">'+esc(rate)+'</td>'+
      '<td>'+(r.verified?'<span class="st sent" title="人工确认可用">已验证</span>':'<span class="st needs_human">待验证</span>')+'</td>'+
      '<td class="ops"><button class="btn ghost" onclick="showKb('+r.id+')">详情</button></td></tr>'}).join(''):
      '<tr><td colspan="8" class="sub-line">无匹配条目</td></tr>')+'</tbody></table></div></div>');
  $('content').innerHTML=html;
  const inp=$('kbSearch');
  inp.addEventListener('keydown',e=>{if(e.key==='Enter'){kbQ=inp.value.trim();rvKb()}});
}
function setKbF(f){kbF=f;rvKb()}

/* ================= comp ================= */
function rvComp(){
  const su=D.su||[];
  const comps=su.filter(x=>x.track==='comp');
  const kb=kbRows().filter(r=>String(r.source||'').toLowerCase().includes('comp')||
    String(r.source_sub||'').toLowerCase().includes('comp'));
  let html='';
  html+=section('<div class="block-h"><h3>竞品监控订阅</h3><span class="hint">comp 轨道 — 永续监控，新候选进入 pipeline_leads 由 builder 消费</span></div>'+
    (comps.length?'<div class="tbl"><div class="scroll"><table><thead><tr><th>ID</th><th>产品</th><th>24h新增</th>'+
      '<th>最近运行</th><th>Key</th></tr></thead><tbody>'+
      comps.map(r=>'<tr><td class="id">'+r.id+'</td><td class="main">'+esc(r.product)+'</td>'+
        '<td class="num" title="可领取 '+(+r.new_cnt||0)+'">'+(+r.added_24h||0)+'</td><td class="time">'+fmt(r.last_run_at)+'</td>'+
        '<td class="id">'+esc(r.api_key)+'</td></tr>').join('')+
      '</tbody></table></div></div>':
      '<div class="empty"><b>无 comp 订阅</b>由 sub_operator 登记 (key 含 comp_) — 见订阅与系统页轨道说明</div>'));
  html+=section('<div class="block-h"><h3>竞品弱点知识</h3><span class="hint">objection_kb 来源 comp — 用于竞品产品回复与对比</span></div>'+
    (kb.length?'<div class="tbl"><div class="scroll"><table><thead><tr><th>ID</th><th>分类</th><th>障碍</th><th>方案</th><th style="text-align:right">操作</th></tr></thead><tbody>'+
      kb.map(r=>'<tr><td class="id">#'+r.id+'</td><td>'+esc(r.category)+'</td>'+
        '<td class="sub-line" style="max-width:260px">'+esc(String(r.objection||'').slice(0,70))+'</td>'+
        '<td class="sub-line" style="max-width:240px">'+(r.solution?esc(String(r.solution).slice(0,60)):'<span style="color:var(--warn)">待补方案</span>')+'</td>'+
        '<td class="ops"><button class="btn ghost" onclick="showKb('+r.id+')">详情</button></td></tr>').join('')+
      '</tbody></table></div></div>':
      '<div class="empty"><b>暂无竞品弱点条目</b>数据源当前稀疏 — competitor_discovery 半自动维护，post_store 扩容后回访</div>'));
  html+=section('<div class="block-h"><h3>说明</h3><span class="hint">竞品情报工具</span></div>'+
    '<div class="tbl"><div class="scroll"><table><tbody>'+
    '<tr><td class="sub-line" style="width:130px">competitor_discovery</td><td class="sub-line">半自动发现 (无 cron) — 自有池内竞品信号稀疏，待 post_store 扩容后加大覆盖</td></tr>'+
    '<tr><td class="sub-line">builder 消费</td><td class="sub-line">每日 07:40 comp-only 增量拉取 comp 新候选入稿 (pipeline_leads)</td></tr>'+
    '<tr><td class="sub-line">Phase-2 扩规模</td><td class="sub-line">comp_02 新账号 + ReddLeads / OpinionDeck / Redreach — 待新账号开通流程</td></tr>'+
    '</tbody></table></div></div>');
  $('content').innerHTML=html;
}

/* ================= subs ================= */
function renderTrack(track,label,rows){
  if(!rows.length)return '';
  const tot=rows.reduce((s,r)=>s+(+r.added_24h||0),0);
  return '<div class="block-h"><h3>'+esc(label)+'</h3><span class="hint">'+rows.length+' 订阅 · 24h新增 '+tot+'</span></div>'+
    '<div class="tbl"><div class="scroll"><table><thead><tr><th>ID</th><th>产品</th><th>24h新增</th>'+
    '<th>最近运行</th><th>Key</th></tr></thead><tbody>'+
    rows.map(r=>'<tr><td class="id">'+r.id+'</td><td class="main">'+esc(r.product)+'</td>'+
      '<td class="num" title="可领取 '+(+r.new_cnt||0)+'">'+(+r.added_24h||0)+'</td><td class="time">'+fmt(r.last_run_at)+'</td>'+
      '<td class="id">'+esc(r.api_key)+'</td></tr>').join('')+
    '</tbody></table></div></div>';
}
function rvSubs(){
  const su=D.su||[];
  const cold=su.filter(x=>x.track==='cold');
  const hot=su.filter(x=>x.track==='hot');
  const ov=D.ov||{};
  let html='';
  html+=section('<div class="kpis">'+
    kpi(cold.length,'cold 敲门砖轨道','','')+
    kpi(hot.length,'hot 内容源轨道','','')+
    kpi(nz(ov['待订阅']),'待订阅登记',ov['待订阅']>0?'warn':'','')+
    kpi(su.length,'全部 active 订阅','','')+
    '</div>');
  if(!cold.length&&!hot.length){
    html+=section('<div class="empty"><b>暂无 active 营销订阅</b>由 sub_operator 登记 (mkt_/comp_ key) — cron 每日 06:20</div>');
  }else{
    html+=section(renderTrack('cold','敲门砖轨道 (cold — 邮件找客户)',cold));
    html+=section(renderTrack('hot','内容源轨道 (hot — 需求文滚动源)',hot));
    html+=section('<div class="block-h"><h3>竞品轨道</h3><span class="hint">comp 订阅已独立至「竞争情报」页 — 永不退订</span></div>'+
      '<div class="empty" style="text-align:left"><b>跳转</b>查看竞品订阅与弱点 → <a href="javascript:go(\'comp\')">竞争情报</a></div>');
  }
  html+=section('<div class="block-h"><h3>供给与成本趋势</h3><span class="hint">候选供给量 / 订阅登记 / LLM 活跃 — 悬停看每日值</span></div>'+
    '<div class="trend-grid">'+
    trendCard(tSupply(),trSeries(tSupply(),[{k:'n',label:'新候选',color:PAL[0]}]),
      {title:'候选供给 (lead_pool)',span:'每日新增 · PG',note:'9/1-9/2 供给 1300-2400/日 — 质量 vs 数量需在队列消费中验证'})+
    trendCard(tSubs(),trSeries(tSubs(),[{k:'n',label:'登记',color:PAL[1]}]),
      {title:'订阅登记 (subscriptions)',span:'每日 · SQLite'})+
    trendCard(tLlm(),trSeries(tLlm(),[
      {k:'calls',label:'LLM 调用',color:PAL[0],main:true},
      {k:'tokens',label:'tokens (M)',color:PAL[1],aux:true,fn:r=>Math.round((r.tokens||0)/1e6)}]),
      {title:'LLM 活跃 (llm_usage)',span:'每日 · 调用/tokens',note:'tokens 以百万计 — 机器工作量与成本代理 (辅助虚线)'})+
    '</div>');
  html+=section('<div class="block-h"><h3>候选供给管线</h3><span class="hint">新候选流向</span></div>'+
    '<div class="tbl"><div class="scroll"><table><tbody>'+
    '<tr><td class="sub-line" style="width:150px">订阅新候选</td><td class="sub-line">product_subs → lead_pool (new) — cold/hot/comp 各轨道独立累计</td></tr>'+
    '<tr><td class="sub-line">营销日跑</td><td class="sub-line">marketing_flow 06:00 · builder 08:00 · comp-only 07:40 · content_planner 09:30</td></tr>'+
    '<tr><td class="sub-line">数据层</td><td class="sub-line">营销队列 SQLite (marketing.db) · 订阅/候选中枢 PostgreSQL (vibedollar)</td></tr>'+
    '</tbody></table></div></div>');
  $('content').innerHTML=html;
}

/* ================= actions ================= */
async function act(kind,id){
  const r=await api('api/action',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({kind,id})});
  if(!r)return;
  if(r.ok){const m={email_approve:'邮件已批准',email_reject:'邮件已拒绝',content_approve:'发布任务已提交 — 发布后状态更新',
    content_reject:'内容已拒绝',kb_verify:'知识已验证',kb_reject:'条目已删除',inbound_process:'已标记处理'}[kind]||'操作成功';
    toast(m,'ok')}else{toast(r.msg||'操作失败','err')}
  await refreshAll();
  if(DRAWER.id===('email_'+id)||DRAWER.id===('article_'+id)||DRAWER.id===('kb_'+id))closeDrawer();
}
async function sitekwAct(kind,idx){
  const r=await api('api/sitekw_action?kind='+kind+'&idx='+idx);
  if(!r)return;
  toast(r.msg||(r.ok?'成功':'失败'),r.ok?'ok':'err');
  await refreshAll();
}
async function sitekwApply(){
  const btn=$('applyBtn');if(!btn||btn.disabled)return;
  btn.disabled=true;btn.innerHTML='<span class="spin"></span>应用中…';
  const r=await api('api/sitekw_apply');
  btn.disabled=false;
  if(r){toast(r.ok?'已应用 (官网文件已备份替换)':'应用失败: '+String(r.msg||'').slice(0,200),r.ok?'ok':'err')}
  await refreshAll();
}

/* ================= drawer ================= */
const DRAWER={id:''};
function openDrawer(title,body,foot,id){
  DRAWER.id=id||'';
  $('dTitle').textContent=title;
  $('dBody').innerHTML=body;
  $('dFoot').innerHTML=foot||'';
  $('overlay').classList.add('on');$('drawer').classList.add('on');
  document.body.style.overflow='hidden';
}
function closeDrawer(){
  $('overlay').classList.remove('on');$('drawer').classList.remove('on');
  document.body.style.overflow='';DRAWER.id='';
}
$('overlay').addEventListener('click',closeDrawer);
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeDrawer()});

async function showEmail(id){
  const e=await api('api/email/'+id);if(!e)return;
  let log='';
  try{const l=JSON.parse(e.decision_log||'{}');
    log=Object.keys(l).length?'<div class="kv">'+Object.entries(l).map(([k,v])=>
      '<div class="row"><b>'+esc(k)+'</b><span>'+esc(typeof v==='string'?v:JSON.stringify(v))+'</span></div>').join('')+'</div>':
      '<div class="fv" style="color:var(--faint)">无决策记录</div>';
  }catch(err){log='<pre class="fv mono">'+esc(e.decision_log||'')+'</pre>'}
  const foot='<button class="btn ghost" onclick="closeDrawer()">关闭</button>'+
    (e.status==='draft'?'<button class="btn ok" onclick="act(\'email_approve\','+e.id+')">批准</button>':'')+
    (e.status==='draft'||e.status==='needs_human'?'<button class="btn danger" onclick="act(\'email_reject\','+e.id+')">拒绝</button>':'');
  openDrawer('邮件 #'+e.id+' · '+stTxt(e.status),
    '<div class="fld">收件人</div><div class="fv main">'+esc(e.to_addr)+'</div>'+
    '<div class="fld">主题</div><div class="fv main">'+esc(e.subject||'')+'</div>'+
    '<div class="fld">创建</div><div class="fv mono">'+esc(e.created_at||'')+'</div>'+
    '<div class="fld">正文</div><pre class="body">'+esc(e.body||'')+'</pre>'+
    '<div class="fld">决策记录</div>'+log,foot,'email_'+id);
}
async function showArticle(id){
  const a=await api('api/article/'+id);if(!a)return;
  const foot='<button class="btn ghost" onclick="closeDrawer()">关闭</button>'+
    (a.status==='draft'?'<button class="btn ok" onclick="act(\'content_approve\','+a.id+')">批准发布</button>'+
      '<button class="btn danger" onclick="act(\'content_reject\','+a.id+')">拒绝</button>':'');
  openDrawer('内容 #'+a.id+' · '+(a.status==='draft'?'待审批':stTxt(a.status)),
    '<div class="fld">标题</div><div class="fv main">'+esc(a.title||'')+'</div>'+
    '<div class="fld">决策记录 (来源/产品)</div><pre class="body" style="color:var(--mut);font-size:12px">'+esc(a.decision||'-')+'</pre>'+
    '<div class="fld">正文全文</div><pre class="body">'+esc(String(a.body||'').slice(0,16000))+'</pre>',foot,'article_'+id);
}
function showKb(id){
  const r=kbRows().find(x=>+x.id===id);if(!r)return;
  let ev='';
  try{const urls=JSON.parse(r.evidence_urls||'[]');
    ev=urls.length?'<div class="evid">'+urls.map(u=>'<a href="'+esc(u)+'" target="_blank" rel="noopener">'+esc(u)+'</a>').join('')+'</div>':
      '<div class="fv" style="color:var(--faint)">无证据链接</div>';
  }catch(err){ev='<div class="fv mono">'+esc(r.evidence_urls||'')+'</div>'}
  const us=+r.usage_count||0,ef=+r.effective_count||0;
  const foot='<button class="btn ghost" onclick="closeDrawer()">关闭</button>'+
    (!r.verified?'<button class="btn ok" onclick="act(\'kb_verify\','+r.id+')">验证</button>'+
      '<button class="btn danger" onclick="act(\'kb_reject\','+r.id+')">删除</button>':'');
  openDrawer('知识库 #'+r.id+' · '+esc(r.category),
    '<div class="fld">分类</div><div class="fv">'+esc(r.category)+'</div>'+
    '<div class="fld">来源</div><div class="fv mono">'+esc(r.source||'-')+(r.source_sub?' · '+esc(r.source_sub):'')+'</div>'+
    '<div class="fld">障碍</div><pre class="body">'+esc(r.objection||'')+'</pre>'+
    '<div class="fld">方案</div><pre class="body">'+(r.solution?esc(r.solution):'<span style="color:var(--warn)">待补方案</span>')+'</pre>'+
    '<div class="fld">证据</div>'+ev+
    '<div class="fld">元数据</div><div class="fv mono">采纳 '+(us>0?ef+'/'+us+' ('+Math.round(ef*100/us)+'%)':'无')+
    ' · 验证 '+(r.verified?'已验':'待验证')+' · 创建 '+fmt(r.created_at)+'</div>',foot,'kb_'+id);
}

/* ---------- boot ---------- */
buildNav();
(function init(){const h=location.hash.replace('#/','');
  if(TABS.find(t=>t.id===h))CUR=h;
  render()})();
</script></body></html>
"""
class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str = "application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self) -> bool:
        # 2026-08-31 review: OPS_KEY 为空时返回 True = 公网无鉴权 (nginx 代理
        # 127.0.0.1 时等同裸奔) — 改为启动时强制 OPS_KEY (main sys.exit) —
        # 此处直接比对 (OPS_KEY 已保证非空)
        return self.headers.get("X-Ops-Key", "").strip() == OPS_KEY.strip()

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/ops.html"):
            return self._send(200, HTML.encode("utf-8"), "text/html; charset=utf-8")
        if not self._auth():
            return self._send(401, json.dumps({"error": "unauthorized"}).encode())
        if path == "/api/overview":
            return self._send(200, json.dumps(_overview(), ensure_ascii=False).encode())
        if path == "/api/trends":
            return self._send(200, json.dumps(_trends(), ensure_ascii=False).encode())
        if path == "/api/queue":
            q = urlparse(self.path).query
            kind = dict(p.split("=", 1) for p in q.split("&") if "=" in p).get(
                "kind", "")
            data = {}
            if kind == "" or kind == "emails":
                data["emails"] = _queue("emails")
            if kind == "" or kind == "kb":
                data["kb"] = _queue("kb")
            if kind == "" or kind == "inbound":
                data["inbound"] = _queue("inbound")
            if kind == "" or kind == "articles":
                data["articles"] = _queue("articles")
            return self._send(200, json.dumps(data, ensure_ascii=False).encode())
        if path == "/api/article/":
            return self._send(200, b'{"error":"need id"}')
        if path.startswith("/api/article/"):
            try:
                aid = int(path.rsplit("/", 1)[1])
                a = _article_detail(aid)
                return self._send(200, json.dumps(a or {"error": "not found"},
                                                  ensure_ascii=False).encode())
            except Exception:  # noqa: BLE001
                return self._send(400, b'{"error":"bad id"}')
        if path == "/api/history":
            return self._send(200, json.dumps(_history(), ensure_ascii=False).encode())
        if path == "/api/social":
            return self._send(200, json.dumps(_social(), ensure_ascii=False).encode())
        if path == "/api/sitekw":
            return self._send(200, json.dumps(_sitekw(), ensure_ascii=False).encode())
        if path == "/api/sitekw_action":
            q = urlparse(self.path).query
            p = dict(kv.split("=", 1) for kv in q.split("&") if "=" in kv)
            ok, msg = _sitekw_action(p.get("kind", ""), int(p.get("idx", -1)))
            return self._send(200, json.dumps({"ok": ok, "msg": msg},
                                              ensure_ascii=False).encode())
        if path == "/api/sitekw_apply":
            import subprocess as _sp
            r = _sp.run(
                ["/opt/vibedollar/venv/bin/python",
                 "/opt/vibedollar/scripts/site_kw_optimizer.py", "--apply"],
                capture_output=True, text=True, timeout=120)
            ok = "已应用" in r.stdout or "应用" in r.stdout
            return self._send(200, json.dumps(
                {"ok": ok, "msg": (r.stdout[-300:] or r.stderr[-200:])},
                ensure_ascii=False).encode())
        if path == "/api/subs":
            return self._send(200, json.dumps(_subs(), ensure_ascii=False).encode())
        if path == "/api/kb":
            return self._send(200, json.dumps(_kb_all(), ensure_ascii=False).encode())
        if path.startswith("/api/email/"):
            try:
                eid = int(path.rsplit("/", 1)[1])
                e = _email_detail(eid)
                return self._send(200, json.dumps(e or {"error": "not found"},
                                                  ensure_ascii=False).encode())
            except Exception:  # noqa: BLE001
                return self._send(400, b'{"error":"bad id"}')
        return self._send(404, b'{"error":"not found"}')

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/api/action" or not self._auth():
            return self._send(404 if path != "/api/action" else 401,
                              b'{"error":"bad"}')
        try:
            n = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(n) or b"{}")
            ok, msg = _action(payload.get("kind", ""), payload)
            return self._send(200 if ok else 400,
                              json.dumps({"ok": ok, "msg": msg}).encode())
        except Exception as e:  # noqa: BLE001
            return self._send(400, json.dumps({"error": str(e)[:80]}).encode())

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Bd 运营控制台")
    ap.add_argument("--port", type=int, default=8788)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    if not OPS_KEY:
        sys.exit("ERROR: OPS_KEY 未设置 — 拒绝启动 (公网无鉴权风险 — "
                 "systemd Environment/EnvironmentFile 必配 — 2026-08-31 review)")
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Bd 控制台: http://{args.host}:{args.port}/ops.html")
    srv.serve_forever()
