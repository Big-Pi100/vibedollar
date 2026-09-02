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
                    "SELECT COUNT(*) FROM product_subs WHERE status='active' "
                    "AND api_key LIKE 'vibedollar_%'").fetchone()[0]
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
        return {
            "订阅": n_active, "待订阅": n_sub, "邮件": n_email, "待审批": n_draft,
            "人工回复": n_human, "已发": n_sent,
            "知识库": n_kb, "待验证": n_kb_v,
            "内容": n_art, "待发布": n_art_draft,
            "flow_daily": json.loads(m["value"]) if m else {},
            "mkt_daily": json.loads(_mk["value"]) if _mk else {},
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
    轨道判定 (对齐 sub_operator): mkt_01/02→cold / mkt_09/10→hot / comp→comp。"""
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
    from vibedollar_v2.pipeline.db import db_conn
    _pg = db_conn()
    try:
        rows = _pg.execute(
            "SELECT ps.id, ps.product, ps.api_key, ps.status, ps.last_run_at, "
            "(SELECT COUNT(*) FROM lead_pool lp WHERE lp.sub_id=ps.id "
            " AND lp.status='new') AS new_cnt "
            "FROM product_subs ps WHERE ps.status='active' "
            "AND ps.api_key LIKE 'vibedollar_%' ORDER BY ps.id").fetchall()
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


HTML = """<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>vibedollar 运营控制台</title>
<style>
:root{--bg:#0d1117;--panel:#161b22;--panel2:#1c2128;--border:#2d333b;--text:#e6edf3;
--muted:#8b949e;--blue:#2f81f7;--green:#3fb950;--yellow:#d29922;--red:#f85149;
--purple:#a371f7;--radius:10px}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
background:var(--bg);color:var(--text);min-height:100vh}
.wrap{max-width:1200px;margin:0 auto;padding:24px 28px 60px}
header{display:flex;align-items:center;justify-content:space-between;gap:16px;
padding:16px 20px;background:var(--panel);border:1px solid var(--border);
border-radius:var(--radius);margin-bottom:20px}
header h1{font-size:17px;font-weight:700;letter-spacing:.2px}
header .sub{font-size:12px;color:var(--muted);margin-top:2px}
.hd-actions{display:flex;gap:8px;align-items:center}
input{background:var(--panel2);border:1px solid var(--border);color:var(--text);
border-radius:6px;padding:7px 10px;font-size:13px;outline:none;width:280px}
input:focus{border-color:var(--blue)}
button{background:var(--blue);color:#fff;border:0;border-radius:6px;padding:7px 14px;
font-size:13px;font-weight:600;cursor:pointer;transition:opacity .15s}
button:hover{opacity:.88}button.ghost{background:var(--panel2);color:var(--text);border:1px solid var(--border)}
button.danger{background:var(--red)}button.ok{background:var(--green)}
h2{font-size:15px;font-weight:700;margin:28px 0 14px;display:flex;align-items:center;gap:8px}
h2 .cnt{font-size:12px;color:var(--muted);font-weight:400}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px}
.card{background:var(--panel);border:1px solid var(--border);border-radius:var(--radius);
padding:16px 18px;position:relative;overflow:hidden}
.card::before{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;background:var(--card-c,var(--blue))}
.card .n{font-size:26px;font-weight:800;line-height:1.1;font-variant-numeric:tabular-nums}
.card .k{font-size:12px;color:var(--muted);margin-top:6px}
.card.warn .n{color:var(--yellow)}.card.alert .n{color:var(--red)}.card.good .n{color:var(--green)}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--border);
border-radius:var(--radius);overflow:hidden;margin-bottom:8px}
th{background:var(--panel2);color:var(--muted);font-size:12px;font-weight:600;
text-align:left;padding:10px 14px;border-bottom:1px solid var(--border)}
td{padding:11px 14px;border-bottom:1px solid var(--border);font-size:13px;vertical-align:top}
tr:last-child td{border-bottom:0}tr:hover td{background:#1a2029}
.badge{display:inline-block;padding:2px 9px;border-radius:20px;font-size:11px;font-weight:600}
.bd-draft{background:#2d333b;color:var(--muted)}.bd-needs_human{background:#4d3200;color:var(--yellow)}
.bd-approved{background:#1f3a5f;color:#79c0ff}.bd-sent{background:#1f3b2c;color:var(--green)}
.bd-replied{background:#3a2145;color:#d2a8ff}
.empty{color:var(--muted);font-size:13px;padding:14px;background:var(--panel);
border:1px solid var(--border);border-radius:var(--radius)}
.cell-main{font-weight:600;font-size:13px}.cell-sub{color:var(--muted);font-size:12px;margin-top:3px}
.detail{background:#0a0d12;border:1px solid var(--border);border-radius:8px;
padding:12px 14px;margin-top:8px;font-size:12px;line-height:1.6;display:none}
.detail.open{display:block}
.detail pre{white-space:pre-wrap;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:#c9d1d9}
.lbl{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.5px;margin:8px 0 3px}
.toast{position:fixed;right:24px;bottom:24px;background:var(--panel2);border:1px solid var(--border);
border-radius:8px;padding:12px 18px;font-size:13px;z-index:99;opacity:0;transition:opacity .25s;
box-shadow:0 8px 24px rgba(0,0,0,.4)}
.toast.show{opacity:1}.toast.ok{border-color:var(--green)}.toast.err{border-color:var(--red)}
.sec{display:flex;gap:8px;flex-wrap:wrap}
@media(max-width:768px){.wrap{padding:14px}.hd-actions{flex-direction:column;align-items:stretch}
input{width:100%}}
</style></head><body>
<div class="wrap">
<header>
  <div><h1>vibedollar 运营控制台</h1><div class="sub">Bd — 人工介入统一入口 · 仪表盘 / 工作台 / 审计</div></div>
  <div class="hd-actions">
    <input id="key" type="password" placeholder="操作 Key (X-Ops-Key)">
    <button onclick="saveKey()">保存</button>
    <button class="ghost" onclick="loadAll()">刷新</button>
  </div>
</header>

<h2>一、仪表盘</h2><div class="cards" id="cards"></div>
<h3 style="margin:18px 0 8px;font-size:13px;color:var(--muted)">营销健康 (今日 C1)</h3>
<div class="cards" id="mktCards"></div>

<h2>二、工作台</h2>
<h3 style="margin:0 0 10px;font-size:13px;color:var(--muted)">待审批邮件</h3><div id="emails"></div>
<h3 style="margin:20px 0 10px;font-size:13px;color:var(--muted)">知识库待验证</h3><div id="kb"></div>
<h3 style="margin:20px 0 10px;font-size:13px;color:var(--muted)">待审批内容 (内容审批闸 — draft 有正文)</h3><div id="artQ"></div>
<h3 style="margin:20px 0 10px;font-size:13px;color:var(--muted)">官网优化建议 (B5 — 待审 — 批准后点应用)</h3><div id="sitekw"></div>
<h3 style="margin:20px 0 10px;font-size:13px;color:var(--muted)">未处理 inbound</h3><div id="inbound"></div>
</div>
<h2>三、订阅目录</h2><div class="empty" id="subs" style="margin-bottom:8px">加载中...</div>
<div class="lbl" style="margin-top:-6px">轨道: cold=敲门砖 / hot=内容源 / comp=竞品监控(永续)</div>

<h2>四、知识库全览</h2><div class="empty" id="kbAll" style="margin-bottom:8px">加载中...</div>

<h2>四、知识库全览</h2><div class="empty" id="kbAll" style="margin-bottom:8px">加载中...</div>

<h2>五、社交触达 (social_accounts — 官网社媒 — 2026-09-01)</h2><div class="empty" id="social" style="margin-bottom:8px">加载中...</div>
<div class="lbl" style="margin-top:-6px">冷门产品社交触达通道 (替代邮箱 — 关注/互动/私信 — 分发手工定调)</div>

<h2>六、发布与发送历史</h2>
<h3 style="margin:0 0 10px;font-size:13px;color:var(--muted)">内容发布历史 (articles)</h3><div id="artHist"></div>
<h3 style="margin:20px 0 10px;font-size:13px;color:var(--muted)">邮件发送历史 (sent/approved/replied)</h3><div id="mailHist"></div>
<div class="toast" id="toast"></div>
<script>
let KEY=localStorage.getItem('ops_key')||'';
function saveKey(){KEY=document.getElementById('key').value.trim();localStorage.setItem('ops_key',KEY);
toast('Key 已保存','ok');loadAll()}
function toast(msg,kind){const t=document.getElementById('toast');t.textContent=msg;
t.className='toast show '+(kind||'');setTimeout(()=>t.className='toast',2200)}
async function api(path,opt={}){opt.headers=opt.headers||{};opt.headers['X-Ops-Key']=KEY;
const rel=path.startsWith('/')?path.slice(1):path;
const r=await fetch(rel,opt);let d;try{d=await r.json()}catch(e){d={error:'bad response'}}
if(r.status===401){toast('Key 无效 — 请重新输入','err');return null}
if(d&&d.error){toast(String(d.error),'err');return null}return d}
function esc(s){return (typeof s==='string'?s:JSON.stringify(s)||'').replace(/[&<>"]/g,
c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function badge(st){const m={'draft':'待审批','needs_human':'待人工回复','approved':'已批准',
'sent':'已发送','replied':'已回复','closed':'已关闭'};
return '<span class="badge bd-'+esc(st)+'">'+esc(m[st]||st)+'</span>'}
function fmt(t){return t?String(t).slice(0,16):'-'}
async function loadAll(){
  const ov=await api('api/overview');if(!ov)return;
  const q=await api('api/queue?all=1');
  // 仪表盘卡
  const cards=[['订阅(active)',ov['订阅']||0],['待订阅登记',ov['待订阅']||0,'warn'],
    ['待审批邮件',ov['待审批']||0,'warn'],['人工回复',ov['人工回复']||0,'warn'],
    ['已发送',ov['已发']||0,'good'],['邮件总数',ov['邮件']||0],['知识库',ov['知识库']||0],
    ['待验证',ov['待验证']||0,'warn'],['内容',ov['内容']||0],['待发布',ov['待发布']||0]];
  document.getElementById('cards').innerHTML=cards.map(([k,v,c])=>
    '<div class="card '+(c||'')+'" style="--card-c:'+
    ({warn:'var(--yellow)',good:'var(--green)',alert:'var(--red)'}[c]||'var(--blue)')+'">'+
    '<div class="n">'+esc(v)+'</div><div class="k">'+esc(k)+'</div></div>').join('');
  renderMktCards(ov.mkt_daily||{});
  renderEmail(q.emails||[]);renderKb(q.kb||[]);renderInbound(q.inbound||[]);
  renderSubs(await api('api/subs'));window._kbRows=await api('api/kb');renderKbAll(window._kbRows);
  renderArtQ(q.articles||[]);
  renderSitekw(await api('api/sitekw'));
  renderSocial(await api('api/social'));
  renderHist(await api('api/history'));}
function renderSocial(rows){
  const el=document.getElementById('social');
  if(!Array.isArray(rows)||!rows.length){el.innerHTML='<div class="empty">暂无社交触达账号 (跑 email_screen_cases --social 入库)</div>';return}
  const byCase={};rows.forEach(r=>{(byCase[r.case_name]=byCase[r.case_name]||[]).push(r)});
  el.innerHTML='<table><tr><th>案例</th><th>社媒账号 (X/IH/LinkedIn 等)</th></tr>'+
    Object.keys(byCase).sort().map(cn=>'<tr><td class="cell-main">'+esc(cn)+'</td><td>'+
      byCase[cn].map(s=>'<a href="'+esc(s.url||'#')+'" target="_blank" rel="noopener">'+
        esc(s.platform)+'@'+esc(s.handle)+'</a>').join(' &nbsp; ')+'</td></tr>').join('')+
    '<tr><td colspan="2" class="lbl">共 '+rows.length+' 个账号 / '+Object.keys(byCase).length+' 案例</td></tr></table>'}
function renderMktCards(mk){
  const el=document.getElementById('mktCards');
  const cards=[['今日发送',mk.sent_today||0,'good'],['累计回复',mk.replied_total||0],
    ['草稿积压',mk.draft||0,'warn'],['人工回复',mk.needs_human||0,'warn'],
    ['知识库本周',mk.kb_new_week||0],['LLM 调用',mk.llm_calls||0],
    ['成本估算',(mk.llm_cost_est||0)+' 元','warn']];
  el.innerHTML=cards.map(([k,v,c])=>
    '<div class="card '+(c||'')+'" style="--card-c:'+
    ({warn:'var(--yellow)',good:'var(--green)'}[c]||'var(--blue)')+'">'+
    '<div class="n">'+esc(v)+'</div><div class="k">'+esc(k)+'</div></div>').join('')}

function renderEmail(rows){
  const el=document.getElementById('emails');
  if(!rows.length){el.innerHTML='<div class="empty">暂无待审批邮件</div>';return}
  el.innerHTML='<table><tr><th>ID</th><th>收件人</th><th>主题</th><th>状态</th><th>创建</th><th>操作</th></tr>'+
  rows.map(r=>'<tr><td>#'+r.id+'</td><td class="cell-main">'+esc(r.to_addr)+'</td>'+
    '<td class="cell-main" style="max-width:340px;word-break:break-all">'+esc(r.subject)+'</td>'+
    '<td>'+badge(r.status)+'</td><td>'+fmt(r.created_at)+'</td>'+
    '<td><div class="sec"><button onclick="showEmail('+r.id+')">详情</button>'+
    (r.status==='draft'?'<button class="ok" onclick="act(&quot;email_approve&quot;,'+r.id+')">批准</button>':'')+
    '<button class="danger" onclick="act(&quot;email_reject&quot;,'+r.id+')">拒绝</button></div></td></tr>').join('')+'</table>'}
async function showEmail(id){
  const e=await api('api/email/'+id);if(!e)return;
  const dlg=document.createElement('div');dlg.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.6);display:flex;align-items:center;justify-content:center;z-index:50';
  dlg.onclick=(ev)=>{if(ev.target===dlg)dlg.remove()};
  let log='';try{const l=JSON.parse(e.decision_log||'{}');log=Object.entries(l).map(([k,v])=>'<span class="lbl">'+esc(k)+'</span><pre>'+esc(typeof v==='string'?v:JSON.stringify(v,null,2))+'</pre>').join('')}catch(err){log='<pre>'+esc(e.decision_log||'')+'</pre>'}
  dlg.innerHTML='<div style="background:var(--panel);border:1px solid var(--border);border-radius:12px;max-width:640px;width:90%;max-height:82vh;overflow:auto;padding:24px">'+
    '<h3 style="font-size:15px;margin-bottom:14px">邮件 #'+e.id+' — '+badge(e.status)+'</h3>'+
    '<div class="lbl">收件人</div><div class="cell-main">'+esc(e.to_addr)+'</div>'+
    '<div class="lbl">主题</div><div class="cell-main">'+esc(e.subject)+'</div>'+
    '<div class="lbl">正文</div><pre style="white-space:pre-wrap;font-size:13px;line-height:1.7">'+esc(e.body)+'</pre>'+
    '<div class="lbl">决策记录</div>'+log+
    '<div style="margin-top:18px;display:flex;gap:10px">'+
    (e.status==='draft'?'<button class="ok" onclick="act(&quot;email_approve&quot;,'+e.id+');document.body.removeChild(this.parentNode.parentNode.parentNode.parentNode)">批准</button>':'')+
    '<button class="danger" onclick="act(&quot;email_reject&quot;,'+e.id+');document.body.removeChild(this.parentNode.parentNode.parentNode.parentNode)">拒绝</button>'+
    '<button class="ghost" onclick="this.closest(&quot;div&quot;).parentNode.remove()">关闭</button></div></div>';
  document.body.appendChild(dlg)}
function renderKb(rows){
  const el=document.getElementById('kb');
  if(!rows.length){el.innerHTML='<div class="empty">暂无待验证条目</div>';return}
  el.innerHTML='<table><tr><th>ID</th><th>分类</th><th>障碍</th><th>来源</th><th>方案</th><th>操作</th></tr>'+
  rows.map(r=>'<tr><td>#'+r.id+'</td><td>'+esc(r.category)+'</td>'+
    '<td style="max-width:300px">'+esc(String(r.objection||'').slice(0,90))+'</td>'+
    '<td>'+esc(r.source)+'</td>'+
    '<td style="max-width:240px">'+(r.solution?'<span style="color:var(--green)">✓ 有方案</span>':'<span style="color:var(--yellow)">待补方案</span>')+'</td>'+
    '<td><div class="sec"><button class="ok" onclick="act(&quot;kb_verify&quot;,'+r.id+')">验证</button>'+
    '<button class="danger" onclick="act(&quot;kb_reject&quot;,'+r.id+')">删除</button></div></td></tr>').join('')+'</table>'}
function renderInbound(rows){
  const el=document.getElementById('inbound');
  if(!rows.length){el.innerHTML='<div class="empty">暂无未处理回复</div>';return}
  el.innerHTML='<table><tr><th>ID</th><th>发件人</th><th>主题</th><th>操作</th></tr>'+
  rows.map(r=>'<tr><td>#'+r.id+'</td><td class="cell-main">'+esc(r.sender)+'</td>'+
    '<td>'+esc(r.subject)+'</td>'+
    '<td><button class="ghost" onclick="act(&quot;inbound_process&quot;,'+r.id+')">标记处理</button></td></tr>').join('')+'</table>'}
function renderHist(h){
  const ae=document.getElementById('artHist');
  const st={'draft':'草稿','published':'已发布','rejected':'已拒绝'};
  if(!h.articles||!h.articles.length){ae.innerHTML='<div class="empty">暂无内容记录</div>'}
  else{ae.innerHTML='<table><tr><th>ID</th><th>标题</th><th>状态</th><th>发布/创建</th></tr>'+
    h.articles.map(r=>'<tr><td>'+r.id+'</td><td class="cell-main" style="max-width:420px">'+esc(String(r.title||'').slice(0,80))+'</td>'+
      '<td><span class="badge bd-'+esc(r.status)+'">'+esc(st[r.status]||r.status)+'</span></td><td>'+fmt(r.updated_at||r.created_at)+'</td></tr>').join('')+'</table>'}
  const me=document.getElementById('mailHist');
  const ms={'sent':'已发送','approved':'已批准','replied':'已回复','closed':'已关闭'};
  if(!h.sent||!h.sent.length){me.innerHTML='<div class="empty">暂无已发送邮件</div>'}
  else{me.innerHTML='<table><tr><th>ID</th><th>收件人</th><th>主题</th><th>状态</th><th>时间</th></tr>'+
    h.sent.map(r=>'<tr><td>'+r.id+'</td><td class="cell-main">'+esc(r.to_addr)+'</td>'+
      '<td style="max-width:340px">'+esc(String(r.subject||'').slice(0,70))+'</td>'+
      '<td>'+badge(r.status)+'</td><td>'+fmt(r.created_at)+'</td></tr>').join('')+'</table>'}}

async function sitekwAct(kind, idx){const r=await api('api/sitekw_action?kind='+kind+'&idx='+idx);toast(r.msg||'?','ok');loadAll()}
async function sitekwApply(){
  const rows=await api('api/sitekw');
  const ap=rows.filter(x=>x.status==='已批准');
  if(!ap.length){toast('无已批准建议 — 先批准','warn');return}
  const r=await api('api/sitekw_apply');toast(r&&r.msg||'应用完成','ok');loadAll()}
function renderSitekw(rows){
  const el=document.getElementById('sitekw');
  if(!rows||!rows.length){el.innerHTML='<div class="empty">暂无建议 — 先跑 site_kw_optimizer --gen</div>';return}
  const st={'待审':'待审','已批准':'✅ 已批准','已拒绝':'❌ 已拒绝'};
  el.innerHTML='<table><tr><th>#</th><th>位置</th><th>当前</th><th>建议</th><th>状态</th><th>操作</th></tr>'+
  rows.map((r,i)=>'<tr><td>'+i+'</td><td class="cell-main">'+esc(r.file+' '+r.loc)+'</td>'+
    '<td class="cell-main" style="max-width:300px">'+esc(r.current||'')+'</td>'+
    '<td class="cell-main" style="max-width:320px">'+esc(r.suggested||'')+
    (r.reason?'<div class="lbl" style="color:var(--blue)">📌 '+esc(r.reason)+'</div>':'')+
    ((r.refs||[]).length?'<div class="lbl">引用词: '+r.refs.map(x=>'<span class="badge bd-cold">'+esc(x.kw)+' ('+x.hit+')</span>').join(' ')+'</div>':'')+
    (r.issues&&r.issues.length?'<div class="lbl" style="color:var(--yellow)">⚠️ '+esc(r.issues.join('; '))+'</div>':'')+'</td>'+
    '<td>'+esc(st[r.status]||r.status)+'</td>'+
    '<td><div class="sec"><button class="ok" onclick="sitekwAct(&quot;sitekw_approve&quot;,'+i+')">批准</button>'+
    '<button class="danger" onclick="sitekwAct(&quot;sitekw_reject&quot;,'+i+')">拒绝</button></div></td></tr>').join('')+
  '</table><div style="margin-top:8px"><button class="ok" onclick="sitekwApply()">应用已批准 (备份+替换)</button></div>'}

function renderArtQ(rows){
  const el=document.getElementById('artQ');
  if(!rows.length){el.innerHTML='<div class="empty">暂无待审批内容</div>';return}
  el.innerHTML='<table><tr><th>ID</th><th>标题</th><th>创建</th><th>操作</th></tr>'+
  rows.map(r=>'<tr><td>'+r.id+'</td><td class="cell-main" style="max-width:400px">'+esc(String(r.title||'').slice(0,80))+'</td>'+
    '<td>'+fmt(r.created_at)+'</td>'+
    '<td><div class="sec"><button onclick="showArticle('+r.id+')">预览</button>'+
    '<button class="ok" onclick="act(&quot;content_approve&quot;,'+r.id+')">批准发布</button>'+
    '<button class="danger" onclick="act(&quot;content_reject&quot;,'+r.id+')">拒绝</button></div></td></tr>').join('')+'</table>'}

async function showArticle(id){
  const a=await api('api/article/'+id);if(!a)return;
  const dlg=document.createElement('div');dlg.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.6);display:flex;align-items:center;justify-content:center;z-index:50';
  dlg.onclick=(ev)=>{if(ev.target===dlg)dlg.remove()};
  dlg.innerHTML='<div style="background:var(--panel);border:1px solid var(--border);border-radius:12px;max-width:720px;width:92%;max-height:84vh;overflow:auto;padding:24px">'+
    '<h3 style="font-size:15px;margin-bottom:14px">内容 #'+a.id+' — 待审批</h3>'+
    '<div class="lbl">标题</div><div class="cell-main">'+esc(a.title||'')+'</div>'+
    '<div class="lbl">决策记录 (来源/产品)</div><pre style="font-size:12px;color:var(--muted);white-space:pre-wrap">'+esc(a.decision||'-')+'</pre>'+
    '<div class="lbl">正文 (全文预览)</div><pre style="white-space:pre-wrap;font-size:12px;line-height:1.7;max-height:50vh;overflow:auto">'+esc(String(a.body||'').slice(0,12000))+'</pre>'+
    '<div style="margin-top:16px;display:flex;gap:10px;justify-content:flex-end">'+
    '<button class="ok" onclick="act(&quot;content_approve&quot;,'+a.id+');document.body.removeChild(this.closest(&quot;div&quot;).parentNode)">批准发布</button>'+
    '<button class="danger" onclick="act(&quot;content_reject&quot;,'+a.id+');document.body.removeChild(this.closest(&quot;div&quot;).parentNode)">拒绝</button>'+
    '<button class="ghost" onclick="this.closest(&quot;div&quot;).parentNode.remove()">关闭</button></div></div>';
  document.body.appendChild(dlg)}

function renderSubs(rows){
  const el=document.getElementById('subs');
  if(!rows||!rows.length){el.innerHTML='<div class="empty">暂无 active 营销/竞品订阅</div>';return}
  const groups={cold:[],hot:[],comp:[]};
  rows.forEach(r=>{(groups[r.track]||groups.cold).push(r)});
  const secs=[['cold','敲门砖轨道 (cold — 邮件找客户)'],['hot','内容源轨道 (hot — 需求文滚动源)'],['comp','竞品监控轨道 (comp — 永不退订)']];
  let html='';
  for(const [k,label] of secs){
    const g=groups[k]||[];if(!g.length)continue;
    const tot=g.reduce((s,r)=>s+(+r.new_cnt||0),0);
    html+='<h3 style="margin:14px 0 8px;font-size:13px;color:var(--muted)">'+esc(label)+' ('+g.length+' 订阅 · 新候选 '+tot+')</h3>'+
    '<table><tr><th>ID</th><th>产品</th><th>新候选</th><th>最近运行</th><th>Key</th></tr>'+
    g.map(r=>'<tr><td>'+r.id+'</td><td class="cell-main">'+esc(r.product)+'</td>'+
      '<td>'+(+r.new_cnt||0)+'</td><td>'+fmt(r.last_run_at)+'</td><td class="cell-sub">'+esc(r.api_key)+'</td></tr>').join('')+'</table>';
  }
  el.innerHTML=html}

function renderKbAll(rows){
  const el=document.getElementById('kbAll');
  if(!rows||!rows.length){el.innerHTML='<div class="empty">知识库为空 — builder 周跑入料中</div>';return}
  el.innerHTML='<table><tr><th>ID</th><th>分类</th><th>来源</th><th>障碍</th><th>方案</th><th>采纳</th><th>验证</th><th></th></tr>'+
  rows.map(r=>{const us=+r.usage_count||0,ef=+r.effective_count||0;
    const rate=us>=5?(ef/us>=0.5?'✓':(ef/us>0?'⚠️':'⚠️ 低')):'样本不足';
    const obj=String(r.objection||''),sol=String(r.solution||'');
    return '<tr><td>#'+r.id+'</td><td>'+esc(r.category)+'</td><td>'+esc(r.source)+'</td>'+
    '<td style="max-width:240px" title="'+esc(obj)+'">'+esc(obj.slice(0,60))+(obj.length>60?'…':'')+'</td>'+
    '<td style="max-width:240px" title="'+esc(sol)+'">'+(sol?'<span style="color:var(--green)">✓</span> '+esc(sol.slice(0,50))+(sol.length>50?'…':''):'<span style="color:var(--yellow)">待补方案</span>')+'</td>'+
    '<td class="cell-sub">'+us+'/'+ef+' '+esc(rate)+'</td>'+
    '<td>'+(r.verified?'<span style="color:var(--green)">✓ 已验</span>':'<span style="color:var(--yellow)">待验证</span>')+'</td>'+
    '<td><button class="ghost" onclick="showKb('+r.id+')">详情</button></td></tr>'}).join('')+'</table>'}

function showKb(id){
  const rows=window._kbRows||[];const r=rows.find(x=>+x.id===id);if(!r)return;
  const obj=String(r.objection||''),sol=String(r.solution||'');
  let ev='';try{ev=JSON.parse(r.evidence_urls||'[]').map(u=>'<pre>'+esc(u)+'</pre>').join('')}catch(e){}
  const dlg=document.createElement('div');dlg.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.6);display:flex;align-items:center;justify-content:center;z-index:50';
  dlg.onclick=(ev2)=>{if(ev2.target===dlg)dlg.remove()};
  dlg.innerHTML='<div style="background:var(--panel);border:1px solid var(--border);border-radius:12px;max-width:680px;width:92%;max-height:84vh;overflow:auto;padding:24px">'+
    '<h3 style="font-size:15px;margin-bottom:14px">知识库 #'+r.id+' — '+esc(r.category)+' ('+esc(r.source)+')</h3>'+
    '<div class="lbl">障碍 (完整)</div><pre style="white-space:pre-wrap;font-size:13px;line-height:1.7">'+esc(obj)+'</pre>'+
    '<div class="lbl">方案 (完整)</div><pre style="white-space:pre-wrap;font-size:13px;line-height:1.7">'+(sol?esc(sol):'<span style="color:var(--yellow)">待补方案</span>')+'</pre>'+
    (ev?'<div class="lbl">证据</div>'+ev:'')+
    '<div class="lbl">元数据</div><pre style="font-size:12px;color:var(--muted)">来源sub: '+esc(r.source_sub||'-')+' | 采纳: '+(+r.usage_count||0)+'/'+(+r.effective_count||0)+' | 验证: '+(r.verified?'✓ 已验':'待验证')+' | 创建: '+fmt(r.created_at)+'</pre>'+
    '<div style="margin-top:16px;text-align:right"><button class="ghost" onclick="this.closest(&quot;div&quot;).parentNode.remove()">关闭</button></div></div>';
  document.body.appendChild(dlg)}

async function act(kind,id){
  const r=await api('api/action',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({kind,id})});
  if(r&&r.ok){toast('操作成功','ok');loadAll()}else if(r){toast(r.msg||'操作失败','err')}}
loadAll();
</script></body></html>"""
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
