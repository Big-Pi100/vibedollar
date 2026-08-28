"""收件轮询 (R35 2026-08-27): 从转发邮箱 (QQ IMAP) 拉取业务回复 → 入库。

背景: hello@vibedollar.net 由 Cloudflare Email Routing 转发到
mr.bigpi100@qq.com — 此前回复靠人工转发给 agent — 本脚本自动
拉取入库 (inbound_mail 表) → 回复检测自动化。

凭据: .env 的 INBOUND_IMAP_USER / INBOUND_IMAP_PASS (授权码 —
不落仓库)。增量: 按 IMAP UID > 库内最大 uid。

用法: python scripts/ops/fetch_inbound.py [--limit N] [--all]
"""
import argparse
import email
import os
import re
import sys
import time
from email.header import decode_header
from pathlib import Path

# 项目根 (scripts/ops/ → 上两级)
_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT))

# R35: 生产主库 (PG) — 缺省 SQLite 导致 %s 占位符报错
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

from vibedollar_v2.pipeline.db import db_conn  # noqa: E402

IMAP_HOST = "imap.qq.com"
IMAP_PORT = 993
# 业务过滤: 只入库发给 vibedollar 域的邮件 (转发保留原收件人) —
# 忽略个人邮件 (隐私)
BIZ_DOMAIN = "vibedollar.net"


def _load_env() -> tuple:
    env_file = _ROOT / ".env"
    env = {}
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and "=" in line and not line.startswith("#"):
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip()
    user = env.get("INBOUND_IMAP_USER") or os.environ.get("INBOUND_IMAP_USER", "")
    pwd = env.get("INBOUND_IMAP_PASS") or os.environ.get("INBOUND_IMAP_PASS", "")
    return user, pwd


def _decode(s) -> str:
    """解码邮件头 (MIME 编码)。"""
    if not s:
        return ""
    parts = decode_header(s)
    out = []
    for data, charset in parts:
        if isinstance(data, bytes):
            try:
                out.append(data.decode(charset or "utf-8", errors="replace"))
            except Exception:
                out.append(data.decode("utf-8", errors="replace"))
        else:
            out.append(data)
    return "".join(out)


def _body_text(msg) -> str:
    """提取正文 (text/plain 优先 — 降级 text/html)。"""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                try:
                    return part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", errors="replace")
                except Exception:
                    continue
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                try:
                    raw = part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", errors="replace")
                    return re.sub(r"<[^>]+>", " ", raw)[:5000]
                except Exception:
                    continue
    else:
        try:
            return msg.get_payload(decode=True).decode(
                msg.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            return str(msg.get_payload())
    return ""


def _ensure_table(c) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS inbound_mail (
        id SERIAL PRIMARY KEY,
        uid INTEGER UNIQUE,
        msg_id TEXT,
        sender TEXT,
        subject TEXT,
        body TEXT,
        is_business INTEGER DEFAULT 1,
        processed INTEGER DEFAULT 0,
        received_at TEXT,
        created_at TEXT)""")
    c.commit()


def fetch(limit: int = 50, fetch_all: bool = False) -> dict:
    import imaplib
    user, pwd = _load_env()
    if not user or not pwd:
        return {"ok": False, "error": "INBOUND_IMAP_USER/PASS 未配置 (.env)"}

    c = db_conn()
    _ensure_table(c)
    max_uid = c.execute("SELECT COALESCE(MAX(uid), 0) FROM inbound_mail").fetchone()[0]

    M = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    M.login(user, pwd)
    M.select("INBOX")

    if fetch_all:
        _, data = M.uid("search", None, "ALL")
    else:
        _, data = M.uid("search", None, f"UID {max_uid + 1}:*")
    uids = [int(x) for x in data[0].split() if x]
    if not uids:
        M.logout()
        c.close()
        return {"ok": True, "new": 0, "total": 0, "note": "无新邮件"}

    uids = uids[-limit:]
    saved = 0
    biz = 0
    for uid in uids:
        try:
            _, d = M.uid("fetch", str(uid), "(BODY.PEEK[])")
            if not d or not d[0]:
                continue
            msg = email.message_from_bytes(d[0][1])
            sender = _decode(msg.get("From", ""))
            subject = _decode(msg.get("Subject", ""))
            msg_id = msg.get("Message-ID", "") or f"uid-{uid}"
            to_all = (_decode(msg.get("To", "")) + " " + _decode(msg.get("Cc", "")) +
                      " " + _decode(msg.get("Delivered-To", "")))
            body = _body_text(msg)
            is_biz = 1 if BIZ_DOMAIN in to_all else 0
            # uid 冲突 (已入库) 跳过
            dup = c.execute("SELECT 1 FROM inbound_mail WHERE uid=%s", (uid,)).fetchone()
            if dup:
                continue
            c.execute("""INSERT INTO inbound_mail
                (uid, msg_id, sender, subject, body, is_business, received_at, created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (uid, msg_id[:200], sender[:200], subject[:300],
                       body[:10000], is_biz,
                       msg.get("Date", "")[:50] or time.strftime("%Y-%m-%d %H:%M:%S"),
                       time.strftime("%Y-%m-%d %H:%M:%S")))
            saved += 1
            biz += is_biz
            # 标记已读 (防重复 — 下次 UID 增量不受影响)
            try:
                M.uid("store", str(uid), "+FLAGS", "(\\Seen)")
            except Exception:
                pass
        except Exception as e:  # noqa: BLE001 — 单封失败跳过
            print(f"  ⚠️ uid {uid}: {str(e)[:60]}")
    c.commit()
    c.close()
    M.logout()
    return {"ok": True, "new": saved, "biz": biz, "total": len(uids),
            "max_uid": max_uid}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--all", action="store_true", help="全量拉取 (首次/补漏)")
    a = ap.parse_args()
    r = fetch(limit=a.limit, fetch_all=a.all)
    print(r)
