#!/usr/bin/env python3
"""B1 执行器 mail_sender — approved 队列 → 发送 (幂等/去重/退订/周配额)。

流程 (设计 P1-B1):
  ① 周配额检查 (本周已发 <5 — 硬红线)
  ② 遍历 emails 表 status=approved
  ③ 退订列表排除 (stop_contact — 合规)
  ④ 同域名去重 (本周该域名已发 ≥1 → 跳过 — 防重复触达)
  ⑤ outreach_mail.send (同名校验 → Resend → PG outreach_log 双写 —
     已有封装 — 幂等键 resend_id)
  ⑥ 成功 → marketing.db 标记 sent + resend_id (双写主库) — 失败保持
     approved (下轮重试)

用法:
  python scripts/mail_sender.py [--dry-run] [--force]
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

WEEKLY_QUOTA = 5  # 敲门砖硬红线 ≤5/周


def _domain(email: str) -> str:
    return (email.split("@")[-1] if "@" in email else email).lower()


def _count_sent_this_week() -> int:
    """本周已发数 (sent 状态 — 发送时刻 updated_at — R-19: 原用 created_at
    = 草稿生成时间 — 老草稿跨周发送逃逸当周配额 — 超 5/周红线)。"""
    from marketing_db import connect
    conn = connect()
    try:
        r = conn.execute(
            "SELECT COUNT(*) c FROM emails WHERE status IN ('sent','replied','followed','closed') "
            "AND updated_at >= date('now', 'weekday 0', '-7 days')").fetchone()
        return int(r["c"]) if r else 0
    finally:
        conn.close()


def _sent_domains_this_week() -> set[str]:
    """本周已发域名 (去重用 — 发送时刻)。"""
    from marketing_db import connect
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT to_addr FROM emails WHERE status IN ('sent','replied','followed') "
            "AND updated_at >= date('now', 'weekday 0', '-7 days')").fetchall()
        return {_domain(r["to_addr"]) for r in rows if r["to_addr"]}
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser(description="B1 执行器 — approved → 发送")
    ap.add_argument("--dry-run", action="store_true", help="不发 — 只列出将发送")
    ap.add_argument("--force", action="store_true", help="忽略周配额 (紧急 — 需人工确认)")
    args = ap.parse_args()

    from marketing_db import (list_emails, update_email_status,
                              is_stop_contact, insert_decision)
    import outreach_mail

    # 周配额
    sent_week = _count_sent_this_week()
    if sent_week >= WEEKLY_QUOTA and not args.force:
        print(f"⛔ 周配额 {WEEKLY_QUOTA} 已满 (本周已发 {sent_week}) — 停止 (--force 可忽略)")
        return
    print(f"本周已发 {sent_week}/{WEEKLY_QUOTA}")

    approved = list_emails("approved")
    if not approved:
        print("无待发邮件 (approved) ✓")
        return
    sent_doms = _sent_domains_this_week()
    sent = 0
    skipped = 0
    for e in approved:
        # 退订排除 (合规)
        if is_stop_contact(e["to_addr"]):
            update_email_status(e["id"], "closed")
            insert_decision("发送跳过", str(e["id"]), "stop_contact", "blocked", "退订列表")
            print(f"  ⛔ #{e['id']} 退订列表 — 标记 closed")
            skipped += 1
            continue
        # R-6 (2026-09-02 rereview): 退信黑名单排除 — 硬退地址不重发
        from marketing_db import is_bounced
        if is_bounced(e["to_addr"]):
            update_email_status(e["id"], "closed")
            insert_decision("发送跳过", str(e["id"]), "bounce_suppress", "blocked",
                            "退信黑名单 (地址不可达)")
            print(f"  ⛔ #{e['id']} 退信黑名单 — 标记 closed")
            skipped += 1
            continue
        # 同域名去重 (本周该域名已发)
        dom = _domain(e["to_addr"])
        if dom in sent_doms:
            print(f"  ⏭️ #{e['id']} 域名 {dom} 本周已触达 — 跳过")
            skipped += 1
            continue
        # R-13 (2026-09-02 rereview): 同地址历史去重 — 防"Resend 已收但响应
        # 丢失 → ok=False 重试 → 同收件人双封" (敲门砖一地址一封)
        _hist = None
        _mk13 = None
        try:
            from marketing_db import connect as _mk13c
            _mk13 = _mk13c()
            _hist = _mk13.execute(
                "SELECT 1 FROM emails WHERE to_addr=? AND status IN "
                "('sent','replied','followed') LIMIT 1",
                (e["to_addr"],)).fetchone()
        except Exception:  # noqa: BLE001 — 查重失败不阻断 (默认放行)
            _hist = None
        finally:
            if _mk13:
                _mk13.close()
        if _hist:
            print(f"  ⏭️ #{e['id']} 地址 {e['to_addr']} 历史已发过 — 跳过 (防双发)")
            skipped += 1
            continue
        # 周配额 (逐封检查)
        if sent_week + sent >= WEEKLY_QUOTA and not args.force:
            print(f"  ⏸️ 周配额将满 — 停止 (剩余待发 {len(approved) - sent - skipped})")
            break
        if args.dry_run:
            print(f"  [dry-run] → {e['to_addr']} | {e['subject'][:50]} | {dom}")
            sent += 1
            continue
        # 发送 (同名校验 + Resend + PG outreach_log 双写 — 已有封装)
        r = outreach_mail.send(e["to_addr"], e["subject"], e["body"],
                               product=e["product"])
        if r.get("ok"):
            update_email_status(e["id"], "sent", {"resend_id": r.get("id", "")})
            insert_decision("邮件发送", str(e["id"]), "mail_sender", "sent",
                            f"resend_id={r.get('id')}")
            print(f"  ✅ #{e['id']} → {e['to_addr']} (resend_id={r.get('id')})")
            sent += 1
            sent_doms.add(dom)
        else:
            err = str(r.get("error", ""))[:80]
            insert_decision("邮件发送", str(e["id"]), "mail_sender", "failed", err)
            print(f"  ❌ #{e['id']} 发送失败: {err} — 保持 approved (下轮重试)")
    print(f"\n本轮: 发送 {sent} / 跳过 {skipped}" + (" (dry-run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
