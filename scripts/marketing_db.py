#!/usr/bin/env python3
"""marketing_db — 营销系统 SQLite 统一存储 (A0 数据契约 — 2026-08-30)。

路径: 本地 data/marketing/marketing.db; VPS /opt/vibedollar/marketing/marketing.db
表 (A0 契约):
  emails       待发邮件队列 (status: draft|approved|sent|replied|followed|closed)
  articles     待发文章队列 (status: draft|approved|published)
  subscriptions 待订阅清单 (官网确认状态 + 生命周期 status)
  materials    素材库 (posts 迁移目标 — 方案B)
  decisions    决策记录 (证据来源/判定理由/拦截原因 — 追溯)
  metrics      每日指标聚合 (C3/D0)
  stop_contact 退订列表 (合规 — B1)
  creation_params 创作参数 (版本化 — D5)
  distributions 分发监控 (D6 — Reddit/IH/X 互动)
WAL 并发: cron 写 + 控制台审批同时安全。
"""
from __future__ import annotations

import json
import os
import sqlite3
import time

# 本地开发路径 — VPS 部署为 /opt/vibedollar/marketing/marketing.db (Bc)
_here_dir = os.path.dirname(os.path.abspath(__file__))
if os.path.isdir("/opt/vibedollar"):
    _DB_DIR = "/opt/vibedollar/marketing"
    _DB_PATH = os.path.join(_DB_DIR, "marketing.db")
else:
    _DB_DIR = os.path.join(os.path.dirname(_here_dir), "data", "marketing")
    _DB_PATH = os.path.join(_DB_DIR, "marketing.db")

# 状态常量 (C2 状态机 — 与表 status 对齐)
EMAIL_STATUS = ("draft", "approved", "sent", "replied", "followed", "closed",
                "needs_human")  # needs_human: 元认知兜底 b — B3 无法解决 → 人工回复队列 (2026-08-31)
ARTICLE_STATUS = ("draft", "approved", "published", "rejected")  # rejected: 内容审批闸拒绝 (2026-08-31)
SUB_STATUS = ("采集中", "候选足", "已触达", "有回复", "跟进中", "转化", "关闭")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    to_addr TEXT NOT NULL,
    product TEXT NOT NULL,
    evidence TEXT DEFAULT '[]',          -- JSON: [{author, subreddit, title, post_id}]
    status TEXT NOT NULL DEFAULT 'draft',
    decision_log TEXT DEFAULT '{}',      -- JSON: {source, verdict, reason, gate}
    resend_id TEXT DEFAULT '',
    message_id TEXT DEFAULT '',
    dedup_key TEXT DEFAULT '',           -- P3 (2026-09-03): A1 草稿去重键 —
                                         -- md5(product|to_addr|排序证据post_id)
                                         -- 崩溃窗口重产拦截 (部分唯一索引)
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body TEXT DEFAULT '',                -- B2 六-f 全文 (HTML 正文)
    evidence TEXT DEFAULT '[]',
    keywords TEXT DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'draft',
    decision TEXT DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_name TEXT NOT NULL,
    sub_id INTEGER DEFAULT 0,            -- vibe_subscribe 返回的订阅 id
    email TEXT DEFAULT '',
    website_status TEXT DEFAULT '',      -- 官网确认状态 (ok/block)
    status TEXT NOT NULL DEFAULT '采集中',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sub_id INTEGER DEFAULT 0,
    post_id TEXT DEFAULT '',
    title TEXT DEFAULT '',
    author TEXT DEFAULT '',
    subreddit TEXT DEFAULT '',
    body TEXT DEFAULT '',
    score INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
