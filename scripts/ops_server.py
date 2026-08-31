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
        m = c.execute(
            "SELECT value FROM metrics WHERE key='flow_daily' AND date=?",
            (time.strftime("%Y-%m-%d"),)).fetchone()
        return {
            "订阅": n_sub, "邮件": n_email, "待审批": n_draft,
            "人工回复": n_human, "已发": n_sent,
            "知识库": n_kb, "待验证": n_kb_v,
            "内容": n_art, "待发布": n_art_draft,
            "flow_daily": json.loads(m["value"]) if m else {},
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    finally:
        c.close()


def _queue(kind: str) -> list[dict]:
    c = _db()
    try:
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
                return [dict(r) for r in pg.execute(
                    "SELECT id, sender, subject FROM inbound_mail "
                    "WHERE processed=0 ORDER BY id DESC LIMIT 20").fetchall()]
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
            c.execute("UPDATE emails SET status='approved', updated_at=? "
                      "WHERE id=?", (time.strftime("%Y-%m-%d %H:%M:%S"),
                                     payload["id"]))
            c.execute("INSERT INTO decisions (action, entity_id, source, "
                      "verdict, reason, created_at) "
                      "VALUES ('邮件批准',?,?,?,?,?)",
                      (str(payload["id"]), "控制台", "approve", "",
                       time.strftime("%Y-%m-%d %H:%M:%S")))
        elif kind == "email_reject":
            c.execute("UPDATE emails SET status='closed', updated_at=? "
                      "WHERE id=?", (time.strftime("%Y-%m-%d %H:%M:%S"),
                                     payload["id"]))
            c.execute("INSERT INTO decisions (action, entity_id, source, "
                      "verdict, reason, created_at) "
                      "VALUES ('邮件拒绝',?,?,?,?,?)",
                      (str(payload["id"]), "控制台", "reject",
                       str(payload.get("reason", ""))[:200],
                       time.strftime("%Y-%m-%d %H:%M:%S")))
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
<html lang="zh"><head><meta charset="utf-8"><title>vibedollar 运营控制台</title>
<style>
body{font-family:system-ui;background:#12151a;color:#e8eaed;margin:0;padding:20px}
h1{font-size:20px} h2{font-size:16px;margin-top:24px}
.cards{display:flex;flex-wrap:wrap;gap:10px}
.card{background:#1c2128;border:1px solid #2d333b;border-radius:8px;padding:12px 16px;min-width:120px}
.card .n{font-size:24px;font-weight:700}.card .k{font-size:12px;color:#9aa4b2}
table{width:100%;border-collapse:collapse;margin-top:8px;background:#1c2128;border-radius:8px}
th,td{padding:8px 12px;border-bottom:1px solid #2d333b;font-size:13px;text-align:left}
th{color:#9aa4b2;font-weight:600}
button{background:#2f81f7;color:#fff;border:0;border-radius:6px;padding:6px 14px;cursor:pointer;margin-right:6px}
button.gray{background:#444c56}button.red{background:#da3633}
.warn{color:#f0b429}
pre{white-space:pre-wrap;background:#0d1117;padding:10px;border-radius:6px;font-size:12px}
#keybox{margin:20px 0}
</style></head><body>
<h1>vibedollar 运营控制台 <span style="font-size:12px;color:#9aa4b2">(Bd — 人工介入统一入口)</span></h1>
<div id="keybox">操作 Key: <input id="key" type="password" placeholder="X-Ops-Key">
<button onclick="saveKey()">保存</button></div>
<button onclick="loadAll()">刷新</button>
<h2>一、仪表盘</h2><div class="cards" id="cards"></div>
<h2>二、工作台</h2>
<h3>待审批邮件 (draft/needs_human)</h3>
<div id="emails"></div>
<h3>知识库待验证</h3><div id="kb"></div>
<h3>未处理 inbound</h3><div id="inbound"></div>
<script>
let KEY=localStorage.getItem('ops_key')||'';
function saveKey(){KEY=document.getElementById('key').value.trim();localStorage.setItem('ops_key',KEY);loadAll()}
async function api(path,opt={}){opt.headers=opt.headers||{};opt.headers['X-Ops-Key']=KEY;
// 相对路径 (nginx /ops/ 代理只匹配 /ops/* — 绝对 /api/ 会 404 — 2026-08-31 fix)
const rel=path.replace(/^\\//,'');
const r=await fetch(rel,opt);const d=await r.json();if(d.error)alert(d.error);return d}
function esc(s){return (typeof s==='string'?s:JSON.stringify(s)||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
async function loadAll(){
  const ov=await api('api/overview');const q=await api('api/queue?all=1');
  document.getElementById('cards').innerHTML=Object.entries(ov).filter(([k])=>k!=='ts')
    .map(([k,v])=>'<div class="card"><div class="n">'+esc(typeof v==='object'?JSON.stringify(v):v)+'</div><div class="k">'+esc(k)+'</div></div>').join('');
  const em=q.emails||[];document.getElementById('emails').innerHTML=em.length?table(em,'emails'):'<p>无</p>';
  const kb=q.kb||[];document.getElementById('kb').innerHTML=kb.length?table(kb,'kb'):'<p>无</p>';
  const ib=q.inbound||[];document.getElementById('inbound').innerHTML=ib.length?table(ib,'inbound'):'<p>无</p>';}
function table(rows,kind){return '<table><tr>'+Object.keys(rows[0]).map(k=>'<th>'+esc(k)+'</th>').join('')+'<th>操作</th></tr>'+rows.map(r=>{
  const id=r.id;
  let btns='';
  if(kind==='emails'){btns='<button onclick="act(\\'email_approve\\','+id+')">批准</button><button class="red" onclick="act(\\'email_reject\\','+id+')">拒绝</button>'}
  if(kind==='kb'){btns='<button onclick="act(\\'kb_verify\\','+id+')">验证</button><button class="red" onclick="act(\\'kb_reject\\','+id+')">删除</button>'}
  if(kind==='inbound'){btns='<button class="gray" onclick="act(\\'inbound_process\\','+id+')">标记处理</button>'}
  return '<tr>'+Object.values(r).map(v=>'<td>'+esc(String(v).slice(0,80))+'</td>').join('')+'<td>'+btns+'</td></tr>'}).join('')+'</table>'}
async function act(kind,id){const r=await api('api/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind,id})});
  if(!r.error){loadAll()}}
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
            return self._send(200, json.dumps(data, ensure_ascii=False).encode())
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
