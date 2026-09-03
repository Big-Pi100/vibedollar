"""收件轮询 (R35 2026-08-27): 从转发邮箱 (QQ IMAP) 拉取业务回复 → 入库。

背景: hello@vibedollar.net 由 Cloudflare Email Routing 转发到
mr.bigpi100@qq.com — 此前回复靠人工转发给 agent — 本脚本自动
拉取入库 (inbound_mail 表) → 回复检测自动化。

2026-09-02 审计 2.3 (退信闭环 — 邮箱可达性): 识别退信 (sender/subject/
DSN 特征) → inbound_mail.is_bounce + 提取被退地址 bounce_for → 关停
对应 emails (sent/approved → closed — 防重发/跟进无效) + decisions 留痕
→ mkt_check 17 号统计告警。

凭据: .env 的 INBOUND_IMAP_USER / INBOUND_IMAP_PASS (授权码 —
不落仓库)。增量: 按 IMAP UID > 库内最大 uid。

用法: python scripts/ops/fetch_inbound.py [--limit N] [--all]
"""
import argparse
import email
import json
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
    # 2026-09-02 审计 2.3 (退信闭环): 退信识别列 — 幂等加列 (PG)
    try:
        cols = {r[0] for r in c.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='inbound_mail'").fetchall()}
    except Exception:  # noqa: BLE001 — 非 PG 环境 (测试)
        cols = {r[1] for r in c.execute(
            "PRAGMA table_info(inbound_mail)").fetchall()}
    if "is_bounce" not in cols:
        c.execute("ALTER TABLE inbound_mail ADD COLUMN is_bounce INTEGER DEFAULT 0")
    if "bounce_for" not in cols:
        c.execute("ALTER TABLE inbound_mail ADD COLUMN bounce_for TEXT DEFAULT ''")
    c.commit()


BOUNCE_SENDERS = ("mailer-daemon", "postmaster", "mail delivery system",
                  "mailer daemon", "mdaemon")
BOUNCE_SUBJECT = ("undeliverable", "delivery status notification",
                  "mail delivery failed", "mail delivery failure",
                  "returned mail", "退信", "无法送达", "投递失败",
                  "delivery has failed", "message not delivered")


def _is_bounce(sender: str, subject: str, body: str) -> bool:
    """退信识别 (2026-09-02 审计 2.3): sender 系统发件人或 subject 退信词
    或 body 含 RFC 3464 DSN 特征 (Final-Recipient/Diagnostic-Code/Status: 5.x)。"""
    s = (sender or "").lower()
    if any(b in s for b in BOUNCE_SENDERS):
        return True
    subj = (subject or "").lower()
    if any(b in subj for b in BOUNCE_SUBJECT):
        return True
    b = (body or "").lower()
    if any(dsn in b for dsn in ("final-recipient", "diagnostic-code",
                                "x-failed-recipients", "status: 5.")):
        return True
    return False


def _extract_bounce_for(sender: str, body: str, subject: str) -> list[str]:
    """提取被退收件地址: body Final-Recipient: rfc822; xxx 优先 → 头
    X-Failed-Recipients → To。宁缺勿猜 — 提取不到返回空。"""
    out = []
    for pat in (r"final-recipient\s*:\s*rfc822;\s*([^\s<>,;]+)",
                r"x-failed-recipients\s*:\s*([^\s<>,;]+)",
                r"to\s*:\s*([^\s<>,;]+@[^\s<>,;]+)"):
        for m in re.finditer(pat, (body or "") + "\n" + (sender or ""),
                             re.IGNORECASE):
            addr = m.group(1).strip().strip("<>")
            if re.match(r"^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$", addr) and \
                    addr not in out:
                out.append(addr)
            if len(out) >= 3:
                return out
    return out


def _close_bounced_emails(bounce_for: list[str]) -> int:
    """闭环 (2026-09-02 审计 2.3): 被退地址对应 emails (sent/approved) →
    标 closed — 不再重发/跟进 (防配额浪费 + 跟进链无效)。写 marketing.db
    + decisions 留痕 (含 DSN 诊断)。返回关闭数。"""
    if not bounce_for:
        return 0
    import sys as _sys
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _root not in _sys.path:
        _sys.path.insert(0, _root)
    import marketing_db
    mk = marketing_db.connect()
    try:
        closed = 0
        for addr in bounce_for:
            rows = mk.execute(
                "SELECT id, status FROM emails WHERE LOWER(to_addr)=LOWER(?) "
                "AND status IN ('sent','approved')", (addr,)).fetchall()
            for r in rows:
                mk.execute(
                    "UPDATE emails SET status='closed', updated_at=? WHERE id=?",
                    (time.strftime("%Y-%m-%d %H:%M:%S"), r["id"]))
                # decision_log 追加退信标记
                try:
                    _dl = mk.execute(
                        "SELECT decision_log FROM emails WHERE id=?",
                        (r["id"],)).fetchone()
                    _log = {}
                    if _dl and _dl["decision_log"]:
                        import json as _j
                        try:
                            _log = _j.loads(_dl["decision_log"])
                        except Exception:  # noqa: BLE001
                            _log = {}
                    _log["bounce"] = True
                    _log["bounce_closed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    mk.execute(
                        "UPDATE emails SET decision_log=? WHERE id=?",
                        (json.dumps(_log, ensure_ascii=False), r["id"]))
                except Exception:  # noqa: BLE001
                    pass
                closed += 1
        mk.commit()
        # R-6 (2026-09-02 rereview): 持久黑名单 — 原只关现存行 — A1 仍可从
        # subscriptions.email 重新选材再发硬退地址 — 写 bounce_suppress 供
        # A1 选材/B1 发送前置排除
        for addr in bounce_for:
            try:
                from marketing_db import add_bounce
                add_bounce(addr, source="fetch_inbound")
            except Exception:  # noqa: BLE001
                pass
        # decisions 留痕 (每地址一条 — 幂等去重靠人工/巡检看 24h 计数)
        for addr in bounce_for:
            try:
                from marketing_db import insert_decision
                insert_decision("退信", addr, "fetch_inbound", "bounce",
                                f"地址不可达 — 已关停 emails + 黑名单")
            except Exception:  # noqa: BLE001
                pass
        return closed
    finally:
        mk.close()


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
            # 2026-09-02 审计 2.3 (退信闭环): 识别退信 + 提取被退地址
            is_bounce = 1 if _is_bounce(sender, subject, body) else 0
            bounce_for = ""
            if is_bounce:
                bf = _extract_bounce_for(sender, body, subject)
                if bf:
                    bounce_for = ",".join(bf)
            # uid 冲突 (已入库) 跳过
            dup = c.execute("SELECT 1 FROM inbound_mail WHERE uid=%s", (uid,)).fetchone()
            if dup:
                continue
            c.execute("""INSERT INTO inbound_mail
                (uid, msg_id, sender, subject, body, is_business, is_bounce,
                 bounce_for, received_at, created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (uid, msg_id[:200], sender[:200], subject[:300],
                       body[:10000], is_biz, is_bounce, bounce_for[:500],
                       msg.get("Date", "")[:50] or time.strftime("%Y-%m-%d %H:%M:%S"),
                       time.strftime("%Y-%m-%d %H:%M:%S")))
            saved += 1
            biz += is_biz
            # 闭环 (退信 → 关停对应 emails — 防重发/跟进无效)
            if is_bounce and bf:
                try:
                    n = _close_bounced_emails(bf)
                    if n:
                        print(f"  🔴 退信 {uid}: {bounce_for[:80]} — 关停 {n} 封 emails")
                except Exception as e2:  # noqa: BLE001 — 闭环失败不阻断入库
                    print(f"  ⚠️ 退信闭环失败 uid {uid}: {str(e2)[:60]}")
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
