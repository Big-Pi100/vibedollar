#!/usr/bin/env python3
"""B3 跟进执行器 followup_sender — inbound 回复 → 分类 → 起草 → 人工确认发送。

流程 (设计 P4-B3):
  ① 检测: inbound_mail (PG) processed=0 + subject 含 "Re:" → 跟进候选
  ② 分类: LLM 判回复类型 (异议/感谢/试用引导/不相关)
  ③ 起草: 按类型价值递送模板 (不推销 — 尊重真实用户 — 保密红线: 不泄露
     方法论 — public Reddit threads 口径)
  ④ 落库: marketing.db emails (source=followup + inbound_id — 首次回复
     人工确认: 自动起草 → 人工审 → 人工发送)
  ⑤ 发送: --send 走 outreach_mail.send (Re: 跟进 — 不计入 5/周 限额)

用法 (VPS):
  python followup_sender.py [--list]          # 列跟进候选
  python followup_sender.py [--process N]     # 分类+起草 N 条 → emails draft
  python followup_sender.py --send EMAIL_ID   # 发送已审跟进 (人工确认后)
"""
import argparse
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
# 防遮蔽 (VPS 已知坑 — scripts/inspect.py 遮蔽标准库 — mkt_scoring 同款)
if _HERE in sys.path:
    sys.path.remove(_HERE)
    sys.path.append(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

CLASSIFY_PROMPT = """你是邮件跟进分类器。判断这条回复的类型。

类型:
  - objection: 异议/阻碍 (如: Reddit 封名/信号不适用/已有方案/预算问题)
  - thanks: 感谢/感兴趣 (表达感谢或进一步了解意愿)
  - trial: 试用引导 (询问价格/怎么开始/功能)
  - irrelevant: 不相关 (自动回复/退订/非人工)
只输出 JSON: {"type": "objection|thanks|trial|irrelevant", "reason": "一句话理由"}"""

DRAFT_PROMPT = """你是邮件跟进起草器。为收到的回复写跟进回复。

原则 (v4.4 口径 — 保密红线):
  - 尊重真实用户 — 感谢对方时间 — 不推销不施压
  - 只讲价值: "public Reddit threads" / "leads with the reason each one
    matters" — 不泄露方法 (不提关键词扩展/监控机制/内部环节)
  - 低压力出口: "No worries if it's not relevant — no need to reply."
  - 简洁 ≤80 词; 全英文; 无 AI 味 (不用 Furthermore/Moreover/delve)
输出纯文本回复 (无主题行)。"""


def _get_deepseek_key() -> str:
    key = os.getenv("DEEPSEEK_API_KEY", "")
    if not key:
        env_path = os.path.join(ROOT, ".env")
        if os.path.exists(env_path):
            for line in open(env_path, encoding="utf-8"):
                line = line.strip()
                if line.startswith("DEEPSEEK_API_KEY="):
                    key = line.split("=", 1)[1]
    if not key:
        sys.exit("ERROR: 无 DEEPSEEK_API_KEY — 分类/起草必须 LLM (不降级)")
    return key


def _llm_text(prompt: str, ctx: str, max_tokens: int = 400) -> str:
    """DeepSeek 文本通道 (复用 email_drafter — 纯文本完整返回)。"""
    from email_drafter import _llm_generate_text
    _get_deepseek_key()
    return _llm_generate_text(prompt, ctx, max_tokens=max_tokens)


def _fetch_inbound(conn) -> list[dict]:
    """PG inbound_mail 未处理回复 (subject 含 Re:)。"""
    try:
        rows = conn.execute(
            "SELECT id, sender, subject, body FROM inbound_mail "
            "WHERE processed=0 AND subject ILIKE 'Re:%' ORDER BY id").fetchall()
        return [dict(r) for r in rows]
    except Exception as e:  # noqa: BLE001
        sys.exit(f"ERROR: inbound 查询失败: {str(e)[:100]} (不降级)")


def _classify(subject: str, body: str) -> dict:
    text = _llm_text(CLASSIFY_PROMPT, f"主题: {subject}\n回复:\n{body[:1500]}\n\n输出:")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        sys.exit(f"ERROR: 分类 LLM 未返回 JSON: {text[:120]} (不降级)")
    try:
        return json.loads(m.group())
    except Exception as e:  # noqa: BLE001
        sys.exit(f"ERROR: 分类 JSON 解析失败: {str(e)[:80]} (不降级)")


def _draft_reply(rt: str, subject: str, body: str) -> str:
    ctx = (f"回复类型: {rt}\n原主题: {subject}\n原始回复:\n{body[:1200]}\n\n请写跟进回复:")
    return _llm_text(DRAFT_PROMPT, ctx, max_tokens=300).strip()


def main() -> None:
    ap = argparse.ArgumentParser(description="B3 跟进执行器")
    ap.add_argument("--list", action="store_true", help="列未处理跟进候选")
    ap.add_argument("--process", type=int, default=0, help="处理前 N 条 (0=全部)")
    ap.add_argument("--send", type=int, default=0, help="发送已审跟进 (emails id)")
    args = ap.parse_args()

    from vibedollar_v2.pipeline.db import db_conn  # PG
    from marketing_db import insert_email, get_email, update_email_status

    conn = db_conn()
    cands = _fetch_inbound(conn)

    if args.list or (not args.process and not args.send):
        print(f"跟进候选 {len(cands)} 条 (processed=0 + Re:):")
        for c in cands:
            print(f"  #{c['id']} {c['sender'][:40]} — {str(c['subject'])[:50]}")
        conn.close()
        return

    if args.send:
        e = get_email(args.send)
        if not e:
            sys.exit(f"ERROR: emails #{args.send} 不存在")
        if e["status"] != "approved":
            sys.exit(f"ERROR: #{args.send} 状态 {e['status']} — 需先 approve (人工确认)")
        from outreach_mail import send as _send
        r = _send(e["to_addr"], e["subject"], e["body"], sender="hello@vibedollar.net")
        if not r or not r.get("ok"):
            sys.exit(f"ERROR: 发送失败: {str(r)[:120]} (不降级)")
        update_email_status(args.send, "sent", {"message_id": r.get("message_id")})
        # 标记 inbound processed
        try:
            dl = json.loads(e.get("decision_log") or "{}")
            conn.execute("UPDATE inbound_mail SET processed=1 WHERE id=?",
                         (dl.get("inbound_id", 0),))
            conn.commit()
        except Exception:  # noqa: BLE001
            pass
        print(f"✅ 已发送跟进 #{args.send} → {e['to_addr']} (Re: 跟进不计周配额)")
        conn.close()
        return

    # 处理: 分类 + 起草 + 落 draft
    batch = cands[: args.process] if args.process else cands
    made = 0
    for c in batch:
        try:
            cl = _classify(c["subject"], c["body"])
            rt = str(cl.get("type") or "thanks")
            if rt not in ("objection", "thanks", "trial", "irrelevant"):
                rt = "thanks"
            if rt == "irrelevant":
                conn.execute("UPDATE inbound_mail SET processed=1 WHERE id=?", (c["id"],))
                conn.commit()
                print(f"  # {c['id']} 不相关 — 标记 processed 跳过")
                continue
            reply = _draft_reply(rt, c["subject"], c["body"])
            subj = "Re: " + re.sub(r"^Re:\s*", "", str(c["subject"])).strip()
            eid = insert_email(
                subject=subj[:200], body=reply, to_addr=c["sender"],
                product="(followup)",
                evidence=[],  # 跟进无证据帖
                decision_log={"source": "followup", "inbound_id": c["id"],
                              "type": rt, "reason": cl.get("reason", "")[:100]})
            print(f"  ✅ 草稿 #{eid} ({rt}): {subj[:40]} → {c['sender'][:30]}")
            made += 1
        except Exception as e:  # noqa: BLE001
            sys.exit(f"ERROR: 处理 #{c['id']} 失败: {str(e)[:120]} (不降级)")
    conn.close()
    print(f"\n跟进草稿 {made} 条 → 人工审 (approve_drafts --show {', '.join(str(i) for i in range(0)) or '...'}) → --send 发送")


if __name__ == "__main__":
    main()
