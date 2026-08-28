"""P3 触达器: 候选≥20 订阅 → 敲门砖邮件生成 → 待发队列 (2026-08-24)。

用法:
  python email_gen.py [--limit N]     # 生成待发邮件 (候选≥20)
  python email_send.py [--id N] [--all-approved]  # 发送 (人审后)
邮件 = 模板 + 真实候选证据 (3 条最强) — 无报告页依赖 (简化 P3)
人审: 生成 → 队列 (pending) → 人工查看 → 发送
"""
import os
import re
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.dirname(_HERE))  # scripts/ (outreach_mail)
from db import conn
from outreach_mail import send as send_mail

QUEUE_SCHEMA = """
CREATE TABLE IF NOT EXISTS outreach_queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  startup_id INTEGER, to_addr TEXT, subject TEXT DEFAULT '',
  body TEXT DEFAULT '', status TEXT DEFAULT 'pending',
  top3 TEXT DEFAULT '', created_at TEXT DEFAULT '', sent_at TEXT DEFAULT '')
"""


def _candidates(c, sub_id, limit=3):
    return c.execute(
        "SELECT title, subreddit, score FROM lead_pool "
        "WHERE sub_id=? AND status='new' ORDER BY score DESC LIMIT ?",
        (sub_id, limit)).fetchall()


def build_email(name, email, cands):
    """敲门砖模板 (真实候选证据)。"""
    subject = f"People on Reddit are asking for what {name} does"
    lines = [f"Hi {name} team,", "",
             "I run vibedollar, a service that watches Reddit for the exact products "
             "people are looking for. Your product came up in our monitoring, so I "
             "pulled the posts together for you.", ""]
    if cands:
        lines.append("A few of the strongest signals:")
        for i, (t, sub, sc) in enumerate(cands[:3], 1):
            lines.append(f"{i}. {sc}/100. \"{t[:90]}\" (r/{sub})")
        lines.append("")
    lines += ["The full pattern across these posts is clear — people are actively "
              "looking for what you build, and right now they're using Reddit to find it.",
              "",
              "If you want a continuous stream of posts like these, we can set that up. "
              "No strings either way.",
              "",
              "Best,",
              "vibedollar",
              "https://vibedollar.net"]
    return subject, "\n".join(lines)


def run(limit=10):
    c = conn()
    c.execute(QUEUE_SCHEMA)
    rows = c.execute(
        "SELECT sp.id, sp.name, sp.email, sp.sub_id FROM startup_pipeline sp "
        "WHERE sp.sub_status='subscribed' AND sp.email != '' "
        "AND sp.email_sent_at='' AND sp.id NOT IN "
        "(SELECT startup_id FROM outreach_queue) LIMIT ?", (limit,)).fetchall()
    if not rows:
        print("无待生成 (候选≥20 且未发邮件)")
        c.close()
        return
    made = 0
    for sid, name, email, subid in rows:
        n_cand = c.execute("SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='new'",
                           (subid,)).fetchone()[0]
        if n_cand < 20:
            continue  # 候选不足
        cands = _candidates(c, subid)
        subject, body = build_email(name, email, cands)
        c.execute("INSERT INTO outreach_queue (startup_id, to_addr, subject, body, "
                  "status, top3, created_at) VALUES (?,?,?,?,?,?,?)",
                  (sid, email, subject, body, "pending",
                   "; ".join(f"{s} r/{sub}" for _, sub, s in cands[:3]),
                   time.strftime("%Y-%m-%d %H:%M:%S")))
        made += 1
        print(f"  ⏳ #{sid} {name[:24]}: {len(cands)} 候选 → 队列")
    c.commit()
    c.close()
    print(f"\n生成 {made} 封待发邮件 (队列 pending)")


def send_approved(c):
    """发送 approved 队列 (人审后)。"""
    rows = c.execute("SELECT id, startup_id, to_addr, subject, body FROM outreach_queue "
                     "WHERE status='approved' ORDER BY id LIMIT 20").fetchall()
    sent = 0
    for qid, sid, to, subject, body in rows:
        r = send_mail(to, subject, body)
        if r.get("ok"):
            c.execute("UPDATE outreach_queue SET status='sent', sent_at=? WHERE id=?",
                      (time.strftime("%Y-%m-%d %H:%M:%S"), qid))
            c.execute("UPDATE startup_pipeline SET email_sent_at=? WHERE id=?",
                      (time.strftime("%Y-%m-%d %H:%M:%S"), sid))
            print(f"  ✅ {to}: sent")
            sent += 1
        else:
            print(f"  ❌ {to}: {str(r.get('error'))[:60]}")
    c.commit()
    return sent


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "send":
        c = conn()
        n = send_approved(c)
        c.close()
        print(f"发送完成: {n} 封")
    else:
        limit = int(sys.argv[1]) if len(sys.argv) > 1 else 10
        run(limit)