-- 2026-09-02 判真独立服务 (lead_judge_sync) 扩容列 — 与 A1 证据契约 +
-- 服务端判定字段对齐 (judge-sync-service-design-20260902.md)
CREATE INDEX IF NOT EXISTS idx_mat_sub_post ON materials(sub_id, post_id);
-- 2026-09-02 营销管线正式数据层 pipeline_leads (用户定调: 判真独立服务 +
-- 本地数据化 — 领取→判真→选材 中间产物正式建表 — A1/A3 消费此表 —
-- judge-sync-service-design-20260902.md 阶段3)
CREATE TABLE IF NOT EXISTS pipeline_leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sub_id INTEGER NOT NULL,             -- 主程序订阅 id (vibe_subscribe)
    api_key TEXT DEFAULT '',             -- 轨道 key (cold/hot/comp 前缀)
    track TEXT DEFAULT 'cold',           -- cold/hot/comp (api_key 推导)
    product TEXT DEFAULT '',             -- 产品名 (订阅描述)
    post_id TEXT NOT NULL,               -- Reddit 真实 id (/comments/{id} 提取)
    url TEXT DEFAULT '',
    title TEXT DEFAULT '',
    author TEXT DEFAULT '',
    subreddit TEXT DEFAULT '',
    body TEXT DEFAULT '',
    score INTEGER DEFAULT 0,             -- 服务端热度/相关分
    reason TEXT DEFAULT '',              -- 判真理由 (服务端判定存证)
    intent TEXT DEFAULT '',              -- strong/medium/weak (服务端)
    kw TEXT DEFAULT '',                  -- 来源词 (回溯 n_pooled)
    verdict TEXT DEFAULT 'relevant',     -- 服务端判定 (判真单点化 — 池=已判相关)
    judge_source TEXT DEFAULT 'server',  -- server/llm/human
    status TEXT NOT NULL DEFAULT 'new',  -- new/claimed/drafted/sent/closed
    claimed_at TEXT DEFAULT '',          -- A1/A3 领走时间 (状态机)
    consumer TEXT DEFAULT '',            -- 消费方 (sub_selector/content_planner)
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(sub_id, post_id)              -- 幂等 (同 sub 同帖不重复 — 重跑安全)
);
CREATE INDEX IF NOT EXISTS idx_pl_status_sub ON pipeline_leads(status, sub_id);
CREATE INDEX IF NOT EXISTS idx_pl_sub ON pipeline_leads(sub_id);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,                -- 邮件草稿/订阅/拦截...
    entity_id TEXT DEFAULT '',
    source TEXT DEFAULT '',              -- 证据来源 (vibe_leads/案例库...)
    verdict TEXT DEFAULT '',             -- ok/block/conflict/uncertain...
    reason TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS metrics (
    date TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (date, key)
);
CREATE TABLE IF NOT EXISTS stop_contact (
    email TEXT PRIMARY KEY,
    reason TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
-- R-6 (2026-09-02 rereview): 退信持久黑名单 — 地址不可达 (硬退) —
-- 与 stop_contact (用户主动退订合规) 分开 — A1 选材/B1 发送前置排除 —
-- 防退信地址被重新选材再发 (域名信誉损害 — bounce-closure-design 防重发目的)
CREATE TABLE IF NOT EXISTS bounce_suppress (
    email TEXT PRIMARY KEY,
    first_bounced_at TEXT NOT NULL,
    last_bounced_at TEXT NOT NULL,
    bounce_count INTEGER DEFAULT 1,
    source TEXT DEFAULT 'fetch_inbound'   -- fetch_inbound/人工
);
-- 2026-09-03 (B1 迁主库 — 用户定稿): sub_catalog (全量注册表) 迁主库
-- (post_store.init_tables 建表 — 消费者 reserve_sync/B3 均主侧) — 本库
-- 不再维护该表 (早前建的表留存量 — 无引用方 — 无害)。
CREATE TABLE IF NOT EXISTS creation_params (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pkey TEXT NOT NULL,                  -- 词表权重/选题阈值/模板变量
    pvalue TEXT DEFAULT '',
    version INTEGER DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS distributions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    post_url TEXT DEFAULT '',
    posted_at TEXT DEFAULT '',
    views INTEGER DEFAULT 0,
    comments INTEGER DEFAULT 0,
    upvotes INTEGER DEFAULT 0,
    likes INTEGER DEFAULT 0,
    collected_at TEXT NOT NULL,
    source TEXT DEFAULT 'manual'         -- api|manual
);
CREATE TABLE IF NOT EXISTS objection_kb (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,              -- 封号/联系障碍/定价/功能/信任/迁移/数据
    objection TEXT NOT NULL,             -- 障碍描述 (社区原话提炼)
    objection_hash TEXT UNIQUE,          -- 去重键: md5(规范化 objection) — 仅 objection (防 LLM 分类漂移)
    solution TEXT NOT NULL,              -- 社区共识解决方案
    evidence_urls TEXT DEFAULT '[]',     -- JSON: 证据帖 URL
    source_sub TEXT DEFAULT '',          -- 来源 subreddit
    source_id TEXT DEFAULT '',           -- inbound 时存 inbound_mail.id (与 B3 processed 竞争防重 — review)
    source TEXT DEFAULT 'community',     -- community (1-3 端) / inbound (缺口 A — 真实客户回复高置信)
    usage_count INTEGER DEFAULT 0,       -- 被 B3 引用总次数
    effective_count INTEGER DEFAULT 0,   -- 有效使用次数 (客户回应/接受/成交) — 采纳率 = effective/usage (缺口 C)
    verified INTEGER DEFAULT 0,          -- 人工确认 (可信条目)
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS social_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_name TEXT NOT NULL,             -- 案例名（产品）
    platform TEXT NOT NULL,              -- X/IndieHackers/LinkedIn/YouTube/GitHub/Facebook/Instagram
    handle TEXT NOT NULL,                -- 账号名
    url TEXT DEFAULT '',                 -- 完整链接
    source_page TEXT DEFAULT '',         -- 提取页面（/ /contact — 2026-09-01）
    via TEXT DEFAULT 'regex',            -- regex/llm
    created_at TEXT NOT NULL,
    UNIQUE(case_name, platform, handle)  -- 去重（同案例同平台同账号）
);
"""


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def get_db_path() -> str:
    return _DB_PATH


def connect() -> sqlite3.Connection:
    os.makedirs(_DB_DIR, exist_ok=True)
    conn = sqlite3.connect(_DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")  # cron 写 + 控制台审批并发安全
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    """建表 (幂等) + 兼容已有库的增量列。"""
    conn = connect()
    try:
        conn.executescript(_SCHEMA)
        # 增量列兼容 (2026-08-31): articles.body — B2 六-f 全文存储
        cols = {r[1] for r in conn.execute("PRAGMA table_info(articles)").fetchall()}
        if "body" not in cols:
            conn.execute("ALTER TABLE articles ADD COLUMN body TEXT DEFAULT ''")
        # objection_kb.source_id (2026-08-31 review): inbound 去重 — B3 processed 竞争防重
        kcols = {r[1] for r in conn.execute("PRAGMA table_info(objection_kb)").fetchall()}
        if "source_id" not in kcols:
            conn.execute("ALTER TABLE objection_kb ADD COLUMN source_id TEXT DEFAULT ''")
        # materials 扩容列 (2026-09-02 判真独立服务 — 幂等)
        mcols = {r[1] for r in conn.execute("PRAGMA table_info(materials)").fetchall()}
        for _col, _ddl in (("url", "TEXT DEFAULT ''"),
                           ("reason", "TEXT DEFAULT ''"),
                           ("intent", "TEXT DEFAULT ''"),
                           ("kw", "TEXT DEFAULT ''"),
                           ("verdict", "TEXT DEFAULT ''"),
                           ("judge_source", "TEXT DEFAULT 'server'"),
                           ("claimed_at", "TEXT DEFAULT ''")):
            if _col not in mcols:
                conn.execute(f"ALTER TABLE materials ADD COLUMN {_col} {_ddl}")
        # emails.dedup_key (P3 2026-09-03 — A1 草稿去重键 — 幂等迁移 +
        # 部分唯一索引 (key='' 排除 — 跟进/无证据邮件不冲突))
        try:
            ecols = {r[1] for r in conn.execute(
                "PRAGMA table_info(emails)").fetchall()}
            if "dedup_key" not in ecols:
                conn.execute(
                    "ALTER TABLE emails ADD COLUMN dedup_key TEXT DEFAULT ''")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_emails_dedup "
                "ON emails(dedup_key) WHERE dedup_key != ''")
        except Exception:  # noqa: BLE001 — 迁移失败 (旧库异常) 容错
            pass
        # P3 卫生 (2026-09-03): 存量退信地址归一 (大小写变体漏关修复)
        try:
            conn.execute(
                "UPDATE bounce_suppress SET email=LOWER(email) "
                "WHERE email != LOWER(email)")
        except Exception:  # noqa: BLE001
            pass
        conn.commit()
    finally:
        conn.close()


# ── emails 操作 ──────────────────────────────────────────────────────
def email_dedup_key(product: str, to_addr: str,
                    evidence: list | None = None) -> str:
    """A1 草稿去重键 (P3 2026-09-03): md5(product|to_addr|排序证据post_id)。
    同证据批重试 (崩溃窗口 — draft 已插但状态未迁移) → 同 key → 唯一索引
    拦截重产; 新证据 (不同 post_id 集) → 不同 key → 正常新建。
    无证据 (跟进等) → '' (不参与去重)。"""
    import hashlib as _hl
    ids = sorted(str(e.get("post_id") or "") for e in (evidence or [])
                 if isinstance(e, dict) and e.get("post_id"))
    if not ids:
        return ""
    raw = f"{str(product)}|{str(to_addr)}|{'|'.join(ids)}"
    return _hl.md5(raw.encode("utf-8")).hexdigest()


def get_email_by_dedup(dedup_key: str) -> dict | None:
    """按去重键查已有草稿 (崩溃恢复 — 命中复用不重产)。"""
    if not dedup_key:
        return None
    conn = connect()
    try:
        r = conn.execute(
            "SELECT * FROM emails WHERE dedup_key=? ORDER BY id LIMIT 1",
            (dedup_key,)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def insert_email(subject: str, body: str, to_addr: str, product: str,
                 evidence: list | None = None,
                 decision_log: dict | None = None) -> int:
    conn = connect()
    try:
        cur = conn.execute(
            "INSERT INTO emails (subject, body, to_addr, product, evidence, "
            "status, decision_log, dedup_key, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (subject, body, to_addr, product,
             json.dumps(evidence or [], ensure_ascii=False),
             "draft",
             json.dumps(decision_log or {}, ensure_ascii=False),
             email_dedup_key(product, to_addr, evidence),
             _now(), _now()))
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def update_email_status(email_id: int, status: str, extra: dict | None = None) -> bool:
    """状态流转 (draft→approved→sent... — C2 全生命周期)。"""
    if status not in EMAIL_STATUS:
        raise ValueError(f"非法邮件状态: {status}")
    conn = connect()
    try:
        sets = ["status = ?", "updated_at = ?"]
        args = [status, _now()]
        if extra:
            for k, v in extra.items():
                if k in ("resend_id", "message_id"):
                    sets.append(f"{k} = ?")
                    args.append(v)
        args.append(email_id)
        cur = conn.execute(f"UPDATE emails SET {', '.join(sets)} WHERE id = ?", args)
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def update_email_content(email_id: int, subject: str, body: str,
                         decision_log: dict | None = None) -> bool:
    """A2 草稿器填充 subject/body (并更新 decision_log)。"""
    conn = connect()
    try:
        dl = None
        if decision_log:
            row = conn.execute(
                "SELECT decision_log FROM emails WHERE id = ?", (email_id,)).fetchone()
            if row and row["decision_log"]:
                try:
                    dl = json.loads(row["decision_log"])
                except Exception:  # noqa: BLE001
                    dl = {}
            dl = dl or {}
            dl.update(decision_log)
        cur = conn.execute(
            "UPDATE emails SET subject = ?, body = ?, decision_log = ?, updated_at = ? "
            "WHERE id = ?",
            (subject, body,
             json.dumps(dl or {}, ensure_ascii=False), _now(), email_id))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def list_emails(status: str | None = None) -> list[dict]:
    conn = connect()
    try:
        if status:
            rows = conn.execute(
                "SELECT * FROM emails WHERE status = ? ORDER BY id", (status,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM emails ORDER BY id").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_email(email_id: int) -> dict | None:
    conn = connect()
    try:
        r = conn.execute("SELECT * FROM emails WHERE id = ?", (email_id,)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def get_emails_by_product(product: str, status: str | None = None) -> list[dict]:
    conn = connect()
    try:
        if status:
            rows = conn.execute(
                "SELECT * FROM emails WHERE product = ? AND status = ? ORDER BY id",
                (product, status)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM emails WHERE product = ? ORDER BY id", (product,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_sent_message_ids() -> set:
    """已发 message_id 集合 (幂等键)。"""
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT resend_id, message_id FROM emails WHERE status IN ('sent','replied','followed','closed')"
        ).fetchall()
        return {r["resend_id"] for r in rows if r["resend_id"]} | \
               {r["message_id"] for r in rows if r["message_id"]}
    finally:
        conn.close()


# ── decisions ────────────────────────────────────────────────────────
def insert_decision(action: str, entity_id: str = "", source: str = "",
                    verdict: str = "", reason: str = "") -> int:
    conn = connect()
    try:
        cur = conn.execute(
            "INSERT INTO decisions (action, entity_id, source, verdict, reason, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (action, entity_id, source, verdict, reason, _now()))
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def list_decisions(limit: int = 50) -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ── stop_contact (退订列表 — B1 合规) ────────────────────────────────
def is_stop_contact(email: str) -> bool:
    conn = connect()
    try:
        r = conn.execute(
            "SELECT 1 FROM stop_contact WHERE email = ?", (email,)).fetchone()
        return r is not None
    finally:
        conn.close()


def add_stop_contact(email: str, reason: str = "") -> None:
    conn = connect()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO stop_contact (email, reason, created_at) VALUES (?,?,?)",
            (email, reason, _now()))
        conn.commit()
    finally:
        conn.close()


# ── bounce_suppress (退信黑名单 — R-6 2026-09-02 rereview) ────────────
def _norm_addr(email: str) -> str:
    """P3 卫生 (2026-09-03): 地址归一 — 退信 BINARY 精确等值漏关 (大小写/
    显示名变体) — 存储/查询统一小写纯地址。"""
    return str(email or "").strip().lower()


def is_bounced(email: str) -> bool:
    """地址曾硬退 (不可达) — A1 选材/B1 发送前置排除 (大小写不敏感)。"""
    conn = connect()
    try:
        r = conn.execute(
            "SELECT 1 FROM bounce_suppress WHERE email = ?",
            (_norm_addr(email),)).fetchone()
        return r is not None
    finally:
        conn.close()


def add_bounce(email: str, source: str = "fetch_inbound") -> None:
    """记录硬退地址 (幂等 — 已存在则更新计数/时间 — 小写归一存储)。"""
    conn = connect()
    try:
        now = _now()
        addr = _norm_addr(email)
        if not addr:
            return
        conn.execute(
            "INSERT INTO bounce_suppress (email, first_bounced_at, "
            "last_bounced_at, bounce_count, source) VALUES (?,?,?,1,?) "
            "ON CONFLICT(email) DO UPDATE SET last_bounced_at=excluded."
            "last_bounced_at, bounce_count=bounce_count+1, "
            "source=excluded.source",
            (addr, now, now, source))
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    print(f"marketing.db 就绪: {_DB_PATH}")
    print(f"  WAL={sqlite3.connect(_DB_PATH).execute('PRAGMA journal_mode').fetchone()[0]}")
