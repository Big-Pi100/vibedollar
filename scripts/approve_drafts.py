#!/usr/bin/env python3
"""approve_drafts — 邮件草稿审批 CLI (设计 §五⑤ — 人工保留最终审批权)。

用法:
  python scripts/approve_drafts.py --list              # 列待审 (status=draft)
  python scripts/approve_drafts.py --show <id>         # 看单封 (evidence/理由)
  python scripts/approve_drafts.py --approve <id,...>  # 批量批准 (draft→approved)
  python scripts/approve_drafts.py --reject <id> --reason <理由>  # 拒绝 (写 decisions)
  python scripts/approve_drafts.py --similarity-top3   # 批内抽样比对 Top3 (防批量雷同)

status 流转: draft → approved → sent (B1 发送后回写)。
"""
from __future__ import annotations

import argparse
import json
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from marketing_db import (  # noqa: E402
    get_email, list_emails, update_email_status, insert_decision,
)


def _show(e: dict, full: bool = False) -> None:
    print(f"--- #{e['id']} [{e['status']}] {e['product']} → {e['to_addr']}")
    print(f"Subject: {e['subject']}")
    if full:
        print(f"Body:\n{e['body']}")
        try:
            ev = json.loads(e['evidence'])
            print("Evidence:")
            for x in ev:
                print(f"  - u/{x.get('author')}, r/{x.get('subreddit')} — \"{x.get('title')}\""
                      + (f" (post_id={x.get('post_id')})" if x.get('post_id') else ""))
        except Exception:
            print(f"  (evidence 解析失败: {e['evidence'][:100]})")
        try:
            dl = json.loads(e['decision_log'])
            print(f"Decision: {dl}")
        except Exception:
            pass



def _kb_feedback(e: dict):
    """2026-08-31 用户定调: 邮件拒绝 → 若草稿用过知识库 (decision_log.kb_id)
    → usage_count+1 (引用已发生) + decisions '知识库无效使用' (采纳率分母
    增长分子不增 — 降权信号 — 进入优化循环)。"""
    import json as _json
    from marketing_db import connect as _mk_connect, insert_decision as _id
    try:
        log = _json.loads(e.get("decision_log") or "{}")
        kb_id = log.get("kb_id")
    except Exception:  # noqa: BLE001
        return
    if not kb_id:
        return
    try:
        mk = _mk_connect()
        mk.execute("UPDATE objection_kb SET usage_count=usage_count+1 "
                   "WHERE id=?", (kb_id,))
        mk.commit()
        mk.close()
        _id("知识库反馈", str(kb_id), "approve_drafts", "invalid",
            "邮件拒绝 — 该条方案未获认可")
    except Exception:  # noqa: BLE001
        pass


def main():
    ap = argparse.ArgumentParser(description="邮件草稿审批 (draft→approved→sent)")
    ap.add_argument("--list", action="store_true", help="列待审草稿")
    ap.add_argument("--show", type=int, help="查看单封 (含 evidence/理由)")
    ap.add_argument("--approve", default="", help="批量批准 (逗号分隔 id)")
    ap.add_argument("--reject", default="", help="拒绝 (逗号分隔 id)")
    ap.add_argument("--reason", default="", help="拒绝理由 (写 decisions 表)")
    ap.add_argument("--similarity-top3", action="store_true", help="批内抽样比对 Top3")
    args = ap.parse_args()

    if args.list:
        drafts = list_emails("draft") + list_emails("needs_human")
        if not drafts:
            print("无待审草稿 ✓")
            return
        print(f"待审 {len(drafts)} 封 (draft + needs_human 人工回复):")
        for e in drafts:
            _show(e)
        return

    if args.show:
        e = get_email(args.show)
        if not e:
            print(f"❌ 邮件 #{args.show} 不存在")
            sys.exit(1)
        _show(e, full=True)
        return

    if args.approve:
        ids = [int(x.strip()) for x in args.approve.split(",") if x.strip()]
        for i in ids:
            e = get_email(i)
            if not e:
                print(f"  ⚠️ #{i} 不存在 — 跳过")
                continue
            if e["status"] not in ("draft", "needs_human"):
                print(f"  ⚠️ #{i} 状态 {e['status']} (非 draft/needs_human) — 跳过")
                continue
            update_email_status(i, "approved")
            insert_decision("邮件批准", str(i), "approve_drafts", "approved",
                            f"subject={e['subject'][:50]} from={e['status']}")
            print(f"  ✅ #{i} {e['status']} → approved")
        return

    if args.reject:
        ids = [int(x.strip()) for x in args.reject.split(",") if x.strip()]
        for i in ids:
            e = get_email(i)
            if not e:
                print(f"  ⚠️ #{i} 不存在 — 跳过")
                continue
            update_email_status(i, "closed")  # 拒绝 = 关闭 (不再触达)
            insert_decision("邮件拒绝", str(i), "approve_drafts", "rejected",
                            args.reason or "无理由")
            _kb_feedback(e)  # 2026-08-31: 拒绝 → 知识库无效反馈 (采纳率)
            print(f"  ❌ #{i} → closed (拒绝)")
        return

    if args.similarity_top3:
        drafts = list_emails("draft")
        if len(drafts) < 2:
            print("草稿不足 2 封 — 无需比对")
            return
        # 简化: 列全部待审的 subject 供人工比对 (完整相似度检测 P5 控制台做)
        print("批内抽样 (人工终审 — 防批量雷同):")
        for e in drafts[:3]:
            print(f"  #{e['id']}: {e['subject']}")
        return

    ap.print_help()


if __name__ == "__main__":
    main()
